#include "usb_printer_host.h"
#include "config.h"

#include <atomic>
#include <cstring>
#include "driver/gpio.h"
#include "soc/usb_wrap_struct.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "usb/usb_host.h"

namespace {

constexpr uint16_t VID_CH340  = 0x1A86;
constexpr uint16_t VID_CP210X = 0x10C4;
constexpr size_t USB_IN_TRANSFERS = 16;
constexpr size_t USB_RX_RING_SIZE = 16384;
constexpr size_t USB_RX_RING_MASK = USB_RX_RING_SIZE - 1;

enum class ChipType {
    UNKNOWN,
    CH340,
    CP210X,
    CDC_ACM
};

struct UsbHostState {
    usb_host_client_handle_t clientHandle = nullptr;
    usb_device_handle_t devHandle = nullptr;
    std::atomic<bool> connected{false};
    bool interfaceClaimed = false;
    uint8_t interfaceNumber = 0;
    uint8_t alternateSetting = 0;
    uint8_t epInAddr = 0;
    uint8_t epOutAddr = 0;
    uint16_t epInMaxPacket = 64;
    uint16_t epOutMaxPacket = 64;
    ChipType chipType = ChipType::UNKNOWN;

    usb_transfer_t* inTransfers[USB_IN_TRANSFERS] = {nullptr};
    usb_transfer_t* outTransfer = nullptr;
    SemaphoreHandle_t outMutex = nullptr;
    SemaphoreHandle_t outDoneSem = nullptr;

    // Bezzamkowy bufor kolowy SPSC (Core 0 zapisuje bajty, Core 1 sklada linie)
    uint8_t rxRing[USB_RX_RING_SIZE] = {0};
    std::atomic<size_t> rxHead{0};
    std::atomic<size_t> rxTail{0};
    std::atomic<uint32_t> rxDroppedBytes{0};
    std::atomic<uint32_t> rxTransferErrors{0};
    char rxLineBuf[513] = {0};
    size_t rxLineLen = 0;

    std::atomic<uint32_t> daemonLoops{0};
    std::atomic<uint32_t> clientLoops{0};
    std::atomic<uint8_t> pendingDevAddr{0};
    std::atomic<bool> pendingDisconnect{false};
};

UsbHostState g_usb;

const char* chipTypeName(ChipType t) {
    switch (t) {
        case ChipType::CH340:   return "CH340/CH341";
        case ChipType::CP210X:  return "CP210x";
        case ChipType::CDC_ACM: return "CDC-ACM";
        default:                return "Generic-Bulk";
    }
}

void pushRxBytes(const uint8_t* data, size_t len) {
    size_t head = g_usb.rxHead.load(std::memory_order_relaxed);
    size_t tail = g_usb.rxTail.load(std::memory_order_acquire);
    for (size_t i = 0; i < len; ++i) {
        size_t nextHead = (head + 1) & USB_RX_RING_MASK;
        if (nextHead == tail) {
            g_usb.rxDroppedBytes.fetch_add(1, std::memory_order_relaxed);
            break;
        }
        g_usb.rxRing[head] = data[i];
        head = nextHead;
    }
    g_usb.rxHead.store(head, std::memory_order_release);
}

void controlTransferCallback(usb_transfer_t* transfer) {
    SemaphoreHandle_t sem = static_cast<SemaphoreHandle_t>(transfer->context);
    if (sem != nullptr) {
        xSemaphoreGive(sem);
    }
}

esp_err_t sendControlOut(uint8_t bmRequestType, uint8_t bRequest, uint16_t wValue, uint16_t wIndex,
                         const uint8_t* payload = nullptr, uint16_t payloadLen = 0) {
    if (g_usb.devHandle == nullptr) {
        return ESP_ERR_INVALID_STATE;
    }

    usb_transfer_t* xfer = nullptr;
    esp_err_t err = usb_host_transfer_alloc(sizeof(usb_setup_packet_t) + payloadLen, 0, &xfer);
    if (err != ESP_OK) {
        return err;
    }

    SemaphoreHandle_t doneSem = xSemaphoreCreateBinary();
    if (doneSem == nullptr) {
        usb_host_transfer_free(xfer);
        return ESP_ERR_NO_MEM;
    }

    auto* setup = reinterpret_cast<usb_setup_packet_t*>(xfer->data_buffer);
    setup->bmRequestType = bmRequestType;
    setup->bRequest = bRequest;
    setup->wValue = wValue;
    setup->wIndex = wIndex;
    setup->wLength = payloadLen;

    if (payload != nullptr && payloadLen > 0) {
        memcpy(xfer->data_buffer + sizeof(usb_setup_packet_t), payload, payloadLen);
    }

    xfer->device_handle = g_usb.devHandle;
    xfer->bEndpointAddress = 0;
    xfer->num_bytes = sizeof(usb_setup_packet_t) + payloadLen;
    xfer->callback = controlTransferCallback;
    xfer->context = doneSem;

    err = usb_host_transfer_submit_control(g_usb.clientHandle, xfer);
    if (err == ESP_OK) {
        if (xSemaphoreTake(doneSem, pdMS_TO_TICKS(1000)) != pdTRUE) {
            err = ESP_ERR_TIMEOUT;
        } else if (xfer->status != USB_TRANSFER_STATUS_COMPLETED) {
            err = ESP_FAIL;
        }
    }

    vSemaphoreDelete(doneSem);
    usb_host_transfer_free(xfer);
    return err;
}

esp_err_t sendControlIn(uint8_t bmRequestType, uint8_t bRequest, uint16_t wValue, uint16_t wIndex,
                        uint8_t* outBuf, uint16_t len, int* outActual = nullptr) {
    if (g_usb.devHandle == nullptr || outBuf == nullptr) {
        return ESP_ERR_INVALID_STATE;
    }

    usb_transfer_t* xfer = nullptr;
    esp_err_t err = usb_host_transfer_alloc(sizeof(usb_setup_packet_t) + len, 0, &xfer);
    if (err != ESP_OK) {
        return err;
    }

    SemaphoreHandle_t doneSem = xSemaphoreCreateBinary();
    if (doneSem == nullptr) {
        usb_host_transfer_free(xfer);
        return ESP_ERR_NO_MEM;
    }

    auto* setup = reinterpret_cast<usb_setup_packet_t*>(xfer->data_buffer);
    setup->bmRequestType = bmRequestType;
    setup->bRequest = bRequest;
    setup->wValue = wValue;
    setup->wIndex = wIndex;
    setup->wLength = len;

    xfer->device_handle = g_usb.devHandle;
    xfer->bEndpointAddress = 0;
    xfer->num_bytes = sizeof(usb_setup_packet_t) + len;
    xfer->callback = controlTransferCallback;
    xfer->context = doneSem;

    err = usb_host_transfer_submit_control(g_usb.clientHandle, xfer);
    if (err == ESP_OK) {
        if (xSemaphoreTake(doneSem, pdMS_TO_TICKS(1000)) != pdTRUE) {
            err = ESP_ERR_TIMEOUT;
        } else if (xfer->status != USB_TRANSFER_STATUS_COMPLETED) {
            err = ESP_FAIL;
        } else {
            int actualData = xfer->actual_num_bytes - static_cast<int>(sizeof(usb_setup_packet_t));
            if (actualData > 0) {
                if (actualData > len) actualData = len;
                memcpy(outBuf, xfer->data_buffer + sizeof(usb_setup_packet_t), actualData);
            }
            if (outActual != nullptr) {
                *outActual = actualData;
            }
        }
    }

    vSemaphoreDelete(doneSem);
    usb_host_transfer_free(xfer);
    return err;
}

bool configureSerialChip() {
    vTaskDelay(pdMS_TO_TICKS(50));

    if (g_usb.chipType == ChipType::CH340) {
        // Obliczanie dzielnika i preskalera CH340/CH341 (wg sterownika ch341)
        uint32_t baud = BridgeConfig::PRINTER_USB_BAUD;
        uint32_t factor = (baud > 0) ? (1532620800UL / baud) : 0;
        uint8_t divisor = 3;
        while ((factor > 0xFFF0) && divisor > 0) {
            factor >>= 3;
            divisor--;
        }
        factor = 0x10000 - factor;
        uint16_t regValA = static_cast<uint16_t>((factor & 0xFF00) | divisor | 0x0080);
        uint16_t regValB = static_cast<uint16_t>(factor & 0x00FF);

        sendControlOut(0x40, 0xA1, 0x0000, 0x0000);           // CH341_REQ_SERIAL_INIT
        esp_err_t errBaud = sendControlOut(0x40, 0x9A, 0x1312, regValA); // Divisor + Prescaler
        sendControlOut(0x40, 0x9A, 0x0F2C, regValB);          // Fine-tune dzielnika
        esp_err_t errLcr  = sendControlOut(0x40, 0x9A, 0x2518, 0x00C3); // LCR: 8N1, enable RX/TX
        sendControlOut(0x40, 0xA4, 0x00DF, 0x0000);           // DTR + RTS active (opcjonalne)
        if (errBaud != ESP_OK || errLcr != ESP_OK) {
            Serial.printf("[USB] Ostrzezenie: blad konfiguracji CH340 (baud=%lu, errBaud=%d, lcr=%d)\n",
                          static_cast<unsigned long>(baud), static_cast<int>(errBaud), static_cast<int>(errLcr));
            return false;
        }
        Serial.printf("[USB] Skonfigurowano CH340G: %lu 8N1 (A=0x%04X, B=0x%04X)\n",
                      static_cast<unsigned long>(baud), regValA, regValB);
        return true;
    }

    if (g_usb.chipType == ChipType::CP210X) {
        uint32_t baud = BridgeConfig::PRINTER_USB_BAUD;
        esp_err_t err = ESP_OK;
        err |= sendControlOut(0x41, 0x00, 0x0001, g_usb.interfaceNumber); // IFC_ENABLE = 1
        err |= sendControlOut(0x41, 0x1E, 0x0000, g_usb.interfaceNumber,
                              reinterpret_cast<const uint8_t*>(&baud), sizeof(baud)); // SET_BAUDRATE
        err |= sendControlOut(0x41, 0x07, 0x0303, g_usb.interfaceNumber); // DTR/RTS
        if (err != ESP_OK) {
            Serial.printf("[USB] Ostrzezenie: blad konfiguracji CP210x (err=%d)\n", static_cast<int>(err));
            return false;
        }
        Serial.println("[USB] Skonfigurowano CP210x: 115200 8N1");
        return true;
    }

    if (g_usb.chipType == ChipType::CDC_ACM) {
        struct __attribute__((packed)) {
            uint32_t dwDTERate;
            uint8_t bCharFormat;
            uint8_t bParityType;
            uint8_t bDataBits;
        } lineCoding = { BridgeConfig::PRINTER_USB_BAUD, 0, 0, 8 };

        esp_err_t err = ESP_OK;
        err |= sendControlOut(0x21, 0x20, 0x0000, g_usb.interfaceNumber,
                              reinterpret_cast<const uint8_t*>(&lineCoding), sizeof(lineCoding));
        err |= sendControlOut(0x21, 0x22, 0x0003, g_usb.interfaceNumber); // DTR + RTS
        if (err != ESP_OK) {
            Serial.printf("[USB] Ostrzezenie: blad konfiguracji CDC-ACM (err=%d)\n", static_cast<int>(err));
            return false;
        }
        Serial.println("[USB] Skonfigurowano CDC-ACM: 115200 8N1");
        return true;
    }

    return true;
}

void inTransferCallback(usb_transfer_t* transfer) {
    if (!g_usb.connected.load(std::memory_order_acquire)) {
        return;
    }

    if (transfer->status == USB_TRANSFER_STATUS_COMPLETED) {
        if (transfer->actual_num_bytes > 0) {
            pushRxBytes(transfer->data_buffer, transfer->actual_num_bytes);
        }
    } else if (transfer->status != USB_TRANSFER_STATUS_CANCELED &&
               transfer->status != USB_TRANSFER_STATUS_NO_DEVICE) {
        g_usb.rxTransferErrors.fetch_add(1, std::memory_order_relaxed);
    }

    if (g_usb.connected.load(std::memory_order_acquire) && g_usb.devHandle != nullptr &&
        transfer->status != USB_TRANSFER_STATUS_CANCELED &&
        transfer->status != USB_TRANSFER_STATUS_NO_DEVICE) {
        usb_host_transfer_submit(transfer);
    }
}

void outTransferCallback(usb_transfer_t* transfer) {
    if (g_usb.outDoneSem != nullptr) {
        xSemaphoreGive(g_usb.outDoneSem);
    }
}

bool findBulkEndpoints(const usb_config_desc_t* configDesc) {
    int offset = 0;
    const uint8_t* p = reinterpret_cast<const uint8_t*>(configDesc);
    uint16_t totalLen = configDesc->wTotalLength;

    uint8_t curIf = 0;
    uint8_t curAlt = 0;
    uint8_t curClass = 0;
    uint8_t candidateIn = 0;
    uint8_t candidateOut = 0;
    uint16_t candidateInMps = 64;
    uint16_t candidateOutMps = 64;
    bool inValidIf = false;

    while (offset < totalLen) {
        uint8_t bLength = p[offset];
        if (bLength == 0) {
            break;
        }
        uint8_t bDescType = p[offset + 1];

        if (bDescType == USB_B_DESCRIPTOR_TYPE_INTERFACE && bLength >= sizeof(usb_intf_desc_t)) {
            if (inValidIf && candidateIn != 0 && candidateOut != 0) {
                break;
            }
            const auto* intf = reinterpret_cast<const usb_intf_desc_t*>(p + offset);
            curIf = intf->bInterfaceNumber;
            curAlt = intf->bAlternateSetting;
            curClass = intf->bInterfaceClass;
            candidateIn = 0;
            candidateOut = 0;
            inValidIf = true;
            if (g_usb.chipType == ChipType::UNKNOWN && curClass == USB_CLASS_CDC_DATA) {
                g_usb.chipType = ChipType::CDC_ACM;
            }
        } else if (bDescType == USB_B_DESCRIPTOR_TYPE_ENDPOINT && bLength >= sizeof(usb_ep_desc_t) && inValidIf) {
            const auto* ep = reinterpret_cast<const usb_ep_desc_t*>(p + offset);
            uint8_t xferType = ep->bmAttributes & USB_BM_ATTRIBUTES_XFERTYPE_MASK;
            if (xferType == USB_BM_ATTRIBUTES_XFER_BULK) {
                if (USB_EP_DESC_GET_EP_DIR(ep)) {
                    candidateIn = ep->bEndpointAddress;
                    candidateInMps = USB_EP_DESC_GET_MPS(ep);
                } else {
                    candidateOut = ep->bEndpointAddress;
                    candidateOutMps = USB_EP_DESC_GET_MPS(ep);
                }
            }
        }

        offset += bLength;
    }

    if (candidateIn != 0 && candidateOut != 0) {
        g_usb.interfaceNumber = curIf;
        g_usb.alternateSetting = curAlt;
        g_usb.epInAddr = candidateIn;
        g_usb.epOutAddr = candidateOut;
        g_usb.epInMaxPacket = candidateInMps > 0 ? candidateInMps : 64;
        g_usb.epOutMaxPacket = candidateOutMps > 0 ? candidateOutMps : 64;
        return true;
    }
    return false;
}

void cleanupDevice() {
    g_usb.connected.store(false, std::memory_order_release);

    for (size_t i = 0; i < USB_IN_TRANSFERS; ++i) {
        if (g_usb.inTransfers[i] != nullptr) {
            usb_host_transfer_free(g_usb.inTransfers[i]);
            g_usb.inTransfers[i] = nullptr;
        }
    }
    if (g_usb.outTransfer != nullptr) {
        usb_host_transfer_free(g_usb.outTransfer);
        g_usb.outTransfer = nullptr;
    }
    if (g_usb.interfaceClaimed && g_usb.devHandle != nullptr) {
        usb_host_interface_release(g_usb.clientHandle, g_usb.devHandle, g_usb.interfaceNumber);
        g_usb.interfaceClaimed = false;
    }
    if (g_usb.devHandle != nullptr) {
        usb_host_device_close(g_usb.clientHandle, g_usb.devHandle);
        g_usb.devHandle = nullptr;
    }

    g_usb.epInAddr = 0;
    g_usb.epOutAddr = 0;
    g_usb.chipType = ChipType::UNKNOWN;
    g_usb.rxHead.store(0, std::memory_order_relaxed);
    g_usb.rxTail.store(0, std::memory_order_relaxed);
    g_usb.rxLineLen = 0;
}

void openAndConfigureDevice(uint8_t devAddr) {
    if (g_usb.connected.load(std::memory_order_acquire) || g_usb.devHandle != nullptr) {
        return;
    }

    Serial.printf("[USB] Proba otwarcia urzadzenia (adres=%u)...\n", devAddr);

    if (usb_host_device_open(g_usb.clientHandle, devAddr, &g_usb.devHandle) != ESP_OK) {
        Serial.println("[USB] Blad otwarcia urzadzenia USB");
        return;
    }

    const usb_device_desc_t* devDesc = nullptr;
    if (usb_host_get_device_descriptor(g_usb.devHandle, &devDesc) != ESP_OK || devDesc == nullptr) {
        Serial.println("[USB] Blad odczytu deskryptora urzadzenia");
        cleanupDevice();
        return;
    }

    Serial.printf("[USB] VID: 0x%04X, PID: 0x%04X\n", devDesc->idVendor, devDesc->idProduct);

    if (devDesc->idVendor == VID_CH340) {
        g_usb.chipType = ChipType::CH340;
    } else if (devDesc->idVendor == VID_CP210X) {
        g_usb.chipType = ChipType::CP210X;
    } else if (devDesc->bDeviceClass == USB_CLASS_COMM) {
        g_usb.chipType = ChipType::CDC_ACM;
    } else {
        g_usb.chipType = ChipType::UNKNOWN;
    }

    const usb_config_desc_t* configDesc = nullptr;
    esp_err_t cfgErr = usb_host_get_active_config_descriptor(g_usb.devHandle, &configDesc);
    if (cfgErr == ESP_OK && configDesc != nullptr) {
        if (!findBulkEndpoints(configDesc)) {
            Serial.println("[USB] Nie znaleziono pary endpointow Bulk IN/OUT");
            cleanupDevice();
            return;
        }
    } else {
        Serial.printf("[USB] Brak aktywnego configDesc (err=%d: %s)\n",
                      static_cast<int>(cfgErr), esp_err_to_name(cfgErr));
        uint8_t cfgBuf[9] = {0};
        int actual = 0;
        esp_err_t getErr = sendControlIn(0x80, 0x06, 0x0200, 0x0000, cfgBuf, 9, &actual);
        Serial.printf("[USB] Test GET_CONFIG_DESC(9B): err=%d (%s), actual=%d, bytes=%02X %02X %02X %02X %02X %02X\n",
                      static_cast<int>(getErr), esp_err_to_name(getErr), actual,
                      cfgBuf[0], cfgBuf[1], cfgBuf[2], cfgBuf[3], cfgBuf[4], cfgBuf[5]);
        cleanupDevice();
        return;
    }

    Serial.printf("[USB] Uklad: %s | IF=%u | EP_IN=0x%02X (%uB) | EP_OUT=0x%02X (%uB)\n",
                  chipTypeName(g_usb.chipType), g_usb.interfaceNumber,
                  g_usb.epInAddr, g_usb.epInMaxPacket,
                  g_usb.epOutAddr, g_usb.epOutMaxPacket);

    if (usb_host_interface_claim(g_usb.clientHandle, g_usb.devHandle,
                                 g_usb.interfaceNumber, g_usb.alternateSetting) != ESP_OK) {
        Serial.println("[USB] Blad zajecia interfejsu USB");
        cleanupDevice();
        return;
    }
    g_usb.interfaceClaimed = true;

    configureSerialChip();

    for (size_t i = 0; i < USB_IN_TRANSFERS; ++i) {
        if (usb_host_transfer_alloc(g_usb.epInMaxPacket, 0, &g_usb.inTransfers[i]) != ESP_OK) {
            Serial.println("[USB] Blad alokacji buforow transferu IN");
            cleanupDevice();
            return;
        }
        g_usb.inTransfers[i]->device_handle = g_usb.devHandle;
        g_usb.inTransfers[i]->bEndpointAddress = g_usb.epInAddr;
        g_usb.inTransfers[i]->num_bytes = g_usb.epInMaxPacket;
        g_usb.inTransfers[i]->callback = inTransferCallback;
        g_usb.inTransfers[i]->context = nullptr;
    }

    if (usb_host_transfer_alloc(256, 0, &g_usb.outTransfer) != ESP_OK) {
        Serial.println("[USB] Blad alokacji bufora transferu OUT");
        cleanupDevice();
        return;
    }

    g_usb.outTransfer->device_handle = g_usb.devHandle;
    g_usb.outTransfer->bEndpointAddress = g_usb.epOutAddr;
    g_usb.outTransfer->callback = outTransferCallback;
    g_usb.outTransfer->context = nullptr;

    g_usb.rxHead.store(0, std::memory_order_relaxed);
    g_usb.rxTail.store(0, std::memory_order_relaxed);
    g_usb.rxDroppedBytes.store(0, std::memory_order_relaxed);
    g_usb.rxTransferErrors.store(0, std::memory_order_relaxed);
    g_usb.rxLineLen = 0;
    g_usb.connected.store(true, std::memory_order_release);

    size_t submitted = 0;
    for (size_t i = 0; i < USB_IN_TRANSFERS; ++i) {
        if (usb_host_transfer_submit(g_usb.inTransfers[i]) == ESP_OK) {
            submitted++;
        }
    }
    if (submitted == 0) {
        Serial.println("[USB] Blad uruchomienia nasluchu Bulk IN");
        cleanupDevice();
        return;
    }

    Serial.printf("[USB] Drukarka gotowa do komunikacji! (IN URBs=%u)\n", static_cast<unsigned int>(submitted));
}

void clientEventCallback(const usb_host_client_event_msg_t* eventMsg, void* arg) {
    if (eventMsg->event == USB_HOST_CLIENT_EVENT_NEW_DEV) {
        g_usb.pendingDevAddr.store(eventMsg->new_dev.address);
    } else if (eventMsg->event == USB_HOST_CLIENT_EVENT_DEV_GONE) {
        g_usb.pendingDisconnect.store(true);
    }
}

void usbDaemonTask(void* arg) {
    while (true) {
        g_usb.daemonLoops++;
        uint32_t eventFlags = 0;
        usb_host_lib_handle_events(pdMS_TO_TICKS(100), &eventFlags);
        if (eventFlags & USB_HOST_LIB_EVENT_FLAGS_NO_CLIENTS) {
            usb_host_device_free_all();
        }
    }
}

void usbClientTask(void* arg) {
    while (true) {
        g_usb.clientLoops++;
        usb_host_client_handle_events(g_usb.clientHandle, pdMS_TO_TICKS(100));
    }
}

} // namespace

bool UsbPrinterHost::begin() {
    g_usb.outMutex = xSemaphoreCreateMutex();
    g_usb.outDoneSem = xSemaphoreCreateBinary();

    if (g_usb.outMutex == nullptr || g_usb.outDoneSem == nullptr) {
        Serial.println("[USB] Blad alokacji prymitywow FreeRTOS");
        return false;
    }

    usb_host_config_t hostConfig = {};
    hostConfig.skip_phy_setup = false;
    hostConfig.intr_flags = ESP_INTR_FLAG_LEVEL1;

    esp_err_t err = usb_host_install(&hostConfig);
    if (err != ESP_OK) {
        Serial.printf("[USB] Blad usb_host_install: %d\n", static_cast<int>(err));
        return false;
    }

    USB_WRAP.otg_conf.ahb_clk_force_on = 1;
    USB_WRAP.otg_conf.phy_clk_force_on = 1;

    usb_host_client_config_t clientConfig = {};
    clientConfig.is_synchronous = false;
    clientConfig.max_num_event_msg = 5;
    clientConfig.async.client_event_callback = clientEventCallback;
    clientConfig.async.callback_arg = nullptr;

    err = usb_host_client_register(&clientConfig, &g_usb.clientHandle);
    if (err != ESP_OK) {
        Serial.printf("[USB] Blad usb_host_client_register: %d\n", static_cast<int>(err));
        return false;
    }

    xTaskCreatePinnedToCore(usbDaemonTask, "usb_daemon", 6144, nullptr, 20, nullptr, 0);
    xTaskCreatePinnedToCore(usbClientTask, "usb_client", 6144, nullptr, 19, nullptr, 0);

    Serial.println("[USB] Stos USB Host uruchomiony (oczekiwanie na drukarke...)");
    return true;
}

void UsbPrinterHost::poll() {
    if (g_usb.pendingDisconnect.exchange(false)) {
        Serial.println("[USB] Drukarka odlaczona / zasilacz 24V wylaczony");
        cleanupDevice();
    }

    uint8_t newAddr = g_usb.pendingDevAddr.exchange(0);
    if (newAddr != 0) {
        Serial.printf("[USB] Event NEW_DEV (adres=%u)\n", newAddr);
        openAndConfigureDevice(newAddr);
    }
}

bool UsbPrinterHost::isConnected() const {
    return g_usb.connected.load(std::memory_order_acquire);
}

bool UsbPrinterHost::sendRaw(const char* data, size_t len) {
    if (!g_usb.connected.load(std::memory_order_acquire) || g_usb.outTransfer == nullptr || g_usb.devHandle == nullptr) {
        return false;
    }
    if (data == nullptr || len == 0 || len > 250) {
        return false;
    }

    if (xSemaphoreTake(g_usb.outMutex, pdMS_TO_TICKS(500)) != pdTRUE) {
        return false;
    }

    // Wyczysc ewentualny zalegly semafor
    xSemaphoreTake(g_usb.outDoneSem, 0);

    memcpy(g_usb.outTransfer->data_buffer, data, len);
    g_usb.outTransfer->num_bytes = len;

    bool ok = false;
    if (usb_host_transfer_submit(g_usb.outTransfer) == ESP_OK) {
        if (xSemaphoreTake(g_usb.outDoneSem, pdMS_TO_TICKS(1000)) == pdTRUE) {
            ok = (g_usb.outTransfer->status == USB_TRANSFER_STATUS_COMPLETED);
        }
    }

    xSemaphoreGive(g_usb.outMutex);
    return ok;
}

bool UsbPrinterHost::sendLine(const String& line) {
    if (!g_usb.connected.load(std::memory_order_acquire) || g_usb.outTransfer == nullptr || g_usb.devHandle == nullptr) {
        return false;
    }

    String payload = line;
    if (!payload.endsWith("\n")) {
        payload += "\n";
    }
    return sendRaw(payload.c_str(), payload.length());
}

bool UsbPrinterHost::readLine(String& outLine) {
    size_t tail = g_usb.rxTail.load(std::memory_order_relaxed);
    size_t head = g_usb.rxHead.load(std::memory_order_acquire);

    while (tail != head) {
        char c = static_cast<char>(g_usb.rxRing[tail]);
        tail = (tail + 1) & USB_RX_RING_MASK;
        if (c == '\r') {
            continue;
        }
        if (c == '\n') {
            g_usb.rxTail.store(tail, std::memory_order_release);
            if (g_usb.rxLineLen > 0) {
                g_usb.rxLineBuf[g_usb.rxLineLen] = '\0';
                outLine = g_usb.rxLineBuf;
                g_usb.rxLineLen = 0;
                return true;
            }
        } else if (g_usb.rxLineLen < sizeof(g_usb.rxLineBuf) - 1) {
            g_usb.rxLineBuf[g_usb.rxLineLen++] = c;
        }
    }

    g_usb.rxTail.store(tail, std::memory_order_release);
    return false;
}

void UsbPrinterHost::discardPartialRxLine() {
    g_usb.rxLineLen = 0;
    g_usb.rxLineBuf[0] = '\0';
}

uint32_t UsbPrinterHost::rxDroppedBytes() const {
    return g_usb.rxDroppedBytes.load(std::memory_order_relaxed);
}

uint32_t UsbPrinterHost::rxTransferErrors() const {
    return g_usb.rxTransferErrors.load(std::memory_order_relaxed);
}

void UsbPrinterHost::printDiagnostics() const {
    usb_host_lib_info_t info = {};
    esp_err_t err = usb_host_lib_info(&info);

    uint8_t devAddrs[4] = {0};
    int numAddrs = 0;
    esp_err_t listErr = usb_host_device_addr_list_fill(4, devAddrs, &numAddrs);

    Serial.printf("[USB-DIAG] dev=%d clients=%d (err=%d) | addrs=%d (listErr=%d) | otg_conf=0x%08lX | dLoops=%lu cLoops=%lu | rxDrop=%lu\n",
                  info.num_devices, info.num_clients, static_cast<int>(err),
                  numAddrs, static_cast<int>(listErr),
                  static_cast<unsigned long>(USB_WRAP.otg_conf.val),
                  static_cast<unsigned long>(g_usb.daemonLoops.load()),
                  static_cast<unsigned long>(g_usb.clientLoops.load()),
                  static_cast<unsigned long>(g_usb.rxDroppedBytes.load()));

    if (listErr == ESP_OK && numAddrs > 0 && !g_usb.connected.load(std::memory_order_acquire)) {
        Serial.printf("[USB-DIAG] Znaleziono adres USB=%u bez eventu NEW_DEV -> otwieram...\n", devAddrs[0]);
        openAndConfigureDevice(devAddrs[0]);
    } else if (info.num_devices > 0 && numAddrs == 0 && !g_usb.connected.load(std::memory_order_acquire)) {
        usb_device_handle_t testHdl = nullptr;
        esp_err_t openErr = usb_host_device_open(g_usb.clientHandle, 1, &testHdl);
        Serial.printf("[USB-DIAG] test open(addr=1) -> err=%d (%s)\n",
                      static_cast<int>(openErr), esp_err_to_name(openErr));
        if (openErr == ESP_OK && testHdl != nullptr) {
            usb_host_device_close(g_usb.clientHandle, testHdl);
            openAndConfigureDevice(1);
        }
    }
}
