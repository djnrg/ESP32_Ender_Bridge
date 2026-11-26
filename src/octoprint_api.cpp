#include "octoprint_api.h"

#include <ArduinoJson.h>
#include <ESPAsyncWebServer.h>

namespace {

AsyncWebServer* g_server = nullptr;
MarlinBridge* g_bridge = nullptr;

String g_uploadFilename;
bool g_uploadStartPrint = false;
bool g_uploadOk = false;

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
  .row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;}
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
    </div>
    <div class="row">
      <input id="gcodeIn" placeholder="Wpisz komende G-code (np. G1 Z10 F600)" onkeydown="if(event.key==='Enter')sendCustom()">
      <button onclick="sendCustom()">Wyslij</button>
    </div>
  </div>
</div>
<script>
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
    const p=document.getElementById('sdProg');
    const st=document.getElementById('sdText');
    if(d.sdTotal>0 && d.sdBusy){
      p.style.display='block'; p.max=d.sdTotal; p.value=d.sdProgress;
      st.textContent='Zapis SD: '+Math.round(100*d.sdProgress/d.sdTotal)+'%';
    }else{
      p.style.display='none';
      st.textContent=d.lastError?('Blad: '+d.lastError):'Gotowy';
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
refresh();
setInterval(refresh,2000);
</script>
</body>
</html>
)rawliteral";

} // namespace

bool OctoPrintApiServer::begin(MarlinBridge* bridge, uint16_t port) {
    if (bridge == nullptr) {
        return false;
    }
    g_bridge = bridge;
    g_server = new AsyncWebServer(port);

    // 0. GET / - panel WWW dla zakladki Device w OrcaSlicer oraz przegladarki
    g_server->on("/", HTTP_GET, [](AsyncWebServerRequest* request) {
        request->send(200, "text/html", DASHBOARD_HTML);
    });

    // 0b. GET /api/bridge/status - szczegoly dla panelu WWW
    g_server->on("/api/bridge/status", HTTP_GET, [](AsyncWebServerRequest* request) {
        PrinterTemperatures t = g_bridge->getTemperatures();
        JsonDocument doc;
        doc["connected"] = g_bridge->isPrinterConnected();
        doc["sdBusy"] = g_bridge->isBusyWithSdTransfer();
        doc["sdProgress"] = g_bridge->getUploadProgressBytes();
        doc["sdTotal"] = g_bridge->getUploadTotalBytes();
        doc["lastError"] = g_bridge->getLastError();
        doc["hotendActual"] = t.hotendActual;
        doc["hotendTarget"] = t.hotendTarget;
        doc["bedActual"] = t.bedActual;
        doc["bedTarget"] = t.bedTarget;
        doc["freePsram"] = ESP.getFreePsram();
        String out;
        serializeJson(doc, out);
        request->send(200, "application/json", out);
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

    // 4. POST /api/printer/command - reczne komendy G-code (np. ruch osi)
    g_server->on(
        "/api/printer/command",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {},
        nullptr,
        [](AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
            if (index + len < total) {
                return;
            }
            if (!g_bridge->isPrinterConnected()) {
                request->send(409, "application/json", "{\"error\":\"Printer not connected\"}");
                return;
            }

            JsonDocument doc;
            DeserializationError err = deserializeJson(doc, data, total);
            if (err) {
                request->send(400, "application/json", "{\"error\":\"Invalid JSON\"}");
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
        });

    // 5. POST /api/files/local - upload pliku G-code (multipart/form-data)
    g_server->on(
        "/api/files/local",
        HTTP_POST,
        [](AsyncWebServerRequest* request) {
            if (!g_uploadOk) {
                String errMsg = g_bridge->getLastError();
                if (errMsg.length() == 0) errMsg = "Upload failed";
                request->send(500, "application/json", "{\"error\":\"" + errMsg + "\"}");
                return;
            }

            JsonDocument doc;
            doc["done"] = true;
            JsonObject localFile = doc["files"]["local"].to<JsonObject>();
            localFile["name"] = g_uploadFilename;
            localFile["origin"] = "local";
            String out;
            serializeJson(doc, out);
            request->send(201, "application/json", out);
        },
        [](AsyncWebServerRequest* request, String filename, size_t index, uint8_t* data, size_t len, bool final) {
            if (index == 0) {
                g_uploadFilename = filename;
                g_uploadStartPrint = false;
                if (request->hasParam("print", true)) {
                    String p = request->getParam("print", true)->value();
                    g_uploadStartPrint = (p == "true" || p == "1");
                }
                g_uploadOk = g_bridge->beginHttpUpload(filename, request->contentLength(), g_uploadStartPrint);
            }

            if (g_uploadOk && len > 0) {
                if (!g_bridge->writeHttpUploadChunk(data, len)) {
                    g_uploadOk = false;
                }
            }

            if (final) {
                if (g_uploadOk) {
                    g_uploadOk = g_bridge->finishHttpUpload();
                } else {
                    g_bridge->abortHttpUpload();
                }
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
