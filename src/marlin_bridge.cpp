#include "marlin_bridge.h"
#include "config.h"

#include <cstring>
#include <vector>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

namespace {

constexpr size_t MAX_PSRAM_GCODE_BYTES = 6 * 1024 * 1024; // 6 MB z 8 MB PSRAM
constexpr size_t CMD_QUEUE_MAX = 32;
constexpr uint8_t SD_MAX_IN_FLIGHT_LINES = 3;   // Maks. liczba linii w oknie
constexpr uint16_t SD_MAX_IN_FLIGHT_BYTES = 56; // Bezpieczny limit nawet dla 64B/128B bufora RX Marlina podczas zapisu SD
constexpr size_t SD_TX_BATCH_MAX = 240;         // Maks. rozmiar paczki USB sendRaw()
constexpr size_t SD_HISTORY_SLOTS = 16;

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
                      static_cast<int>(g_marlin.uploadState),
                      g_marlin.sdInFlight,
                      static_cast<unsigned int>(g_marlin.streamOffset),
                      static_cast<unsigned int>(g_marlin.uploadLen));
        abortSdTransferCleanly();
        return;
    }

    switch (g_marlin.uploadState) {
        case BridgeUploadState::SD_OPENING: {
            if (g_marlin.waitingForCmdOk) {
                if (now - g_marlin.cmdSentMs < 1500) {
                    return;
                }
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
                g_marlin.sdLineNumber++;
                g_marlin.waitingForCmdOk = true;
                g_marlin.cmdSentMs = now;
                g_marlin.uploadState = BridgeUploadState::IDLE;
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
                g_marlin.sdLineNumber++;
                delay(50);
                len = formatMarlinLineBuf(g_marlin.sdLineNumber, "M24", buf, sizeof(buf));
                if (len > 0) {
                    g_marlin.usb->sendRaw(buf, len);
                    Serial.printf("[SD] %.*s", static_cast<int>(len), buf);
                    g_marlin.sdLineNumber++;
                }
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
    uint16_t okCount = 0;
    bool gotOpenFailed = false;
    bool gotDoneSaving = false;
    uint32_t resendLineNum = 0;
    while (g_marlin.usb->readLine(rxLine)) {
        if (rxLine.indexOf("T:") >= 0) {
            parseTemperatureLine(rxLine);
        }
        if (rxLine.startsWith("ok") || rxLine.indexOf(" ok") >= 0) {
            okCount++;
        }
        if (rxLine.indexOf("open failed") >= 0) {
            gotOpenFailed = true;
        }
        if (rxLine.indexOf("Done saving file") >= 0) {
            gotDoneSaving = true;
        }
        if (rxLine.startsWith("Resend:")) {
            long n = rxLine.substring(7).toInt();
            resendLineNum = (n > 0) ? static_cast<uint32_t>(n) : 1;
            if (g_marlin.uploadState != BridgeUploadState::IDLE) {
                g_marlin.sdTransferResends++;
            }
            if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
                g_marlin.telemetry.resendTotal++;
                xSemaphoreGive(g_marlin.mutex);
            }
        }
        if (g_marlin.uploadState == BridgeUploadState::IDLE ||
            !rxLine.startsWith("ok") ||
            rxLine.indexOf("Error") >= 0 ||
            rxLine.indexOf("Resend") >= 0 ||
            rxLine.indexOf("Writing") >= 0 ||
            rxLine.indexOf("Done") >= 0 ||
            rxLine.indexOf("open failed") >= 0) {
            Serial.printf("[ENDER -> ESP] %s\n", rxLine.c_str());
        }
    }

    if (!g_marlin.usb->isConnected()) {
        g_marlin.wasConnected = false;
        if (g_marlin.uploadState != BridgeUploadState::IDLE &&
            g_marlin.uploadState != BridgeUploadState::RECEIVING_HTTP) {
            g_marlin.uploadState = BridgeUploadState::IDLE;
            g_marlin.sdInFlight = 0;
            g_marlin.sdInFlightBytes = 0;
        }
        g_marlin.waitingForCmdOk = false;
        return;
    }

    uint32_t now = millis();

    // Przy nowym polaczeniu USB resetujemy licznik linii Marlina (M110 N0)
    if (!g_marlin.wasConnected) {
        g_marlin.wasConnected = true;
        g_marlin.lastSyncResetMs = now;
        String syncCmd = formatMarlinLine(0, "M110 N0");
        g_marlin.usb->sendLine(syncCmd);
        Serial.printf("[MARLIN] Sync przy polaczeniu: %s\n", syncCmd.c_str());
        g_marlin.waitingForCmdOk = true;
        g_marlin.cmdSentMs = now;
        return;
    }

    // Priorytet 1: Trwajacy transfer pliku G-code na karte SD drukarki
    if (g_marlin.uploadState != BridgeUploadState::IDLE &&
        g_marlin.uploadState != BridgeUploadState::RECEIVING_HTTP) {
        if (okCount > 0) {
            g_marlin.waitingForCmdOk = false;
        }
        processSdTransfer(okCount, gotOpenFailed, gotDoneSaving, resendLineNum);
        return;
    }

    // Jesli w trybie IDLE drukarka zglosi Resend/No Checksum, automatycznie resynchronizujemy M110 N0
    if (resendLineNum > 0 && (now - g_marlin.lastSyncResetMs >= 2000)) {
        g_marlin.lastSyncResetMs = now;
        String syncCmd = formatMarlinLine(0, "M110 N0");
        g_marlin.usb->sendLine(syncCmd);
        Serial.printf("[MARLIN] Auto-resync po Resend: %s\n", syncCmd.c_str());
        g_marlin.waitingForCmdOk = true;
        g_marlin.cmdSentMs = now;
        return;
    }

    if (g_marlin.waitingForCmdOk) {
        if (okCount > 0 || (now - g_marlin.cmdSentMs >= BridgeConfig::MARLIN_OK_TIMEOUT_MS)) {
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

BridgeTelemetry MarlinBridge::getTelemetry() const {
    BridgeTelemetry copy;
    if (xSemaphoreTake(g_marlin.mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        copy = g_marlin.telemetry;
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
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
    g_marlin.sdReplayFromLine = 0;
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
    g_marlin.sdInFlight = 0;
    g_marlin.sdInFlightBytes = 0;
    g_marlin.sdReplayFromLine = 0;
    g_marlin.sdTransferResends = 0;
    g_marlin.sdTransferStartMs = millis();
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
