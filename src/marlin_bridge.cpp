#include "marlin_bridge.h"
#include "config.h"

#include <cstring>
#include <vector>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

namespace {

constexpr size_t MAX_PSRAM_GCODE_BYTES = 6 * 1024 * 1024; // 6 MB z 8 MB PSRAM
constexpr size_t CMD_QUEUE_MAX = 32;

struct MarlinState {
    UsbPrinterHost* usb = nullptr;
    SemaphoreHandle_t mutex = nullptr;

    PrinterTemperatures temps;
    uint32_t lastTempPollMs = 0;

    std::vector<String> cmdQueue;
    bool waitingForCmdOk = false;
    uint32_t cmdSentMs = 0;

    // Bufor PSRAM dla odbieranego G-code
    uint8_t* psramBuf = nullptr;
    size_t psramCapacity = 0;
    size_t uploadLen = 0;
    size_t streamOffset = 0;
    String targetFilename;
    bool startPrintAfter = false;
    BridgeUploadState uploadState = BridgeUploadState::IDLE;
    bool waitingForSdOk = false;
    uint32_t sdStepSentMs = 0;
    String lastError;
};

MarlinState g_marlin;

String sanitizeSdFilename(const String& rawName) {
    // Wyciagnij samą nazwę pliku bez ścieżki
    int slash = rawName.lastIndexOf('/');
    int bslash = rawName.lastIndexOf('\\');
    int cut = max(slash, bslash);
    String name = (cut >= 0) ? rawName.substring(cut + 1) : rawName;

    String clean;
    clean.reserve(name.length());
    for (size_t i = 0; i < name.length(); ++i) {
        char c = name[i];
        if (isalnum(static_cast<unsigned char>(c)) || c == '_' || c == '-' || c == '.') {
            clean += c;
        } else if (c == ' ') {
            clean += '_';
        }
    }
    if (clean.length() == 0) {
        clean = "print.gco";
    }
    // Marlin na karcie SD bezpiecznie przyjmuje nazwy do ~20 znaków
    if (clean.length() > 20) {
        int dot = clean.lastIndexOf('.');
        String ext = (dot >= 0) ? clean.substring(dot) : ".gco";
        if (ext.length() > 6) ext = ".gco";
        clean = clean.substring(0, 20 - ext.length()) + ext;
    }
    return clean;
}

void parseTemperatureLine(const String& line) {
    // Przyklad Marlina: "ok T:21.25 /0.00 B:21.87 /0.00 @:0 B@:0"
    int tIdx = line.indexOf("T:");
    if (tIdx < 0) {
        return;
    }

    float tAct = 0.0f, tTgt = 0.0f, bAct = 0.0f, bTgt = 0.0f;
    tAct = line.substring(tIdx + 2).toFloat();
    int tSlash = line.indexOf('/', tIdx);
    if (tSlash > tIdx) {
        tTgt = line.substring(tSlash + 1).toFloat();
    }

    int bIdx = line.indexOf("B:");
    if (bIdx >= 0) {
        bAct = line.substring(bIdx + 2).toFloat();
        int bSlash = line.indexOf('/', bIdx);
        if (bSlash > bIdx) {
            bTgt = line.substring(bSlash + 1).toFloat();
        }
    }

    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        g_marlin.temps.hotendActual = tAct;
        g_marlin.temps.hotendTarget = tTgt;
        g_marlin.temps.bedActual = bAct;
        g_marlin.temps.bedTarget = bTgt;
        g_marlin.temps.valid = true;
        g_marlin.temps.lastUpdateMs = millis();
        xSemaphoreGive(g_marlin.mutex);
    }
}

bool extractNextGcodeLine(String& outLine) {
    while (g_marlin.streamOffset < g_marlin.uploadLen) {
        size_t start = g_marlin.streamOffset;
        size_t end = start;
        while (end < g_marlin.uploadLen && g_marlin.psramBuf[end] != '\n') {
            end++;
        }
        g_marlin.streamOffset = (end < g_marlin.uploadLen) ? (end + 1) : end;

        // Zbuduj linię i usuń \r oraz komentarz ';'
        String line;
        line.reserve(end - start);
        for (size_t i = start; i < end; ++i) {
            char c = static_cast<char>(g_marlin.psramBuf[i]);
            if (c == '\r') continue;
            if (c == ';') break;
            line += c;
        }
        line.trim();
        if (line.length() > 0) {
            outLine = line;
            return true;
        }
    }
    return false;
}

void processSdTransfer(bool gotOk, const String& rxLine) {
    if (g_marlin.usb == nullptr || !g_marlin.usb->isConnected()) {
        g_marlin.lastError = "Utracono polaczenie USB podczas zapisu na SD";
        g_marlin.uploadState = BridgeUploadState::IDLE;
        g_marlin.waitingForSdOk = false;
        return;
    }

    uint32_t now = millis();
    if (g_marlin.waitingForSdOk) {
        if (gotOk) {
            g_marlin.waitingForSdOk = false;
        } else if (now - g_marlin.sdStepSentMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS) {
            g_marlin.lastError = "Timeout odpowiedzi ok z Marlina podczas zapisu SD";
            Serial.printf("[MARLIN] %s\n", g_marlin.lastError.c_str());
            g_marlin.uploadState = BridgeUploadState::IDLE;
            g_marlin.waitingForSdOk = false;
            return;
        } else {
            return;
        }
    }

    switch (g_marlin.uploadState) {
        case BridgeUploadState::SD_OPENING: {
            String cmd = "M28 " + g_marlin.targetFilename;
            if (g_marlin.usb->sendLine(cmd)) {
                Serial.printf("[SD] %s\n", cmd.c_str());
                g_marlin.waitingForSdOk = true;
                g_marlin.sdStepSentMs = now;
                g_marlin.uploadState = BridgeUploadState::SD_STREAMING;
            }
            break;
        }

        case BridgeUploadState::SD_STREAMING: {
            if (rxLine.indexOf("open failed") >= 0) {
                g_marlin.lastError = "Blad otwarcia pliku na karcie SD (brak karty SD?)";
                Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
                g_marlin.uploadState = BridgeUploadState::IDLE;
                return;
            }
            String nextLine;
            if (extractNextGcodeLine(nextLine)) {
                if (g_marlin.usb->sendLine(nextLine)) {
                    g_marlin.waitingForSdOk = true;
                    g_marlin.sdStepSentMs = now;
                }
            } else {
                g_marlin.uploadState = BridgeUploadState::SD_CLOSING;
            }
            break;
        }

        case BridgeUploadState::SD_CLOSING: {
            if (g_marlin.usb->sendLine("M29")) {
                Serial.println("[SD] M29 (zapis zakonczony)");
                g_marlin.waitingForSdOk = true;
                g_marlin.sdStepSentMs = now;
                if (g_marlin.startPrintAfter) {
                    g_marlin.uploadState = BridgeUploadState::STARTING_PRINT;
                } else {
                    g_marlin.uploadState = BridgeUploadState::IDLE;
                }
            }
            break;
        }

        case BridgeUploadState::STARTING_PRINT: {
            String selectAndPrint = "M23 " + g_marlin.targetFilename;
            if (g_marlin.usb->sendLine(selectAndPrint)) {
                Serial.printf("[SD] %s -> M24\n", selectAndPrint.c_str());
                delay(50);
                g_marlin.usb->sendLine("M24");
                g_marlin.uploadState = BridgeUploadState::IDLE;
            }
            break;
        }

        default:
            break;
    }
}

} // namespace

bool MarlinBridge::begin(UsbPrinterHost* usbHost) {
    g_marlin.usb = usbHost;
    g_marlin.mutex = xSemaphoreCreateMutex();
    if (g_marlin.mutex == nullptr) {
        return false;
    }

    if (psramFound()) {
        g_marlin.psramBuf = static_cast<uint8_t*>(ps_malloc(MAX_PSRAM_GCODE_BYTES));
        if (g_marlin.psramBuf != nullptr) {
            g_marlin.psramCapacity = MAX_PSRAM_GCODE_BYTES;
            Serial.printf("[MARLIN] Zaalokowano bufor PSRAM: %u bajtow\n",
                          static_cast<unsigned int>(g_marlin.psramCapacity));
        }
    }

    if (g_marlin.psramBuf == nullptr) {
        Serial.println("[MARLIN] OSTRZEZENIE: brak bufora PSRAM dla plikow G-code!");
    }
    return true;
}

void MarlinBridge::update() {
    if (g_marlin.usb == nullptr) {
        return;
    }

    String rxLine;
    bool gotOk = false;
    while (g_marlin.usb->readLine(rxLine)) {
        if (rxLine.indexOf("T:") >= 0) {
            parseTemperatureLine(rxLine);
        }
        if (rxLine.startsWith("ok") || rxLine.indexOf(" ok") >= 0) {
            gotOk = true;
        }
        if (g_marlin.uploadState == BridgeUploadState::IDLE) {
            Serial.printf("[ENDER -> ESP] %s\n", rxLine.c_str());
        }
    }

    if (!g_marlin.usb->isConnected()) {
        if (g_marlin.uploadState != BridgeUploadState::IDLE &&
            g_marlin.uploadState != BridgeUploadState::RECEIVING_HTTP) {
            g_marlin.uploadState = BridgeUploadState::IDLE;
            g_marlin.waitingForSdOk = false;
        }
        g_marlin.waitingForCmdOk = false;
        return;
    }

    // Priorytet 1: Trwajacy transfer pliku G-code na karte SD drukarki
    if (g_marlin.uploadState != BridgeUploadState::IDLE &&
        g_marlin.uploadState != BridgeUploadState::RECEIVING_HTTP) {
        processSdTransfer(gotOk, rxLine);
        return;
    }

    uint32_t now = millis();
    if (g_marlin.waitingForCmdOk) {
        if (gotOk || (now - g_marlin.cmdSentMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS)) {
            g_marlin.waitingForCmdOk = false;
        } else {
            return;
        }
    }

    // Priorytet 2: Kolejka komend recznych z OctoPrint API
    String nextCmd;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
        if (!g_marlin.cmdQueue.empty()) {
            nextCmd = g_marlin.cmdQueue.front();
            g_marlin.cmdQueue.erase(g_marlin.cmdQueue.begin());
        }
        xSemaphoreGive(g_marlin.mutex);
    }

    if (nextCmd.length() > 0) {
        if (g_marlin.usb->sendLine(nextCmd)) {
            Serial.printf("[ESP -> ENDER] %s\n", nextCmd.c_str());
            g_marlin.waitingForCmdOk = true;
            g_marlin.cmdSentMs = now;
        }
        return;
    }

    // Priorytet 3: Cykliczne odpytywanie temperatur (M105)
    if (now - g_marlin.lastTempPollMs >= BridgeConfig::TEMP_POLL_INTERVAL_MS) {
        g_marlin.lastTempPollMs = now;
        if (g_marlin.usb->sendLine("M105")) {
            g_marlin.waitingForCmdOk = true;
            g_marlin.cmdSentMs = now;
        }
    }
}

bool MarlinBridge::enqueueCommand(const String& gcode) {
    String trimmed = gcode;
    trimmed.trim();
    if (trimmed.length() == 0) {
        return false;
    }

    bool added = false;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (g_marlin.cmdQueue.size() < CMD_QUEUE_MAX) {
            g_marlin.cmdQueue.push_back(trimmed);
            added = true;
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return added;
}

PrinterTemperatures MarlinBridge::getTemperatures() const {
    PrinterTemperatures copy;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        copy = g_marlin.temps;
        xSemaphoreGive(g_marlin.mutex);
    }
    return copy;
}

bool MarlinBridge::isPrinterConnected() const {
    return g_marlin.usb != nullptr && g_marlin.usb->isConnected();
}

bool MarlinBridge::isBusyWithSdTransfer() const {
    return g_marlin.uploadState != BridgeUploadState::IDLE;
}

bool MarlinBridge::beginHttpUpload(const String& filename, size_t expectedSize, bool startPrintAfter) {
    if (g_marlin.psramBuf == nullptr || g_marlin.uploadState != BridgeUploadState::IDLE) {
        g_marlin.lastError = "Bufor PSRAM niedostepny lub trwa inny zapis";
        return false;
    }
    if (expectedSize > g_marlin.psramCapacity) {
        g_marlin.lastError = "Plik przekracza limit 6 MB bufora PSRAM";
        return false;
    }

    g_marlin.targetFilename = sanitizeSdFilename(filename);
    g_marlin.startPrintAfter = startPrintAfter;
    g_marlin.uploadLen = 0;
    g_marlin.streamOffset = 0;
    g_marlin.lastError = "";
    g_marlin.waitingForSdOk = false;
    g_marlin.uploadState = BridgeUploadState::RECEIVING_HTTP;
    Serial.printf("[SD] Rozpoczeto odbior pliku: %s (print=%d)\n",
                  g_marlin.targetFilename.c_str(), startPrintAfter ? 1 : 0);
    return true;
}

bool MarlinBridge::writeHttpUploadChunk(const uint8_t* data, size_t len) {
    if (g_marlin.uploadState != BridgeUploadState::RECEIVING_HTTP || g_marlin.psramBuf == nullptr) {
        return false;
    }
    if (g_marlin.uploadLen + len > g_marlin.psramCapacity) {
        g_marlin.lastError = "Plik przekracza pojemnosc 6 MB PSRAM";
        abortHttpUpload();
        return false;
    }
    memcpy(g_marlin.psramBuf + g_marlin.uploadLen, data, len);
    g_marlin.uploadLen += len;
    return true;
}

bool MarlinBridge::finishHttpUpload() {
    if (g_marlin.uploadState != BridgeUploadState::RECEIVING_HTTP) {
        return false;
    }
    Serial.printf("[SD] Odebrano do PSRAM %u bajtow -> start zapisu na SD...\n",
                  static_cast<unsigned int>(g_marlin.uploadLen));
    g_marlin.streamOffset = 0;
    g_marlin.waitingForSdOk = false;
    g_marlin.uploadState = BridgeUploadState::SD_OPENING;
    return true;
}

void MarlinBridge::abortHttpUpload() {
    g_marlin.uploadState = BridgeUploadState::IDLE;
    g_marlin.uploadLen = 0;
    g_marlin.streamOffset = 0;
}

BridgeUploadState MarlinBridge::getUploadState() const {
    return g_marlin.uploadState;
}

String MarlinBridge::getLastError() const {
    return g_marlin.lastError;
}

size_t MarlinBridge::getUploadProgressBytes() const {
    return g_marlin.streamOffset;
}

size_t MarlinBridge::getUploadTotalBytes() const {
    return g_marlin.uploadLen;
}
