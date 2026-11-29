#pragma once

#include <Arduino.h>
#include "usb_printer_host.h"

struct PrinterTemperatures {
    float hotendActual = 0.0f;
    float hotendTarget = 0.0f;
    float bedActual = 0.0f;
    float bedTarget = 0.0f;
    bool valid = false;
    uint32_t lastUpdateMs = 0;
};

struct BridgeTelemetry {
    uint32_t resendTotal = 0;
    uint32_t lastResendCount = 0;
    uint32_t lastTransferBytes = 0;
    uint32_t lastTransferMs = 0;
    float lastTransferKbps = 0.0f;
};

enum class BridgeUploadState {
    IDLE,
    RECEIVING_HTTP,
    SD_OPENING,
    SD_STREAMING,
    SD_CLOSING,
    SD_REFRESHING,
    STARTING_PRINT
};

/**
 * @brief Warstwa protokolu Marlina (M105, kolejkowanie komend, kontrola "ok", M28/M29 w PSRAM).
 */
class MarlinBridge {
public:
    bool begin(UsbPrinterHost* usbHost);
    void update();

    bool enqueueCommand(const String& gcode);
    PrinterTemperatures getTemperatures() const;
    BridgeTelemetry getTelemetry() const;
    bool isPrinterConnected() const;
    bool isBusyWithSdTransfer() const;

    // Obsluga buforowanego zapisu G-code z HTTP do PSRAM i nastepnie na karte SD drukarki
    bool beginHttpUpload(const String& filename, size_t expectedSize, bool startPrintAfter);
    bool writeHttpUploadChunk(const uint8_t* data, size_t len);
    bool finishHttpUpload();
    void abortHttpUpload();

    BridgeUploadState getUploadState() const;
    String getLastError() const;
    size_t getUploadProgressBytes() const;
    size_t getUploadTotalBytes() const;
};
