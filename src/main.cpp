#include <Arduino.h>
#include <WiFi.h>
#include <ESPmDNS.h>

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

UsbPrinterHost usbHost;
MarlinBridge marlinBridge;
OctoPrintApiServer octoServer;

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
    } else {
        Serial.println("[WIFI] Nie udalo sie polaczyc w 15s (sprawdz include/secrets.h)");
    }
}

void setup() {
    Serial.begin(BridgeConfig::DEBUG_SERIAL_BAUD);
    delay(500);

    Serial.println();
    Serial.println("==========================================");
    Serial.println(" ESP32-S3 Ender 3 V2 Bridge - Etap 3");
    Serial.println("==========================================");

    if (psramFound()) {
        Serial.printf("[MEM] PSRAM OK: %lu bajtow (wolne: %lu bajtow)\n",
                      static_cast<unsigned long>(ESP.getPsramSize()),
                      static_cast<unsigned long>(ESP.getFreePsram()));
    } else {
        Serial.println("[MEM] OSTRZEZENIE: PSRAM nie zostal wykryty!");
    }

    if (!usbHost.begin()) {
        Serial.println("[ERR] Nie udalo sie uruchomic USB Host!");
    }

    marlinBridge.begin(&usbHost);
    connectWiFi();
    octoServer.begin(&marlinBridge, 80);
}

void loop() {
    usbHost.poll();
    marlinBridge.update();

    // Automatyczny reconnect Wi-Fi w razie rozlaczenia
    static uint32_t lastWifiCheckMs = 0;
    if (millis() - lastWifiCheckMs >= 10000) {
        lastWifiCheckMs = millis();
        if (WiFi.status() != WL_CONNECTED) {
            Serial.println("[WIFI] Ponowne laczenie...");
            WiFi.reconnect();
        }
    }

    if (marlinBridge.isBusyWithSdTransfer()) {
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
