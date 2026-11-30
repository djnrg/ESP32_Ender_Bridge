#include "marlin_bridge.h"
#include "config.h"

#include <atomic>
#include <cctype>
#include <cstring>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

namespace {

constexpr size_t MAX_PSRAM_GCODE_BYTES = 6 * 1024 * 1024; // 6 MB z 8 MB PSRAM
constexpr size_t CMD_QUEUE_MAX = 32;
constexpr size_t EXEC_SLOTS = 10;
constexpr size_t EXEC_BUF_BYTES = 65536;        // 64 KB na odpowiedz transakcji (10 * 64 KB = 640 KB w PSRAM)
constexpr uint8_t SD_MAX_IN_FLIGHT_LINES = 3;   // Maks. liczba linii w oknie
constexpr uint16_t SD_MAX_IN_FLIGHT_BYTES = 56; // Bezpieczny limit nawet dla 64B/128B bufora RX Marlina podczas zapisu SD
constexpr size_t SD_TX_BATCH_MAX = 240;         // Maks. rozmiar paczki USB sendRaw()
constexpr size_t SD_HISTORY_SLOTS = 16;

enum class ActiveCmdKind : uint8_t {
    NONE = 0,
    SYNC_RESET = 1,
    TEMP_POLL = 2,
    MANUAL_CMD = 3,
    EXEC_CMD = 4
};

struct QueuedCmd {
    char text[128] = {0};
    uint32_t execId = 0; // 0 = komenda bez transakcji (/api/printer/command)
    uint32_t customTimeoutMs = 0;
};

struct ExecSlot {
    uint32_t id = 0;
    BridgeExecState state = BridgeExecState::QUEUED;
    char command[128] = {0};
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

struct MarlinState {
    UsbPrinterHost* usb = nullptr;
    SemaphoreHandle_t mutex = nullptr;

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

    // Bufor PSRAM dla odbieranego G-code
    uint8_t* psramBuf = nullptr;
    size_t psramCapacity = 0;
    size_t uploadLen = 0;
    size_t streamOffset = 0;
    String targetFilename;
    bool startPrintAfter = false;
    std::atomic<BridgeUploadState> uploadState{BridgeUploadState::IDLE};

    // Stan pipeliningu SD (zero alokacji String na linii)
    uint8_t sdInFlight = 0;
    uint16_t sdInFlightBytes = 0;
    uint32_t sdAckedLine = 0;
    uint32_t sdLastActivityMs = 0;
    uint32_t sdLineNumber = 0;
    bool sdOpenedFile = false;
    uint8_t sdResendCount = 0;
    SentSdLine sdHistory[SD_HISTORY_SLOTS];
    uint32_t sdReplayFromLine = 0; // != 0 oznacza koniecznosc doslania z historii po Resend
    uint32_t sdResendWaitUntilMs = 0; // Chwila na oproznienie bufora RX Marlina po Resend
    uint32_t sdTransferStartMs = 0;
    uint32_t sdTransferResends = 0;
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

    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        g_marlin.telemetry.lastTransferBytes = static_cast<uint32_t>(g_marlin.uploadLen);
        g_marlin.telemetry.lastTransferMs = elapsedMs;
        g_marlin.telemetry.lastTransferKbps = kbps;
        g_marlin.telemetry.lastResendCount = g_marlin.sdTransferResends;
        xSemaphoreGive(g_marlin.mutex);
    }

    Serial.printf("[SD] Zapis zakonczony: %u B w %lu ms (%.2f KB/s, Resend=%lu)\n",
                  static_cast<unsigned int>(g_marlin.uploadLen),
                  static_cast<unsigned long>(elapsedMs),
                  kbps,
                  static_cast<unsigned long>(g_marlin.sdTransferResends));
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

// Wyciaga kolejna niepusta linie G-code (bez komentarzy) do stalego bufora char[] bez alokacji sterty
bool extractNextGcodeLineBuf(char* outBuf, size_t maxLen, size_t& outLen) {
    while (g_marlin.streamOffset < g_marlin.uploadLen) {
        size_t start = g_marlin.streamOffset;
        size_t end = start;
        while (end < g_marlin.uploadLen && g_marlin.psramBuf[end] != '\n') {
            end++;
        }
        g_marlin.streamOffset = (end < g_marlin.uploadLen) ? (end + 1) : end;

        size_t len = 0;
        bool leading = true;
        for (size_t i = start; i < end; ++i) {
            char c = static_cast<char>(g_marlin.psramBuf[i]);
            if (c == '\r') continue;
            if (c == ';') break;
            if (leading && (c == ' ' || c == '\t')) continue;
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

void abortSdTransferCleanly() {
    if (g_marlin.sdOpenedFile && g_marlin.usb != nullptr && g_marlin.usb->isConnected()) {
        char buf[48];
        size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber++, "M29", buf, sizeof(buf));
        if (len > 0) {
            g_marlin.usb->sendRaw(buf, len);
            Serial.printf("[SD] Awaryjne zamkniecie: %.*s", static_cast<int>(len), buf);
        }
    }
    g_marlin.sdOpenedFile = false;
    g_marlin.uploadState = BridgeUploadState::IDLE;
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
}

void processSdTransfer(uint16_t okCount, bool gotOpenFailed, bool gotDoneSaving, uint32_t resendLineNum) {
    if (g_marlin.usb == nullptr || !g_marlin.usb->isConnected()) {
        g_marlin.lastError = "Utracono polaczenie USB podczas zapisu na SD";
        g_marlin.uploadState = BridgeUploadState::IDLE;
        g_marlin.sdInFlight = 0;
        g_marlin.sdInFlightBytes = 0;
        return;
    }

    if (gotOpenFailed) {
        g_marlin.lastError = "Blad otwarcia pliku na karcie SD (brak karty SD?)";
        Serial.printf("[SD] %s\n", g_marlin.lastError.c_str());
        g_marlin.sdOpenedFile = false;
        g_marlin.uploadState = BridgeUploadState::IDLE;
        g_marlin.sdInFlight = 0;
        g_marlin.sdInFlightBytes = 0;
        return;
    }

    uint32_t now = millis();

    if (resendLineNum > 0) {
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
        g_marlin.sdInFlight = 0;
        g_marlin.sdInFlightBytes = 0;
        g_marlin.sdAckedLine = resendLineNum;
        g_marlin.sdReplayFromLine = resendLineNum;
        g_marlin.sdResendWaitUntilMs = now + 20;
        g_marlin.sdLastActivityMs = now;
        return;
    }

    if (okCount > 0) {
        while (okCount > 0 && g_marlin.sdInFlight > 0) {
            const SentSdLine* acked = findSdHistory(g_marlin.sdAckedLine);
            if (acked != nullptr && g_marlin.sdInFlightBytes >= acked->len) {
                g_marlin.sdInFlightBytes -= acked->len;
            } else if (g_marlin.sdInFlight == 1) {
                g_marlin.sdInFlightBytes = 0;
            }
            g_marlin.sdAckedLine++;
            g_marlin.sdInFlight--;
            okCount--;
        }
        g_marlin.sdLastActivityMs = now;
        if (g_marlin.sdReplayFromLine == 0) {
            g_marlin.sdResendCount = 0;
        }
    } else if ((g_marlin.uploadState == BridgeUploadState::STARTING_PRINT ||
                g_marlin.uploadState == BridgeUploadState::SD_REFRESHING) &&
               gotDoneSaving) {
        g_marlin.sdInFlight = 0;
        g_marlin.sdInFlightBytes = 0;
        g_marlin.sdLastActivityMs = now;
    }

    if (g_marlin.sdInFlight > 0 && (now - g_marlin.sdLastActivityMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS)) {
        g_marlin.lastError = "Timeout odpowiedzi ok z Marlina podczas zapisu SD";
        Serial.printf("[MARLIN] %s (stan=%d, inFlight=%u, offset=%u/%u)\n",
                      g_marlin.lastError.c_str(),
                      static_cast<int>(g_marlin.uploadState.load()),
                      g_marlin.sdInFlight,
                      static_cast<unsigned int>(g_marlin.streamOffset),
                      static_cast<unsigned int>(g_marlin.uploadLen));
        abortSdTransferCleanly();
        return;
    }

    switch (g_marlin.uploadState.load()) {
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
                g_marlin.sdLineNumber = 1;
                g_marlin.sdAckedLine = 0;
                g_marlin.sdOpenedFile = false;
                g_marlin.sdResendCount = 0;
                g_marlin.sdReplayFromLine = 0;
                g_marlin.sdInFlight = 1;
                g_marlin.sdInFlightBytes = static_cast<uint16_t>(len);
                g_marlin.sdOpenedFile = false;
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
                }
                break;
            }

            // Najpierw ewentualny replay linii po Resend (pojedynczo po odczekaniu na oproznienie RX Marlina)
            if (g_marlin.sdReplayFromLine > 0) {
                if (now < g_marlin.sdResendWaitUntilMs || g_marlin.sdInFlight > 0) {
                    return;
                }
                if (g_marlin.sdReplayFromLine >= g_marlin.sdLineNumber) {
                    g_marlin.sdReplayFromLine = 0;
                } else {
                    const SentSdLine* hist = findSdHistory(g_marlin.sdReplayFromLine);
                    if (hist == nullptr) {
                        g_marlin.lastError = "Brak linii w historii do Resend";
                        abortSdTransferCleanly();
                        return;
                    }
                    if (g_marlin.usb->sendRaw(hist->formatted, hist->len)) {
                        g_marlin.sdInFlight = 1;
                        g_marlin.sdInFlightBytes = hist->len;
                        g_marlin.sdReplayFromLine++;
                        g_marlin.sdLastActivityMs = now;
                        if (g_marlin.sdReplayFromLine >= g_marlin.sdLineNumber) {
                            g_marlin.sdReplayFromLine = 0;
                        }
                    }
                    return;
                }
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
                    size_t prevOffset = g_marlin.streamOffset;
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

                    if (batchLines > 0 &&
                        (batchLen + fmtLen > SD_TX_BATCH_MAX ||
                         g_marlin.sdInFlightBytes + batchLen + fmtLen > SD_MAX_IN_FLIGHT_BYTES)) {
                        // Cofnij offset i wyslij zebrana paczke natychmiast
                        g_marlin.streamOffset = prevOffset;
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
            break;
        }

        case BridgeUploadState::SD_CLOSING: {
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
            char buf[48];
            size_t len = formatMarlinLineBuf(g_marlin.sdLineNumber, "M21", buf, sizeof(buf));
            if (len > 0 && g_marlin.usb->sendRaw(buf, len)) {
                Serial.printf("[SD] Odswiezanie listy LCD: %.*s", static_cast<int>(len), buf);
                pushConsole(ConsoleDir::TX, "M21", now);
                g_marlin.sdLineNumber++;
                startWaitingCmd(ActiveCmdKind::MANUAL_CMD, false, 0, now);
                g_marlin.uploadState.store(BridgeUploadState::IDLE);
            }
            break;
        }

        case BridgeUploadState::STARTING_PRINT: {
            if (g_marlin.sdInFlight > 0) {
                return; // Poczekaj na ok / Done saving file po M29
            }
            recordCompletedSdTransfer(now);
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

        g_marlin.consoleRing = static_cast<ConsoleEntry*>(
            ps_malloc(sizeof(ConsoleEntry) * BridgeConfig::CONSOLE_RING_CAPACITY));
        g_marlin.execPoolMem = static_cast<uint8_t*>(ps_malloc(EXEC_SLOTS * EXEC_BUF_BYTES));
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

    if (g_marlin.psramBuf == nullptr) {
        Serial.println("[MARLIN] OSTRZEZENIE: brak bufora PSRAM dla plikow G-code!");
    }
    return true;
}

void MarlinBridge::update() {
    if (g_marlin.usb == nullptr) {
        return;
    }

    static String rxLine;
    uint32_t now = millis();
    BridgeUploadState curUploadState = g_marlin.uploadState.load();
    bool isSdTransferActive = (curUploadState != BridgeUploadState::IDLE &&
                               curUploadState != BridgeUploadState::RECEIVING_HTTP);

    uint16_t okCount = 0;
    bool gotOpenFailed = false;
    bool gotDoneSaving = false;
    uint32_t resendLineNum = 0;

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
            if (isOk) {
                okCount++;
            }
            if (strstr(line, "open failed") != nullptr) {
                gotOpenFailed = true;
            }
            if (strstr(line, "Done saving file") != nullptr) {
                gotDoneSaving = true;
            }
            if (!isOk || isErr || resendLineNum > 0 ||
                strstr(line, "Writing") != nullptr ||
                strstr(line, "Done") != nullptr ||
                gotOpenFailed) {
                Serial.printf("[ENDER -> ESP] %s\n", line);
                if (isErr || gotOpenFailed) {
                    pushConsole(ConsoleDir::RX, line, now);
                }
            }
            continue;
        }

        // Tryb komend interaktywnych / IDLE
        bool suppressConsole = g_marlin.consoleFilterTemp.load() &&
                               (isPureTempOk ||
                                (g_marlin.activeCmdKind == ActiveCmdKind::TEMP_POLL &&
                                 strncmp(line, "T:", 2) == 0));
        if (!suppressConsole) {
            pushConsole(ConsoleDir::RX, line, now);
        }

        // Nie blokuj Core 1 na 115200 UART przy duzych zrzutach (np. M503 po USB 250000)
        if (Serial.availableForWrite() > 80) {
            Serial.printf("[ENDER -> ESP] %s\n", line);
        }

        if (g_marlin.waitingForCmdOk) {
            uint32_t eventNow = millis();
            bool hasProgressData = (g_marlin.activeCmdIsLong && !isOk && !isErr);
            if (isBusy || hasProgressData) {
                g_marlin.cmdLastActivityMs = eventNow;
            }

            if (g_marlin.activeCmdKind == ActiveCmdKind::EXEC_CMD) {
                if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
                    ExecSlot* slot = findExecSlotLocked(g_marlin.activeExecId);
                    if (slot != nullptr) {
                        appendExecLineLocked(*slot, line);
                        if (isOk) {
                            slot->state = BridgeExecState::DONE;
                            slot->finishedMs = eventNow;
                        } else if (isErr) {
                            slot->state = BridgeExecState::ERROR;
                            strncpy(slot->error, line, sizeof(slot->error) - 1);
                            slot->error[sizeof(slot->error) - 1] = '\0';
                            slot->finishedMs = eventNow;
                        }
                    }
                    xSemaphoreGive(g_marlin.mutex);
                }
                if (isOk || isErr) {
                    g_marlin.waitingForCmdOk = false;
                    g_marlin.activeCmdKind = ActiveCmdKind::NONE;
                    g_marlin.activeExecId = 0;
                }
            } else {
                if (isOk || isErr) {
                    g_marlin.waitingForCmdOk = false;
                    g_marlin.activeCmdKind = ActiveCmdKind::NONE;
                }
            }
        }
    }

    if (!g_marlin.usb->isConnected()) {
        g_marlin.wasConnected = false;
        if (curUploadState != BridgeUploadState::IDLE &&
            curUploadState != BridgeUploadState::RECEIVING_HTTP) {
            g_marlin.uploadState.store(BridgeUploadState::IDLE);
            g_marlin.sdInFlight = 0;
            g_marlin.sdInFlightBytes = 0;
        }
        if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
            failAllPendingExecLocked("Brak polaczenia USB z drukarka", now);
            xSemaphoreGive(g_marlin.mutex);
        }
        g_marlin.waitingForCmdOk = false;
        g_marlin.activeCmdKind = ActiveCmdKind::NONE;
        g_marlin.activeExecId = 0;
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
        if (okCount > 0) {
            g_marlin.waitingForCmdOk = false;
        }
        processSdTransfer(okCount, gotOpenFailed, gotDoneSaving, resendLineNum);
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

            if (g_marlin.activeCmdKind == ActiveCmdKind::EXEC_CMD && g_marlin.activeExecId > 0) {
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
        } else {
            return;
        }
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
        char txBuf[132];
        int txLen = snprintf(txBuf, sizeof(txBuf), "%s\n", nextCmd.text);
        if (txLen > 0 && static_cast<size_t>(txLen) < sizeof(txBuf) &&
            g_marlin.usb->sendRaw(txBuf, static_cast<size_t>(txLen))) {
            Serial.printf("[ESP -> ENDER] %s%s\n", nextCmd.text, isLong ? " [LONG]" : "");
            pushConsole(ConsoleDir::TX, nextCmd.text, now);
            if (nextCmd.execId > 0) {
                g_marlin.activeExecId = nextCmd.execId;
                startWaitingCmd(ActiveCmdKind::EXEC_CMD, isLong, nextCmd.customTimeoutMs, now);
            } else {
                g_marlin.activeExecId = 0;
                startWaitingCmd(ActiveCmdKind::MANUAL_CMD, isLong, nextCmd.customTimeoutMs, now);
            }
        } else {
            if (nextCmd.execId > 0 && xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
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
            strncpy(q.text, cleanCmd, sizeof(q.text) - 1);
            q.text[sizeof(q.text) - 1] = '\0';
            q.execId = 0;
            q.customTimeoutMs = 0;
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

bool MarlinBridge::beginHttpUpload(const String& filename, size_t expectedSize, bool startPrintAfter) {
    if (g_marlin.psramBuf == nullptr) {
        g_marlin.lastError = "Bufor PSRAM niedostepny";
        return false;
    }
    if (expectedSize > g_marlin.psramCapacity) {
        g_marlin.lastError = "Plik przekracza limit 6 MB bufora PSRAM";
        return false;
    }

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
        return false;
    }

    g_marlin.targetFilename = sanitizeSdFilename(filename);
    g_marlin.startPrintAfter = startPrintAfter;
    g_marlin.uploadLen = 0;
    g_marlin.streamOffset = 0;
    g_marlin.lastError = "";
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
    g_marlin.sdReplayFromLine = 0;
    Serial.printf("[SD] Rozpoczeto odbior pliku: %s (print=%d)\n",
                  g_marlin.targetFilename.c_str(), startPrintAfter ? 1 : 0);
    return true;
}

bool MarlinBridge::writeHttpUploadChunk(const uint8_t* data, size_t len) {
    if (g_marlin.uploadState.load() != BridgeUploadState::RECEIVING_HTTP || g_marlin.psramBuf == nullptr) {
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
    if (g_marlin.uploadState.load() != BridgeUploadState::RECEIVING_HTTP) {
        return false;
    }
    Serial.printf("[SD] Odebrano do PSRAM %u bajtow -> start zapisu na SD...\n",
                  static_cast<unsigned int>(g_marlin.uploadLen));
    g_marlin.streamOffset = 0;
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
    g_marlin.sdReplayFromLine = 0;
    g_marlin.sdTransferResends = 0;
    g_marlin.sdTransferStartMs = millis();
    g_marlin.uploadState.store(BridgeUploadState::SD_OPENING);
    return true;
}

void MarlinBridge::abortHttpUpload() {
    g_marlin.uploadState.store(BridgeUploadState::IDLE);
    g_marlin.uploadLen = 0;
    g_marlin.streamOffset = 0;
}

BridgeUploadState MarlinBridge::getUploadState() const {
    return g_marlin.uploadState.load();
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
