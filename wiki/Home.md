# ESP32-S3 ↔ Creality Ender 3 V2 Bridge (`MRiscoC`) — Wiki

**Język:** **Polski** • [English](Home-%28EN%29)

Witaj w oficjalnej Wiki projektu **ESP32_Ender_Bridge** — autonomicznego mostka **Wi-Fi ↔ USB OTG Host** na układzie **ESP32-S3-N16R8** oraz dwujęzycznego pluginu **MRiscoC Panel** (`v1.5.0`) dla **OrcaSlicer 2.5.2**.

Projekt umożliwia bezprzewodowe przesyłanie plików G-code (wraz z kolorowymi miniaturami JPEG na ekran LCD), uruchamianie i anulowanie wydruków na karcie SD drukarki, a także pełną kalibrację **Creality Ender 3 V2** (BLTouch + Dual-Z + firmware **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud) przez jedno asynchroniczne HTTP REST API na porcie `80`.

> **Aktualny status:** Etapy **0–6 ukończone i zweryfikowane na sprzęcie**  
> **Firmware ESP32-S3:** `1.4.1-etap6` (`v1.4.1`) • **Plugin OrcaSlicer 2.5.2:** `v1.5.0` (**PL / EN**) • **Testy jednostkowe:** `14/14` OK

---

## Najważniejsze możliwości

| Obszar | Rozwiązanie w projekcie |
| :--- | :--- |
| **USB OTG Host (`250000` baud)** | Dedykowane zadania USB przypięte do **Core 0** (`16× Bulk IN URB`, bufor SPSC `16 KB`), obsługa `CH340G` / `CP210x` / `CDC-ACM`, liczniki `usbRxDrop` i `usbRxErr`. |
| **Hybrydowy spooler (`GcodeSource`)** | Pliki `≤ 6 MB` trafiają wyłącznie do **8 MB OPI PSRAM** (zero zużycia Flash). Pliki `> 6 MB` (do ~`11.8 MB`) buforowane są w **LittleFS** (`/spool.gcode`) i kasowane po zapisie na SD. |
| **Binarny transfer SD (`M28 B1`)** | Protokół **Marlin Binary File Transfer** (`96 B` payload, ramki Fletcher-16, `~12.1–12.6 KB/s`, `0` resendów) przenoszący surowe bajty 1:1 wraz z miniaturami **JPEG `230×180`** (z automatycznym fallbackiem do ASCII `M28`). |
| **Autonomiczny druk z karty SD** | Wydruk uruchamiany lokalnie na drukarce (`M23` + `M24`), czyste anulowanie (`M524`), lista plików (`M20 L` / `M21`), usuwanie (`M30`). Utrata Wi-Fi w trakcie druku nie przerywa pracy maszyny. |
| **Plugin `MRiscoC Panel` (`v1.5.0`)** | 8-zakładkowy panel w Pythonie (wyłącznie `stdlib`, przełącznik **PL / EN**), obsługa kodów `G / M / T / C`, wykresy `<canvas>`, kalibracja UBL/Tramming/M48/MPC/PID/Kinematyka/Motywy LCD `C11` oraz `SlicingPipeline`. |
| **Podwójne Wi-Fi OTA** | Bezprzewodowe wgrywanie firmware przez `ArduinoOTA` (`PlatformIO`) lub przez HTTP (`POST /api/bridge/ota`) z wbudowanego panelu WWW (`GET /`). |

---

## Architektura systemu

```mermaid
flowchart LR
    subgraph Host["macOS / OrcaSlicer 2.5.2"]
        OP["Natywny OctoPrint API"]
        PL["Plugin MRiscoC Panel (8 zakładek, PL/EN)"]
        SP["SlicingPipeline (JPEG 230x180 + AML)"]
    end

    subgraph ESP["ESP32-S3-N16R8 (ender3v2.local :80)"]
        HTTP["ESPAsyncWebServer (:80) + DASHBOARD_HTML"]
        SPOOL["Hybrydowy spooler\nPSRAM ≤ 6 MB / LittleFS > 6 MB"]
        BRIDGE["MarlinBridge (Core 1)\nM28 B1 BFT / ASCII / Exec / Konsola"]
        USB["USB OTG Host (Core 0)\n16x Bulk IN URB + 16 KB SPSC"]
    end

    subgraph HW["Izolacja VBUS + Drukarka"]
        BRK["Płytka przelotowa 2-Port\nVBUS (+5V) ROZWARTY\nGND, D+, D-"]
        PRN["Creality Ender 3 V2\nPłyta 4.2.2 (CH340G @ 250000 baud)\nMRiscoC BLTUBL-MPC + Karta SD"]
    end

    Host <-->|"Wi-Fi HTTP REST (:80)"| HTTP
    HTTP <--> SPOOL
    HTTP <--> BRIDGE
    SPOOL --> BRIDGE
    BRIDGE <--> USB
    USB <-->|"USB OTG (GPIO 19/20)"| BRK
    BRK <-->|"USB-A ↔ Micro-USB"| PRN
```

---

## Podgląd interfejsu

| Wbudowany panel WWW ESP32-S3 (`GET /`) | Plugin `MRiscoC Panel` w OrcaSlicer 2.5.2 |
| :---: | :---: |
| ![Wbudowany panel WWW ESP32-S3](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/esp32_dashboard.png) | ![MRiscoC Panel w OrcaSlicer](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab1_main.png) |

---

## Spis treści Wiki

| Strona | Zakres tematyczny |
| :--- | :--- |
| **[Szybki start i sprzęt](Szybki-Start-i-Sprzet)** | Schemat 2-portowy z izolacją `VBUS`, wymagania sprzętowe, kompilacja, konfiguracja OctoPrint w OrcaSlicer i instalacja pluginu. |
| **[Firmware, partycje i OTA](Firmware-Partycje-i-OTA)** | Tablica partycji `16 MB`, `platformio.ini`, `include/secrets.h`, `ArduinoOTA`, `HTTP OTA` oraz wbudowany panel awaryjny `GET /`. |
| **[Protokół BFT i buforowanie](Protokol-BFT-i-Buforowanie)** | Architektura USB OTG Host na Core 0, routing PSRAM vs LittleFS, protokół `M28 B1` (Fletcher-16) i format miniatur JPEG `230×180`. |
| **[HTTP REST API](HTTP-REST-API)** | Pełny kontrakt endpointów OctoPrint i `/api/bridge/*` wraz z kodami błędów (`409`/`413`) i przykładami `curl`. |
| **[Plugin OrcaSlicer (`MRiscoC Panel`)](Plugin-OrcaSlicer)** | Przewodnik użytkownika po wszystkich **8 zakładkach** (ze zrzutami ekranu), `SlicingPipeline` i trybie CLI `--postprocess`. |
| **[Kalibracja i kody MRiscoC](Kalibracja-i-Kody-MRiscoC)** | Referencja kodów `C10`, `C11`, `C29`, `C35`/`G30`, `C100–C125`, `C104`, `C108`, `M48`, `M306` MPC, `M303`/`M304` PID oraz raport Etapu 0. |
| **[Diagnostyka i bezpieczeństwo](Diagnostyka-i-Bezpieczenstwo)** | Najczęstsze problemy (USB 24V, macOS Sequoia, `409`/`413`, `C35`, `M48 E`, miniatury LCD) oraz zasady bezpiecznej eksploatacji. |
| **[Roadmapa i zmiany](Roadmapa-i-Zmiany)** | Podsumowanie Etapów 0–6, wydanie `v1.4.1`, plugin `v1.5.0`, testy automatyczne i planowane rozszerzenia (Backlog). |
