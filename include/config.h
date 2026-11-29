#pragma once

#include <cstdint>

namespace BridgeConfig {
    // Wersja firmware mostka
    constexpr const char* FW_VERSION = "1.1.1-etap1";

    // Port diagnostyczny UART (logi przez Serial)
    constexpr uint32_t DEBUG_SERIAL_BAUD = 115200;

    // Port USB Host -> Creality Ender 3 V2 (CH340G: 250000 dla mriscoc, 115200 dla fabrycznego Marlina)
    constexpr uint32_t PRINTER_USB_BAUD = 250000;

    // Interwal odpytywania temperatur (M105) w ms
    constexpr uint32_t TEMP_POLL_INTERVAL_MS = 2500;

    // Timeout oczekiwania na odpowiedz "ok" z Marlina w ms
    constexpr uint32_t MARLIN_OK_TIMEOUT_MS = 10000;

    // Domyslny rozmiar bufora strumieniowego w PSRAM dla G-code (2 MB)
    constexpr size_t PSRAM_STREAM_BUFFER_BYTES = 2 * 1024 * 1024;
}
