#include "marlin_bridge.h"
#include "config.h"

#include <LittleFS.h>
#include <atomic>
#include <cctype>
#include <cstring>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

namespace {

constexpr size_t MAX_PSRAM_GCODE_BYTES = BridgeConfig::PSRAM_STREAM_BUFFER_BYTES; // 6 MB z 8 MB PSRAM
constexpr size_t CMD_QUEUE_MAX = 32;
constexpr size_t EXEC_SLOTS = 10;
constexpr size_t EXEC_BUF_BYTES = 65536;        // 64 KB na odpowiedz transakcji (10 * 64 KB = 640 KB w PSRAM)
constexpr uint8_t SD_MAX_IN_FLIGHT_LINES = 4;   // Maks. liczba linii w oknie
constexpr uint16_t SD_MAX_IN_FLIGHT_BYTES = 120; // Limit dla 3x G1 w oknie (test z SD_TX_BATCH_MAX = 64)
constexpr size_t SD_TX_BATCH_MAX = 64;          // Max 64B na pojedynczy USB sendRaw() (ochrona FIFO CH340G)
constexpr size_t SD_HISTORY_SLOTS = 32;
constexpr uint32_t SD_LIST_TIMEOUT_MS = 30000;  // 30 s max na pelne M20 L z podkatalogami

constexpr uint8_t BFT_PROTO_CONTROL = 0;
constexpr uint8_t BFT_PROTO_FILE_TRANSFER = 1;
constexpr uint8_t BFT_CTRL_SYNC = 1;
constexpr uint8_t BFT_CTRL_CLOSE = 2;
constexpr uint8_t BFT_FT_QUERY = 0;
constexpr uint8_t BFT_FT_OPEN = 1;
constexpr uint8_t BFT_FT_CLOSE = 2;
constexpr uint8_t BFT_FT_WRITE = 3;
constexpr uint8_t BFT_FT_ABORT = 4;

enum class ActiveCmdKind : uint8_t {
    NONE = 0,
    SYNC_RESET = 1,
    TEMP_POLL = 2,
    MANUAL_CMD = 3,
    EXEC_CMD = 4,
    SD_LIST = 5,
    CAPS_PROBE = 6
};

enum class BftPhase : uint8_t {
    NONE = 0,
    WAIT_M28_B1_OK = 1,
    WAIT_SYNC_SS = 2,
    WAIT_ABORT_BEFORE_OPEN = 3,
    WAIT_OPEN_ACK = 4,
    STREAM_WRITE = 5,
    WAIT_FILE_CLOSE_ACK = 6,
    WAIT_CTRL_CLOSE_ACK = 7
};

enum class ExecPostAction : uint8_t {
    NONE = 0,
    SD_PRINT_M23_M24 = 1,
    SD_PRINT_WAIT_M24 = 2,
    SD_DELETE_M30 = 3,
    SD_CANCEL_M524 = 4
};

struct QueuedCmd {
    char text[160] = {0};
    uint32_t execId = 0; // 0 = komenda bez transakcji lub wew. komenda mostka
    uint32_t customTimeoutMs = 0;
    bool isSdList = false;
    bool isCapsProbe = false;
    ExecPostAction postAction = ExecPostAction::NONE;
    char targetShortPath[128] = {0};
};

struct SentBftPacket {
    uint8_t seq = 0;
    uint16_t packetLen = 0;
    uint16_t payloadLen = 0;
    uint8_t packet[128] = {0};
};

struct BftRxEvents {
    bool sawSwitchToBinary = false;
    bool sawAsciiOk = false;
    bool sawSs = false;
    uint8_t ssSync = 0;
    uint16_t ssBufSize = 96;
    bool sawPftSuccess = false;
    bool sawPftBusy = false;
    bool sawPftFail = false;
    bool hasResend = false;
    uint8_t resendSeq = 0;
    bool hasFatal = false;
    bool sawError = false;
    uint8_t okSeqs[16] = {0};
    uint8_t okSeqCount = 0;
};

struct ExecSlot {
    uint32_t id = 0;
    BridgeExecState state = BridgeExecState::QUEUED;
    char command[160] = {0};
    char error[128] = {0};
    uint32_t createdMs = 0;
    uint32_t startedMs = 0;
    uint32_t finishedMs = 0;
    bool truncated = false;
    char* buf = nullptr; // EXEC_BUF_BYTES w PSRAM
    size_t len = 0;
};

struct SentSdLine {
    uint32_t lineNum = 0;
    char formatted[112] = {0}; // z koncowym '\n'
    uint8_t len = 0;
};

// Abstrakcja zrodla bajtow G-code (PSRAM <= 6 MB lub LittleFS > 6 MB ze statycznym buforem read-ahead 4 KB)
class GcodeSource {
public:
    void setIoBuffer(uint8_t* buf, size_t capacity) {
        ioBuf_ = buf;
        ioBufCap_ = capacity;
    }

    bool openPsram(const uint8_t* data, size_t totalLen) {
        close();
        if (data == nullptr) {
            return false;
        }
        mode_ = BridgeSpoolSource::PSRAM;
        psramPtr_ = data;
        totalLen_ = totalLen;
        pos_ = 0;
        return true;
    }

    bool openLittleFs(const char* path, size_t totalLen) {
        close();
        if (path == nullptr || ioBuf_ == nullptr || ioBufCap_ == 0) {
            return false;
        }
        file_ = LittleFS.open(path, FILE_READ);
        if (!file_) {
            return false;
        }
        size_t actualSize = file_.size();
        mode_ = BridgeSpoolSource::LITTLEFS;
        totalLen_ = (totalLen > 0 && totalLen <= actualSize) ? totalLen : actualSize;
        pos_ = 0;
        winStart_ = 0;
        winLen_ = 0;
        return true;
    }

    void close() {
        if (file_) {
            file_.close();
        }
        mode_ = BridgeSpoolSource::NONE;
        psramPtr_ = nullptr;
        totalLen_ = 0;
        pos_ = 0;
        winStart_ = 0;
        winLen_ = 0;
    }

    BridgeSpoolSource mode() const { return mode_; }
    size_t position() const { return pos_; }
    size_t totalSize() const { return totalLen_; }

    bool seek(size_t newPos) {
        if (newPos > totalLen_) {
            return false;
        }
        pos_ = newPos;
        return true;
    }

    bool readByte(uint8_t& outByte) {
        if (pos_ >= totalLen_) {
            return false;
        }
        if (mode_ == BridgeSpoolSource::PSRAM) {
            outByte = psramPtr_[pos_++];
            return true;
        }
        if (mode_ == BridgeSpoolSource::LITTLEFS) {
            if (pos_ < winStart_ || pos_ >= (winStart_ + winLen_)) {
                if (!refillWindow(pos_)) {
                    return false;
                }
            }
            outByte = ioBuf_[pos_ - winStart_];
            pos_++;
            return true;
        }
        return false;
    }

    size_t readBytes(uint8_t* dst, size_t maxLen) {
        if (dst == nullptr || maxLen == 0 || pos_ >= totalLen_) {
            return 0;
        }
        size_t avail = totalLen_ - pos_;
        size_t toRead = (maxLen < avail) ? maxLen : avail;
        if (mode_ == BridgeSpoolSource::PSRAM) {
            memcpy(dst, psramPtr_ + pos_, toRead);
            pos_ += toRead;
            return toRead;
        }
        if (mode_ == BridgeSpoolSource::LITTLEFS) {
            size_t copied = 0;
            while (copied < toRead) {
                if (pos_ < winStart_ || pos_ >= (winStart_ + winLen_)) {
                    if (!refillWindow(pos_)) {
                        break;
                    }
                }
                size_t inWin = (winStart_ + winLen_) - pos_;
                size_t rem = toRead - copied;
                size_t n = (rem < inWin) ? rem : inWin;
                memcpy(dst + copied, ioBuf_ + (pos_ - winStart_), n);
                pos_ += n;
                copied += n;
            }
            return copied;
        }
        return 0;
    }

private:
    bool refillWindow(size_t targetPos) {
        if (!file_ || ioBuf_ == nullptr || ioBufCap_ == 0 || targetPos >= totalLen_) {
            return false;
        }
        size_t alignedStart = targetPos & ~(ioBufCap_ - 1);
        if (!file_.seek(alignedStart, SeekSet)) {
            return false;
        }
        size_t toRead = ioBufCap_;
        if (alignedStart + toRead > totalLen_) {
            toRead = totalLen_ - alignedStart;
        }
        size_t n = file_.read(ioBuf_, toRead);
        if (n == 0) {
            winStart_ = 0;
            winLen_ = 0;
            return false;
        }
        winStart_ = alignedStart;
        winLen_ = n;
        return (targetPos >= winStart_ && targetPos < (winStart_ + winLen_));
    }

    BridgeSpoolSource mode_ = BridgeSpoolSource::NONE;
    const uint8_t* psramPtr_ = nullptr;
    File file_;
    uint8_t* ioBuf_ = nullptr;
    size_t ioBufCap_ = 0;
    size_t totalLen_ = 0;
    size_t pos_ = 0;
    size_t winStart_ = 0;
    size_t winLen_ = 0;
};

struct MarlinState {
    UsbPrinterHost* usb = nullptr;
    SemaphoreHandle_t mutex = nullptr;
    bool littleFsReady = false;

    PrinterTemperatures temps;
    uint32_t lastTempPollMs = 0;
    bool wasConnected = false;
    uint32_t lastSyncResetMs = 0;

    // Kolejka komend FIFO (zero alokacji String na linii)
    QueuedCmd cmdQueue[CMD_QUEUE_MAX];
    size_t cmdHead = 0;
    size_t cmdCount = 0;

    bool waitingForCmdOk = false;
    ActiveCmdKind activeCmdKind = ActiveCmdKind::NONE;
    bool activeCmdIsLong = false;
    uint32_t activeExecId = 0;
    ExecPostAction activeExecPostAction = ExecPostAction::NONE;
    char activeExecTargetShort[128] = {0};
    bool activeCancelSawAction = false;
    bool activeCancelSawCount = false;
    uint32_t activeCancelActionMs = 0;
    uint32_t activeCancelCountMs = 0;
    std::atomic<bool> sdCancelPreemptTemp{false};
    std::atomic<bool> usbCmdInFlight{false};
    uint32_t cmdSentMs = 0;
    uint32_t cmdLastActivityMs = 0;
    uint32_t activeCmdInactivityMs = BridgeConfig::MARLIN_OK_TIMEOUT_MS;
    uint32_t activeCmdMaxMs = BridgeConfig::MARLIN_OK_TIMEOUT_MS;

    // Bufor kolowy konsoli w PSRAM (128 wpisow po 128 B)
    ConsoleEntry* consoleRing = nullptr;
    size_t consoleWriteIdx = 0;
    size_t consoleCount = 0;
    uint32_t consoleNextSeq = 1;
    std::atomic<bool> consoleFilterTemp{true};

    // Pula transakcji /api/bridge/exec w PSRAM
    ExecSlot execSlots[EXEC_SLOTS];
    uint8_t* execPoolMem = nullptr;
    uint32_t nextExecId = 1;

    // Zarzadzanie lista plikow karty SD drukarki (M20 L) w PSRAM
    SdFileEntry* sdFiles = nullptr;
    size_t sdFilesCount = 0;
    bool sdListValid = false;
    bool sdListRefreshing = false;
    bool sdListQueued = false;
    bool sdMediaPresent = true;
    bool sdListTruncated = false;
    uint32_t sdListSeq = 0;
    uint32_t sdListUpdatedMs = 0;
    char sdListError[128] = {0};

    // Bufor roboczy dla aktywnego parsowania M20 L (tylko Core 1)
    SdFileEntry* sdStagingFiles = nullptr;
    size_t sdStagingCount = 0;
    bool sdStagingInList = false;
    bool sdStagingSawBegin = false;
    bool sdStagingSawEnd = false;
    bool sdStagingNoMedia = false;
    bool sdStagingTruncated = false;

    // Auto-detekcja mozliwosci M115 (BFT M28 B1 / PROUI_AML)
    bool capsProbed = false;
    bool capsProbeQueued = false;

    // Hybrydowy bufor G-code: PSRAM (<= 6 MB) lub LittleFS (/spool.gcode, > 6 MB)
    uint8_t* psramBuf = nullptr;
    size_t psramCapacity = 0;
    uint8_t fileIoBuf[BridgeConfig::GCODE_READAHEAD_BYTES] = {0};
    File spoolWriteFile;
    size_t writeStageLen = 0;
    size_t littleFsMaxAllowed = 0;
    bool littleFsDeferredOpen = false;
    size_t littleFsPrebufLen = 0;
    uint32_t littleFsUploadStartMs = 0;
    BridgeSpoolSource activeSpoolSource = BridgeSpoolSource::NONE;
    GcodeSource gcodeSource;

    size_t uploadLen = 0;
    std::atomic<size_t> streamProgressBytes{0};
    String targetFilename;
    bool startPrintAfter = false;
    std::atomic<BridgeUploadState> uploadState{BridgeUploadState::IDLE};
    UploadInitStatus lastUploadStatus = UploadInitStatus::OK;

    // Stan pipeliningu SD (zero alokacji String na linii)
    uint8_t sdInFlight = 0;
    uint16_t sdInFlightBytes = 0;
    uint32_t sdAckedLine = 0;
    uint32_t sdLastActivityMs = 0;
    uint32_t sdLineNumber = 0;
    bool sdOpenedFile = false;
    uint8_t sdResendCount = 0;
    uint8_t sdStallProbeCount = 0;
    SentSdLine sdHistory[SD_HISTORY_SLOTS];
    uint32_t sdReplayFromLine = 0; // != 0 oznacza koniecznosc doslania z historii po Resend
    uint32_t sdResendWaitUntilMs = 0; // Chwila na oproznienie bufora RX Marlina po Resend
    uint32_t sdTransferStartMs = 0;
    uint32_t sdTransferResends = 0;

    // Stan transferu binarnego BFT (M28 B1)
    std::atomic<BridgeTransferMode> activeTransferMode{BridgeTransferMode::NONE};
    bool bftActive = false;
    bool bftInBinaryMode = false;
    bool bftFileOpen = false;
    BftPhase bftPhase = BftPhase::NONE;
    bool bftSawSwitch = false;
    bool bftSawCmdOk = false;
    uint8_t bftSyncRetries = 0;
    uint8_t bftSeq = 0;
    uint8_t bftAckedSeq = 0;
    uint8_t bftOpenSeq = 0;
    uint8_t bftCloseSeq = 0;
    uint8_t bftCtrlCloseSeq = 0;
    bool bftGotPhaseOk = false;
    bool bftGotPhasePft = false;
    uint8_t bftInFlight = 0;
    uint16_t bftMarlinBufSize = 96;
    uint16_t bftMaxPayload = BridgeConfig::BFT_CHUNK_MAX_BYTES;
    uint8_t bftResendCount = 0;
    uint8_t bftStallProbes = 0;
    bool bftReplayActive = false;
    uint8_t bftReplaySeq = 0;
    uint8_t bftReplayUntilSeq = 0;
    uint32_t bftResendWaitUntilMs = 0;
    SentBftPacket bftHistory[BridgeConfig::BFT_HISTORY_SLOTS];

    BridgeTelemetry telemetry;
    String lastError;
};

MarlinState g_marlin;

bool isMarlinOkLine(const char* line) {
    if (line == nullptr) return false;
    return strcmp(line, "ok") == 0 || strncmp(line, "ok ", 3) == 0 || strncmp(line, "ok\t", 3) == 0;
}

bool isMarlinErrorLine(const char* line) {
    if (line == nullptr) return false;
    return strncmp(line, "Error:", 6) == 0 || strncmp(line, "!!", 2) == 0;
}

bool isMarlinBusyLine(const char* line) {
    if (line == nullptr) return false;
    return strstr(line, "busy: processing") != nullptr || strstr(line, "busy: paused") != nullptr;
}

bool normalizeAndValidateCmd(const String& raw, char* outBuf, size_t maxLen) {
    if (outBuf == nullptr || maxLen < 2) {
        return false;
    }
    const char* s = raw.c_str();
    size_t len = raw.length();
    size_t start = 0;
    while (start < len && (s[start] == ' ' || s[start] == '\t' || s[start] == '\r' || s[start] == '\n')) {
        start++;
    }
    size_t end = len;
    while (end > start && (s[end - 1] == ' ' || s[end - 1] == '\t' || s[end - 1] == '\r' || s[end - 1] == '\n')) {
        end--;
    }
    size_t cleanLen = end - start;
    if (cleanLen == 0 || cleanLen >= maxLen) {
        return false;
    }
    for (size_t i = start; i < end; ++i) {
        if (s[i] == '\r' || s[i] == '\n') {
            return false; // Odrzuc wieloliniowe wstrzykiwanie komend
        }
    }
    memcpy(outBuf, s + start, cleanLen);
    outBuf[cleanLen] = '\0';
    return true;
}

bool isLongCommand(const char* cmd) {
    if (cmd == nullptr) return false;
    const char* p = cmd;
    while (*p == ' ' || *p == '\t') p++;

    // Pomin opcjonalny numer linii N<liczba>
    if ((*p == 'N' || *p == 'n') && isdigit(static_cast<unsigned char>(p[1]))) {
        p++;
        while (isdigit(static_cast<unsigned char>(*p))) p++;
        while (*p == ' ' || *p == '\t') p++;
    }

    char letter = static_cast<char>(toupper(static_cast<unsigned char>(*p)));
    if (letter != 'G' && letter != 'M' && letter != 'C') {
        return false;
    }
    p++;
    if (!isdigit(static_cast<unsigned char>(*p))) {
        return false;
    }
    unsigned long code = 0;
    while (isdigit(static_cast<unsigned char>(*p))) {
        code = code * 10UL + static_cast<unsigned long>(*p - '0');
        p++;
    }

    if (letter == 'G') {
        return code == 27 || code == 28 || code == 29 || code == 30 || code == 35;
    }
    if (letter == 'C') {
        return code == 35;
    }
    // M48 (test sondy), M109/M190 (grzanie z oczekiwaniem), M400 (czekaj na ruchy), M303/M306 (autotune)
    return code == 48 || code == 109 || code == 190 || code == 303 || code == 306 || code == 400;
}

void pushConsoleLocked(ConsoleDir dir, const char* text, uint32_t tsMs) {
    if (g_marlin.consoleRing == nullptr || text == nullptr || text[0] == '\0') {
        return;
    }
    ConsoleEntry& entry = g_marlin.consoleRing[g_marlin.consoleWriteIdx];
    entry.seq = g_marlin.consoleNextSeq++;
    entry.tsMs = tsMs;
    entry.dir = dir;
    strncpy(entry.text, text, BridgeConfig::CONSOLE_LINE_MAX - 1);
    entry.text[BridgeConfig::CONSOLE_LINE_MAX - 1] = '\0';

    g_marlin.consoleWriteIdx = (g_marlin.consoleWriteIdx + 1) % BridgeConfig::CONSOLE_RING_CAPACITY;
    if (g_marlin.consoleCount < BridgeConfig::CONSOLE_RING_CAPACITY) {
        g_marlin.consoleCount++;
    }
}

void pushConsole(ConsoleDir dir, const char* text, uint32_t tsMs) {
    if (g_marlin.mutex == nullptr) return;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
        pushConsoleLocked(dir, text, tsMs);
        xSemaphoreGive(g_marlin.mutex);
    }
}

ExecSlot* findExecSlotLocked(uint32_t id) {
    if (id == 0) return nullptr;
    for (size_t i = 0; i < EXEC_SLOTS; ++i) {
        if (g_marlin.execSlots[i].id == id) {
            return &g_marlin.execSlots[i];
        }
    }
    return nullptr;
}

ExecSlot* allocateExecSlotLocked() {
    ExecSlot* oldestFinished = nullptr;
    for (size_t i = 0; i < EXEC_SLOTS; ++i) {
        ExecSlot& s = g_marlin.execSlots[i];
        if (s.id == 0) {
            return &s;
        }
        if (s.state != BridgeExecState::QUEUED && s.state != BridgeExecState::RUNNING) {
            if (oldestFinished == nullptr || s.id < oldestFinished->id) {
                oldestFinished = &s;
            }
        }
    }
    return oldestFinished;
}

void appendExecLineLocked(ExecSlot& slot, const char* line) {
    if (slot.buf == nullptr || line == nullptr) {
        return;
    }
    size_t lineLen = strlen(line);
    size_t needed = (slot.len > 0 ? 1 : 0) + lineLen;
    if (slot.len + needed >= EXEC_BUF_BYTES) {
        slot.truncated = true;
        return;
    }
    if (slot.len > 0) {
        slot.buf[slot.len++] = '\n';
    }
    memcpy(slot.buf + slot.len, line, lineLen);
    slot.len += lineLen;
    slot.buf[slot.len] = '\0';
}

void startWaitingCmd(ActiveCmdKind kind, bool isLong, uint32_t customTimeoutMs, uint32_t now) {
    g_marlin.waitingForCmdOk = true;
    g_marlin.usbCmdInFlight.store(true, std::memory_order_release);
    g_marlin.activeCmdKind = kind;
    g_marlin.activeCmdIsLong = isLong;
    g_marlin.cmdSentMs = now;
    g_marlin.cmdLastActivityMs = now;

    if (customTimeoutMs > 0) {
        uint32_t clampedMax = customTimeoutMs;
        if (clampedMax < 1000) clampedMax = 1000;
        if (clampedMax > 1200000) clampedMax = 1200000;
        uint32_t clampedInact = (clampedMax > 300000) ? 300000 : clampedMax;
        g_marlin.activeCmdInactivityMs = clampedInact;
        g_marlin.activeCmdMaxMs = clampedMax;
    } else if (isLong) {
        g_marlin.activeCmdInactivityMs = BridgeConfig::MARLIN_LONG_CMD_TIMEOUT_MS;
        g_marlin.activeCmdMaxMs = BridgeConfig::MARLIN_LONG_CMD_TIMEOUT_MS;
    } else {
        g_marlin.activeCmdInactivityMs = BridgeConfig::MARLIN_OK_TIMEOUT_MS;
        g_marlin.activeCmdMaxMs = BridgeConfig::MARLIN_LONG_CMD_TIMEOUT_MS;
    }
}

void failAllPendingExecLocked(const char* reason, uint32_t now) {
    for (size_t i = 0; i < EXEC_SLOTS; ++i) {
        ExecSlot& s = g_marlin.execSlots[i];
        if (s.id != 0 && (s.state == BridgeExecState::QUEUED || s.state == BridgeExecState::RUNNING)) {
            s.state = BridgeExecState::ERROR;
            s.finishedMs = now;
            strncpy(s.error, reason, sizeof(s.error) - 1);
            s.error[sizeof(s.error) - 1] = '\0';
        }
    }
    g_marlin.cmdHead = 0;
    g_marlin.cmdCount = 0;
    g_marlin.sdListQueued = false;
    g_marlin.sdListRefreshing = false;
    g_marlin.capsProbeQueued = false;
}

bool equalsIgnoreCaseAscii(const char* a, const char* b) {
    if (a == nullptr || b == nullptr) return false;
    while (*a != '\0' && *b != '\0') {
        if (tolower(static_cast<unsigned char>(*a)) != tolower(static_cast<unsigned char>(*b))) {
            return false;
        }
        ++a;
        ++b;
    }
    return *a == '\0' && *b == '\0';
}

bool strncasecmpAscii(const char* a, const char* b, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        if (a[i] == '\0' || b[i] == '\0') {
            return a[i] == b[i];
        }
        if (tolower(static_cast<unsigned char>(a[i])) != tolower(static_cast<unsigned char>(b[i]))) {
            return false;
        }
    }
    return true;
}

bool containsIgnoreCaseAscii(const char* haystack, const char* needle) {
    if (haystack == nullptr || needle == nullptr || needle[0] == '\0') {
        return false;
    }
    size_t nLen = strlen(needle);
    for (const char* p = haystack; *p != '\0'; ++p) {
        if (strncasecmpAscii(p, needle, nLen)) {
            return true;
        }
    }
    return false;
}

bool endsWithIgnoreCaseAscii(const char* str, size_t strLen, const char* suffix) {
    size_t sufLen = strlen(suffix);
    if (strLen < sufLen) {
        return false;
    }
    return strncasecmpAscii(str + (strLen - sufLen), suffix, sufLen);
}

bool hasHiddenOrSystemSegment(const char* path, size_t len) {
    if (path == nullptr || len == 0) {
        return true;
    }
    size_t segStart = 0;
    for (size_t i = 0; i <= len; ++i) {
        if (i == len || path[i] == '/' || path[i] == '\\') {
            size_t segLen = i - segStart;
            if (segLen > 0) {
                if (path[segStart] == '.') {
                    return true; // .Spotlight-V100, .Trashes, .fseventsd, ._plik.gcode
                }
                if (segLen == 25 && strncasecmpAscii(path + segStart, "System Volume Information", 25)) {
                    return true;
                }
            }
            segStart = i + 1;
        }
    }
    return false;
}

bool isAllowedSdGcodePath(const char* path, size_t len) {
    if (path == nullptr || len == 0) {
        return false;
    }
    if (path[len - 1] == '/' || path[len - 1] == '\\') {
        return false;
    }
    if (hasHiddenOrSystemSegment(path, len)) {
        return false;
    }
    return endsWithIgnoreCaseAscii(path, len, ".gcode") ||
           endsWithIgnoreCaseAscii(path, len, ".gco");
}

bool parseM20LFileLine(const char* line, SdFileEntry& outEntry) {
    if (line == nullptr || line[0] == '\0') {
        return false;
    }
    const char* p = line;
    while (*p == ' ' || *p == '\t') p++;
    if (*p == '\0') return false;

    const char* shortStart = p;
    while (*p != '\0' && *p != ' ' && *p != '\t') p++;
    size_t shortLen = static_cast<size_t>(p - shortStart);
    if (shortLen == 0 || shortLen >= sizeof(outEntry.shortPath)) {
        return false;
    }

    while (*p == ' ' || *p == '\t') p++;
    if (!isdigit(static_cast<unsigned char>(*p))) {
        return false;
    }
    uint64_t sizeBytes = 0;
    while (isdigit(static_cast<unsigned char>(*p))) {
        sizeBytes = sizeBytes * 10ULL + static_cast<uint64_t>(*p - '0');
        p++;
    }

    const char* longStart = nullptr;
    size_t longLen = 0;
    if (*p == ' ' || *p == '\t') {
        p++; // W M20 L po rozmiarze jest pojedyncza spacja przed dluga nazwa
        while (*p == ' ' || *p == '\t') p++;
        longStart = p;
        longLen = strlen(longStart);
        while (longLen > 0 && (longStart[longLen - 1] == ' ' || longStart[longLen - 1] == '\t')) {
            longLen--;
        }
    }
    if (longStart == nullptr || longLen == 0) {
        longStart = shortStart;
        longLen = shortLen;
    }
    if (longLen >= sizeof(outEntry.longPath)) {
        return false;
    }

    if (hasHiddenOrSystemSegment(shortStart, shortLen) ||
        !isAllowedSdGcodePath(longStart, longLen)) {
        return false;
    }

    memcpy(outEntry.shortPath, shortStart, shortLen);
    outEntry.shortPath[shortLen] = '\0';
    memcpy(outEntry.longPath, longStart, longLen);
    outEntry.longPath[longLen] = '\0';
    outEntry.sizeBytes = sizeBytes;
    return true;
}

bool validateSafeSdPathArg(const String& raw, char* outBuf, size_t maxLen) {
    if (outBuf == nullptr || maxLen < 2) {
        return false;
    }
    const char* s = raw.c_str();
    size_t len = raw.length();
    size_t start = 0;
    while (start < len && (s[start] == ' ' || s[start] == '\t' || s[start] == '/')) {
        start++;
    }
    size_t end = len;
    while (end > start && (s[end - 1] == ' ' || s[end - 1] == '\t' || s[end - 1] == '\r' || s[end - 1] == '\n')) {
        end--;
    }
    size_t cleanLen = end - start;
    if (cleanLen == 0 || cleanLen >= maxLen) {
        return false;
    }
    for (size_t i = start; i < end; ++i) {
        char c = s[i];
        if (c == '\r' || c == '\n' || c == '\\') {
            return false;
        }
        if (c == '.' && i + 1 < end && s[i + 1] == '.') {
            return false;
        }
    }
    memcpy(outBuf, s + start, cleanLen);
    outBuf[cleanLen] = '\0';
    return true;
}

bool resolveSdPathLocked(const char* query, char* outShort, size_t shortMax, char* outLong, size_t longMax) {
    if (query == nullptr || query[0] == '\0' || g_marlin.sdFiles == nullptr) {
        return false;
    }
    for (size_t i = 0; i < g_marlin.sdFilesCount; ++i) {
        const SdFileEntry& e = g_marlin.sdFiles[i];
        if (equalsIgnoreCaseAscii(e.shortPath, query) || equalsIgnoreCaseAscii(e.longPath, query)) {
            if (outShort != nullptr && shortMax > 0) {
                strncpy(outShort, e.shortPath, shortMax - 1);
                outShort[shortMax - 1] = '\0';
            }
            if (outLong != nullptr && longMax > 0) {
                strncpy(outLong, e.longPath, longMax - 1);
                outLong[longMax - 1] = '\0';
            }
            return true;
        }
    }
    return false;
}

void removeSdEntryLocked(const char* shortPath, uint32_t now) {
    if (shortPath == nullptr || shortPath[0] == '\0' || g_marlin.sdFiles == nullptr) {
        return;
    }
    for (size_t i = 0; i < g_marlin.sdFilesCount; ++i) {
        if (equalsIgnoreCaseAscii(g_marlin.sdFiles[i].shortPath, shortPath)) {
            for (size_t j = i + 1; j < g_marlin.sdFilesCount; ++j) {
                g_marlin.sdFiles[j - 1] = g_marlin.sdFiles[j];
            }
            g_marlin.sdFilesCount--;
            g_marlin.sdListUpdatedMs = now;
            g_marlin.sdListSeq++;
            break;
        }
    }
}

void cleanupSpoolStorage() {
    if (g_marlin.spoolWriteFile) {
        g_marlin.spoolWriteFile.close();
    }
    g_marlin.writeStageLen = 0;
    g_marlin.littleFsDeferredOpen = false;
    g_marlin.littleFsPrebufLen = 0;
    g_marlin.littleFsUploadStartMs = 0;
    g_marlin.gcodeSource.close();
    g_marlin.streamProgressBytes.store(0, std::memory_order_relaxed);
    g_marlin.activeSpoolSource = BridgeSpoolSource::NONE;
    g_marlin.activeTransferMode.store(BridgeTransferMode::NONE, std::memory_order_relaxed);
    if (g_marlin.littleFsReady && LittleFS.exists(BridgeConfig::LITTLEFS_SPOOL_PATH)) {
        if (LittleFS.remove(BridgeConfig::LITTLEFS_SPOOL_PATH)) {
            Serial.println("[FS] Usunieto plik tymczasowy /spool.gcode");
        }
    }
}

size_t computeLittleFsMaxBytes() {
    if (!g_marlin.littleFsReady) {
        return 0;
    }
    size_t fsTotal = LittleFS.totalBytes();
    size_t fsUsed = LittleFS.usedBytes();
    size_t fsFree = (fsTotal >= fsUsed) ? (fsTotal - fsUsed) : 0;
    if (fsFree <= BridgeConfig::LITTLEFS_SAFETY_MARGIN_BYTES) {
        return 0;
    }
    return fsFree - BridgeConfig::LITTLEFS_SAFETY_MARGIN_BYTES;
}

bool flushLittleFsWriteStage() {
    if (g_marlin.writeStageLen == 0) {
        return true;
    }
    if (!g_marlin.spoolWriteFile) {
        return false;
    }
    size_t written = g_marlin.spoolWriteFile.write(g_marlin.fileIoBuf, g_marlin.writeStageLen);
    if (written != g_marlin.writeStageLen) {
        return false;
    }
    g_marlin.writeStageLen = 0;
    return true;
}

bool openAndFlushDeferredLittleFs() {
    if (!g_marlin.littleFsDeferredOpen) {
        return true;
    }
    if (!g_marlin.littleFsReady) {
        g_marlin.lastError = "LittleFS niedostepny";
        return false;
    }
    g_marlin.spoolWriteFile = LittleFS.open(BridgeConfig::LITTLEFS_SPOOL_PATH, FILE_WRITE);
    if (!g_marlin.spoolWriteFile) {
        g_marlin.lastError = "Blad otwarcia /spool.gcode w LittleFS";
        return false;
    }

    size_t offset = 0;
    while (offset < g_marlin.littleFsPrebufLen) {
        size_t rem = g_marlin.littleFsPrebufLen - offset;
        if (rem >= sizeof(g_marlin.fileIoBuf)) {
            size_t written = g_marlin.spoolWriteFile.write(
                g_marlin.psramBuf + offset, sizeof(g_marlin.fileIoBuf));
            if (written != sizeof(g_marlin.fileIoBuf)) {
                g_marlin.lastError = "Blad zapisu bufora wstepnego LittleFS";
                return false;
            }
            offset += sizeof(g_marlin.fileIoBuf);
            if ((offset & 0xFFFFU) == 0) {
                vTaskDelay(1);
            }
        } else {
            memcpy(g_marlin.fileIoBuf, g_marlin.psramBuf + offset, rem);
            g_marlin.writeStageLen = rem;
            offset += rem;
        }
    }

    g_marlin.littleFsDeferredOpen = false;
    g_marlin.littleFsPrebufLen = 0;
    return true;
}

String sanitizeSdFilename(const String& rawName) {
    // Wyciagnij sama nazwe pliku bez sciezki
    int slash = rawName.lastIndexOf('/');
    int bslash = rawName.lastIndexOf('\\');
    int cut = max(slash, bslash);
    String name = (cut >= 0) ? rawName.substring(cut + 1) : rawName;

    int dot = name.lastIndexOf('.');
    String base = (dot > 0) ? name.substring(0, dot) : name;
    String ext = (dot > 0) ? name.substring(dot + 1) : "";
    ext.toLowerCase();

    // Zachowaj .gco dla skryptow konfiguracyjnych (np. C10), w pozostalych przypadkach .gcode (LFN_WRITE:1)
    String outExt = (ext == "gco") ? ".gco" : ".gcode";

    // Bezpieczne dlugie nazwy LFN (bez spacji i znakow specjalnych, maks. 36 znakow podstawy)
    constexpr size_t MAX_LFN_BASE = 36;
    String clean;
    clean.reserve(MAX_LFN_BASE);
    bool lastUnderscore = false;
    for (size_t i = 0; i < base.length() && clean.length() < MAX_LFN_BASE; ++i) {
        char c = base[i];
        if (isalnum(static_cast<unsigned char>(c))) {
            clean += c;
            lastUnderscore = false;
        } else if (c == '-' || c == '_') {
            clean += c;
            lastUnderscore = (c == '_');
        } else if (c == ' ' || c == '.') {
            if (!lastUnderscore && clean.length() > 0) {
                clean += '_';
                lastUnderscore = true;
            }
        }
    }
    while (clean.endsWith("_")) {
        clean.remove(clean.length() - 1);
    }
    if (clean.length() == 0) {
        clean = "print";
    }
    return clean + outExt;
}

void recordCompletedSdTransfer(uint32_t now) {
    uint32_t elapsedMs = now - g_marlin.sdTransferStartMs;
    if (elapsedMs == 0) {
        elapsedMs = 1;
    }
    float kbps = (static_cast<float>(g_marlin.uploadLen) / 1024.0f) /
                 (static_cast<float>(elapsedMs) / 1000.0f);
    BridgeTransferMode mode = g_marlin.activeTransferMode.load(std::memory_order_relaxed);

    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        g_marlin.telemetry.lastTransferBytes = static_cast<uint32_t>(g_marlin.uploadLen);
        g_marlin.telemetry.lastTransferMs = elapsedMs;
        g_marlin.telemetry.lastTransferKbps = kbps;
        g_marlin.telemetry.lastResendCount = g_marlin.sdTransferResends;
        g_marlin.telemetry.lastTransferMode = mode;
        xSemaphoreGive(g_marlin.mutex);
    }

    const char* modeLabel = (mode == BridgeTransferMode::BFT) ? "BFT" : "ASCII";
    Serial.printf("[SD] Zapis zakonczony (%s): %u B w %lu ms (%.2f KB/s, Resend=%lu)\n",
                  modeLabel,
                  static_cast<unsigned int>(g_marlin.uploadLen),
                  static_cast<unsigned long>(elapsedMs),
                  kbps,
                  static_cast<unsigned long>(g_marlin.sdTransferResends));
}

void parseCapabilityLine(const char* line) {
    if (line == nullptr || strncmp(line, "Cap:", 4) != 0) {
        return;
    }
    if (strncmp(line, "Cap:BINARY_FILE_TRANSFER:", 25) == 0) {
        bool supported = (line[25] == '1');
        if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
            g_marlin.telemetry.bftDetected = true;
            g_marlin.telemetry.bftSupported = supported;
            xSemaphoreGive(g_marlin.mutex);
        }
    } else if (strncmp(line, "Cap:PROUI_AML:", 14) == 0) {
        bool supported = (line[14] == '1');
        if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
            g_marlin.telemetry.amlSupported = supported;
            xSemaphoreGive(g_marlin.mutex);
        }
    }
}

void enqueueInternalCapsProbe() {
    if (g_marlin.mutex == nullptr) {
        return;
    }
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (!g_marlin.capsProbed && !g_marlin.capsProbeQueued && g_marlin.cmdCount < CMD_QUEUE_MAX) {
            size_t tail = (g_marlin.cmdHead + g_marlin.cmdCount) % CMD_QUEUE_MAX;
            QueuedCmd& q = g_marlin.cmdQueue[tail];
            q = QueuedCmd{};
            strncpy(q.text, "M115", sizeof(q.text) - 1);
            q.isCapsProbe = true;
            g_marlin.cmdCount++;
            g_marlin.capsProbeQueued = true;
        }
        xSemaphoreGive(g_marlin.mutex);
    }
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

// Wyciaga kolejna niepusta linie G-code (bez komentarzy) z GcodeSource bez alokacji sterty
bool extractNextGcodeLineBuf(char* outBuf, size_t maxLen, size_t& outLen) {
    uint8_t byte = 0;
    while (g_marlin.gcodeSource.position() < g_marlin.gcodeSource.totalSize()) {
        size_t len = 0;
        bool leading = true;
        bool inComment = false;
        while (g_marlin.gcodeSource.readByte(byte)) {
            char c = static_cast<char>(byte);
            if (c == '\n') {
                break;
            }
            if (c == '\r' || inComment) {
                continue;
            }
            if (c == ';') {
                inComment = true;
                continue;
            }
            if (leading && (c == ' ' || c == '\t')) {
                continue;
            }
            leading = false;
            if (len < maxLen - 1 && len < 80) {
                outBuf[len++] = c;
            }
        }
        while (len > 0 && (outBuf[len - 1] == ' ' || outBuf[len - 1] == '\t')) {
            len--;
        }
        if (len > 0) {
            outBuf[len] = '\0';
            outLen = len;
            return true;
        }
    }
    return false;
}

String formatMarlinLine(uint32_t lineNum, const String& cmd) {
    String msg = "N" + String(lineNum) + " " + cmd;
    uint8_t cs = 0;
    for (size_t i = 0; i < msg.length(); ++i) {
        cs ^= static_cast<uint8_t>(msg[i]);
    }
    return msg + "*" + String(cs);
}

// Szybkie formatowanie do bufora char[] z '\n' na koncu (zero alokacji heap)
size_t formatMarlinLineBuf(uint32_t lineNum, const char* cmd, char* outBuf, size_t maxLen) {
    int prefixLen = snprintf(outBuf, maxLen, "N%lu %s", static_cast<unsigned long>(lineNum), cmd);
    if (prefixLen <= 0 || static_cast<size_t>(prefixLen) + 6 >= maxLen) {
        return 0;
    }
    uint8_t cs = 0;
    for (int i = 0; i < prefixLen; ++i) {
        cs ^= static_cast<uint8_t>(outBuf[i]);
    }
    int suffixLen = snprintf(outBuf + prefixLen, maxLen - prefixLen, "*%u\n", static_cast<unsigned int>(cs));
    if (suffixLen <= 0) {
        return 0;
    }
    return static_cast<size_t>(prefixLen + suffixLen);
}

void recordSdHistory(uint32_t lineNum, const char* formatted, size_t len) {
    SentSdLine& slot = g_marlin.sdHistory[lineNum % SD_HISTORY_SLOTS];
    slot.lineNum = lineNum;
    size_t copyLen = (len < sizeof(slot.formatted) - 1) ? len : (sizeof(slot.formatted) - 1);
    memcpy(slot.formatted, formatted, copyLen);
    slot.formatted[copyLen] = '\0';
    slot.len = static_cast<uint8_t>(copyLen);
}

const SentSdLine* findSdHistory(uint32_t lineNum) {
    const SentSdLine& slot = g_marlin.sdHistory[lineNum % SD_HISTORY_SLOTS];
    if (slot.lineNum == lineNum && slot.len > 0) {
        return &slot;
    }
    return nullptr;
}

uint16_t bftFletcherUpdate(uint16_t cs, uint8_t value) {
    uint16_t low = ((cs & 0xFFU) + value) % 255U;
    uint16_t high = (((cs >> 8) & 0xFFU) + low) % 255U;
    return static_cast<uint16_t>((high << 8) | low);
}

size_t buildBftPacket(uint8_t seq,
                      uint8_t proto,
                      uint8_t type,
                      const uint8_t* payload,
                      uint16_t payloadLen,
                      uint8_t* outBuf,
                      size_t outCap) {
    size_t totalLen = (payloadLen == 0) ? 8U : (10U + static_cast<size_t>(payloadLen));
    if (outBuf == nullptr || totalLen > outCap) {
        return 0;
    }
    outBuf[0] = static_cast<uint8_t>(BridgeConfig::BFT_HEADER_TOKEN & 0xFFU);
    outBuf[1] = static_cast<uint8_t>((BridgeConfig::BFT_HEADER_TOKEN >> 8) & 0xFFU);
    outBuf[2] = seq;
    outBuf[3] = static_cast<uint8_t>(((proto & 0x0FU) << 4) | (type & 0x0FU));
    outBuf[4] = static_cast<uint8_t>(payloadLen & 0xFFU);
    outBuf[5] = static_cast<uint8_t>((payloadLen >> 8) & 0xFFU);

    uint16_t cs = 0;
    for (size_t i = 2; i < 6; ++i) {
        cs = bftFletcherUpdate(cs, outBuf[i]);
    }
    outBuf[6] = static_cast<uint8_t>(cs & 0xFFU);
    outBuf[7] = static_cast<uint8_t>((cs >> 8) & 0xFFU);

    if (payloadLen == 0) {
        return 8U;
    }

    // Marlin binary_stream.h wlacza rowniez 2 bajty header.checksum do sumy koncowej
    cs = bftFletcherUpdate(cs, outBuf[6]);
    cs = bftFletcherUpdate(cs, outBuf[7]);
    if (payload != nullptr) {
        memcpy(outBuf + 8, payload, payloadLen);
        for (uint16_t i = 0; i < payloadLen; ++i) {
            cs = bftFletcherUpdate(cs, payload[i]);
        }
    }
    outBuf[8 + payloadLen] = static_cast<uint8_t>(cs & 0xFFU);
    outBuf[9 + payloadLen] = static_cast<uint8_t>((cs >> 8) & 0xFFU);
    return totalLen;
}

bool sendBftPacket(uint8_t seq,
                   uint8_t proto,
                   uint8_t type,
                   const uint8_t* payload,
                   uint16_t payloadLen,
                   bool recordHistory) {
    if (g_marlin.usb == nullptr) {
        return false;
    }
    uint8_t pkt[128];
    size_t len = buildBftPacket(seq, proto, type, payload, payloadLen, pkt, sizeof(pkt));
    if (len == 0) {
        return false;
    }
    if (recordHistory) {
        SentBftPacket& slot = g_marlin.bftHistory[seq % BridgeConfig::BFT_HISTORY_SLOTS];
        slot.seq = seq;
        slot.packetLen = static_cast<uint16_t>(len);
        slot.payloadLen = payloadLen;
        memcpy(slot.packet, pkt, len);
    }
    return g_marlin.usb->sendRaw(reinterpret_cast<const char*>(pkt), len);
}

const SentBftPacket* findBftHistory(uint8_t seq) {
    const SentBftPacket& slot = g_marlin.bftHistory[seq % BridgeConfig::BFT_HISTORY_SLOTS];
    if (slot.seq == seq && slot.packetLen > 0) {
        return &slot;
    }
    return nullptr;
}

void resetBftRuntimeState() {
    g_marlin.bftActive = false;
    g_marlin.bftInBinaryMode = false;
    g_marlin.bftFileOpen = false;
    g_marlin.bftPhase = BftPhase::NONE;
    g_marlin.bftSawSwitch = false;
    g_marlin.bftSawCmdOk = false;
    g_marlin.bftSyncRetries = 0;
    g_marlin.bftInFlight = 0;
    g_marlin.bftResendCount = 0;
    g_marlin.bftStallProbes = 0;
    g_marlin.bftReplayActive = false;
    g_marlin.bftGotPhaseOk = false;
    g_marlin.bftGotPhasePft = false;
    memset(g_marlin.bftHistory, 0, sizeof(g_marlin.bftHistory));
}

void abortSdTransferCleanly() {
    if (g_marlin.usb != nullptr && g_marlin.usb->isConnected()) {
        if (g_marlin.bftActive && g_marlin.bftInBinaryMode) {
            if (g_marlin.bftFileOpen) {
                sendBftPacket(g_marlin.bftSeq++, BFT_PROTO_FILE_TRANSFER, BFT_FT_ABORT, nullptr, 0, false);
            }
            sendBftPacket(g_marlin.bftSeq++, BFT_PROTO_CONTROL, BFT_CTRL_CLOSE, nullptr, 0, false);
            Serial.println("[SD] Awaryjne zamkniecie sesji BFT (ABORT + CTRL CLOSE)");
        } else if (g_marlin.sdOpenedFile) {
            char buf[48];
            size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber++, "M29", buf, sizeof(buf));
            if (len > 0) {
                g_marlin.usb->sendRaw(buf, len);
                Serial.printf("[SD] Awaryjne zamkniecie: %.*s", static_cast<int>(len), buf);
            }
        }
    }
    resetBftRuntimeState();
    cleanupSpoolStorage();
    g_marlin.sdOpenedFile = false;
    g_marlin.uploadState = BridgeUploadState::IDLE;
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
    g_marlin.sdStallProbeCount = 0;
}

// Wykrywa standardowe i lekko uszkodzone potwierdzenia SD (np. "ok N123 P15 B15" lub "okPN123 P15 B15")
void parseSdAckLine(const char* line,
                    uint32_t minLine,
                    uint32_t maxLineExclusive,
                    bool& outHasAckLine,
                    uint32_t& outAckLine,
                    bool& outUnnumberedOk,
                    bool& outWasRepaired) {
    outHasAckLine = false;
    outAckLine = 0;
    outUnnumberedOk = false;
    outWasRepaired = false;
    if (line == nullptr || line[0] == '\0') {
        return;
    }

    bool strictOk = isMarlinOkLine(line);
    bool looseOkPrefix = (strncmp(line, "ok", 2) == 0);
    uint32_t bestLine = 0;
    bool foundLine = false;

    for (const char* p = line; *p != '\0'; ++p) {
        if (*p != 'N') {
            continue;
        }
        // Wymagaj separatora lub prefiksu ok/P przed N<liczba>
        if (p > line) {
            char prev = p[-1];
            if (prev != ' ' && prev != '\t' && prev != 'k' && prev != 'P') {
                continue;
            }
        }
        if (!isdigit(static_cast<unsigned char>(p[1]))) {
            continue;
        }
        char* endPtr = nullptr;
        unsigned long val = strtoul(p + 1, &endPtr, 10);
        if (endPtr == nullptr || endPtr == p + 1) {
            continue;
        }
        if (*endPtr != ' ' && *endPtr != '\t' && *endPtr != '\0') {
            continue;
        }
        if (val >= minLine && val < maxLineExclusive) {
            // Jesli linia nie zaczyna sie od "ok", wymagaj sufiksu ADVANCED_OK (" P<liczba>")
            bool hasAdvOkSuffix = false;
            const char* q = endPtr;
            while (*q == ' ' || *q == '\t') q++;
            if (*q == 'P' && isdigit(static_cast<unsigned char>(q[1]))) {
                hasAdvOkSuffix = true;
            }
            if (looseOkPrefix || hasAdvOkSuffix) {
                uint32_t lineVal = static_cast<uint32_t>(val);
                if (!foundLine || lineVal > bestLine) {
                    bestLine = lineVal;
                    foundLine = true;
                }
            }
        }
    }

    if (foundLine) {
        outHasAckLine = true;
        outAckLine = bestLine;
        outWasRepaired = !strictOk;
    } else if (strictOk) {
        outUnnumberedOk = true;
    }
}

void acknowledgeSdLineOne() {
    const SentSdLine* acked = findSdHistory(g_marlin.sdAckedLine);
    if (acked != nullptr && g_marlin.sdInFlightBytes >= acked->len) {
        g_marlin.sdInFlightBytes -= acked->len;
    } else if (g_marlin.sdInFlight == 1) {
        g_marlin.sdInFlightBytes = 0;
    }
    g_marlin.sdAckedLine++;
    g_marlin.sdInFlight--;
}

bool processSdResendReplay(uint32_t now) {
    if (g_marlin.sdReplayFromLine == 0) {
        return false;
    }
    if (now < g_marlin.sdResendWaitUntilMs || g_marlin.sdInFlight > 0) {
        return true;
    }
    if (g_marlin.sdReplayFromLine >= g_marlin.sdLineNumber) {
        g_marlin.sdReplayFromLine = 0;
        return false;
    }
    const SentSdLine* hist = findSdHistory(g_marlin.sdReplayFromLine);
    if (hist == nullptr) {
        g_marlin.lastError = "Brak linii w historii do Resend";
        abortSdTransferCleanly();
        return true;
    }
    if (g_marlin.usb->sendRaw(hist->formatted, hist->len)) {
        g_marlin.sdInFlight = 1;
        g_marlin.sdInFlightBytes = hist->len;
        g_marlin.sdReplayFromLine++;
        g_marlin.sdLastActivityMs = now;
        g_marlin.sdStallProbeCount = 0;
        if (g_marlin.sdReplayFromLine >= g_marlin.sdLineNumber) {
            g_marlin.sdReplayFromLine = 0;
        }
    }
    return true;
}

void processSdBftTransfer(uint32_t now, const BftRxEvents& ev) {
    if (ev.hasFatal && g_marlin.bftPhase >= BftPhase::WAIT_SYNC_SS) {
        g_marlin.lastError = "Krytyczny blad BFT (fe) z Marlina";
        Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
        abortSdTransferCleanly();
        return;
    }

    switch (g_marlin.bftPhase) {
        case BftPhase::NONE: {
            if (ev.sawAsciiOk) {
                g_marlin.sdInFlight = 0;
                g_marlin.sdInFlightBytes = 0;
            }
            if (g_marlin.sdInFlight > 0) {
                if (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS) {
                    g_marlin.lastError = "Timeout M110 N0 przed BFT";
                    abortSdTransferCleanly();
                }
                return;
            }
            char buf[64];
            size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber, "M28 B1", buf, sizeof(buf));
            if (len > 0 && g_marlin.usb->sendRaw(buf, len)) {
                Serial.printf("[SD] BFT start: %.*s", static_cast<int>(len), buf);
                pushConsole(ConsoleDir::TX, "M28 B1", now);
                g_marlin.sdLineNumber++;
                g_marlin.sdInFlight = 1;
                g_marlin.sdInFlightBytes = static_cast<uint16_t>(len);
                g_marlin.bftSawSwitch = false;
                g_marlin.bftSawCmdOk = false;
                g_marlin.bftPhase = BftPhase::WAIT_M28_B1_OK;
                g_marlin.sdLastActivityMs = now;
            }
            return;
        }

        case BftPhase::WAIT_M28_B1_OK: {
            if (ev.sawSwitchToBinary) {
                g_marlin.bftSawSwitch = true;
            }
            if (ev.sawAsciiOk) {
                g_marlin.bftSawCmdOk = true;
                g_marlin.sdInFlight = 0;
                g_marlin.sdInFlightBytes = 0;
            }
            if (ev.sawError || (g_marlin.bftSawCmdOk && !g_marlin.bftSawSwitch)) {
                Serial.println("[SD] M28 B1 nie wlaczyl protokolu binarnego -> fallback ASCII M28");
                resetBftRuntimeState();
                g_marlin.activeTransferMode.store(BridgeTransferMode::ASCII, std::memory_order_relaxed);
                g_marlin.sdOpenedFile = false;
                g_marlin.sdInFlight = 0;
                g_marlin.sdInFlightBytes = 0;
                return;
            }
            if (g_marlin.bftSawSwitch && g_marlin.bftSawCmdOk) {
                g_marlin.bftInBinaryMode = true;
                g_marlin.bftSyncRetries = 0;
                if (sendBftPacket(0, BFT_PROTO_CONTROL, BFT_CTRL_SYNC, nullptr, 0, false)) {
                    g_marlin.bftPhase = BftPhase::WAIT_SYNC_SS;
                    g_marlin.sdLastActivityMs = now;
                } else {
                    g_marlin.lastError = "Blad wysylki BFT SYNC po USB";
                    abortSdTransferCleanly();
                }
                return;
            }
            if (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS) {
                g_marlin.lastError = "Timeout odpowiedzi na M28 B1";
                abortSdTransferCleanly();
            }
            return;
        }

        case BftPhase::WAIT_SYNC_SS: {
            if (!ev.sawSs) {
                if (now - g_marlin.sdLastActivityMs >= 2000) {
                    if (g_marlin.bftSyncRetries < 2) {
                        g_marlin.bftSyncRetries++;
                        sendBftPacket(0, BFT_PROTO_CONTROL, BFT_CTRL_SYNC, nullptr, 0, false);
                        g_marlin.sdLastActivityMs = now;
                    } else {
                        g_marlin.lastError = "Brak odpowiedzi SYNC (ss) w trybie BFT";
                        abortSdTransferCleanly();
                    }
                }
                return;
            }

            g_marlin.bftSeq = ev.ssSync;
            g_marlin.bftMarlinBufSize = (ev.ssBufSize >= 32 && ev.ssBufSize <= 240) ? ev.ssBufSize : 96;
            uint16_t cap = static_cast<uint16_t>(BridgeConfig::BFT_CHUNK_MAX_BYTES);
            g_marlin.bftMaxPayload = (g_marlin.bftMarlinBufSize < cap) ? g_marlin.bftMarlinBufSize : cap;

            uint8_t openPayload[120] = {0};
            openPayload[0] = 0x00; // dummy_transfer = 0
            openPayload[1] = 0x00; // compression = 0 (surowe bajty bez heatshrink)
            const char* fname = g_marlin.targetFilename.c_str();
            size_t fnameLen = strlen(fname);
            size_t maxFname = (g_marlin.bftMarlinBufSize > 3) ? static_cast<size_t>(g_marlin.bftMarlinBufSize - 3) : 12;
            if (maxFname > sizeof(openPayload) - 3) {
                maxFname = sizeof(openPayload) - 3;
            }
            if (fnameLen > maxFname) {
                fnameLen = maxFname;
            }
            memcpy(openPayload + 2, fname, fnameLen);
            openPayload[2 + fnameLen] = '\0';
            uint16_t openLen = static_cast<uint16_t>(3 + fnameLen);

            g_marlin.bftOpenSeq = g_marlin.bftSeq;
            g_marlin.bftGotPhaseOk = false;
            g_marlin.bftGotPhasePft = false;
            if (sendBftPacket(g_marlin.bftSeq, BFT_PROTO_FILE_TRANSFER, BFT_FT_OPEN, openPayload, openLen, true)) {
                g_marlin.bftSeq++;
                g_marlin.bftPhase = BftPhase::WAIT_OPEN_ACK;
                g_marlin.sdLastActivityMs = now;
            } else {
                g_marlin.lastError = "Blad wysylki BFT OPEN po USB";
                abortSdTransferCleanly();
            }
            return;
        }

        case BftPhase::WAIT_ABORT_BEFORE_OPEN: {
            for (uint8_t i = 0; i < ev.okSeqCount; ++i) {
                if (ev.okSeqs[i] == g_marlin.bftOpenSeq) {
                    g_marlin.bftGotPhaseOk = true;
                }
            }
            if (ev.sawPftSuccess) {
                g_marlin.bftGotPhasePft = true;
            }
            if ((g_marlin.bftGotPhaseOk && g_marlin.bftGotPhasePft) ||
                (now - g_marlin.sdLastActivityMs >= 1500)) {
                uint8_t openPayload[120] = {0};
                openPayload[0] = 0x00;
                openPayload[1] = 0x00;
                const char* fname = g_marlin.targetFilename.c_str();
                size_t fnameLen = strlen(fname);
                size_t maxFname = (g_marlin.bftMarlinBufSize > 3) ? static_cast<size_t>(g_marlin.bftMarlinBufSize - 3) : 12;
                if (maxFname > sizeof(openPayload) - 3) maxFname = sizeof(openPayload) - 3;
                if (fnameLen > maxFname) fnameLen = maxFname;
                memcpy(openPayload + 2, fname, fnameLen);
                openPayload[2 + fnameLen] = '\0';
                g_marlin.bftOpenSeq = g_marlin.bftSeq;
                g_marlin.bftGotPhaseOk = false;
                g_marlin.bftGotPhasePft = false;
                if (sendBftPacket(g_marlin.bftSeq, BFT_PROTO_FILE_TRANSFER, BFT_FT_OPEN,
                                  openPayload, static_cast<uint16_t>(3 + fnameLen), true)) {
                    g_marlin.bftSeq++;
                    g_marlin.bftPhase = BftPhase::WAIT_OPEN_ACK;
                    g_marlin.sdLastActivityMs = now;
                } else {
                    g_marlin.lastError = "Blad ponownego BFT OPEN po ABORT";
                    abortSdTransferCleanly();
                }
            }
            return;
        }

        case BftPhase::WAIT_OPEN_ACK: {
            if (ev.sawPftFail || ev.sawError) {
                g_marlin.lastError = "Blad otwarcia pliku na karcie SD (BFT PFT:fail)";
                Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
                abortSdTransferCleanly();
                return;
            }
            if (ev.sawPftBusy) {
                g_marlin.bftOpenSeq = g_marlin.bftSeq;
                g_marlin.bftGotPhaseOk = false;
                g_marlin.bftGotPhasePft = false;
                sendBftPacket(g_marlin.bftSeq++, BFT_PROTO_FILE_TRANSFER, BFT_FT_ABORT, nullptr, 0, true);
                g_marlin.bftPhase = BftPhase::WAIT_ABORT_BEFORE_OPEN;
                g_marlin.sdLastActivityMs = now;
                return;
            }
            if (ev.hasResend) {
                const SentBftPacket* pkt = findBftHistory(ev.resendSeq);
                if (pkt != nullptr) {
                    delay(10);
                    g_marlin.usb->sendRaw(reinterpret_cast<const char*>(pkt->packet), pkt->packetLen);
                    g_marlin.sdLastActivityMs = now;
                }
                return;
            }
            for (uint8_t i = 0; i < ev.okSeqCount; ++i) {
                if (ev.okSeqs[i] == g_marlin.bftOpenSeq) {
                    g_marlin.bftGotPhaseOk = true;
                }
            }
            if (ev.sawPftSuccess) {
                g_marlin.bftGotPhasePft = true;
            }
            if (!(g_marlin.bftGotPhaseOk && g_marlin.bftGotPhasePft)) {
                if (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS) {
                    g_marlin.lastError = "Timeout otwarcia pliku BFT (OPEN)";
                    abortSdTransferCleanly();
                }
                return;
            }

            g_marlin.bftFileOpen = true;
            g_marlin.bftInFlight = 0;
            g_marlin.bftAckedSeq = g_marlin.bftSeq;
            g_marlin.bftReplayActive = false;
            g_marlin.bftResendCount = 0;
            g_marlin.bftStallProbes = 0;
            g_marlin.bftPhase = BftPhase::STREAM_WRITE;
            g_marlin.sdLastActivityMs = now;
            Serial.printf("[SD] BFT otwarty: %s (sync=%u, marlinBuf=%uB, chunk=%uB, okno=%u)\n",
                          g_marlin.targetFilename.c_str(),
                          static_cast<unsigned int>(g_marlin.bftSeq),
                          static_cast<unsigned int>(g_marlin.bftMarlinBufSize),
                          static_cast<unsigned int>(g_marlin.bftMaxPayload),
                          static_cast<unsigned int>(BridgeConfig::BFT_MAX_IN_FLIGHT));
            break;
        }

        case BftPhase::STREAM_WRITE:
            break;

        case BftPhase::WAIT_FILE_CLOSE_ACK: {
            if (ev.sawPftFail || ev.sawError) {
                g_marlin.lastError = "Blad zamkniecia pliku BFT (PFT:ioerror)";
                abortSdTransferCleanly();
                return;
            }
            if (ev.hasResend) {
                const SentBftPacket* pkt = findBftHistory(ev.resendSeq);
                if (pkt != nullptr) {
                    delay(10);
                    g_marlin.usb->sendRaw(reinterpret_cast<const char*>(pkt->packet), pkt->packetLen);
                    g_marlin.sdLastActivityMs = now;
                }
                return;
            }
            for (uint8_t i = 0; i < ev.okSeqCount; ++i) {
                if (ev.okSeqs[i] == g_marlin.bftCloseSeq) {
                    g_marlin.bftGotPhaseOk = true;
                }
            }
            if (ev.sawPftSuccess) {
                g_marlin.bftGotPhasePft = true;
            }
            if (g_marlin.bftGotPhaseOk && g_marlin.bftGotPhasePft) {
                g_marlin.bftFileOpen = false;
                g_marlin.bftCtrlCloseSeq = g_marlin.bftSeq;
                g_marlin.bftGotPhaseOk = false;
                if (sendBftPacket(g_marlin.bftSeq, BFT_PROTO_CONTROL, BFT_CTRL_CLOSE, nullptr, 0, true)) {
                    g_marlin.bftSeq++;
                    g_marlin.bftPhase = BftPhase::WAIT_CTRL_CLOSE_ACK;
                    g_marlin.sdLastActivityMs = now;
                } else {
                    g_marlin.lastError = "Blad wysylki BFT CTRL CLOSE";
                    abortSdTransferCleanly();
                }
                return;
            }
            if (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS) {
                g_marlin.lastError = "Timeout zamkniecia pliku BFT (CLOSE)";
                abortSdTransferCleanly();
            }
            return;
        }

        case BftPhase::WAIT_CTRL_CLOSE_ACK: {
            if (ev.hasResend) {
                const SentBftPacket* pkt = findBftHistory(ev.resendSeq);
                if (pkt != nullptr) {
                    delay(10);
                    g_marlin.usb->sendRaw(reinterpret_cast<const char*>(pkt->packet), pkt->packetLen);
                    g_marlin.sdLastActivityMs = now;
                }
                return;
            }
            for (uint8_t i = 0; i < ev.okSeqCount; ++i) {
                if (ev.okSeqs[i] == g_marlin.bftCtrlCloseSeq) {
                    g_marlin.bftGotPhaseOk = true;
                }
            }
            if (g_marlin.bftGotPhaseOk) {
                g_marlin.bftInBinaryMode = false;
                g_marlin.bftActive = false;
                g_marlin.bftPhase = BftPhase::NONE;
                g_marlin.sdInFlight = 0;
                g_marlin.sdInFlightBytes = 0;
                g_marlin.sdOpenedFile = false;
                g_marlin.uploadState = g_marlin.startPrintAfter
                                           ? BridgeUploadState::STARTING_PRINT
                                           : BridgeUploadState::SD_REFRESHING;
                return;
            }
            if (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS) {
                g_marlin.lastError = "Timeout wyjscia z trybu BFT (CTRL CLOSE)";
                abortSdTransferCleanly();
            }
            return;
        }
    }

    // Faza STREAM_WRITE
    if (ev.sawPftFail || ev.sawError) {
        g_marlin.lastError = "Blad zapisu danych BFT na karte SD";
        Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
        abortSdTransferCleanly();
        return;
    }

    if (ev.hasResend) {
        bool fromProbeAhead = (ev.resendSeq == g_marlin.bftSeq && g_marlin.bftStallProbes > 0);
        if (!fromProbeAhead) {
            g_marlin.bftResendCount++;
            if (g_marlin.bftResendCount > 12) {
                g_marlin.lastError = "Zbyt wiele bledow rs podczas zapisu BFT";
                Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
                abortSdTransferCleanly();
                return;
            }
        }
        g_marlin.sdLastActivityMs = now;
        g_marlin.bftStallProbes = 0;
        if (ev.resendSeq == g_marlin.bftSeq) {
            g_marlin.bftInFlight = 0;
            g_marlin.bftAckedSeq = ev.resendSeq;
            g_marlin.bftReplayActive = false;
        } else {
            g_marlin.bftInFlight = 0;
            g_marlin.bftAckedSeq = ev.resendSeq;
            g_marlin.bftReplaySeq = ev.resendSeq;
            g_marlin.bftReplayUntilSeq = g_marlin.bftSeq;
            g_marlin.bftReplayActive = (g_marlin.bftReplaySeq != g_marlin.bftReplayUntilSeq);
            g_marlin.bftResendWaitUntilMs = now + 20;
        }
        return;
    }

    for (uint8_t i = 0; i < ev.okSeqCount; ++i) {
        uint8_t ackSeq = ev.okSeqs[i];
        uint8_t delta = static_cast<uint8_t>(ackSeq - g_marlin.bftAckedSeq);
        if (g_marlin.bftInFlight > 0 && delta < g_marlin.bftInFlight) {
            uint8_t ackedCount = static_cast<uint8_t>(delta + 1U);
            g_marlin.bftAckedSeq = static_cast<uint8_t>(ackSeq + 1U);
            g_marlin.bftInFlight -= ackedCount;
            g_marlin.sdLastActivityMs = now;
            g_marlin.bftStallProbes = 0;
            if (!g_marlin.bftReplayActive) {
                g_marlin.bftResendCount = 0;
            }
        }
    }

    if (g_marlin.bftInFlight > 0 &&
        !g_marlin.bftReplayActive &&
        (now - g_marlin.sdLastActivityMs >= 2000) &&
        g_marlin.bftStallProbes < 3) {
        const SentBftPacket* probe = findBftHistory(g_marlin.bftAckedSeq);
        if (probe != nullptr &&
            g_marlin.usb->sendRaw(reinterpret_cast<const char*>(probe->packet), probe->packetLen)) {
            g_marlin.bftStallProbes++;
            g_marlin.sdLastActivityMs = now;
            Serial.printf("[SD] BFT brak ok%u od 2s -> sonda odzyskiwania (proba=%u)\n",
                          static_cast<unsigned int>(g_marlin.bftAckedSeq),
                          static_cast<unsigned int>(g_marlin.bftStallProbes));
            return;
        }
    }

    if (g_marlin.bftInFlight > 0 && (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS)) {
        g_marlin.lastError = "Timeout odpowiedzi ok w trybie BFT";
        abortSdTransferCleanly();
        return;
    }

    if (g_marlin.bftReplayActive) {
        if (now < g_marlin.bftResendWaitUntilMs || g_marlin.bftInFlight > 0) {
            return;
        }
        const SentBftPacket* hist = findBftHistory(g_marlin.bftReplaySeq);
        if (hist == nullptr) {
            g_marlin.lastError = "Brak pakietu BFT w historii do Resend";
            abortSdTransferCleanly();
            return;
        }
        if (g_marlin.usb->sendRaw(reinterpret_cast<const char*>(hist->packet), hist->packetLen)) {
            g_marlin.bftInFlight = 1;
            g_marlin.bftReplaySeq++;
            g_marlin.sdLastActivityMs = now;
            g_marlin.bftStallProbes = 0;
            if (g_marlin.bftReplaySeq == g_marlin.bftReplayUntilSeq) {
                g_marlin.bftReplayActive = false;
            }
        }
        return;
    }

    while (g_marlin.bftInFlight < BridgeConfig::BFT_MAX_IN_FLIGHT &&
           g_marlin.gcodeSource.position() < g_marlin.gcodeSource.totalSize()) {
        uint8_t chunk[120];
        size_t maxChunk = g_marlin.bftMaxPayload;
        if (maxChunk > sizeof(chunk)) {
            maxChunk = sizeof(chunk);
        }
        size_t n = g_marlin.gcodeSource.readBytes(chunk, maxChunk);
        if (n == 0) {
            break;
        }
        uint8_t seq = g_marlin.bftSeq;
        if (sendBftPacket(seq, BFT_PROTO_FILE_TRANSFER, BFT_FT_WRITE, chunk, static_cast<uint16_t>(n), true)) {
            g_marlin.bftSeq++;
            g_marlin.bftInFlight++;
            g_marlin.sdLastActivityMs = now;
        } else {
            g_marlin.bftReplaySeq = seq;
            g_marlin.bftSeq++;
            g_marlin.bftReplayUntilSeq = g_marlin.bftSeq;
            g_marlin.bftReplayActive = true;
            break;
        }
    }

    g_marlin.streamProgressBytes.store(g_marlin.gcodeSource.position(), std::memory_order_relaxed);

    if (g_marlin.gcodeSource.position() >= g_marlin.gcodeSource.totalSize() &&
        !g_marlin.bftReplayActive &&
        g_marlin.bftInFlight == 0) {
        g_marlin.bftCloseSeq = g_marlin.bftSeq;
        g_marlin.bftGotPhaseOk = false;
        g_marlin.bftGotPhasePft = false;
        if (sendBftPacket(g_marlin.bftSeq, BFT_PROTO_FILE_TRANSFER, BFT_FT_CLOSE, nullptr, 0, true)) {
            g_marlin.bftSeq++;
            g_marlin.bftPhase = BftPhase::WAIT_FILE_CLOSE_ACK;
            g_marlin.sdLastActivityMs = now;
        } else {
            g_marlin.lastError = "Blad wysylki BFT CLOSE po USB";
            abortSdTransferCleanly();
        }
    }
}

void processSdTransfer(uint16_t unnumberedOkCount,
                       bool hasAckThroughLine,
                       uint32_t ackThroughLine,
                       bool gotOpenFailed,
                       bool gotDoneSaving,
                       uint32_t resendLineNum,
                       const BftRxEvents& bftEv) {
    if (g_marlin.usb == nullptr || !g_marlin.usb->isConnected()) {
        g_marlin.lastError = "Utracono polaczenie USB podczas zapisu na SD";
        resetBftRuntimeState();
        cleanupSpoolStorage();
        g_marlin.uploadState = BridgeUploadState::IDLE;
        g_marlin.sdInFlight = 0;
        g_marlin.sdInFlightBytes = 0;
        return;
    }

    if (gotOpenFailed) {
        g_marlin.lastError = "Blad otwarcia pliku na karcie SD (brak karty SD?)";
        Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
        resetBftRuntimeState();
        cleanupSpoolStorage();
        g_marlin.sdOpenedFile = false;
        g_marlin.uploadState = BridgeUploadState::IDLE;
        g_marlin.sdInFlight = 0;
        g_marlin.sdInFlightBytes = 0;
        return;
    }

    uint32_t now = millis();
    BridgeUploadState curState = g_marlin.uploadState.load();

    if (curState == BridgeUploadState::SD_STREAMING && g_marlin.bftActive) {
        processSdBftTransfer(now, bftEv);
        return;
    }

    if (resendLineNum > 0) {
        bool fromProbeAhead = (resendLineNum >= g_marlin.sdLineNumber && g_marlin.sdStallProbeCount > 0);
        if (!fromProbeAhead) {
            if (g_marlin.sdResendCount >= 10) {
                g_marlin.lastError = "Zbyt wiele bledow Resend podczas zapisu SD";
                Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
                abortSdTransferCleanly();
                return;
            }
            // Jesli juz czekamy na oproznienie bufora po tym samym Resend, nie nabijaj licznika ponownie
            if (g_marlin.sdReplayFromLine != resendLineNum || now >= g_marlin.sdResendWaitUntilMs) {
                g_marlin.sdResendCount++;
            }
        }
        g_marlin.sdInFlight = 0;
        g_marlin.sdInFlightBytes = 0;
        g_marlin.sdAckedLine = resendLineNum;
        g_marlin.sdReplayFromLine = resendLineNum;
        g_marlin.sdResendWaitUntilMs = now + 20;
        g_marlin.sdLastActivityMs = now;
        g_marlin.sdStallProbeCount = 0;
        return;
    }

    if (hasAckThroughLine || unnumberedOkCount > 0) {
        if (hasAckThroughLine) {
            while (g_marlin.sdInFlight > 0 && g_marlin.sdAckedLine <= ackThroughLine) {
                acknowledgeSdLineOne();
            }
        }
        while (unnumberedOkCount > 0 && g_marlin.sdInFlight > 0) {
            acknowledgeSdLineOne();
            unnumberedOkCount--;
        }
        g_marlin.sdLastActivityMs = now;
        g_marlin.sdStallProbeCount = 0;
        if (g_marlin.sdReplayFromLine == 0) {
            g_marlin.sdResendCount = 0;
        }
    } else if ((g_marlin.uploadState == BridgeUploadState::STARTING_PRINT ||
                g_marlin.uploadState == BridgeUploadState::SD_REFRESHING) &&
               gotDoneSaving) {
        // Odswiez znacznik czasu i poczekaj na wlasciwe "ok" z M29 przed wyslaniem M21/M20 L
        g_marlin.sdLastActivityMs = now;
        g_marlin.sdStallProbeCount = 0;
    }

    // Jesli ok zostalo calkowicie zgubione po UART, ponow najstarsza linie z historii po 3.5 s ciszy
    if (g_marlin.sdInFlight > 0 &&
        g_marlin.sdOpenedFile &&
        g_marlin.sdReplayFromLine == 0 &&
        (curState == BridgeUploadState::SD_STREAMING || curState == BridgeUploadState::SD_CLOSING) &&
        (now - g_marlin.sdLastActivityMs >= 3500) &&
        g_marlin.sdStallProbeCount < 2) {
        const SentSdLine* probe = findSdHistory(g_marlin.sdAckedLine);
        if (probe != nullptr && g_marlin.usb->sendRaw(probe->formatted, probe->len)) {
            g_marlin.sdStallProbeCount++;
            g_marlin.sdLastActivityMs = now;
            Serial.printf("[SD] Brak ok od 3.5s -> sonda odzyskiwania linii N%lu (proba=%u)\n",
                          static_cast<unsigned long>(g_marlin.sdAckedLine),
                          static_cast<unsigned int>(g_marlin.sdStallProbeCount));
            return;
        }
    }

    if (g_marlin.sdInFlight > 0 && (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS)) {
        g_marlin.lastError = "Timeout odpowiedzi ok z Marlina podczas zapisu SD";
        Serial.printf("[MARLIN] %s (stan=%d, inFlight=%u, offset=%u/%u)\n",
                      g_marlin.lastError.c_str(),
                      static_cast<int>(g_marlin.uploadState.load()),
                      g_marlin.sdInFlight,
                      static_cast<unsigned int>(g_marlin.gcodeSource.position()),
                      static_cast<unsigned int>(g_marlin.uploadLen));
        abortSdTransferCleanly();
        return;
    }

    switch (curState) {
        case BridgeUploadState::SD_OPENING: {
            if (g_marlin.waitingForCmdOk) {
                if (now - g_marlin.cmdSentMs < 1500) {
                    return;
                }
                if (g_marlin.activeExecId > 0 && xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                    failAllPendingExecLocked("Przerwano przez transfer SD", now);
                    xSemaphoreGive(g_marlin.mutex);
                }
                g_marlin.activeExecId = 0;
                g_marlin.activeCmdKind = ActiveCmdKind::NONE;
                g_marlin.waitingForCmdOk = false;
            }
            char buf[64];
            size_t len = formatMarlinLineBuf(0, "M110 N0", buf, sizeof(buf));
            if (len > 0 && g_marlin.usb->sendRaw(buf, len)) {
                Serial.printf("[SD] %.*s", static_cast<int>(len), buf);
                bool tryBft = false;
                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                    tryBft = g_marlin.telemetry.bftEnabled && g_marlin.telemetry.bftSupported;
                    xSemaphoreGive(g_marlin.mutex);
                }
                if (g_marlin.uploadLen == 0) {
                    tryBft = false;
                }
                resetBftRuntimeState();
                g_marlin.bftActive = tryBft;
                g_marlin.activeTransferMode.store(
                    tryBft ? BridgeTransferMode::BFT : BridgeTransferMode::ASCII,
                    std::memory_order_relaxed);
                g_marlin.sdLineNumber = 1;
                g_marlin.sdAckedLine = 0;
                g_marlin.sdOpenedFile = false;
                g_marlin.sdResendCount = 0;
                g_marlin.sdStallProbeCount = 0;
                g_marlin.sdReplayFromLine = 0;
                g_marlin.sdInFlight = 1;
                g_marlin.sdInFlightBytes = static_cast<uint16_t>(len);
                g_marlin.sdLastActivityMs = now;
                recordSdHistory(0, buf, len);
                g_marlin.uploadState = BridgeUploadState::SD_STREAMING;
            }
            break;
        }

        case BridgeUploadState::SD_STREAMING: {
            if (!g_marlin.sdOpenedFile) {
                if (g_marlin.sdInFlight > 0) {
                    return; // Poczekaj na ok od M110 N0
                }
                char cmd[64];
                snprintf(cmd, sizeof(cmd), "M28 %s", g_marlin.targetFilename.c_str());
                char buf[96];
                size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber, cmd, buf, sizeof(buf));
                if (len > 0 && g_marlin.usb->sendRaw(buf, len)) {
                    Serial.printf("[SD] %.*s", static_cast<int>(len), buf);
                    pushConsole(ConsoleDir::TX, cmd, now);
                    recordSdHistory(g_marlin.sdLineNumber, buf, len);
                    g_marlin.sdAckedLine = g_marlin.sdLineNumber;
                    g_marlin.sdLineNumber++;
                    g_marlin.sdOpenedFile = true;
                    g_marlin.sdInFlight = 1;
                    g_marlin.sdInFlightBytes = static_cast<uint16_t>(len);
                    g_marlin.sdLastActivityMs = now;
                    g_marlin.sdStallProbeCount = 0;
                }
                break;
            }

            if (processSdResendReplay(now)) {
                return;
            }

            // Pakujemy wiele krotkich linii do jednej paczki USB w ramach okna bajtowego (bez przepelniania RX Marlina)
            bool eof = false;
            if (g_marlin.sdReplayFromLine == 0 &&
                g_marlin.sdInFlight < SD_MAX_IN_FLIGHT_LINES &&
                g_marlin.sdInFlightBytes < SD_MAX_IN_FLIGHT_BYTES) {
                char batchBuf[SD_TX_BATCH_MAX];
                size_t batchLen = 0;
                uint8_t batchLines = 0;
                uint32_t firstBatchLine = g_marlin.sdLineNumber;

                while ((g_marlin.sdInFlight + batchLines) < SD_MAX_IN_FLIGHT_LINES &&
                       (g_marlin.sdInFlightBytes + batchLen) < SD_MAX_IN_FLIGHT_BYTES) {
                    size_t prevOffset = g_marlin.gcodeSource.position();
                    char rawCmd[84];
                    size_t rawLen = 0;
                    if (!extractNextGcodeLineBuf(rawCmd, sizeof(rawCmd), rawLen)) {
                        eof = true;
                        break;
                    }

                    char formatted[112];
                    uint32_t lineNo = firstBatchLine + batchLines;
                    size_t fmtLen = formatMarlinLineBuf(lineNo, rawCmd, formatted, sizeof(formatted));
                    if (fmtLen == 0) {
                        continue;
                    }

                    if ((g_marlin.sdInFlight + batchLines) > 0 &&
                        (batchLen + fmtLen > SD_TX_BATCH_MAX ||
                         g_marlin.sdInFlightBytes + batchLen + fmtLen > SD_MAX_IN_FLIGHT_BYTES)) {
                        // Cofnij offset i wyslij zebrana paczke natychmiast
                        g_marlin.gcodeSource.seek(prevOffset);
                        break;
                    }

                    recordSdHistory(lineNo, formatted, fmtLen);
                    memcpy(batchBuf + batchLen, formatted, fmtLen);
                    batchLen += fmtLen;
                    batchLines++;
                }

                if (batchLen > 0) {
                    if (g_marlin.usb->sendRaw(batchBuf, batchLen)) {
                        g_marlin.sdLineNumber += batchLines;
                        g_marlin.sdInFlight += batchLines;
                        g_marlin.sdInFlightBytes += static_cast<uint16_t>(batchLen);
                        g_marlin.sdLastActivityMs = now;
                    } else {
                        g_marlin.sdLineNumber += batchLines;
                        g_marlin.sdReplayFromLine = firstBatchLine;
                        return;
                    }
                }
            }

            if (eof && g_marlin.sdReplayFromLine == 0) {
                g_marlin.uploadState = BridgeUploadState::SD_CLOSING;
            }
            g_marlin.streamProgressBytes.store(g_marlin.gcodeSource.position(), std::memory_order_relaxed);
            break;
        }

        case BridgeUploadState::SD_CLOSING: {
            if (processSdResendReplay(now)) {
                return;
            }
            if (g_marlin.sdInFlight > 0) {
                return; // Poczekaj na potwierdzenie wszystkich linii przed M29
            }
            char buf[48];
            size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber, "M29", buf, sizeof(buf));
            if (len > 0 && g_marlin.usb->sendRaw(buf, len)) {
                Serial.printf("[SD] %.*s", static_cast<int>(len), buf);
                pushConsole(ConsoleDir::TX, "M29", now);
                recordSdHistory(g_marlin.sdLineNumber, buf, len);
                g_marlin.sdAckedLine = g_marlin.sdLineNumber;
                g_marlin.sdLineNumber++;
                g_marlin.sdInFlight = 1;
                g_marlin.sdInFlightBytes = static_cast<uint16_t>(len);
                g_marlin.sdOpenedFile = false;
                g_marlin.sdLastActivityMs = now;
                if (g_marlin.startPrintAfter) {
                    g_marlin.uploadState = BridgeUploadState::STARTING_PRINT;
                } else {
                    g_marlin.uploadState = BridgeUploadState::SD_REFRESHING;
                }
            }
            break;
        }

        case BridgeUploadState::SD_REFRESHING: {
            if (g_marlin.sdInFlight > 0) {
                return; // Poczekaj na ok / Done saving file po M29
            }
            recordCompletedSdTransfer(now);
            cleanupSpoolStorage();
            char buf[48];
            size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber, "M21", buf, sizeof(buf));
            if (len > 0 && g_marlin.usb->sendRaw(buf, len)) {
                Serial.printf("[SD] Odswiezanie listy LCD: %.*s", static_cast<int>(len), buf);
                pushConsole(ConsoleDir::TX, "M21", now);
                g_marlin.sdLineNumber++;
                startWaitingCmd(ActiveCmdKind::MANUAL_CMD, false, 0, now);
                g_marlin.uploadState.store(BridgeUploadState::IDLE);
                // Odswiez rowniez cache M20 L po zakonczeniu M21
                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                    if (!g_marlin.sdListQueued && !g_marlin.sdListRefreshing &&
                        g_marlin.cmdCount < CMD_QUEUE_MAX) {
                        size_t tail = (g_marlin.cmdHead + g_marlin.cmdCount) % CMD_QUEUE_MAX;
                        QueuedCmd& q = g_marlin.cmdQueue[tail];
                        q = QueuedCmd{};
                        strncpy(q.text, "M20 L", sizeof(q.text) - 1);
                        q.isSdList = true;
                        q.customTimeoutMs = SD_LIST_TIMEOUT_MS;
                        g_marlin.cmdCount++;
                        g_marlin.sdListQueued = true;
                    }
                    xSemaphoreGive(g_marlin.mutex);
                }
            }
            break;
        }

        case BridgeUploadState::STARTING_PRINT: {
            if (g_marlin.sdInFlight > 0) {
                return; // Poczekaj na ok / Done saving file po M29
            }
            recordCompletedSdTransfer(now);
            cleanupSpoolStorage();
            char cmd[64];
            snprintf(cmd, sizeof(cmd), "M23 %s", g_marlin.targetFilename.c_str());
            char buf[96];
            size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber, cmd, buf, sizeof(buf));
            if (len > 0 && g_marlin.usb->sendRaw(buf, len)) {
                Serial.printf("[SD] %.*s", static_cast<int>(len), buf);
                pushConsole(ConsoleDir::TX, cmd, now);
                g_marlin.sdLineNumber++;
                delay(50);
                len = formatMarlinLineBuf(g_marlin.sdLineNumber, "M24", buf, sizeof(buf));
                if (len > 0) {
                    g_marlin.usb->sendRaw(buf, len);
                    Serial.printf("[SD] %.*s", static_cast<int>(len), buf);
                    pushConsole(ConsoleDir::TX, "M24", now);
                    g_marlin.sdLineNumber++;
                }
                g_marlin.uploadState.store(BridgeUploadState::IDLE);
            }
            break;
        }

        default:
            break;
    }
}

} // namespace

bool MarlinBridge::begin(UsbPrinterHost* usbHost, bool littleFsReady) {
    g_marlin.usb = usbHost;
    g_marlin.littleFsReady = littleFsReady;
    g_marlin.mutex = xSemaphoreCreateMutex();
    if (g_marlin.mutex == nullptr) {
        return false;
    }

    g_marlin.gcodeSource.setIoBuffer(g_marlin.fileIoBuf, sizeof(g_marlin.fileIoBuf));
    if (g_marlin.littleFsReady && LittleFS.exists(BridgeConfig::LITTLEFS_SPOOL_PATH)) {
        LittleFS.remove(BridgeConfig::LITTLEFS_SPOOL_PATH);
        Serial.println("[FS] Usunieto pozostaly /spool.gcode z poprzedniej sesji");
    }

    if (psramFound()) {
        g_marlin.psramBuf = static_cast<uint8_t*>(ps_malloc(MAX_PSRAM_GCODE_BYTES));
        if (g_marlin.psramBuf != nullptr) {
            g_marlin.psramCapacity = MAX_PSRAM_GCODE_BYTES;
            Serial.printf("[MARLIN] Zaalokowano bufor PSRAM: %u bajtow\n",
                          static_cast<unsigned int>(g_marlin.psramCapacity));
        }

        g_marlin.consoleRing = static_cast<ConsoleEntry*>(
            ps_malloc(sizeof(ConsoleEntry) * BridgeConfig::CONSOLE_RING_CAPACITY));
        g_marlin.execPoolMem = static_cast<uint8_t*>(ps_malloc(EXEC_SLOTS * EXEC_BUF_BYTES));
        g_marlin.sdFiles = static_cast<SdFileEntry*>(
            ps_malloc(sizeof(SdFileEntry) * BridgeConfig::SD_LIST_MAX_FILES));
        g_marlin.sdStagingFiles = static_cast<SdFileEntry*>(
            ps_malloc(sizeof(SdFileEntry) * BridgeConfig::SD_LIST_MAX_FILES));
    }

    if (g_marlin.consoleRing == nullptr) {
        g_marlin.consoleRing = static_cast<ConsoleEntry*>(
            malloc(sizeof(ConsoleEntry) * BridgeConfig::CONSOLE_RING_CAPACITY));
    }
    if (g_marlin.consoleRing != nullptr) {
        memset(g_marlin.consoleRing, 0, sizeof(ConsoleEntry) * BridgeConfig::CONSOLE_RING_CAPACITY);
        Serial.printf("[MARLIN] Konsola PSRAM/RAM: %u wpisow (%u B)\n",
                      static_cast<unsigned int>(BridgeConfig::CONSOLE_RING_CAPACITY),
                      static_cast<unsigned int>(sizeof(ConsoleEntry) * BridgeConfig::CONSOLE_RING_CAPACITY));
    }

    if (g_marlin.execPoolMem == nullptr) {
        g_marlin.execPoolMem = static_cast<uint8_t*>(malloc(EXEC_SLOTS * EXEC_BUF_BYTES));
    }
    if (g_marlin.execPoolMem != nullptr) {
        memset(g_marlin.execPoolMem, 0, EXEC_SLOTS * EXEC_BUF_BYTES);
        for (size_t i = 0; i < EXEC_SLOTS; ++i) {
            g_marlin.execSlots[i].buf = reinterpret_cast<char*>(g_marlin.execPoolMem + (i * EXEC_BUF_BYTES));
        }
        Serial.printf("[MARLIN] Pula transakcji exec: %u slotow x %u B\n",
                      static_cast<unsigned int>(EXEC_SLOTS),
                      static_cast<unsigned int>(EXEC_BUF_BYTES));
    }

    if (g_marlin.sdFiles != nullptr) {
        memset(g_marlin.sdFiles, 0, sizeof(SdFileEntry) * BridgeConfig::SD_LIST_MAX_FILES);
    }
    if (g_marlin.sdStagingFiles != nullptr) {
        memset(g_marlin.sdStagingFiles, 0, sizeof(SdFileEntry) * BridgeConfig::SD_LIST_MAX_FILES);
    }
    if (g_marlin.sdFiles != nullptr && g_marlin.sdStagingFiles != nullptr) {
        Serial.printf("[MARLIN] Bufor listy plikow SD w PSRAM: %u wpisow\n",
                      static_cast<unsigned int>(BridgeConfig::SD_LIST_MAX_FILES));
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

    struct ScopedCmdInFlightSync {
        ~ScopedCmdInFlightSync() {
            g_marlin.usbCmdInFlight.store(g_marlin.waitingForCmdOk, std::memory_order_release);
        }
    } cmdInFlightSync;

    static String rxLine;
    uint32_t now = millis();
    BridgeUploadState curUploadState = g_marlin.uploadState.load();
    bool isSdTransferActive = (curUploadState != BridgeUploadState::IDLE &&
                               curUploadState != BridgeUploadState::RECEIVING_HTTP);

    uint16_t unnumberedOkCount = 0;
    bool hasAckThroughLine = false;
    uint32_t ackThroughLine = 0;
    bool gotOpenFailed = false;
    bool gotDoneSaving = false;
    uint32_t resendLineNum = 0;
    BftRxEvents bftEv;

    while (g_marlin.usb->readLine(rxLine)) {
        const char* line = rxLine.c_str();
        bool isTempLine = (strstr(line, "T:") != nullptr);
        bool isOk = isMarlinOkLine(line);
        bool isErr = isMarlinErrorLine(line);
        bool isBusy = isMarlinBusyLine(line);
        bool isPureTempOk = isOk && (strncmp(line, "ok T:", 5) == 0);

        if (isTempLine) {
            parseTemperatureLine(rxLine);
        }
        parseCapabilityLine(line);

        if (strncmp(line, "Resend:", 7) == 0) {
            long n = strtol(line + 7, nullptr, 10);
            resendLineNum = (n > 0) ? static_cast<uint32_t>(n) : 1;
            if (curUploadState != BridgeUploadState::IDLE) {
                g_marlin.sdTransferResends++;
            }
            if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                g_marlin.telemetry.resendTotal++;
                xSemaphoreGive(g_marlin.mutex);
            }
        }

        if (isSdTransferActive) {
            bool lineOpenFailed = (strstr(line, "open failed") != nullptr);
            if (lineOpenFailed) {
                gotOpenFailed = true;
            }
            if (strstr(line, "Done saving file") != nullptr) {
                gotDoneSaving = true;
            }

            if (g_marlin.bftActive) {
                if (strstr(line, "Switching to Binary Protocol") != nullptr) {
                    bftEv.sawSwitchToBinary = true;
                }
                if (isOk) {
                    bftEv.sawAsciiOk = true;
                }
                if (isErr) {
                    bftEv.sawError = true;
                }

                bool isBftSeqAck = false;
                if (strncmp(line, "ss", 2) == 0 && isdigit(static_cast<unsigned char>(line[2]))) {
                    char* afterSync = nullptr;
                    long syncVal = strtol(line + 2, &afterSync, 10);
                    bftEv.sawSs = true;
                    bftEv.ssSync = static_cast<uint8_t>(syncVal & 0xFF);
                    if (afterSync != nullptr && *afterSync == ',') {
                        long bufVal = strtol(afterSync + 1, nullptr, 10);
                        if (bufVal >= 32 && bufVal <= 512) {
                            bftEv.ssBufSize = static_cast<uint16_t>(bufVal);
                        }
                    }
                } else if (strncmp(line, "ok", 2) == 0 && isdigit(static_cast<unsigned char>(line[2]))) {
                    char* endPtr = nullptr;
                    long seqVal = strtol(line + 2, &endPtr, 10);
                    if (seqVal >= 0 && seqVal <= 255) {
                        if (bftEv.okSeqCount < (sizeof(bftEv.okSeqs) / sizeof(bftEv.okSeqs[0]))) {
                            bftEv.okSeqs[bftEv.okSeqCount++] = static_cast<uint8_t>(seqVal);
                        }
                        isBftSeqAck = true;
                    }
                } else if (strstr(line, "PFT:success") != nullptr) {
                    bftEv.sawPftSuccess = true;
                } else if (strstr(line, "PFT:busy") != nullptr) {
                    bftEv.sawPftBusy = true;
                } else if (strstr(line, "PFT:fail") != nullptr || strstr(line, "PFT:ioerror") != nullptr) {
                    bftEv.sawPftFail = true;
                } else if (strncmp(line, "rs", 2) == 0 && isdigit(static_cast<unsigned char>(line[2]))) {
                    long seqVal = strtol(line + 2, nullptr, 10);
                    bftEv.hasResend = true;
                    bftEv.resendSeq = static_cast<uint8_t>(seqVal & 0xFF);
                    g_marlin.sdTransferResends++;
                    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                        g_marlin.telemetry.resendTotal++;
                        xSemaphoreGive(g_marlin.mutex);
                    }
                } else if (strncmp(line, "fe", 2) == 0 && isdigit(static_cast<unsigned char>(line[2]))) {
                    bftEv.hasFatal = true;
                }

                if ((!isBftSeqAck && !isOk) || isErr || lineOpenFailed ||
                    bftEv.hasResend || bftEv.hasFatal || bftEv.sawSs ||
                    strstr(line, "PFT:") != nullptr ||
                    strstr(line, "Switching to Binary") != nullptr) {
                    if (Serial.availableForWrite() > 80) {
                        Serial.printf("[ENDER -> ESP] [BFT] %s\n", line);
                    }
                    if (isErr || lineOpenFailed || bftEv.hasFatal || bftEv.sawPftFail) {
                        pushConsole(ConsoleDir::RX, line, now);
                    }
                }
                continue;
            }

            bool isResendLine = (strncmp(line, "Resend:", 7) == 0);
            bool lineHasAck = false;
            uint32_t lineAckNum = 0;
            bool lineUnnumberedOk = false;
            bool lineRepaired = false;
            if (!isErr && !isResendLine && !lineOpenFailed) {
                parseSdAckLine(line,
                               g_marlin.sdAckedLine,
                               g_marlin.sdLineNumber,
                               lineHasAck,
                               lineAckNum,
                               lineUnnumberedOk,
                               lineRepaired);
                if (lineHasAck) {
                    if (!hasAckThroughLine || lineAckNum > ackThroughLine) {
                        ackThroughLine = lineAckNum;
                    }
                    hasAckThroughLine = true;
                } else if (lineUnnumberedOk) {
                    unnumberedOkCount++;
                }
            }

            bool isCleanAck = (lineHasAck && !lineRepaired) || lineUnnumberedOk;
            if (!isCleanAck || isErr || isResendLine ||
                strstr(line, "Writing") != nullptr ||
                strstr(line, "Done") != nullptr ||
                lineOpenFailed) {
                if (Serial.availableForWrite() > 80) {
                    Serial.printf("[ENDER -> ESP]%s %s\n", lineRepaired ? " [ACK-REC]" : "", line);
                }
                if (isErr || lineOpenFailed) {
                    pushConsole(ConsoleDir::RX, line, now);
                }
            }
            continue;
        }

        // Tryb komend interaktywnych / IDLE
        bool suppressSdListConsole = (g_marlin.waitingForCmdOk &&
                                      g_marlin.activeCmdKind == ActiveCmdKind::SD_LIST &&
                                      !isErr);
        bool suppressCapsProbeConsole = (g_marlin.waitingForCmdOk &&
                                         g_marlin.activeCmdKind == ActiveCmdKind::CAPS_PROBE &&
                                         !isErr);
        bool suppressConsole = suppressSdListConsole ||
                               suppressCapsProbeConsole ||
                               (g_marlin.consoleFilterTemp.load() &&
                                (isPureTempOk ||
                                 (g_marlin.activeCmdKind == ActiveCmdKind::TEMP_POLL &&
                                  strncmp(line, "T:", 2) == 0)));
        if (!suppressConsole) {
            pushConsole(ConsoleDir::RX, line, now);
        }

        // Nie blokuj Core 1 na 115200 UART przy duzych zrzutach (np. M503 po USB 250000)
        if (!suppressSdListConsole && !suppressCapsProbeConsole && Serial.availableForWrite() > 80) {
            Serial.printf("[ENDER -> ESP] %s\n", line);
        }

        if (g_marlin.waitingForCmdOk) {
            uint32_t eventNow = millis();
            bool hasProgressData = ((g_marlin.activeCmdIsLong || g_marlin.activeCmdKind == ActiveCmdKind::SD_LIST) &&
                                    !isOk && !isErr);
            if (isBusy || hasProgressData) {
                g_marlin.cmdLastActivityMs = eventNow;
            }

            if (g_marlin.activeCmdKind == ActiveCmdKind::SD_LIST) {
                if (!isOk && !isErr) {
                    if (strcmp(line, "Begin file list") == 0) {
                        g_marlin.sdStagingSawBegin = true;
                        g_marlin.sdStagingInList = true;
                    } else if (strcmp(line, "End file list") == 0) {
                        g_marlin.sdStagingInList = false;
                        g_marlin.sdStagingSawEnd = true;
                    } else if (containsIgnoreCaseAscii(line, "No media") ||
                               containsIgnoreCaseAscii(line, "SD init fail")) {
                        g_marlin.sdStagingNoMedia = true;
                    } else if (g_marlin.sdStagingInList) {
                        SdFileEntry entry;
                        if (parseM20LFileLine(line, entry) && g_marlin.sdStagingFiles != nullptr) {
                            if (g_marlin.sdStagingCount < BridgeConfig::SD_LIST_MAX_FILES) {
                                g_marlin.sdStagingFiles[g_marlin.sdStagingCount++] = entry;
                            } else {
                                g_marlin.sdStagingTruncated = true;
                            }
                        }
                    }
                } else {
                    bool okMedia = !isErr && !g_marlin.sdStagingNoMedia &&
                                   (g_marlin.sdStagingSawBegin || g_marlin.sdStagingSawEnd);
                    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                        g_marlin.sdListRefreshing = false;
                        g_marlin.sdListValid = true;
                        g_marlin.sdListUpdatedMs = eventNow;
                        g_marlin.sdListSeq++;
                        if (okMedia && g_marlin.sdFiles != nullptr && g_marlin.sdStagingFiles != nullptr) {
                            g_marlin.sdMediaPresent = true;
                            g_marlin.sdFilesCount = g_marlin.sdStagingCount;
                            if (g_marlin.sdStagingCount > 0) {
                                memcpy(g_marlin.sdFiles,
                                       g_marlin.sdStagingFiles,
                                       g_marlin.sdStagingCount * sizeof(SdFileEntry));
                            }
                            g_marlin.sdListTruncated = g_marlin.sdStagingTruncated;
                            g_marlin.sdListError[0] = '\0';
                        } else {
                            g_marlin.sdMediaPresent = false;
                            g_marlin.sdFilesCount = 0;
                            g_marlin.sdListTruncated = false;
                            snprintf(g_marlin.sdListError, sizeof(g_marlin.sdListError), "%s",
                                     isErr ? line : "Brak karty SD lub blad odczytu (No media)");
                        }
                        xSemaphoreGive(g_marlin.mutex);
                    }
                    char infoBuf[96];
                    if (okMedia) {
                        snprintf(infoBuf, sizeof(infoBuf), "[SD] Lista plikow SD: %u (.gcode/.gco)",
                                 static_cast<unsigned int>(g_marlin.sdStagingCount));
                    } else {
                        snprintf(infoBuf, sizeof(infoBuf), "[SD] Brak karty SD lub blad listy M20 L");
                    }
                    Serial.println(infoBuf);
                    pushConsole(ConsoleDir::INFO, infoBuf, eventNow);
                    g_marlin.waitingForCmdOk = false;
                    g_marlin.activeCmdKind = ActiveCmdKind::NONE;
                }
            } else if (g_marlin.activeCmdKind == ActiveCmdKind::EXEC_CMD) {
                bool execFinished = false;
                bool chainM24 = false;
                bool queueSdRefresh = false;
                bool isCancelAction = (g_marlin.activeExecPostAction == ExecPostAction::SD_CANCEL_M524);

                if (isCancelAction) {
                    if (strstr(line, "//action:cancel") != nullptr ||
                        strstr(line, "//action:notification Print Aborted") != nullptr) {
                        g_marlin.activeCancelSawAction = true;
                        g_marlin.activeCancelActionMs = eventNow;
                    }
                    if (g_marlin.activeCancelSawAction && strstr(line, "Count X:") != nullptr) {
                        g_marlin.activeCancelSawCount = true;
                        g_marlin.activeCancelCountMs = eventNow;
                    }
                }

                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                    ExecSlot* slot = findExecSlotLocked(g_marlin.activeExecId);
                    if (slot != nullptr) {
                        appendExecLineLocked(*slot, line);
                        if (isErr) {
                            slot->state = BridgeExecState::ERROR;
                            strncpy(slot->error, line, sizeof(slot->error) - 1);
                            slot->error[sizeof(slot->error) - 1] = '\0';
                            slot->finishedMs = eventNow;
                            execFinished = true;
                        } else if (isOk && !(isCancelAction && isPureTempOk)) {
                            if (g_marlin.activeExecPostAction == ExecPostAction::SD_PRINT_M23_M24) {
                                bool openFailed = (slot->buf != nullptr) &&
                                                  (containsIgnoreCaseAscii(slot->buf, "open failed") ||
                                                   containsIgnoreCaseAscii(slot->buf, "error:"));
                                if (openFailed) {
                                    slot->state = BridgeExecState::ERROR;
                                    snprintf(slot->error, sizeof(slot->error),
                                             "Blad otwarcia pliku na karcie SD (open failed)");
                                    slot->finishedMs = eventNow;
                                    execFinished = true;
                                } else {
                                    chainM24 = true;
                                }
                            } else if (g_marlin.activeExecPostAction == ExecPostAction::SD_DELETE_M30) {
                                bool delFailed = (slot->buf != nullptr) &&
                                                 (containsIgnoreCaseAscii(slot->buf, "Deletion failed") ||
                                                  containsIgnoreCaseAscii(slot->buf, "open failed") ||
                                                  containsIgnoreCaseAscii(slot->buf, "error:"));
                                if (delFailed) {
                                    slot->state = BridgeExecState::ERROR;
                                    snprintf(slot->error, sizeof(slot->error),
                                             "Nie udalo sie usunac pliku z karty SD");
                                    slot->finishedMs = eventNow;
                                } else {
                                    slot->state = BridgeExecState::DONE;
                                    slot->finishedMs = eventNow;
                                    removeSdEntryLocked(g_marlin.activeExecTargetShort, eventNow);
                                    queueSdRefresh = true;
                                }
                                execFinished = true;
                            } else {
                                slot->state = BridgeExecState::DONE;
                                slot->finishedMs = eventNow;
                                execFinished = true;
                            }
                        }
                    } else if ((isOk && !(isCancelAction && isPureTempOk)) || isErr) {
                        execFinished = true;
                    }
                    xSemaphoreGive(g_marlin.mutex);
                }

                if (chainM24) {
                    if (g_marlin.usb->sendRaw("M24\n", 4)) {
                        Serial.println("[ESP -> ENDER] M24");
                        pushConsole(ConsoleDir::TX, "M24", eventNow);
                        g_marlin.activeExecPostAction = ExecPostAction::SD_PRINT_WAIT_M24;
                        startWaitingCmd(ActiveCmdKind::EXEC_CMD, false, 0, eventNow);
                    } else {
                        if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                            ExecSlot* slot = findExecSlotLocked(g_marlin.activeExecId);
                            if (slot != nullptr) {
                                slot->state = BridgeExecState::ERROR;
                                slot->finishedMs = eventNow;
                                snprintf(slot->error, sizeof(slot->error), "Blad wysylki M24 po USB");
                            }
                            xSemaphoreGive(g_marlin.mutex);
                        }
                        execFinished = true;
                    }
                }

                if (execFinished) {
                    g_marlin.waitingForCmdOk = false;
                    g_marlin.activeCmdKind = ActiveCmdKind::NONE;
                    g_marlin.activeExecId = 0;
                    g_marlin.activeExecPostAction = ExecPostAction::NONE;
                    g_marlin.activeExecTargetShort[0] = '\0';
                    if (queueSdRefresh) {
                        requestSdListRefresh();
                    }
                }
            } else {
                bool wasSyncReset = (g_marlin.activeCmdKind == ActiveCmdKind::SYNC_RESET);
                bool wasCapsProbe = (g_marlin.activeCmdKind == ActiveCmdKind::CAPS_PROBE);
                if (isOk || isErr) {
                    g_marlin.waitingForCmdOk = false;
                    g_marlin.activeCmdKind = ActiveCmdKind::NONE;
                    if (wasCapsProbe) {
                        g_marlin.capsProbed = true;
                        g_marlin.capsProbeQueued = false;
                        bool bftSup = false;
                        bool amlSup = false;
                        if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                            bftSup = g_marlin.telemetry.bftSupported;
                            amlSup = g_marlin.telemetry.amlSupported;
                            xSemaphoreGive(g_marlin.mutex);
                        }
                        Serial.printf("[MARLIN] M115 Cap: BFT=%d, AML=%d\n",
                                      bftSup ? 1 : 0, amlSup ? 1 : 0);
                    }
                    if (isOk && wasSyncReset) {
                        enqueueInternalCapsProbe();
                        if (!g_marlin.sdListValid) {
                            requestSdListRefresh();
                        }
                    }
                }
            }
        }
    }

    if (!g_marlin.usb->isConnected()) {
        g_marlin.wasConnected = false;
        if (curUploadState != BridgeUploadState::IDLE &&
            curUploadState != BridgeUploadState::RECEIVING_HTTP) {
            resetBftRuntimeState();
            cleanupSpoolStorage();
            g_marlin.uploadState.store(BridgeUploadState::IDLE);
            g_marlin.sdInFlight = 0;
            g_marlin.sdInFlightBytes = 0;
        }
        if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
            failAllPendingExecLocked("Brak polaczenia USB z drukarka", now);
            g_marlin.capsProbed = false;
            g_marlin.capsProbeQueued = false;
            g_marlin.telemetry.bftDetected = false;
            g_marlin.telemetry.bftSupported = false;
            g_marlin.telemetry.amlSupported = false;
            g_marlin.sdListValid = false;
            g_marlin.sdFilesCount = 0;
            g_marlin.sdListSeq++;
            xSemaphoreGive(g_marlin.mutex);
        }
        g_marlin.waitingForCmdOk = false;
        g_marlin.activeCmdKind = ActiveCmdKind::NONE;
        g_marlin.activeExecId = 0;
        g_marlin.activeExecPostAction = ExecPostAction::NONE;
        g_marlin.activeExecTargetShort[0] = '\0';
        return;
    }

    // Przy nowym polaczeniu USB resetujemy licznik linii Marlina (M110 N0)
    if (!g_marlin.wasConnected) {
        g_marlin.wasConnected = true;
        g_marlin.lastSyncResetMs = now;
        String syncCmd = formatMarlinLine(0, "M110 N0");
        g_marlin.usb->sendLine(syncCmd);
        Serial.printf("[MARLIN] Sync przy polaczeniu: %s\n", syncCmd.c_str());
        pushConsole(ConsoleDir::TX, syncCmd.c_str(), now);
        startWaitingCmd(ActiveCmdKind::SYNC_RESET, false, 0, now);
        return;
    }

    // Priorytet 1: Trwajacy transfer pliku G-code na karte SD drukarki
    if (isSdTransferActive) {
        if ((!g_marlin.bftActive && (hasAckThroughLine || unnumberedOkCount > 0)) ||
            (g_marlin.bftActive && bftEv.sawAsciiOk)) {
            g_marlin.waitingForCmdOk = false;
        }
        processSdTransfer(unnumberedOkCount, hasAckThroughLine, ackThroughLine,
                          gotOpenFailed, gotDoneSaving, resendLineNum, bftEv);
        return;
    }

    // Jesli w trybie IDLE drukarka zglosi Resend/No Checksum, automatycznie resynchronizujemy M110 N0
    if (resendLineNum > 0 && (now - g_marlin.lastSyncResetMs >= 2000)) {
        g_marlin.lastSyncResetMs = now;
        if (g_marlin.activeExecId > 0 && xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
            ExecSlot* slot = findExecSlotLocked(g_marlin.activeExecId);
            if (slot != nullptr && slot->state == BridgeExecState::RUNNING) {
                slot->state = BridgeExecState::ERROR;
                slot->finishedMs = now;
                strncpy(slot->error, "Marlin zglosil Resend podczas komendy", sizeof(slot->error) - 1);
            }
            xSemaphoreGive(g_marlin.mutex);
            g_marlin.activeExecId = 0;
        }
        String syncCmd = formatMarlinLine(0, "M110 N0");
        g_marlin.usb->sendLine(syncCmd);
        Serial.printf("[MARLIN] Auto-resync po Resend: %s\n", syncCmd.c_str());
        pushConsole(ConsoleDir::TX, syncCmd.c_str(), now);
        startWaitingCmd(ActiveCmdKind::SYNC_RESET, false, 0, now);
        return;
    }

    // Oczekiwanie na zakonczenie aktywnej komendy (wstrzymuje M105!)
    if (g_marlin.waitingForCmdOk) {
        if (g_marlin.sdCancelPreemptTemp.exchange(false) &&
            g_marlin.activeCmdKind == ActiveCmdKind::TEMP_POLL) {
            g_marlin.waitingForCmdOk = false;
            g_marlin.activeCmdKind = ActiveCmdKind::NONE;
        }
    }

    if (g_marlin.waitingForCmdOk) {
        uint32_t checkNow = millis();
        // MRiscoC po M524 w trakcie druku SD wysyla //action:cancel i ruch parkowania (Count X:), ale czasem pomija koncowe "ok"
        if (g_marlin.activeCmdKind == ActiveCmdKind::EXEC_CMD &&
            g_marlin.activeExecPostAction == ExecPostAction::SD_CANCEL_M524 &&
            g_marlin.activeCancelSawAction) {
            bool settledCount = g_marlin.activeCancelSawCount &&
                                (static_cast<int32_t>(checkNow - g_marlin.activeCancelCountMs) >= 800);
            bool settledNoMove = !g_marlin.activeCancelSawCount &&
                                 (static_cast<int32_t>(checkNow - g_marlin.activeCancelActionMs) >= 5000) &&
                                 (static_cast<int32_t>(checkNow - g_marlin.cmdLastActivityMs) >= 2500);
            if (settledCount || settledNoMove) {
                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                    ExecSlot* slot = findExecSlotLocked(g_marlin.activeExecId);
                    if (slot != nullptr && slot->state == BridgeExecState::RUNNING) {
                        slot->state = BridgeExecState::DONE;
                        slot->finishedMs = checkNow;
                    }
                    xSemaphoreGive(g_marlin.mutex);
                }
                g_marlin.waitingForCmdOk = false;
                g_marlin.activeCmdKind = ActiveCmdKind::NONE;
                g_marlin.activeExecId = 0;
                g_marlin.activeExecPostAction = ExecPostAction::NONE;
                g_marlin.activeExecTargetShort[0] = '\0';
            }
        }
    }

    if (g_marlin.waitingForCmdOk) {
        uint32_t checkNow = millis();
        bool inactivityTimedOut = (static_cast<int32_t>(checkNow - g_marlin.cmdLastActivityMs) >=
                                   static_cast<int32_t>(g_marlin.activeCmdInactivityMs));
        bool maxTimedOut = (static_cast<int32_t>(checkNow - g_marlin.cmdSentMs) >=
                            static_cast<int32_t>(g_marlin.activeCmdMaxMs));
        if (inactivityTimedOut || maxTimedOut) {
            Serial.printf("[MARLIN] Timeout komendy (kind=%d, execId=%lu, totalMs=%lu, inact=%d, max=%d)\n",
                          static_cast<int>(g_marlin.activeCmdKind),
                          static_cast<unsigned long>(g_marlin.activeExecId),
                          static_cast<unsigned long>(checkNow - g_marlin.cmdSentMs),
                          inactivityTimedOut ? 1 : 0,
                          maxTimedOut ? 1 : 0);
            pushConsole(ConsoleDir::INFO, "[TIMEOUT] Brak odpowiedzi ok z Marlina", checkNow);
            g_marlin.usb->discardPartialRxLine();

            if (g_marlin.activeCmdKind == ActiveCmdKind::CAPS_PROBE) {
                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                    g_marlin.capsProbeQueued = false;
                    xSemaphoreGive(g_marlin.mutex);
                }
            } else if (g_marlin.activeCmdKind == ActiveCmdKind::SD_LIST) {
                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                    g_marlin.sdListRefreshing = false;
                    snprintf(g_marlin.sdListError, sizeof(g_marlin.sdListError),
                             "Timeout odczytu listy SD (M20 L)");
                    xSemaphoreGive(g_marlin.mutex);
                }
            } else if (g_marlin.activeCmdKind == ActiveCmdKind::EXEC_CMD && g_marlin.activeExecId > 0) {
                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                    ExecSlot* slot = findExecSlotLocked(g_marlin.activeExecId);
                    if (slot != nullptr && slot->state == BridgeExecState::RUNNING) {
                        slot->state = BridgeExecState::TIMEOUT;
                        slot->finishedMs = checkNow;
                        strncpy(slot->error, "Timeout oczekiwania na odpowiedz z Marlina", sizeof(slot->error) - 1);
                        slot->error[sizeof(slot->error) - 1] = '\0';
                    }
                    xSemaphoreGive(g_marlin.mutex);
                }
            }
            g_marlin.waitingForCmdOk = false;
            g_marlin.activeCmdKind = ActiveCmdKind::NONE;
            g_marlin.activeExecId = 0;
            g_marlin.activeExecPostAction = ExecPostAction::NONE;
            g_marlin.activeExecTargetShort[0] = '\0';
        } else {
            return;
        }
    }

    // Podczas odbioru HTTP nie wysylamy nowych komend z kolejki ani cyklicznych M105,
    // aby kasowanie sektorow Flash w LittleFS nie nakladalo sie z ruchem USB RX (CH340G FIFO).
    if (g_marlin.uploadState.load(std::memory_order_acquire) == BridgeUploadState::RECEIVING_HTTP) {
        return;
    }

    // Priorytet 2: Kolejka komend FIFO (OctoPrint /api/printer/command oraz /api/bridge/exec)
    QueuedCmd nextCmd;
    bool hasNextCmd = false;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
        if (g_marlin.cmdCount > 0) {
            nextCmd = g_marlin.cmdQueue[g_marlin.cmdHead];
            g_marlin.cmdHead = (g_marlin.cmdHead + 1) % CMD_QUEUE_MAX;
            g_marlin.cmdCount--;
            hasNextCmd = true;
            if (nextCmd.isSdList) {
                g_marlin.sdListQueued = false;
                g_marlin.sdListRefreshing = true;
            }
            if (nextCmd.execId > 0) {
                ExecSlot* slot = findExecSlotLocked(nextCmd.execId);
                if (slot != nullptr) {
                    slot->state = BridgeExecState::RUNNING;
                    slot->startedMs = now;
                }
            }
        }
        xSemaphoreGive(g_marlin.mutex);
    }

    if (hasNextCmd) {
        bool isLong = isLongCommand(nextCmd.text);
        char txBuf[164];
        int txLen = snprintf(txBuf, sizeof(txBuf), "%s\n", nextCmd.text);
        if (txLen > 0 && static_cast<size_t>(txLen) < sizeof(txBuf) &&
            g_marlin.usb->sendRaw(txBuf, static_cast<size_t>(txLen))) {
            Serial.printf("[ESP -> ENDER] %s%s\n", nextCmd.text, isLong ? " [LONG]" : "");
            pushConsole(ConsoleDir::TX, nextCmd.text, now);
            if (nextCmd.isSdList) {
                g_marlin.sdStagingCount = 0;
                g_marlin.sdStagingInList = false;
                g_marlin.sdStagingSawBegin = false;
                g_marlin.sdStagingSawEnd = false;
                g_marlin.sdStagingNoMedia = false;
                g_marlin.sdStagingTruncated = false;
                g_marlin.activeExecId = 0;
                g_marlin.activeExecPostAction = ExecPostAction::NONE;
                g_marlin.activeExecTargetShort[0] = '\0';
                startWaitingCmd(ActiveCmdKind::SD_LIST, false, SD_LIST_TIMEOUT_MS, now);
            } else if (nextCmd.isCapsProbe) {
                g_marlin.activeExecId = 0;
                g_marlin.activeExecPostAction = ExecPostAction::NONE;
                g_marlin.activeExecTargetShort[0] = '\0';
                startWaitingCmd(ActiveCmdKind::CAPS_PROBE, false, 0, now);
            } else if (nextCmd.execId > 0) {
                g_marlin.activeExecId = nextCmd.execId;
                g_marlin.activeExecPostAction = nextCmd.postAction;
                g_marlin.activeCancelSawAction = false;
                g_marlin.activeCancelSawCount = false;
                g_marlin.activeCancelActionMs = 0;
                g_marlin.activeCancelCountMs = 0;
                if (nextCmd.postAction == ExecPostAction::SD_CANCEL_M524) {
                    isLong = true;
                }
                strncpy(g_marlin.activeExecTargetShort, nextCmd.targetShortPath,
                        sizeof(g_marlin.activeExecTargetShort) - 1);
                g_marlin.activeExecTargetShort[sizeof(g_marlin.activeExecTargetShort) - 1] = '\0';
                startWaitingCmd(ActiveCmdKind::EXEC_CMD, isLong, nextCmd.customTimeoutMs, now);
            } else {
                g_marlin.activeExecId = 0;
                g_marlin.activeExecPostAction = ExecPostAction::NONE;
                g_marlin.activeExecTargetShort[0] = '\0';
                startWaitingCmd(ActiveCmdKind::MANUAL_CMD, isLong, nextCmd.customTimeoutMs, now);
            }
        } else {
            if (nextCmd.isCapsProbe && xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                g_marlin.capsProbeQueued = false;
                xSemaphoreGive(g_marlin.mutex);
            } else if (nextCmd.isSdList && xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                g_marlin.sdListRefreshing = false;
                snprintf(g_marlin.sdListError, sizeof(g_marlin.sdListError), "Blad wysylki M20 L po USB");
                xSemaphoreGive(g_marlin.mutex);
            } else if (nextCmd.execId > 0 && xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                ExecSlot* slot = findExecSlotLocked(nextCmd.execId);
                if (slot != nullptr) {
                    slot->state = BridgeExecState::ERROR;
                    slot->finishedMs = now;
                    strncpy(slot->error, "Blad wysylki komendy po USB", sizeof(slot->error) - 1);
                }
                xSemaphoreGive(g_marlin.mutex);
            }
            pushConsole(ConsoleDir::INFO, "[ERR] Nie udalo sie wyslac komendy po USB", now);
        }
        return;
    }

    // Priorytet 3: Cykliczne odpytywanie temperatur (M105)
    if (now - g_marlin.lastTempPollMs >= BridgeConfig::TEMP_POLL_INTERVAL_MS) {
        g_marlin.lastTempPollMs = now;
        if (g_marlin.usb->sendRaw("M105\n", 5)) {
            if (!g_marlin.consoleFilterTemp.load()) {
                pushConsole(ConsoleDir::TX, "M105", now);
            }
            g_marlin.activeExecId = 0;
            startWaitingCmd(ActiveCmdKind::TEMP_POLL, false, 0, now);
        }
    }
}

bool MarlinBridge::enqueueCommand(const String& gcode) {
    char cleanCmd[128];
    if (!normalizeAndValidateCmd(gcode, cleanCmd, sizeof(cleanCmd))) {
        return false;
    }
    if (!isPrinterConnected() || g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
        return false;
    }

    bool added = false;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (g_marlin.uploadState.load() == BridgeUploadState::IDLE &&
            g_marlin.cmdCount < CMD_QUEUE_MAX) {
            size_t tail = (g_marlin.cmdHead + g_marlin.cmdCount) % CMD_QUEUE_MAX;
            QueuedCmd& q = g_marlin.cmdQueue[tail];
            q = QueuedCmd{};
            strncpy(q.text, cleanCmd, sizeof(q.text) - 1);
            q.text[sizeof(q.text) - 1] = '\0';
            g_marlin.cmdCount++;
            added = true;
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return added;
}

ExecEnqueueStatus MarlinBridge::enqueueExec(const String& gcode, uint32_t& outId, uint32_t customTimeoutMs) {
    outId = 0;
    if (g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
        return ExecEnqueueStatus::BUSY_SD_TRANSFER;
    }
    if (!isPrinterConnected()) {
        return ExecEnqueueStatus::PRINTER_OFFLINE;
    }

    char cleanCmd[128];
    if (!normalizeAndValidateCmd(gcode, cleanCmd, sizeof(cleanCmd))) {
        return ExecEnqueueStatus::INVALID_COMMAND;
    }

    ExecEnqueueStatus status = ExecEnqueueStatus::QUEUE_FULL;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
            status = ExecEnqueueStatus::BUSY_SD_TRANSFER;
        } else if (g_marlin.cmdCount < CMD_QUEUE_MAX) {
            ExecSlot* slot = allocateExecSlotLocked();
            if (slot != nullptr && slot->buf != nullptr) {
                uint32_t newId = g_marlin.nextExecId++;
                if (newId == 0) {
                    newId = g_marlin.nextExecId++;
                }
                slot->id = newId;
                slot->state = BridgeExecState::QUEUED;
                strncpy(slot->command, cleanCmd, sizeof(slot->command) - 1);
                slot->command[sizeof(slot->command) - 1] = '\0';
                slot->error[0] = '\0';
                slot->createdMs = millis();
                slot->startedMs = 0;
                slot->finishedMs = 0;
                slot->truncated = false;
                slot->len = 0;
                slot->buf[0] = '\0';

                size_t tail = (g_marlin.cmdHead + g_marlin.cmdCount) % CMD_QUEUE_MAX;
                QueuedCmd& q = g_marlin.cmdQueue[tail];
                q = QueuedCmd{};
                strncpy(q.text, cleanCmd, sizeof(q.text) - 1);
                q.text[sizeof(q.text) - 1] = '\0';
                q.execId = newId;
                q.customTimeoutMs = customTimeoutMs;
                g_marlin.cmdCount++;

                outId = newId;
                status = ExecEnqueueStatus::OK;
            }
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return status;
}

bool MarlinBridge::getExecSnapshot(uint32_t id, BridgeExecSnapshot& out) const {
    out.found = false;
    out.id = id;
    out.output = "";
    if (id == 0 || g_marlin.mutex == nullptr) {
        return false;
    }

    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        const ExecSlot* slot = findExecSlotLocked(id);
        if (slot != nullptr) {
            out.found = true;
            out.id = slot->id;
            out.state = slot->state;
            memcpy(out.command, slot->command, sizeof(out.command));
            memcpy(out.error, slot->error, sizeof(out.error));
            out.createdMs = slot->createdMs;
            out.startedMs = slot->startedMs;
            out.finishedMs = slot->finishedMs;
            out.truncated = slot->truncated;
            if (slot->buf != nullptr && slot->len > 0) {
                out.output.reserve(slot->len + 1);
                out.output.concat(slot->buf, slot->len);
            }
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return out.found;
}

size_t MarlinBridge::copyConsoleSince(uint32_t sinceSeq,
                                      ConsoleEntry* outEntries,
                                      size_t maxEntries,
                                      uint32_t& outLastSeq,
                                      uint32_t& outOldestSeq,
                                      bool& outTruncated,
                                      bool& outFilterTemp) const {
    outLastSeq = 0;
    outOldestSeq = 0;
    outTruncated = false;
    outFilterTemp = g_marlin.consoleFilterTemp.load();
    if (g_marlin.mutex == nullptr || g_marlin.consoleRing == nullptr) {
        return 0;
    }

    size_t copied = 0;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        outLastSeq = (g_marlin.consoleNextSeq > 1) ? (g_marlin.consoleNextSeq - 1) : 0;
        if (g_marlin.consoleCount > 0) {
            size_t cap = BridgeConfig::CONSOLE_RING_CAPACITY;
            size_t startIdx = (g_marlin.consoleWriteIdx + cap - g_marlin.consoleCount) % cap;
            outOldestSeq = g_marlin.consoleRing[startIdx].seq;
            if (sinceSeq > 0 && (sinceSeq + 1) < outOldestSeq) {
                outTruncated = true;
            }
            for (size_t i = 0; i < g_marlin.consoleCount && copied < maxEntries; ++i) {
                size_t idx = (startIdx + i) % cap;
                const ConsoleEntry& e = g_marlin.consoleRing[idx];
                if (e.seq > sinceSeq) {
                    if (outEntries != nullptr) {
                        outEntries[copied] = e;
                    }
                    copied++;
                }
            }
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return copied;
}

void MarlinBridge::setConsoleFilterTemp(bool enabled) {
    g_marlin.consoleFilterTemp.store(enabled);
}

bool MarlinBridge::isConsoleFilterTemp() const {
    return g_marlin.consoleFilterTemp.load();
}

PrinterTemperatures MarlinBridge::getTemperatures() const {
    PrinterTemperatures copy;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        copy = g_marlin.temps;
        xSemaphoreGive(g_marlin.mutex);
    }
    return copy;
}

BridgeTelemetry MarlinBridge::getTelemetry() const {
    BridgeTelemetry copy;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        copy = g_marlin.telemetry;
        xSemaphoreGive(g_marlin.mutex);
    }
    if (g_marlin.usb != nullptr) {
        copy.usbRxDropped = g_marlin.usb->rxDroppedBytes();
        copy.usbRxErrors = g_marlin.usb->rxTransferErrors();
    }
    return copy;
}

bool MarlinBridge::isPrinterConnected() const {
    return g_marlin.usb != nullptr && g_marlin.usb->isConnected();
}

bool MarlinBridge::isBusyWithSdTransfer() const {
    return g_marlin.uploadState.load() != BridgeUploadState::IDLE;
}

namespace {

ExecEnqueueStatus enqueueSdFileAction(const char* cmdPrefix,
                                      ExecPostAction postAction,
                                      const String& path,
                                      uint32_t& outId,
                                      char* outShortPath,
                                      size_t shortMax,
                                      char* outLongPath,
                                      size_t longMax) {
    outId = 0;
    if (outShortPath != nullptr && shortMax > 0) outShortPath[0] = '\0';
    if (outLongPath != nullptr && longMax > 0) outLongPath[0] = '\0';

    if (g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
        return ExecEnqueueStatus::BUSY_SD_TRANSFER;
    }
    if (!g_marlin.usb || !g_marlin.usb->isConnected()) {
        return ExecEnqueueStatus::PRINTER_OFFLINE;
    }

    char cleanQuery[256];
    if (!validateSafeSdPathArg(path, cleanQuery, sizeof(cleanQuery))) {
        return ExecEnqueueStatus::INVALID_COMMAND;
    }

    ExecEnqueueStatus status = ExecEnqueueStatus::QUEUE_FULL;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
            status = ExecEnqueueStatus::BUSY_SD_TRANSFER;
        } else {
            char resolvedShort[128] = {0};
            char resolvedLong[256] = {0};
            bool found = resolveSdPathLocked(cleanQuery,
                                             resolvedShort, sizeof(resolvedShort),
                                             resolvedLong, sizeof(resolvedLong));
            if (!found) {
                if (g_marlin.sdListValid && !g_marlin.sdListRefreshing) {
                    xSemaphoreGive(g_marlin.mutex);
                    return ExecEnqueueStatus::NOT_FOUND;
                }
                if (strlen(cleanQuery) >= sizeof(resolvedShort)) {
                    xSemaphoreGive(g_marlin.mutex);
                    return ExecEnqueueStatus::INVALID_COMMAND;
                }
                strncpy(resolvedShort, cleanQuery, sizeof(resolvedShort) - 1);
                strncpy(resolvedLong, cleanQuery, sizeof(resolvedLong) - 1);
            }

            char fullCmd[160];
            int cmdLen = snprintf(fullCmd, sizeof(fullCmd), "%s %s", cmdPrefix, resolvedShort);
            if (cmdLen <= 0 || static_cast<size_t>(cmdLen) >= sizeof(fullCmd)) {
                status = ExecEnqueueStatus::INVALID_COMMAND;
            } else if (g_marlin.cmdCount < CMD_QUEUE_MAX) {
                ExecSlot* slot = allocateExecSlotLocked();
                if (slot != nullptr && slot->buf != nullptr) {
                    uint32_t newId = g_marlin.nextExecId++;
                    if (newId == 0) {
                        newId = g_marlin.nextExecId++;
                    }
                    slot->id = newId;
                    slot->state = BridgeExecState::QUEUED;
                    strncpy(slot->command, fullCmd, sizeof(slot->command) - 1);
                    slot->command[sizeof(slot->command) - 1] = '\0';
                    slot->error[0] = '\0';
                    slot->createdMs = millis();
                    slot->startedMs = 0;
                    slot->finishedMs = 0;
                    slot->truncated = false;
                    slot->len = 0;
                    slot->buf[0] = '\0';

                    size_t tail = (g_marlin.cmdHead + g_marlin.cmdCount) % CMD_QUEUE_MAX;
                    QueuedCmd& q = g_marlin.cmdQueue[tail];
                    q = QueuedCmd{};
                    strncpy(q.text, fullCmd, sizeof(q.text) - 1);
                    q.text[sizeof(q.text) - 1] = '\0';
                    q.execId = newId;
                    q.postAction = postAction;
                    strncpy(q.targetShortPath, resolvedShort, sizeof(q.targetShortPath) - 1);
                    q.targetShortPath[sizeof(q.targetShortPath) - 1] = '\0';
                    g_marlin.cmdCount++;

                    outId = newId;
                    if (outShortPath != nullptr && shortMax > 0) {
                        strncpy(outShortPath, resolvedShort, shortMax - 1);
                        outShortPath[shortMax - 1] = '\0';
                    }
                    if (outLongPath != nullptr && longMax > 0) {
                        strncpy(outLongPath, resolvedLong, longMax - 1);
                        outLongPath[longMax - 1] = '\0';
                    }
                    status = ExecEnqueueStatus::OK;
                }
            }
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return status;
}

bool promotePsramUploadToLittleFs() {
    if (!g_marlin.littleFsReady || g_marlin.psramBuf == nullptr) {
        g_marlin.lastError = "LittleFS niedostepny po przekroczeniu 6 MB PSRAM";
        return false;
    }
    if (LittleFS.exists(BridgeConfig::LITTLEFS_SPOOL_PATH)) {
        LittleFS.remove(BridgeConfig::LITTLEFS_SPOOL_PATH);
    }
    g_marlin.spoolWriteFile = LittleFS.open(BridgeConfig::LITTLEFS_SPOOL_PATH, FILE_WRITE);
    if (!g_marlin.spoolWriteFile) {
        g_marlin.lastError = "Nie mozna utworzyc /spool.gcode na LittleFS";
        return false;
    }
    size_t offset = 0;
    while (offset < g_marlin.uploadLen) {
        size_t chunk = g_marlin.uploadLen - offset;
        if (chunk > BridgeConfig::GCODE_READAHEAD_BYTES) {
            chunk = BridgeConfig::GCODE_READAHEAD_BYTES;
        }
        size_t written = g_marlin.spoolWriteFile.write(g_marlin.psramBuf + offset, chunk);
        if (written != chunk) {
            g_marlin.lastError = "Blad zapisu do LittleFS podczas przelaczenia z PSRAM";
            return false;
        }
        offset += chunk;
        if ((offset & 0xFFFFU) == 0) {
            vTaskDelay(1);
        }
    }
    g_marlin.activeSpoolSource = BridgeSpoolSource::LITTLEFS;
    g_marlin.writeStageLen = 0;
    Serial.printf("[FS] Przelaczono upload > 6 MB z PSRAM do LittleFS (/spool.gcode, dotychczas=%u B)\n",
                  static_cast<unsigned int>(g_marlin.uploadLen));
    return true;
}

} // namespace

bool MarlinBridge::requestSdListRefresh() {
    if (!isPrinterConnected() || g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
        return false;
    }
    bool ok = false;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (g_marlin.uploadState.load() == BridgeUploadState::IDLE) {
            if (g_marlin.sdListQueued || g_marlin.sdListRefreshing) {
                ok = true;
            } else if (g_marlin.cmdCount < CMD_QUEUE_MAX) {
                size_t tail = (g_marlin.cmdHead + g_marlin.cmdCount) % CMD_QUEUE_MAX;
                QueuedCmd& q = g_marlin.cmdQueue[tail];
                q = QueuedCmd{};
                strncpy(q.text, "M20 L", sizeof(q.text) - 1);
                q.isSdList = true;
                q.customTimeoutMs = SD_LIST_TIMEOUT_MS;
                g_marlin.cmdCount++;
                g_marlin.sdListQueued = true;
                ok = true;
            }
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return ok;
}

size_t MarlinBridge::copySdFiles(SdFileEntry* outEntries, size_t maxEntries, SdFileListSnapshot& outMeta) const {
    outMeta = SdFileListSnapshot{};
    if (g_marlin.mutex == nullptr) {
        return 0;
    }
    size_t copied = 0;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        outMeta.valid = g_marlin.sdListValid;
        outMeta.refreshing = g_marlin.sdListRefreshing || g_marlin.sdListQueued;
        outMeta.mediaPresent = g_marlin.sdMediaPresent;
        outMeta.truncated = g_marlin.sdListTruncated;
        outMeta.seq = g_marlin.sdListSeq;
        outMeta.updatedMs = g_marlin.sdListUpdatedMs;
        strncpy(outMeta.error, g_marlin.sdListError, sizeof(outMeta.error) - 1);
        outMeta.error[sizeof(outMeta.error) - 1] = '\0';
        outMeta.count = g_marlin.sdFilesCount;

        if (outEntries != nullptr && g_marlin.sdFiles != nullptr && maxEntries > 0) {
            size_t n = (g_marlin.sdFilesCount < maxEntries) ? g_marlin.sdFilesCount : maxEntries;
            if (n > 0) {
                memcpy(outEntries, g_marlin.sdFiles, n * sizeof(SdFileEntry));
            }
            copied = n;
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return copied;
}

ExecEnqueueStatus MarlinBridge::enqueueSdPrint(const String& path,
                                               uint32_t& outId,
                                               char* outShortPath,
                                               size_t shortMax,
                                               char* outLongPath,
                                               size_t longMax) {
    return enqueueSdFileAction("M23", ExecPostAction::SD_PRINT_M23_M24, path,
                             outId, outShortPath, shortMax, outLongPath, longMax);
}

ExecEnqueueStatus MarlinBridge::enqueueSdCancel(uint32_t& outId) {
    outId = 0;
    if (g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
        return ExecEnqueueStatus::BUSY_SD_TRANSFER;
    }
    if (!isPrinterConnected()) {
        return ExecEnqueueStatus::PRINTER_OFFLINE;
    }

    ExecEnqueueStatus status = ExecEnqueueStatus::QUEUE_FULL;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (g_marlin.uploadState.load() != BridgeUploadState::IDLE) {
            status = ExecEnqueueStatus::BUSY_SD_TRANSFER;
        } else if (g_marlin.cmdCount < CMD_QUEUE_MAX) {
            ExecSlot* slot = allocateExecSlotLocked();
            if (slot != nullptr && slot->buf != nullptr) {
                uint32_t newId = g_marlin.nextExecId++;
                if (newId == 0) {
                    newId = g_marlin.nextExecId++;
                }
                slot->id = newId;
                slot->state = BridgeExecState::QUEUED;
                strncpy(slot->command, "M524", sizeof(slot->command) - 1);
                slot->command[sizeof(slot->command) - 1] = '\0';
                slot->error[0] = '\0';
                slot->createdMs = millis();
                slot->startedMs = 0;
                slot->finishedMs = 0;
                slot->truncated = false;
                slot->len = 0;
                slot->buf[0] = '\0';

                // Wstaw na poczatek kolejki FIFO jako komenda priorytetowa
                g_marlin.cmdHead = (g_marlin.cmdHead + CMD_QUEUE_MAX - 1) % CMD_QUEUE_MAX;
                QueuedCmd& q = g_marlin.cmdQueue[g_marlin.cmdHead];
                q = QueuedCmd{};
                strncpy(q.text, "M524", sizeof(q.text) - 1);
                q.execId = newId;
                q.postAction = ExecPostAction::SD_CANCEL_M524;
                q.customTimeoutMs = 30000;
                g_marlin.cmdCount++;
                g_marlin.sdCancelPreemptTemp.store(true);

                outId = newId;
                status = ExecEnqueueStatus::OK;
            }
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    return status;
}

ExecEnqueueStatus MarlinBridge::enqueueSdDelete(const String& path,
                                                uint32_t& outId,
                                                char* outShortPath,
                                                size_t shortMax,
                                                char* outLongPath,
                                                size_t longMax) {
    return enqueueSdFileAction("M30", ExecPostAction::SD_DELETE_M30, path,
                             outId, outShortPath, shortMax, outLongPath, longMax);
}

UploadInitStatus MarlinBridge::beginHttpUpload(const String& filename, size_t expectedSize, bool startPrintAfter) {
    bool acquired = false;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        if (g_marlin.uploadState.load() == BridgeUploadState::IDLE) {
            g_marlin.uploadState.store(BridgeUploadState::RECEIVING_HTTP);
            acquired = true;
        }
        xSemaphoreGive(g_marlin.mutex);
    }
    if (!acquired) {
        g_marlin.lastError = "Trwa inny transfer SD";
        return UploadInitStatus::BUSY;
    }

    cleanupSpoolStorage();
    g_marlin.littleFsMaxAllowed = computeLittleFsMaxBytes();
    g_marlin.targetFilename = sanitizeSdFilename(filename);
    g_marlin.startPrintAfter = startPrintAfter;
    g_marlin.uploadLen = 0;
    g_marlin.streamProgressBytes.store(0, std::memory_order_relaxed);
    g_marlin.lastError = "";
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
    g_marlin.sdReplayFromLine = 0;

    if (expectedSize > MAX_PSRAM_GCODE_BYTES || g_marlin.psramBuf == nullptr) {
        if (!g_marlin.littleFsReady || g_marlin.littleFsMaxAllowed == 0) {
            g_marlin.lastError = "Plik przekracza 6 MB PSRAM, a LittleFS jest niedostepny";
            g_marlin.uploadState.store(BridgeUploadState::IDLE);
            return UploadInitStatus::STORAGE_ERROR;
        }
        if (expectedSize > g_marlin.littleFsMaxAllowed) {
            g_marlin.lastError = "Plik jest za duzy dla bufora LittleFS";
            g_marlin.uploadState.store(BridgeUploadState::IDLE);
            return UploadInitStatus::TOO_LARGE;
        }
        g_marlin.activeSpoolSource = BridgeSpoolSource::LITTLEFS;
        g_marlin.writeStageLen = 0;
        g_marlin.littleFsPrebufLen = 0;
        g_marlin.littleFsUploadStartMs = millis();
        if (g_marlin.psramBuf != nullptr) {
            g_marlin.littleFsDeferredOpen = true;
        } else {
            g_marlin.littleFsDeferredOpen = false;
            g_marlin.spoolWriteFile = LittleFS.open(BridgeConfig::LITTLEFS_SPOOL_PATH, FILE_WRITE);
            if (!g_marlin.spoolWriteFile) {
                g_marlin.lastError = "Blad otwarcia /spool.gcode w LittleFS";
                g_marlin.uploadState.store(BridgeUploadState::IDLE);
                return UploadInitStatus::STORAGE_ERROR;
            }
        }
        Serial.printf("[SD] Rozpoczeto odbior duzego pliku do LittleFS (%s, oczekiwane=%u B, limit=%u B, print=%d)\n",
                      g_marlin.targetFilename.c_str(),
                      static_cast<unsigned int>(expectedSize),
                      static_cast<unsigned int>(g_marlin.littleFsMaxAllowed),
                      startPrintAfter ? 1 : 0);
    } else {
        g_marlin.activeSpoolSource = BridgeSpoolSource::PSRAM;
        Serial.printf("[SD] Rozpoczeto odbior pliku do PSRAM (%s, oczekiwane=%u B, print=%d)\n",
                      g_marlin.targetFilename.c_str(),
                      static_cast<unsigned int>(expectedSize),
                      startPrintAfter ? 1 : 0);
    }
    return UploadInitStatus::OK;
}

bool MarlinBridge::writeHttpUploadChunk(const uint8_t* data, size_t len) {
    if (g_marlin.uploadState.load() != BridgeUploadState::RECEIVING_HTTP) {
        return false;
    }
    if (data == nullptr || len == 0) {
        return true;
    }

    if (g_marlin.activeSpoolSource == BridgeSpoolSource::PSRAM) {
        if (g_marlin.psramBuf != nullptr && g_marlin.uploadLen + len <= g_marlin.psramCapacity) {
            memcpy(g_marlin.psramBuf + g_marlin.uploadLen, data, len);
            g_marlin.uploadLen += len;
            return true;
        }
        if (g_marlin.uploadLen + len > g_marlin.littleFsMaxAllowed) {
            g_marlin.lastError = "Plik przekracza limit bufora LittleFS";
            abortHttpUpload();
            return false;
        }
        if (!promotePsramUploadToLittleFs()) {
            abortHttpUpload();
            return false;
        }
    }

    if (g_marlin.activeSpoolSource == BridgeSpoolSource::LITTLEFS) {
        if (g_marlin.uploadLen + len > g_marlin.littleFsMaxAllowed) {
            g_marlin.lastError = "Plik przekracza dostepne miejsce w LittleFS";
            abortHttpUpload();
            return false;
        }

        if (g_marlin.littleFsDeferredOpen) {
            const size_t deferredCap = (g_marlin.psramCapacity < 1048576U) ? g_marlin.psramCapacity : 1048576U;
            bool usbBusy = g_marlin.usbCmdInFlight.load(std::memory_order_acquire);
            bool withinQuietWindow = usbBusy ||
                                     (static_cast<int32_t>(millis() - g_marlin.littleFsUploadStartMs) < 250);
            if (g_marlin.psramBuf != nullptr && withinQuietWindow &&
                (g_marlin.littleFsPrebufLen + len <= deferredCap)) {
                memcpy(g_marlin.psramBuf + g_marlin.littleFsPrebufLen, data, len);
                g_marlin.littleFsPrebufLen += len;
                g_marlin.uploadLen += len;
                return true;
            }
            if (!openAndFlushDeferredLittleFs()) {
                abortHttpUpload();
                return false;
            }
        }

        if (!g_marlin.spoolWriteFile) {
            g_marlin.lastError = "Plik bufora LittleFS nie jest otwarty";
            abortHttpUpload();
            return false;
        }

        size_t pos = 0;
        while (pos < len) {
            size_t space = sizeof(g_marlin.fileIoBuf) - g_marlin.writeStageLen;
            size_t avail = len - pos;
            if (g_marlin.writeStageLen == 0 && avail >= sizeof(g_marlin.fileIoBuf)) {
                size_t written = g_marlin.spoolWriteFile.write(data + pos, sizeof(g_marlin.fileIoBuf));
                if (written != sizeof(g_marlin.fileIoBuf)) {
                    g_marlin.lastError = "Blad zapisu paczki do LittleFS";
                    abortHttpUpload();
                    return false;
                }
                pos += sizeof(g_marlin.fileIoBuf);
                g_marlin.uploadLen += sizeof(g_marlin.fileIoBuf);
            } else {
                size_t copyLen = (avail < space) ? avail : space;
                memcpy(g_marlin.fileIoBuf + g_marlin.writeStageLen, data + pos, copyLen);
                g_marlin.writeStageLen += copyLen;
                pos += copyLen;
                g_marlin.uploadLen += copyLen;
                if (g_marlin.writeStageLen == sizeof(g_marlin.fileIoBuf)) {
                    if (!flushLittleFsWriteStage()) {
                        g_marlin.lastError = "Blad zapisu bufora 4 KB do LittleFS";
                        abortHttpUpload();
                        return false;
                    }
                }
            }
        }
        return true;
    }

    return false;
}

bool MarlinBridge::finishHttpUpload() {
    if (g_marlin.uploadState.load() != BridgeUploadState::RECEIVING_HTTP) {
        return false;
    }

    BridgeSpoolSource usedSource = g_marlin.activeSpoolSource;
    if (usedSource == BridgeSpoolSource::LITTLEFS) {
        if (g_marlin.littleFsDeferredOpen && !openAndFlushDeferredLittleFs()) {
            abortHttpUpload();
            return false;
        }
        if (!flushLittleFsWriteStage()) {
            g_marlin.lastError = "Blad koncowego zapisu LittleFS";
            abortHttpUpload();
            return false;
        }
        if (g_marlin.spoolWriteFile) {
            g_marlin.spoolWriteFile.close();
        }
        if (!g_marlin.gcodeSource.openLittleFs(BridgeConfig::LITTLEFS_SPOOL_PATH, g_marlin.uploadLen)) {
            g_marlin.lastError = "Nie udalo sie otworzyc /spool.gcode do odczytu";
            abortHttpUpload();
            return false;
        }
        Serial.printf("[SD] Odebrano do LittleFS %u bajtow -> start zapisu na SD...\n",
                      static_cast<unsigned int>(g_marlin.uploadLen));
    } else if (usedSource == BridgeSpoolSource::PSRAM) {
        if (!g_marlin.gcodeSource.openPsram(g_marlin.psramBuf, g_marlin.uploadLen)) {
            g_marlin.lastError = "Blad inicjalizacji zrodla PSRAM";
            abortHttpUpload();
            return false;
        }
        Serial.printf("[SD] Odebrano do PSRAM %u bajtow -> start zapisu na SD...\n",
                      static_cast<unsigned int>(g_marlin.uploadLen));
    } else {
        abortHttpUpload();
        return false;
    }

    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        g_marlin.telemetry.lastSpoolSource = usedSource;
        xSemaphoreGive(g_marlin.mutex);
    }

    g_marlin.streamProgressBytes.store(0, std::memory_order_relaxed);
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
    g_marlin.sdReplayFromLine = 0;
    g_marlin.sdTransferResends = 0;
    g_marlin.sdTransferStartMs = millis();
    g_marlin.uploadState.store(BridgeUploadState::SD_OPENING);
    return true;
}

void MarlinBridge::abortHttpUpload(const char* reason) {
    size_t received = g_marlin.uploadLen;
    if (reason != nullptr && reason[0] != '\0') {
        g_marlin.lastError = reason;
        char infoBuf[BridgeConfig::CONSOLE_LINE_MAX];
        snprintf(infoBuf, sizeof(infoBuf), "[SD] %s (odebrano %u B)",
                 reason, static_cast<unsigned int>(received));
        pushConsole(ConsoleDir::INFO, infoBuf, millis());
    }
    cleanupSpoolStorage();
    g_marlin.uploadState.store(BridgeUploadState::IDLE);
    g_marlin.uploadLen = 0;
}

BridgeUploadState MarlinBridge::getUploadState() const {
    return g_marlin.uploadState.load();
}

BridgeSpoolSource MarlinBridge::getActiveSpoolSource() const {
    return g_marlin.activeSpoolSource;
}

String MarlinBridge::getLastError() const {
    return g_marlin.lastError;
}

size_t MarlinBridge::getUploadProgressBytes() const {
    return g_marlin.streamProgressBytes.load(std::memory_order_relaxed);
}

size_t MarlinBridge::getUploadTotalBytes() const {
    return g_marlin.uploadLen;
}

BridgeTransferMode MarlinBridge::getActiveTransferMode() const {
    return g_marlin.activeTransferMode.load(std::memory_order_relaxed);
}

bool MarlinBridge::setBftEnabled(bool enabled) {
    if (isBusyWithSdTransfer()) {
        return false;
    }
    if (g_marlin.mutex != nullptr && xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        g_marlin.telemetry.bftEnabled = enabled;
        xSemaphoreGive(g_marlin.mutex);
        Serial.printf("[SD] Tryb binarny BFT (M28 B1): %s\n", enabled ? "WLACZONY" : "WYLACZONY");
        return true;
    }
    g_marlin.telemetry.bftEnabled = enabled;
    return true;
}

bool MarlinBridge::isBftEnabled() const {
    return getTelemetry().bftEnabled;
}

bool MarlinBridge::isBftSupported() const {
    return getTelemetry().bftSupported;
}

bool MarlinBridge::isAmlSupported() const {
    return getTelemetry().amlSupported;
}
