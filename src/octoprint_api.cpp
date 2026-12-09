#include "octoprint_api.h"
#include "config.h"

#include <ArduinoJson.h>
#include <ESPAsyncWebServer.h>
#include <LittleFS.h>
#include <Update.h>
#include <WiFi.h>
#include <cmath>
#include <cstdlib>
#include <cstring>

namespace {

AsyncWebServer* g_server = nullptr;
MarlinBridge* g_bridge = nullptr;
bool g_littleFsReady = false;

String g_uploadFilename;
bool g_uploadStartPrint = false;
bool g_uploadOk = false;
int g_uploadHttpStatus = 500;
String g_uploadErrMsg;
AsyncWebServerRequest* g_uploadOwner = nullptr;
AsyncWebServerRequest* g_uploadCompletedReq = nullptr;

portMUX_TYPE g_otaMux = portMUX_INITIALIZER_UNLOCKED;
bool g_otaActive = false;
bool g_externalOtaActive = false;
bool g_otaRebootPending = false;
uint32_t g_otaRebootAtMs = 0;
AsyncWebServerRequest* g_otaOwner = nullptr;
bool g_otaHadError = false;
char g_otaError[96] = {0};

bool checkOtaInProgress() {
    bool active = false;
    portENTER_CRITICAL(&g_otaMux);
    active = g_otaActive || g_externalOtaActive || g_otaRebootPending;
    portEXIT_CRITICAL(&g_otaMux);
    return active;
}

bool checkHttpOtaInProgress() {
    bool active = false;
    portENTER_CRITICAL(&g_otaMux);
    active = g_otaActive || g_otaRebootPending;
    portEXIT_CRITICAL(&g_otaMux);
    return active;
}

void setOtaError(const char* msg) {
    g_otaHadError = true;
    snprintf(g_otaError, sizeof(g_otaError), "%s", (msg != nullptr && msg[0] != '\0') ? msg : "Blad aktualizacji OTA");
}

void clearOtaOwnership(AsyncWebServerRequest* request, bool clearActiveFlag) {
    portENTER_CRITICAL(&g_otaMux);
    if (g_otaOwner == request) {
        g_otaOwner = nullptr;
        if (clearActiveFlag && !g_otaRebootPending) {
            g_otaActive = false;
        }
    }
    portEXIT_CRITICAL(&g_otaMux);
}

void handleOtaChunk(AsyncWebServerRequest* request, const uint8_t* data, size_t len, size_t index, bool final) {
    if (index == 0) {
        if (g_bridge->isBusyWithSdTransfer()) {
            return;
        }
        bool acquired = false;
        portENTER_CRITICAL(&g_otaMux);
        if (!g_otaActive && !g_externalOtaActive && !g_otaRebootPending) {
            g_otaActive = true;
            g_otaOwner = request;
            g_otaHadError = false;
            g_otaError[0] = '\0';
            acquired = true;
        }
        portEXIT_CRITICAL(&g_otaMux);

        if (!acquired) {
            return;
        }

        if (request->client() != nullptr) {
            request->client()->setRxTimeout(BridgeConfig::HTTP_UPLOAD_RX_TIMEOUT_S);
        }

        request->onDisconnect([request]() {
            bool abortNeeded = false;
            portENTER_CRITICAL(&g_otaMux);
            if (g_otaOwner == request) {
                g_otaOwner = nullptr;
                if (!g_otaRebootPending) {
                    g_otaActive = false;
                    abortNeeded = true;
                }
            }
            portEXIT_CRITICAL(&g_otaMux);
            if (abortNeeded) {
                Update.abort();
                Serial.println("[OTA] Przerwano HTTP OTA po rozlaczeniu klienta");
            }
        });

        Serial.println("[OTA] Start aktualizacji HTTP OTA...");
        if (!Update.begin(UPDATE_SIZE_UNKNOWN, U_FLASH)) {
            setOtaError(Update.errorString());
            Serial.printf("[OTA] Blad Update.begin: %s\n", g_otaError);
        }
    }

    if (g_otaOwner != request) {
        return;
    }

    if (!g_otaHadError && len > 0) {
        if (Update.write(const_cast<uint8_t*>(data), len) != len) {
            setOtaError(Update.errorString());
            Serial.printf("[OTA] Blad Update.write: %s\n", g_otaError);
            Update.abort();
        }
    }

    if (final) {
        if (!g_otaHadError) {
            if (Update.end(true)) {
                Serial.println("[OTA] HTTP OTA zakonczone pomyslnie, restart za 500 ms");
                portENTER_CRITICAL(&g_otaMux);
                g_otaRebootPending = true;
                g_otaRebootAtMs = millis() + 500;
                portEXIT_CRITICAL(&g_otaMux);
            } else {
                setOtaError(Update.errorString());
                Serial.printf("[OTA] Blad Update.end: %s\n", g_otaError);
                Update.abort();
            }
        } else {
            Update.abort();
        }
    }
}

const char* execStateName(BridgeExecState state) {
    switch (state) {
        case BridgeExecState::QUEUED:  return "queued";
        case BridgeExecState::RUNNING: return "running";
        case BridgeExecState::DONE:    return "done";
        case BridgeExecState::ERROR:   return "error";
        case BridgeExecState::TIMEOUT: return "timeout";
        default:                       return "unknown";
    }
}

const char* consoleDirName(ConsoleDir dir) {
    switch (dir) {
        case ConsoleDir::TX:   return "tx";
        case ConsoleDir::RX:   return "rx";
        case ConsoleDir::INFO: return "info";
        default:               return "rx";
    }
}

constexpr size_t MAX_JSON_BODY_BYTES = 2048;

void accumulateJsonBody(AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
    if (total == 0 || total > MAX_JSON_BODY_BYTES) {
        return;
    }
    if (index == 0 && request->_tempObject == nullptr) {
        request->_tempObject = calloc(total + 1, 1);
    }
    if (request->_tempObject != nullptr && index + len <= total) {
        memcpy(static_cast<uint8_t*>(request->_tempObject) + index, data, len);
    }
}

bool parseAccumulatedJsonBody(AsyncWebServerRequest* request, JsonDocument& doc) {
    if (request->contentLength() > MAX_JSON_BODY_BYTES) {
        request->send(413, "application/json", "{\"error\":\"Request body too large\"}");
        return false;
    }
    if (request->_tempObject == nullptr) {
        request->send(400, "application/json", "{\"error\":\"Empty JSON body\"}");
        return false;
    }
    DeserializationError err = deserializeJson(doc, static_cast<const char*>(request->_tempObject));
    free(request->_tempObject);
    request->_tempObject = nullptr;
    if (err) {
        request->send(400, "application/json", "{\"error\":\"Invalid JSON\"}");
        return false;
    }
    return true;
}

void writeJsonString(Print& out, const char* s, size_t len) {
    out.write('"');
    for (size_t i = 0; i < len; ++i) {
        uint8_t c = static_cast<uint8_t>(s[i]);
        switch (c) {
            case '"':  out.print("\\\""); break;
            case '\\': out.print("\\\\"); break;
            case '\b': out.print("\\b"); break;
            case '\f': out.print("\\f"); break;
            case '\n': out.print("\\n"); break;
            case '\r': out.print("\\r"); break;
            case '\t': out.print("\\t"); break;
            default:
                if (c < 0x20) {
                    char esc[7];
                    snprintf(esc, sizeof(esc), "\\u%04x", static_cast<unsigned int>(c));
                    out.print(esc);
                } else {
                    out.write(c);
                }
                break;
        }
    }
    out.write('"');
}

bool rejectIfBusyOrOffline(AsyncWebServerRequest* request) {
    if (checkOtaInProgress() || g_bridge->isBusyWithSdTransfer()) {
        request->send(409, "application/json", "{\"error\":\"Trwa transfer na karte SD lub aktualizacja OTA\"}");
        return true;
    }
    if (!g_bridge->isPrinterConnected()) {
        request->send(409, "application/json", "{\"error\":\"Printer not connected\"}");
        return true;
    }
    return false;
}

const char* spoolSourceName(BridgeSpoolSource src) {
    switch (src) {
        case BridgeSpoolSource::PSRAM:    return "psram";
        case BridgeSpoolSource::LITTLEFS: return "littlefs";
        default:                          return "none";
    }
}

const char* transferModeName(BridgeTransferMode mode) {
    switch (mode) {
        case BridgeTransferMode::BFT:   return "bft";
        case BridgeTransferMode::ASCII: return "ascii";
        default:                        return "none";
    }
}

void sendExecEnqueueError(AsyncWebServerRequest* request, ExecEnqueueStatus st) {
    switch (st) {
        case ExecEnqueueStatus::BUSY_SD_TRANSFER:
            request->send(409, "application/json", "{\"error\":\"Trwa transfer na karte SD\"}");
            break;
        case ExecEnqueueStatus::PRINTER_OFFLINE:
            request->send(409, "application/json", "{\"error\":\"Printer not connected\"}");
            break;
        case ExecEnqueueStatus::NOT_FOUND:
            request->send(404, "application/json", "{\"error\":\"Nie znaleziono pliku na karcie SD\"}");
            break;
        case ExecEnqueueStatus::INVALID_COMMAND:
            request->send(400, "application/json", "{\"error\":\"Nieprawidlowa lub zbyt dluga komenda/sciezka\"}");
            break;
        case ExecEnqueueStatus::QUEUE_FULL:
        default:
            request->send(503, "application/json", "{\"error\":\"Kolejka komend pelna\"}");
            break;
    }
}

void sendSdFilesJson(AsyncWebServerRequest* request) {
    bool forceRefresh = request->hasParam("refresh") && request->getParam("refresh")->value() == "1";
    SdFileListSnapshot meta;
    g_bridge->copySdFiles(nullptr, 0, meta);

    if (forceRefresh || (!meta.valid && !meta.refreshing &&
                         g_bridge->isPrinterConnected() &&
                         !g_bridge->isBusyWithSdTransfer() &&
                         !checkOtaInProgress())) {
        g_bridge->requestSdListRefresh();
        g_bridge->copySdFiles(nullptr, 0, meta);
    }

    SdFileEntry* entries = nullptr;
    size_t copied = 0;
    if (meta.count > 0) {
        size_t allocBytes = sizeof(SdFileEntry) * meta.count;
        entries = static_cast<SdFileEntry*>(psramFound() ? ps_malloc(allocBytes) : malloc(allocBytes));
        if (entries == nullptr) {
            entries = static_cast<SdFileEntry*>(malloc(allocBytes));
        }
        if (entries == nullptr) {
            request->send(500, "application/json", "{\"error\":\"Out of memory\"}");
            return;
        }
        copied = g_bridge->copySdFiles(entries, meta.count, meta);
    }

    size_t estSize = copied * 220 + 512;
    if (estSize < 1024) estSize = 1024;
    AsyncResponseStream* resp = request->beginResponseStream("application/json", estSize);
    if (resp == nullptr) {
        free(entries);
        request->send(500, "application/json", "{\"error\":\"Out of memory\"}");
        return;
    }

    resp->printf("{\"connected\":%s,\"sdBusy\":%s,\"refreshing\":%s,\"valid\":%s,\"mediaPresent\":%s,"
                 "\"truncated\":%s,\"seq\":%lu,\"updatedMs\":%lu,\"free\":0,\"total\":0,\"error\":",
                 g_bridge->isPrinterConnected() ? "true" : "false",
                 g_bridge->isBusyWithSdTransfer() ? "true" : "false",
                 meta.refreshing ? "true" : "false",
                 meta.valid ? "true" : "false",
                 meta.mediaPresent ? "true" : "false",
                 meta.truncated ? "true" : "false",
                 static_cast<unsigned long>(meta.seq),
                 static_cast<unsigned long>(meta.updatedMs));
    writeJsonString(*resp, meta.error, strlen(meta.error));
    resp->print(",\"files\":[");

    for (size_t i = 0; i < copied; ++i) {
        if (i > 0) {
            resp->write(',');
        }
        const SdFileEntry& e = entries[i];
        const char* lastSlash = strrchr(e.longPath, '/');
        const char* baseName = (lastSlash != nullptr) ? (lastSlash + 1) : e.longPath;
        size_t folderLen = (lastSlash != nullptr) ? static_cast<size_t>(lastSlash - e.longPath) : 0;

        resp->print("{\"name\":");
        writeJsonString(*resp, baseName, strlen(baseName));
        resp->print(",\"display\":");
        writeJsonString(*resp, e.longPath, strlen(e.longPath));
        resp->print(",\"path\":");
        writeJsonString(*resp, e.longPath, strlen(e.longPath));
        resp->print(",\"shortPath\":");
        writeJsonString(*resp, e.shortPath, strlen(e.shortPath));
        resp->print(",\"folder\":");
        writeJsonString(*resp, e.longPath, folderLen);
        resp->printf(",\"origin\":\"local\",\"type\":\"machinecode\",\"typePath\":[\"machinecode\",\"gcode\"],"
                     "\"size\":%llu,\"refs\":{\"resource\":",
                     static_cast<unsigned long long>(e.sizeBytes));
        String resPath = String("/api/files/local/") + e.shortPath;
        writeJsonString(*resp, resPath.c_str(), resPath.length());
        resp->print("}}");
    }

    resp->print("]}");
    free(entries);
    request->send(resp);
}

void handleSdDeleteRequest(AsyncWebServerRequest* request, const char* prefix) {
    if (rejectIfBusyOrOffline(request)) {
        return;
    }
    const String& url = request->url();
    size_t prefixLen = strlen(prefix);
    if (url.length() <= prefixLen) {
        request->send(400, "application/json", "{\"error\":\"Brak nazwy pliku\"}");
        return;
    }
    String relPath = url.substring(prefixLen);
    uint32_t execId = 0;
    char shortBuf[128] = {0};
    char longBuf[256] = {0};
    ExecEnqueueStatus st = g_bridge->enqueueSdDelete(
        relPath, execId, shortBuf, sizeof(shortBuf), longBuf, sizeof(longBuf));
    if (st != ExecEnqueueStatus::OK) {
        sendExecEnqueueError(request, st);
        return;
    }

    JsonDocument doc;
    doc["ok"] = true;
    doc["id"] = execId;
    doc["state"] = "queued";
    doc["command"] = String("M30 ") + shortBuf;
    doc["shortPath"] = shortBuf;
    doc["longPath"] = longBuf;
    String out;
    serializeJson(doc, out);
    request->send(202, "application/json", out);
}

const char DASHBOARD_HTML[] PROGMEM = R"rawliteral(
<!DOCTYPE html>
<html lang="pl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ESP32-S3 Ender 3 V2 Bridge</title>
<style>
  body{font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;background:#12151c;color:#e6edf3;margin:0;padding:20px;}
  .wrap{max-width:760px;margin:0 auto;display:grid;gap:16px;}
  .card{background:#1b202b;border:1px solid #2d3545;border-radius:10px;padding:16px;}
  h1{margin:0 0 8px;font-size:1.25rem;}
  .badge{display:inline-block;padding:4px 10px;border-radius:999px;font-size:.82rem;font-weight:600;}
  .ok{background:#193c29;color:#4ade80;}
  .off{background:#3f1d24;color:#f87171;}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;}
  .val{font-size:1.6rem;font-weight:700;margin-top:4px;}
  .sub{color:#8b949e;font-size:.85rem;}
  .row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;align-items:center;}
  button{background:#2563eb;color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer;font-weight:600;}
  button:hover{background:#1d4ed8;}
  button.sec{background:#30363d;}
  button.sec:hover{background:#3c444d;}
  button.danger{background:#b91c1c;}
  input{flex:1;min-width:180px;background:#0d1117;border:1px solid #30363d;color:#e6edf3;border-radius:6px;padding:8px 10px;}
  progress{width:100%;height:14px;margin-top:8px;}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>ESP32-S3 &harr; Ender 3 V2 Bridge</h1>
    <span id="usbBadge" class="badge off">Sprawdzanie...</span>
    <span id="sdText" class="sub" style="margin-left:10px;"></span>
    <div id="sysInfo" class="sub" style="margin-top:8px;"></div>
    <progress id="sdProg" value="0" max="100" style="display:none;"></progress>
  </div>
  <div class="grid">
    <div class="card">
      <div class="sub">Dysza (Hotend)</div>
      <div class="val" id="hotend">-- &deg;C</div>
      <div class="sub" id="hotendTgt">Cel: -- &deg;C</div>
    </div>
    <div class="card">
      <div class="sub">Stol (Bed)</div>
      <div class="val" id="bed">-- &deg;C</div>
      <div class="sub" id="bedTgt">Cel: -- &deg;C</div>
    </div>
  </div>
  <div class="card">
    <div class="sub">Szybkie sterowanie G-code</div>
    <div class="row">
      <button onclick="sendCmd('G28')">Home All (G28)</button>
      <button class="sec" onclick="sendCmd(['M104 S200','M140 S60'])">Grzej PLA (200/60)</button>
      <button class="danger" onclick="sendCmd(['M104 S0','M140 S0'])">Wylacz grzalki</button>
      <button class="sec" onclick="sendCmd('M84')">Wylacz silniki (M84)</button>
      <button class="sec" onclick="sendCmd(['G28','C35'])">Poziomuj rogi (C35)</button>
      <button class="sec" onclick="sendCmd('C108')">Potwierdz LCD (C108)</button>
      <button class="danger" onclick="cancelSdPrint()">Anuluj druk (M524)</button>
    </div>
    <div class="row">
      <input id="gcodeIn" placeholder="Wpisz komende G-code (np. G1 Z10 F600)" onkeydown="if(event.key==='Enter')sendCustom()">
      <button onclick="sendCustom()">Wyslij</button>
    </div>
  </div>
  <div class="card">
    <div class="sub">Aktualizacja Firmware Wi-Fi OTA (.bin)</div>
    <div class="row">
      <input id="otaFile" type="file" accept=".bin">
      <button class="sec" onclick="uploadOta()">Wgraj OTA</button>
    </div>
    <div id="otaStatus" class="sub" style="margin-top:8px;"></div>
  </div>
</div>
<script>
let cmdMsg='';
let cmdMsgUntil=0;
async function refresh(){
  try{
    const r=await fetch('/api/bridge/status');
    const d=await r.json();
    const b=document.getElementById('usbBadge');
    b.textContent=d.connected?'USB Polaczone':'Drukarka Offline';
    b.className='badge '+(d.connected?'ok':'off');
    document.getElementById('hotend').innerHTML=d.hotendActual.toFixed(1)+' &deg;C';
    document.getElementById('hotendTgt').innerHTML='Cel: '+d.hotendTarget.toFixed(0)+' &deg;C';
    document.getElementById('bed').innerHTML=d.bedActual.toFixed(1)+' &deg;C';
    document.getElementById('bedTgt').innerHTML='Cel: '+d.bedTarget.toFixed(0)+' &deg;C';
    const fsMb=(d.fsFree/1048576).toFixed(2)+'/'+(d.fsTotal/1048576).toFixed(2)+' MB';
    const rssi=(d.wifiRssi!==undefined && d.wifiRssi!==0)?(d.wifiRssi+' dBm'):'--';
    const srcTag=(d.lastSpoolSource&&d.lastSpoolSource!=='none')?(' ['+d.lastSpoolSource+((d.lastTransferMode&&d.lastTransferMode!=='none')?('/'+d.lastTransferMode.toUpperCase()):'')+']'):'';
    const bftState=d.bftDetected?(d.bftSupported?(d.bftEnabled?'BFT':'ASCII'):'brak BFT'):'?';
    const xfer=(d.lastTransferBytes>0)?(' | SD: '+(d.lastTransferKbps||0).toFixed(1)+' KB/s'+srcTag):'';
    document.getElementById('sysInfo').textContent='FW: '+(d.fwVersion||'-')+' | Wi-Fi: '+rssi+' | '+bftState+' | Resend: '+(d.resendTotal||0)+xfer+' | LittleFS: '+fsMb;
    const p=document.getElementById('sdProg');
    const st=document.getElementById('sdText');
    if(d.sdTotal>0 && d.sdBusy){
      p.style.display='block'; p.max=d.sdTotal; p.value=d.sdProgress;
      const src=(d.spoolSource&&d.spoolSource!=='none')?(' ['+d.spoolSource+']'):'';
      st.textContent='Zapis SD'+src+': '+Math.round(100*d.sdProgress/d.sdTotal)+'%';
    }else{
      p.style.display='none';
      if(cmdMsg && Date.now()<cmdMsgUntil){
        st.textContent=cmdMsg;
      }else{
        cmdMsg='';
        st.textContent=d.lastError?('Blad: '+d.lastError):'Gotowy';
      }
    }
  }catch(e){}
}
async function sendCmd(cmd){
  const body=Array.isArray(cmd)?{commands:cmd}:{command:cmd};
  await fetch('/api/printer/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
}
function sendCustom(){
  const el=document.getElementById('gcodeIn');
  if(el.value.trim()){sendCmd(el.value.trim());el.value='';}
}
async function cancelSdPrint(){
  if(!confirm('Anulowac aktywny wydruk z karty SD komenda M524?'))return;
  const st=document.getElementById('sdText');
  try{
    const r=await fetch('/api/bridge/sd/cancel',{method:'POST'});
    const j=await r.json().catch(()=>({}));
    cmdMsg=r.ok?'Wyslano anulowanie druku (M524)':('Blad M524: '+(j.error||r.status));
    cmdMsgUntil=Date.now()+6000;
    st.textContent=cmdMsg;
  }catch(e){
    cmdMsg='Blad polaczenia przy M524';
    cmdMsgUntil=Date.now()+6000;
    st.textContent=cmdMsg;
  }
}
async function uploadOta(){
  const fi=document.getElementById('otaFile');
  const st=document.getElementById('otaStatus');
  if(!fi.files||!fi.files.length){st.textContent='Wybierz plik firmware.bin';return;}
  st.textContent='Wysylanie firmware przez OTA...';
  const fd=new FormData();
  fd.append('file',fi.files[0]);
  try{
    const r=await fetch('/api/bridge/ota',{method:'POST',body:fd});
    const j=await r.json().catch(()=>({}));
    if(r.ok){st.textContent='OTA OK! Restart mostka...';setTimeout(refresh,4000);}
    else{st.textContent='Blad OTA ('+r.status+'): '+(j.error||'Niepowodzenie');}
  }catch(e){st.textContent='Blad polaczenia podczas OTA';}
}
refresh();
setInterval(refresh,2000);
</script>
</body>
</html>
)rawliteral";

} // namespace

bool OctoPrintApiServer::begin(MarlinBridge* bridge, uint16_t port, bool littleFsReady) {
    if (bridge == nullptr) {
        return false;
    }
    g_bridge = bridge;
    g_littleFsReady = littleFsReady;
    g_server = new AsyncWebServer(port);

    // 0. GET / - panel WWW dla zakladki Device w OrcaSlicer oraz przegladarki
    g_server->on("/", HTTP_GET, [](AsyncWebServerRequest* request) {
        request->send(200, "text/html", DASHBOARD_HTML);
    });

    // 0b. GET /api/bridge/status - szczegoly dla panelu WWW
    g_server->on("/api/bridge/status", HTTP_GET, [](AsyncWebServerRequest* request) {
        PrinterTemperatures t = g_bridge->getTemperatures();
        BridgeTelemetry tel = g_bridge->getTelemetry();
        SdFileListSnapshot sdMeta;
        g_bridge->copySdFiles(nullptr, 0, sdMeta);
        size_t fsTotal = g_littleFsReady ? LittleFS.totalBytes() : 0;
        size_t fsUsed = g_littleFsReady ? LittleFS.usedBytes() : 0;
        size_t fsFree = (fsTotal >= fsUsed) ? (fsTotal - fsUsed) : 0;

        JsonDocument doc;
        doc["connected"] = g_bridge->isPrinterConnected();
        doc["sdBusy"] = g_bridge->isBusyWithSdTransfer();
        doc["sdProgress"] = g_bridge->getUploadProgressBytes();
        doc["sdTotal"] = g_bridge->getUploadTotalBytes();
        doc["spoolSource"] = spoolSourceName(g_bridge->getActiveSpoolSource());
        doc["lastSpoolSource"] = spoolSourceName(tel.lastSpoolSource);
        doc["transferMode"] = transferModeName(g_bridge->getActiveTransferMode());
        doc["lastTransferMode"] = transferModeName(tel.lastTransferMode);
        doc["bftDetected"] = tel.bftDetected;
        doc["bftSupported"] = tel.bftSupported;
        doc["bftEnabled"] = tel.bftEnabled;
        doc["amlSupported"] = tel.amlSupported;
        doc["sdFilesCount"] = sdMeta.count;
        doc["sdListSeq"] = sdMeta.seq;
        doc["sdRefreshing"] = sdMeta.refreshing;
        doc["sdMediaPresent"] = sdMeta.mediaPresent;
        doc["lastError"] = g_bridge->getLastError();
        doc["hotendActual"] = t.hotendActual;
        doc["hotendTarget"] = t.hotendTarget;
        doc["bedActual"] = t.bedActual;
        doc["bedTarget"] = t.bedTarget;
        doc["freePsram"] = ESP.getFreePsram();
        doc["fsTotal"] = fsTotal;
        doc["fsFree"] = fsFree;
        doc["fwVersion"] = BridgeConfig::FW_VERSION;
        doc["wifiRssi"] = (WiFi.status() == WL_CONNECTED) ? WiFi.RSSI() : 0;
        doc["uptimeMs"] = millis();
        doc["resendTotal"] = tel.resendTotal;
        doc["lastResendCount"] = tel.lastResendCount;
        doc["lastTransferBytes"] = tel.lastTransferBytes;
        doc["lastTransferMs"] = tel.lastTransferMs;
        doc["lastTransferKbps"] = roundf(tel.lastTransferKbps * 100.0f) / 100.0f;
        doc["usbRxDrop"] = tel.usbRxDropped;
        doc["usbRxErr"] = tel.usbRxErrors;
        String out;
        serializeJson(doc, out);
        request->send(200, "application/json", out);
    });

    // 0c. POST /api/bridge/ota - aktualizacja firmware przez HTTP (multipart lub raw .bin)
    g_server->on(
        "/api/bridge/ota",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            if (g_otaOwner != request) {
                bool busy = checkOtaInProgress() || g_bridge->isBusyWithSdTransfer();
                if (!busy && request->contentLength() == 0) {
                    request->send(400, "application/json", "{\"error\":\"Brak pliku firmware\"}");
                } else {
                    request->send(409, "application/json", "{\"error\":\"Trwa transfer SD lub inna aktualizacja OTA\"}");
                }
                return;
            }

            if (g_otaHadError) {
                String err = g_otaError;
                clearOtaOwnership(request, true);
                JsonDocument doc;
                doc["error"] = err;
                String out;
                serializeJson(doc, out);
                request->send(500, "application/json", out);
                return;
            }

            if (g_otaRebootPending) {
                clearOtaOwnership(request, false);
                AsyncWebServerResponse* resp = request->beginResponse(
                    200, "application/json", "{\"ok\":true,\"message\":\"OTA zakonczone, restart za 500 ms\"}");
                resp->addHeader("Connection", "close");
                request->send(resp);
                return;
            }

            Update.abort();
            clearOtaOwnership(request, true);
            request->send(400, "application/json", "{\"error\":\"Niekompletny upload OTA\"}");
        },
        [](AsyncWebServerRequest* request, String filename, size_t index, uint8_t* data, size_t len, bool final) {
            (void)filename;
            handleOtaChunk(request, data, len, index, final);
        },
        [](AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
            bool final = (total > 0) && (index + len >= total);
            handleOtaChunk(request, data, len, index, final);
        });

    // 1. GET /api/version - test polaczenia w OrcaSlicer
    g_server->on("/api/version", HTTP_GET, [](AsyncWebServerRequest* request) {
        JsonDocument doc;
        doc["api"] = "0.1";
        doc["server"] = "1.9.0";
        doc["text"] = "OctoPrint 1.9.0 (ESP32-S3 Bridge)";
        String out;
        serializeJson(doc, out);
        request->send(200, "application/json", out);
    });

    // 2. GET /api/printer - raportowanie temperatur i stanu
    g_server->on("/api/printer", HTTP_GET, [](AsyncWebServerRequest* request) {
        if (!g_bridge->isPrinterConnected()) {
            request->send(409, "application/json", "{\"error\":\"Printer is not operational\"}");
            return;
        }

        PrinterTemperatures t = g_bridge->getTemperatures();
        bool busy = g_bridge->isBusyWithSdTransfer();

        JsonDocument doc;
        JsonObject state = doc["state"].to<JsonObject>();
        state["text"] = busy ? "Printing" : "Operational";
        JsonObject flags = state["flags"].to<JsonObject>();
        flags["operational"] = true;
        flags["paused"] = false;
        flags["printing"] = busy;
        flags["cancelling"] = false;
        flags["pausing"] = false;
        flags["sdReady"] = true;
        flags["error"] = false;
        flags["ready"] = !busy;
        flags["closedOrError"] = false;

        JsonObject temp = doc["temperature"].to<JsonObject>();
        JsonObject tool0 = temp["tool0"].to<JsonObject>();
        tool0["actual"] = t.hotendActual;
        tool0["target"] = t.hotendTarget;
        tool0["offset"] = 0;

        JsonObject bed = temp["bed"].to<JsonObject>();
        bed["actual"] = t.bedActual;
        bed["target"] = t.bedTarget;
        bed["offset"] = 0;

        String out;
        serializeJson(doc, out);
        request->send(200, "application/json", out);
    });

    // 3. GET /api/job - status zadania (wymagane przez niektore wersje OrcaSlicer)
    g_server->on("/api/job", HTTP_GET, [](AsyncWebServerRequest* request) {
        JsonDocument doc;
        bool busy = g_bridge->isBusyWithSdTransfer();
        doc["state"] = g_bridge->isPrinterConnected()
                           ? (busy ? "Printing" : "Operational")
                           : "Offline";
        JsonObject job = doc["job"].to<JsonObject>();
        job["file"]["name"] = nullptr;
        JsonObject progress = doc["progress"].to<JsonObject>();
        progress["completion"] = 0;
        String out;
        serializeJson(doc, out);
        request->send(200, "application/json", out);
    });

    // 4. POST /api/printer/command - reczne komendy G/M/T/C-code (blokowane 409 podczas zapisu SD)
    g_server->on(
        "/api/printer/command",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            if (rejectIfBusyOrOffline(request)) {
                return;
            }

            JsonDocument doc;
            if (!parseAccumulatedJsonBody(request, doc)) {
                return;
            }

            if (doc["command"].is<const char*>()) {
                g_bridge->enqueueCommand(doc["command"].as<const char*>());
            } else if (doc["commands"].is<JsonArray>()) {
                for (JsonVariant v : doc["commands"].as<JsonArray>()) {
                    if (v.is<const char*>()) {
                        g_bridge->enqueueCommand(v.as<const char*>());
                    }
                }
            }

            request->send(204);
        },
        nullptr,
        accumulateJsonBody);

    // 4b. POST /api/bridge/exec - asynchroniczna transakcja komendy z pelnym przechwytem odpowiedzi
    g_server->on(
        "/api/bridge/exec",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            if (rejectIfBusyOrOffline(request)) {
                return;
            }

            JsonDocument doc;
            if (!parseAccumulatedJsonBody(request, doc)) {
                return;
            }

            if (!doc["command"].is<const char*>()) {
                request->send(400, "application/json", "{\"error\":\"Brak pola command\"}");
                return;
            }

            uint32_t customTimeoutMs = 0;
            if (doc["timeoutMs"].is<uint32_t>()) {
                customTimeoutMs = doc["timeoutMs"].as<uint32_t>();
            }

            uint32_t execId = 0;
            ExecEnqueueStatus st = g_bridge->enqueueExec(doc["command"].as<const char*>(), execId, customTimeoutMs);
            if (st == ExecEnqueueStatus::OK) {
                char respBuf[64];
                snprintf(respBuf, sizeof(respBuf), "{\"id\":%lu,\"state\":\"queued\"}",
                         static_cast<unsigned long>(execId));
                request->send(202, "application/json", respBuf);
            } else {
                sendExecEnqueueError(request, st);
            }
        },
        nullptr,
        accumulateJsonBody);

    // 4c. GET /api/bridge/exec?id=N - pobranie statusu i wyniku transakcji
    g_server->on("/api/bridge/exec", HTTP_GET, [](AsyncWebServerRequest* request) {
        if (!request->hasParam("id")) {
            request->send(400, "application/json", "{\"error\":\"Brak parametru id\"}");
            return;
        }
        uint32_t id = static_cast<uint32_t>(strtoul(request->getParam("id")->value().c_str(), nullptr, 10));
        if (id == 0) {
            request->send(400, "application/json", "{\"error\":\"Nieprawidlowy parametr id\"}");
            return;
        }

        BridgeExecSnapshot snap;
        if (!g_bridge->getExecSnapshot(id, snap)) {
            request->send(404, "application/json", "{\"error\":\"Exec transaction not found\"}");
            return;
        }

        uint32_t durationMs = 0;
        if (snap.startedMs > 0) {
            uint32_t endMs = (snap.finishedMs > 0) ? snap.finishedMs : millis();
            durationMs = (endMs >= snap.startedMs) ? (endMs - snap.startedMs) : 0;
        }

        size_t estSize = snap.output.length() * 2 + 512;
        if (estSize < 1024) estSize = 1024;
        AsyncResponseStream* resp = request->beginResponseStream("application/json", estSize);
        if (resp == nullptr) {
            request->send(500, "application/json", "{\"error\":\"Out of memory\"}");
            return;
        }
        resp->printf("{\"id\":%lu,\"command\":", static_cast<unsigned long>(snap.id));
        writeJsonString(*resp, snap.command, strlen(snap.command));
        resp->printf(",\"state\":\"%s\",\"ok\":%s,\"truncated\":%s,\"durationMs\":%lu,\"error\":",
                     execStateName(snap.state),
                     (snap.state == BridgeExecState::DONE) ? "true" : "false",
                     snap.truncated ? "true" : "false",
                     static_cast<unsigned long>(durationMs));
        writeJsonString(*resp, snap.error, strlen(snap.error));
        resp->print(",\"output\":");
        writeJsonString(*resp, snap.output.c_str(), snap.output.length());
        resp->print(",\"lines\":[");

        const char* p = snap.output.c_str();
        size_t totalLen = snap.output.length();
        size_t pos = 0;
        bool firstLine = true;
        while (pos < totalLen) {
            size_t end = pos;
            while (end < totalLen && p[end] != '\n') {
                end++;
            }
            if (!firstLine) {
                resp->write(',');
            }
            firstLine = false;
            writeJsonString(*resp, p + pos, end - pos);
            pos = (end < totalLen) ? (end + 1) : end;
        }
        resp->print("]}");
        request->send(resp);
    });

    // 4d. GET /api/bridge/console?since=N - przyrostowy odczyt bufora kolowego konsoli z PSRAM
    g_server->on("/api/bridge/console", HTTP_GET, [](AsyncWebServerRequest* request) {
        uint32_t sinceSeq = 0;
        if (request->hasParam("since")) {
            sinceSeq = static_cast<uint32_t>(strtoul(request->getParam("since")->value().c_str(), nullptr, 10));
        }

        size_t bufBytes = sizeof(ConsoleEntry) * BridgeConfig::CONSOLE_RING_CAPACITY;
        ConsoleEntry* entries = static_cast<ConsoleEntry*>(
            psramFound() ? ps_malloc(bufBytes) : malloc(bufBytes));
        if (entries == nullptr) {
            entries = static_cast<ConsoleEntry*>(malloc(bufBytes));
        }
        if (entries == nullptr) {
            request->send(500, "application/json", "{\"error\":\"Out of memory\"}");
            return;
        }

        uint32_t lastSeq = 0;
        uint32_t oldestSeq = 0;
        bool truncated = false;
        bool filterTemp = true;
        size_t count = g_bridge->copyConsoleSince(
            sinceSeq, entries, BridgeConfig::CONSOLE_RING_CAPACITY,
            lastSeq, oldestSeq, truncated, filterTemp);

        size_t estSize = count * 160 + 256;
        if (estSize < 1024) estSize = 1024;
        AsyncResponseStream* resp = request->beginResponseStream("application/json", estSize);
        if (resp == nullptr) {
            free(entries);
            request->send(500, "application/json", "{\"error\":\"Out of memory\"}");
            return;
        }
        resp->printf("{\"since\":%lu,\"lastSeq\":%lu,\"oldestSeq\":%lu,\"truncated\":%s,\"filterTemp\":%s,\"entries\":[",
                     static_cast<unsigned long>(sinceSeq),
                     static_cast<unsigned long>(lastSeq),
                     static_cast<unsigned long>(oldestSeq),
                     truncated ? "true" : "false",
                     filterTemp ? "true" : "false");

        for (size_t i = 0; i < count; ++i) {
            if (i > 0) {
                resp->write(',');
            }
            const ConsoleEntry& e = entries[i];
            resp->printf("{\"seq\":%lu,\"tsMs\":%lu,\"dir\":\"%s\",\"text\":",
                         static_cast<unsigned long>(e.seq),
                         static_cast<unsigned long>(e.tsMs),
                         consoleDirName(e.dir));
            writeJsonString(*resp, e.text, strlen(e.text));
            resp->write('}');
        }
        resp->print("]}");
        free(entries);
        request->send(resp);
    });

    // 4e. POST /api/bridge/console - opcjonalne przelaczenie filtra cyklicznych M105
    g_server->on(
        "/api/bridge/console",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            JsonDocument doc;
            if (!parseAccumulatedJsonBody(request, doc)) {
                return;
            }
            if (!doc["filterTemp"].is<bool>()) {
                request->send(400, "application/json", "{\"error\":\"Brak pola filterTemp (bool)\"}");
                return;
            }
            bool enabled = doc["filterTemp"].as<bool>();
            g_bridge->setConsoleFilterTemp(enabled);
            request->send(200, "application/json",
                          enabled ? "{\"filterTemp\":true}" : "{\"filterTemp\":false}");
        },
        nullptr,
        accumulateJsonBody);

    // 5. GET /api/files oraz GET /api/bridge/sd/files - lista plikow karty SD (.gcode/.gco)
    g_server->on("/api/files", HTTP_GET, [](AsyncWebServerRequest* request) {
        sendSdFilesJson(request);
    });
    g_server->on("/api/bridge/sd/files", HTTP_GET, [](AsyncWebServerRequest* request) {
        sendSdFilesJson(request);
    });

    // 5b. POST /api/bridge/sd/refresh - jawne wymuszenie odswiezenia listy M20 L
    g_server->on("/api/bridge/sd/refresh", HTTP_POST, [](AsyncWebServerRequest* request) {
        if (rejectIfBusyOrOffline(request)) {
            return;
        }
        if (!g_bridge->requestSdListRefresh()) {
            request->send(503, "application/json", "{\"error\":\"Kolejka komend pelna\"}");
            return;
        }
        request->send(202, "application/json", "{\"ok\":true,\"refreshing\":true}");
    });

    // 5c. POST /api/bridge/sd/print - uruchomienie wydruku z karty SD (M23 + M24)
    g_server->on(
        "/api/bridge/sd/print",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            if (rejectIfBusyOrOffline(request)) {
                return;
            }
            JsonDocument doc;
            if (!parseAccumulatedJsonBody(request, doc)) {
                return;
            }
            const char* reqPath = nullptr;
            if (doc["path"].is<const char*>()) reqPath = doc["path"].as<const char*>();
            else if (doc["file"].is<const char*>()) reqPath = doc["file"].as<const char*>();
            else if (doc["name"].is<const char*>()) reqPath = doc["name"].as<const char*>();

            if (reqPath == nullptr || reqPath[0] == '\0') {
                request->send(400, "application/json", "{\"error\":\"Brak pola path/file\"}");
                return;
            }

            uint32_t execId = 0;
            char shortBuf[128] = {0};
            char longBuf[256] = {0};
            ExecEnqueueStatus st = g_bridge->enqueueSdPrint(
                reqPath, execId, shortBuf, sizeof(shortBuf), longBuf, sizeof(longBuf));
            if (st != ExecEnqueueStatus::OK) {
                sendExecEnqueueError(request, st);
                return;
            }

            JsonDocument respDoc;
            respDoc["ok"] = true;
            respDoc["id"] = execId;
            respDoc["state"] = "queued";
            respDoc["shortPath"] = shortBuf;
            respDoc["longPath"] = longBuf;
            String out;
            serializeJson(respDoc, out);
            request->send(202, "application/json", out);
        },
        nullptr,
        accumulateJsonBody);

    // 5d. POST /api/bridge/sd/cancel - bezpieczne anulowanie druku z karty SD (M524)
    g_server->on("/api/bridge/sd/cancel", HTTP_POST, [](AsyncWebServerRequest* request) {
        if (rejectIfBusyOrOffline(request)) {
            return;
        }
        uint32_t execId = 0;
        ExecEnqueueStatus st = g_bridge->enqueueSdCancel(execId);
        if (st != ExecEnqueueStatus::OK) {
            sendExecEnqueueError(request, st);
            return;
        }
        char respBuf[96];
        snprintf(respBuf, sizeof(respBuf),
                 "{\"ok\":true,\"id\":%lu,\"state\":\"queued\",\"command\":\"M524\"}",
                 static_cast<unsigned long>(execId));
        request->send(202, "application/json", respBuf);
    });

    // 5d-b. POST /api/bridge/bft - wlaczenie/wylaczenie binarnego protokolu M28 B1
    g_server->on(
        "/api/bridge/bft",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            if (checkOtaInProgress() || g_bridge->isBusyWithSdTransfer()) {
                request->send(409, "application/json", "{\"error\":\"Trwa transfer na karte SD lub aktualizacja OTA\"}");
                return;
            }
            JsonDocument doc;
            if (!parseAccumulatedJsonBody(request, doc)) {
                return;
            }
            if (!doc["enabled"].is<bool>()) {
                request->send(400, "application/json", "{\"error\":\"Wymagane pole bool enabled\"}");
                return;
            }
            bool enabled = doc["enabled"].as<bool>();
            if (!g_bridge->setBftEnabled(enabled)) {
                request->send(409, "application/json", "{\"error\":\"Trwa transfer na karte SD\"}");
                return;
            }
            BridgeTelemetry tel = g_bridge->getTelemetry();
            JsonDocument respDoc;
            respDoc["ok"] = true;
            respDoc["bftEnabled"] = tel.bftEnabled;
            respDoc["bftSupported"] = tel.bftSupported;
            respDoc["bftDetected"] = tel.bftDetected;
            respDoc["amlSupported"] = tel.amlSupported;
            String out;
            serializeJson(respDoc, out);
            request->send(200, "application/json", out);
        },
        nullptr,
        accumulateJsonBody);

    // 5e. DELETE /api/files/local/<nazwa> (oraz /api/files/sdcard/<nazwa>) - usuwanie pliku M30
    g_server->on(AsyncURIMatcher::dir("/api/files/local"), HTTP_DELETE, [](AsyncWebServerRequest* request) {
        handleSdDeleteRequest(request, "/api/files/local/");
    });
    g_server->on(AsyncURIMatcher::dir("/api/files/sdcard"), HTTP_DELETE, [](AsyncWebServerRequest* request) {
        handleSdDeleteRequest(request, "/api/files/sdcard/");
    });

    // 6. POST /api/files/local - upload pliku G-code (PSRAM <= 6 MB, LittleFS > 6 MB)
    g_server->on(
        "/api/files/local",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            if (g_uploadCompletedReq != request) {
                request->send(409, "application/json", "{\"error\":\"Trwa aktualizacja OTA lub inny transfer SD\"}");
                return;
            }
            g_uploadCompletedReq = nullptr;

            if (!g_uploadOk) {
                JsonDocument doc;
                doc["error"] = g_uploadErrMsg.length() > 0 ? g_uploadErrMsg : "Upload failed";
                String out;
                serializeJson(doc, out);
                request->send(g_uploadHttpStatus, "application/json", out);
                return;
            }

            JsonDocument doc;
            doc["done"] = true;
            doc["spool"] = spoolSourceName(g_bridge->getActiveSpoolSource());
            JsonObject localFile = doc["files"]["local"].to<JsonObject>();
            localFile["name"] = g_uploadFilename;
            localFile["origin"] = "local";
            String out;
            serializeJson(doc, out);
            request->send(201, "application/json", out);
        },
        [](AsyncWebServerRequest* request, String filename, size_t index, uint8_t* data, size_t len, bool final) {
            if (index == 0) {
                if (checkOtaInProgress() || g_bridge->isBusyWithSdTransfer() || g_uploadOwner != nullptr) {
                    return;
                }
                bool startPrint = false;
                if (request->hasParam("print", true)) {
                    String p = request->getParam("print", true)->value();
                    startPrint = (p == "true" || p == "1");
                }

                g_uploadOwner = request;
                g_uploadCompletedReq = nullptr;
                g_uploadFilename = filename;
                g_uploadStartPrint = startPrint;
                g_uploadHttpStatus = 500;
                g_uploadErrMsg = "";

                if (request->client() != nullptr) {
                    request->client()->setRxTimeout(BridgeConfig::HTTP_UPLOAD_RX_TIMEOUT_S);
                }

                request->onDisconnect([request]() {
                    if (g_uploadOwner == request) {
                        g_uploadOwner = nullptr;
                        g_bridge->abortHttpUpload("Przerwano upload HTTP po rozlaczeniu klienta");
                        Serial.println("[SD] Przerwano upload HTTP po rozlaczeniu klienta");
                    }
                    if (g_uploadCompletedReq == request) {
                        g_uploadCompletedReq = nullptr;
                    }
                });

                UploadInitStatus initSt = g_bridge->beginHttpUpload(filename, request->contentLength(), startPrint);
                g_uploadOk = (initSt == UploadInitStatus::OK);
                if (!g_uploadOk) {
                    g_uploadErrMsg = g_bridge->getLastError();
                    if (initSt == UploadInitStatus::BUSY) g_uploadHttpStatus = 409;
                    else if (initSt == UploadInitStatus::TOO_LARGE) g_uploadHttpStatus = 413;
                    else g_uploadHttpStatus = 500;
                }
            }

            if (g_uploadOwner != request) {
                return;
            }

            if (g_uploadOk && len > 0) {
                if (!g_bridge->writeHttpUploadChunk(data, len)) {
                    g_uploadOk = false;
                    g_uploadErrMsg = g_bridge->getLastError();
                    g_uploadHttpStatus = (g_uploadErrMsg.indexOf("przekracza") >= 0) ? 413 : 500;
                }
            }

            if (final) {
                if (g_uploadOk) {
                    g_uploadOk = g_bridge->finishHttpUpload();
                    if (!g_uploadOk) {
                        g_uploadErrMsg = g_bridge->getLastError();
                    }
                } else if (g_uploadHttpStatus != 409) {
                    g_bridge->abortHttpUpload();
                }
                g_uploadCompletedReq = request;
                g_uploadOwner = nullptr;
            }
        });

    g_server->onNotFound([](AsyncWebServerRequest* request) {
        Serial.printf("[HTTP 404] %s %s\n", request->methodToString(), request->url().c_str());
        request->send(404, "application/json", "{\"error\":\"Not found\"}");
    });

    g_server->begin();
    Serial.printf("[HTTP] Serwer OctoPrint API uruchomiony na porcie %u\n", port);
    return true;
}

void OctoPrintApiServer::update() {
    bool doReboot = false;
    portENTER_CRITICAL(&g_otaMux);
    if (g_otaRebootPending && static_cast<int32_t>(millis() - g_otaRebootAtMs) >= 0) {
        doReboot = true;
    }
    portEXIT_CRITICAL(&g_otaMux);

    if (doReboot) {
        Serial.println("[OTA] Restartowanie ESP32-S3...");
        Serial.flush();
        ESP.restart();
    }
}

bool OctoPrintApiServer::isOtaInProgress() const {
    return checkOtaInProgress();
}

bool OctoPrintApiServer::isHttpOtaInProgress() const {
    return checkHttpOtaInProgress();
}

bool OctoPrintApiServer::tryBeginExternalOta() {
    if (g_bridge != nullptr && g_bridge->isBusyWithSdTransfer()) {
        return false;
    }
    bool acquired = false;
    portENTER_CRITICAL(&g_otaMux);
    if (!g_otaActive && !g_externalOtaActive && !g_otaRebootPending) {
        g_externalOtaActive = true;
        acquired = true;
    }
    portEXIT_CRITICAL(&g_otaMux);
    return acquired;
}

void OctoPrintApiServer::endExternalOta() {
    portENTER_CRITICAL(&g_otaMux);
    g_externalOtaActive = false;
    portEXIT_CRITICAL(&g_otaMux);
}
