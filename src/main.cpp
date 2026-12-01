#include <Arduino.h>
#include <ArduinoOTA.h>
#include <ESPmDNS.h>
#include <LittleFS.h>
#include <Update.h>
#include <WiFi.h>

#include "config.h"
#include "usb_printer_host.h"
#include "marlin_bridge.h"
#include "octoprint_api.h"

#if __has_include("secrets.h")
    #include "secrets.h"
#else
    #include "secrets.h.example"
    #warning "Brak pliku include/secrets.h - uzywam domyslnych danych z secrets.h.example!"
#endif

#ifndef OTA_PASSWORD
    #define OTA_PASSWORD OCTOPRINT_API_KEY
#endif

UsbPrinterHost usbHost;
MarlinBridge marlinBridge;
OctoPrintApiServer octoServer;

bool g_littleFsReady = false;
bool g_otaInitialized = false;

void ensureArduinoOtaStarted() {
    if (g_otaInitialized || WiFi.status() != WL_CONNECTED) {
        return;
    }

    ArduinoOTA.setHostname("ender3v2");
    ArduinoOTA.setPassword(OTA_PASSWORD);

    ArduinoOTA.onStart([]() {
        if (!octoServer.tryBeginExternalOta()) {
            Serial.println("[OTA] Odrzucono ArduinoOTA: trwa zapis SD lub HTTP OTA");
            Update.abort();
            return;
        }
        String type = (ArduinoOTA.getCommand() == U_FLASH) ? "firmware" : "filesystem";
        Serial.printf("[OTA] Start ArduinoOTA (%s)...\n", type.c_str());
    });

    ArduinoOTA.onProgress([](unsigned int progress, unsigned int total) {
        static int lastPct = -1;
        if (total == 0) {
            return;
        }
        int pct = static_cast<int>((progress * 100U) / total);
        if (pct / 10 != lastPct / 10 || pct == 100) {
            lastPct = pct;
            Serial.printf("[OTA] Postep ArduinoOTA: %d%%\n", pct);
        }
    });

    ArduinoOTA.onEnd([]() {
        Serial.println("[OTA] ArduinoOTA zakonczone pomyslnie, restart...");
    });

    ArduinoOTA.onError([](ota_error_t error) {
        octoServer.endExternalOta();
        Serial.printf("[OTA] Blad ArduinoOTA [%u]\n", static_cast<unsigned int>(error));
    });

    ArduinoOTA.begin();
    g_otaInitialized = true;
    Serial.println("[OTA] ArduinoOTA gotowe (ender3v2.local)");
}

void connectWiFi() {
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false); // Wylacz oszczedzanie energii Wi-Fi dla stabilnych transferow HTTP
    WiFi.begin(WIFI_SSID, WIFI_PASS);

    Serial.printf("[WIFI] Laczenie z siecia '%s'", WIFI_SSID);
    uint32_t start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
        delay(500);
        Serial.print(".");
    }
    Serial.println();

    if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("[WIFI] Polaczono! IP: %s\n", WiFi.localIP().toString().c_str());
        if (MDNS.begin("ender3v2")) {
            Serial.println("[WIFI] mDNS aktywny: http://ender3v2.local");
        }
        ensureArduinoOtaStarted();
    } else {
        Serial.println("[WIFI] Nie udalo sie polaczyc w 15s (sprawdz include/secrets.h)");
    }
}

void setup() {
    Serial.begin(BridgeConfig::DEBUG_SERIAL_BAUD);
    delay(500);

    Serial.println();
    Serial.println("==========================================");
    Serial.printf(" ESP32-S3 Ender 3 V2 Bridge (%s)\n", BridgeConfig::FW_VERSION);
    Serial.println("==========================================");

    if (psramFound()) {
        Serial.printf("[MEM] PSRAM OK: %lu bajtow (wolne: %lu bajtow)\n",
                      static_cast<unsigned long>(ESP.getPsramSize()),
                      static_cast<unsigned long>(ESP.getFreePsram()));
    } else {
        Serial.println("[MEM] OSTRZEZENIE: PSRAM nie zostal wykryty!");
    }

    g_littleFsReady = LittleFS.begin(true);
    if (g_littleFsReady) {
        size_t total = LittleFS.totalBytes();
        size_t used = LittleFS.usedBytes();
        Serial.printf("[FS] LittleFS OK: %lu bajtow (wolne: %lu bajtow)\n",
                      static_cast<unsigned long>(total),
                      static_cast<unsigned long>(total >= used ? (total - used) : 0));
    } else {
        Serial.println("[FS] OSTRZEZENIE: Nie udalo sie zamontowac LittleFS!");
    }

    if (!usbHost.begin()) {
        Serial.println("[ERR] Nie udalo sie uruchomic USB Host!");
    }

    marlinBridge.begin(&usbHost, g_littleFsReady);
    connectWiFi();
    octoServer.begin(&marlinBridge, 80, g_littleFsReady);
}

void loop() {
    usbHost.poll();
    marlinBridge.update();
    octoServer.update();

    if (WiFi.status() == WL_CONNECTED &&
        !marlinBridge.isBusyWithSdTransfer() &&
        !octoServer.isHttpOtaInProgress()) {
        ensureArduinoOtaStarted();
        ArduinoOTA.handle();
    }

    // Automatyczny reconnect Wi-Fi w razie rozlaczenia
    static uint32_t lastWifiCheckMs = 0;
    if (millis() - lastWifiCheckMs >= 10000) {
        lastWifiCheckMs = millis();
        if (WiFi.status() != WL_CONNECTED) {
            Serial.println("[WIFI] Ponowne laczenie...");
            WiFi.reconnect();
        }
    }

    if (marlinBridge.isBusyWithSdTransfer() || octoServer.isOtaInProgress()) {
        static uint32_t lastYieldDelayMs = 0;
        if (millis() - lastYieldDelayMs >= 100) {
            lastYieldDelayMs = millis();
            delay(1); // Zapobiega zadzialaniu Task Watchdoga na Core 1
        } else {
            taskYIELD();
        }
    } else {
        delay(5);
    }
}
