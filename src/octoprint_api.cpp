#include "octoprint_api.h"

#include <ArduinoJson.h>
#include <ESPAsyncWebServer.h>

namespace {

AsyncWebServer* g_server = nullptr;
MarlinBridge* g_bridge = nullptr;

String g_uploadFilename;
bool g_uploadStartPrint = false;
bool g_uploadOk = false;

} // namespace

bool OctoPrintApiServer::begin(MarlinBridge* bridge, uint16_t port) {
    if (bridge == nullptr) {
        return false;
    }
    g_bridge = bridge;
    g_server = new AsyncWebServer(port);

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
        request->send(404, "application/json", "{\"error\":\"Not found\"}");
    });

    g_server->begin();
    Serial.printf("[HTTP] Serwer OctoPrint API uruchomiony na porcie %u\n", port);
    return true;
}
