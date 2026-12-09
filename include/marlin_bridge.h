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

enum class BridgeSpoolSource : uint8_t {
    NONE = 0,
    PSRAM = 1,
    LITTLEFS = 2
};

enum class BridgeTransferMode : uint8_t {
    NONE = 0,
    ASCII = 1,
    BFT = 2
};

enum class UploadInitStatus : uint8_t {
    OK = 0,
    BUSY = 1,
    TOO_LARGE = 2,
    STORAGE_ERROR = 3
};

struct SdFileEntry {
    char shortPath[128] = {0};
    char longPath[256] = {0};
    uint64_t sizeBytes = 0;
};

struct SdFileListSnapshot {
    bool valid = false;
    bool refreshing = false;
    bool mediaPresent = true;
    bool truncated = false;
    uint32_t seq = 0;
    uint32_t updatedMs = 0;
    char error[128] = {0};
    size_t count = 0;
};

struct BridgeTelemetry {
    uint32_t resendTotal = 0;
    uint32_t lastResendCount = 0;
    uint32_t lastTransferBytes = 0;
    uint32_t lastTransferMs = 0;
    float lastTransferKbps = 0.0f;
    uint32_t usbRxDropped = 0;
    uint32_t usbRxErrors = 0;
    BridgeSpoolSource lastSpoolSource = BridgeSpoolSource::NONE;
    bool bftDetected = false;
    bool bftSupported = false;
    bool amlSupported = false;
    bool bftEnabled = true;
    BridgeTransferMode lastTransferMode = BridgeTransferMode::NONE;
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
    QUEUE_FULL = 4,
    NOT_FOUND = 5
};

struct BridgeExecSnapshot {
    bool found = false;
    uint32_t id = 0;
    BridgeExecState state = BridgeExecState::QUEUED;
    char command[160] = {0};
    char error[128] = {0};
    uint32_t createdMs = 0;
    uint32_t startedMs = 0;
    uint32_t finishedMs = 0;
    bool truncated = false;
    String output;
};

/**
 * @brief Warstwa protokolu Marlina (M105, kolejkowanie komend, kontrola "ok", konsola PSRAM, exec, M28/M29, SD, LittleFS).
 */
class MarlinBridge {
public:
    bool begin(UsbPrinterHost* usbHost, bool littleFsReady = false);
    void update();

    bool enqueueCommand(const String& gcode);
    ExecEnqueueStatus enqueueExec(const String& gcode, uint32_t& outId, uint32_t customTimeoutMs = 0);
    bool getExecSnapshot(uint32_t id, BridgeExecSnapshot& out) const;

    // Zarzadzanie plikami karty SD drukarki (M20 L / M23+M24 / M524 / M30)
    bool requestSdListRefresh();
    size_t copySdFiles(SdFileEntry* outEntries, size_t maxEntries, SdFileListSnapshot& outMeta) const;
    ExecEnqueueStatus enqueueSdPrint(const String& path,
                                     uint32_t& outId,
                                     char* outShortPath = nullptr,
                                     size_t shortMax = 0,
                                     char* outLongPath = nullptr,
                                     size_t longMax = 0);
    ExecEnqueueStatus enqueueSdCancel(uint32_t& outId);
    ExecEnqueueStatus enqueueSdDelete(const String& path,
                                      uint32_t& outId,
                                      char* outShortPath = nullptr,
                                      size_t shortMax = 0,
                                      char* outLongPath = nullptr,
                                      size_t longMax = 0);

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

    // Obsluga hybrydowego buforowania G-code (PSRAM <= 6 MB / LittleFS > 6 MB) i zapisu na karte SD
    UploadInitStatus beginHttpUpload(const String& filename, size_t expectedSize, bool startPrintAfter);
    bool writeHttpUploadChunk(const uint8_t* data, size_t len);
    bool finishHttpUpload();
    void abortHttpUpload(const char* reason = nullptr);

    BridgeUploadState getUploadState() const;
    BridgeSpoolSource getActiveSpoolSource() const;
    BridgeTransferMode getActiveTransferMode() const;
    bool setBftEnabled(bool enabled);
    bool isBftEnabled() const;
    bool isBftSupported() const;
    bool isAmlSupported() const;
    String getLastError() const;
    size_t getUploadProgressBytes() const;
    size_t getUploadTotalBytes() const;
};
