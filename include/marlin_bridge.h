#pragma once

#include <Arduino.h>
#include "config.h"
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
    uint32_t usbRxDropped = 0;
    uint32_t usbRxErrors = 0;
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

enum class ConsoleDir : uint8_t {
    TX = 0,
    RX = 1,
    INFO = 2
};

struct ConsoleEntry {
    uint32_t seq = 0;
    uint32_t tsMs = 0;
    ConsoleDir dir = ConsoleDir::RX;
    char text[BridgeConfig::CONSOLE_LINE_MAX] = {0};
};

enum class BridgeExecState : uint8_t {
    QUEUED = 0,
    RUNNING = 1,
    DONE = 2,
    ERROR = 3,
    TIMEOUT = 4
};

enum class ExecEnqueueStatus : uint8_t {
    OK = 0,
    BUSY_SD_TRANSFER = 1,
    PRINTER_OFFLINE = 2,
    INVALID_COMMAND = 3,
    QUEUE_FULL = 4
};

struct BridgeExecSnapshot {
    bool found = false;
    uint32_t id = 0;
    BridgeExecState state = BridgeExecState::QUEUED;
    char command[128] = {0};
    char error[128] = {0};
    uint32_t createdMs = 0;
    uint32_t startedMs = 0;
    uint32_t finishedMs = 0;
    bool truncated = false;
    String output;
};

/**
 * @brief Warstwa protokolu Marlina (M105, kolejkowanie komend, kontrola "ok", konsola PSRAM, exec, M28/M29).
 */
class MarlinBridge {
public:
    bool begin(UsbPrinterHost* usbHost);
    void update();

    bool enqueueCommand(const String& gcode);
    ExecEnqueueStatus enqueueExec(const String& gcode, uint32_t& outId, uint32_t customTimeoutMs = 0);
    bool getExecSnapshot(uint32_t id, BridgeExecSnapshot& out) const;

    size_t copyConsoleSince(uint32_t sinceSeq,
                            ConsoleEntry* outEntries,
                            size_t maxEntries,
                            uint32_t& outLastSeq,
                            uint32_t& outOldestSeq,
                            bool& outTruncated,
                            bool& outFilterTemp) const;
    void setConsoleFilterTemp(bool enabled);
    bool isConsoleFilterTemp() const;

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
