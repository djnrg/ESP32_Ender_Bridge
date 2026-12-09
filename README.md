# ESP32-S3 ↔ Creality Ender 3 V2 Bridge (`MRiscoC`)

**Język:** **Polski** • [English](README.en.md) • **[📚 GitHub Wiki (PL / EN)](https://github.com/djnrg/ESP32_Ender_Bridge/wiki)**

Autonomiczny mostek **Wi-Fi ↔ USB OTG Host** na układzie **ESP32-S3-N16R8** oraz dedykowany plugin **MRiscoC Panel** dla **OrcaSlicer 2.5.2**, umożliwiające bezprzewodowe drukowanie, pełną kalibrację i zarządzanie drukarką **Creality Ender 3 V2** (BLTouch + Dual-Z + firmware **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud) przez jedno asynchroniczne REST API na porcie `80`.

> **Status projektu:** Etapy **0–6 ukończone i zweryfikowane na sprzęcie**  
> Firmware ESP32-S3: `1.4.1-etap6` • Plugin OrcaSlicer 2.5.2: `v1.5.0` (dwujęzyczny: **PL / EN**)

---

## Najważniejsze możliwości

- **Natywny USB OTG Host (`GPIO 19 / 20`, `250000` baud):** Stabilna obsługa konwertera `CH340G` (a także `CP210x` / `CDC-ACM`) na osobnym zadaniu USB przypiętym do rdzenia Core 0 (`16× Bulk IN URBs`, bufor SPSC `16 KB`).
- **Zgodność z OrcaSlicer (OctoPrint API + `MRiscoC Panel`):** Natywny upload i start druku z OrcaSlicer oraz 8-zakładkowy panel w Pythonie (wyłącznie biblioteka standardowa, przełącznik języka **PL / EN** w nagłówku) z obsługą kodów `G`, `M`, `T` i niestandardowych **`C` MRiscoC**.
- **Hybrydowy bufor PSRAM + LittleFS:**
  - Pliki `≤ 6 MB` trafiają wyłącznie do **8 MB OPI PSRAM** (zero zużycia pamięci Flash).
  - Pliki `> 6 MB` (do ok. `11.8 MB`) są buforowane w **`LittleFS`** (`/spool.gcode`) i automatycznie usuwane po zapisie na kartę SD drukarki.
- **Marlin Binary File Transfer (`M28 B1`):** Binarny transfer na kartę SD z ramkami Fletcher-16 (`96 B` payload, `~12.1–12.6 KB/s`, `0` resendów) przenoszący w skali 1:1 surowe bajty G-code wraz z **miniaturami JPEG `230×180`** na ekran LCD Ender 3 V2 (z automatycznym fallbackiem do ASCII `M28`).
- **Autonomiczny druk z karty SD drukarki:** Pliki są zapisywane na SD drukarki i drukowane lokalnie (`M23` + `M24`, bezpieczne anulowanie przez `M524`, odświeżanie listy `M20 L` / `M21`, usuwanie `M30`) — rozłączenie Wi-Fi w trakcie druku nie przerywa pracy drukarki.
- **Podwójne Wi-Fi OTA:** Bezprzewodowe wgrywanie firmware przez `ArduinoOTA` (`pio run -e esp32s3_n16r8_ota -t upload`) oraz przez HTTP (`POST /api/bridge/ota`) z wbudowanego panelu WWW.

---

## Podgląd interfejsu

| Wbudowany panel WWW ESP32 (`GET /`) | Plugin `MRiscoC Panel` w OrcaSlicer 2.5.2 |
| :---: | :---: |
| ![Panel WWW ESP32-S3](docs/images/esp32_dashboard.png) | ![MRiscoC Panel w OrcaSlicer](docs/images/plugin_tab1_main.png) |

---

## Dokumentacja projektu

| Dokument | Zawartość |
| :--- | :--- |
| **[📚 GitHub Wiki (PL / EN)](https://github.com/djnrg/ESP32_Ender_Bridge/wiki)** | Kompletna dwujęzyczna baza wiedzy (9 stron PL + 9 stron EN, nawigacja boczna, diagramy Mermaid, zrzuty ekranu, referencja kodów MRiscoC, API `curl` i roadmapa; źródła w [`wiki/`](wiki/)). |
| **[Instrukcja pluginu OrcaSlicer (`MRiscoC Panel`)](docs/PLUGIN_GUIDE.md)** | Instalacja na macOS, uprawnienia, szczegółowy opis wszystkich **8 zakładek** ze zrzutami ekranu, `SlicingPipeline` i miniatury JPEG LCD. |
| **[Infrastruktura, sprzęt i HTTP REST API](docs/INFRASTRUCTURE_AND_API.md)** | Schemat 2-portowy z izolacją `VBUS`, tablica partycji 16 MB, kompilacja PlatformIO, Wi-Fi OTA oraz pełna specyfikacja wszystkich endpointów HTTP `:80`. |
| **[Diagnostyka i rozwiązywanie problemów](docs/TROUBLESHOOTING.md)** | Najczęstsze problemy (USB po wyłączeniu 24V, uprawnienia macOS, `409 Conflict`, `C35`/`C108`, bezpieczeństwo `C104` i kopia `C10`). |
| **[Plan Wdrożenia (Etapy 0–6)](Plan_Wdrozenia_ESP32_S3_Ender3.md)** | Pełny opis architektury, decyzji projektowych, zrealizowanych etapów oraz backlogu. |
| **[Raport diagnostyczny Etapu 0](diagnostics/etap0_mriscoc_diagnostics.md)** | Zweryfikowane flagi `Cap:`, surowe odpowiedzi `M115`, `M503`, `M420 V`, `G28`/`C35`/`C108` oraz [kopia EEPROM `C10`](diagnostics/backup_eeprom_c10.gco). |
| **[Skrót README pluginu](orca_plugin/README.md)** | Zwięzłe podsumowanie funkcji i szybka instalacja `mrisoc_ender_bridge.py`. |

---

## Architektura systemu

```text
┌───────────────────────────┐        HTTP REST (:80)        ┌──────────────────────────────┐
│   macOS / OrcaSlicer      │ ◄───────────────────────────► │       ESP32-S3-N16R8         │
│                           │   Wi-Fi (ender3v2.local)      │  • ESPAsyncWebServer (:80)   │
│  • Natywny OctoPrint API  │                               │  • PSRAM 8 MB (≤ 6 MB G-code)│
│  • Plugin MRiscoC Panel   │                               │  • LittleFS ~11.87 MB (>6 MB)│
│  • SlicingPipeline (JPG)  │                               │  • OTA dual-slot (2× 2 MB)   │
└───────────────────────────┘                               └──────────────┬───────────────┘
                                                                           │ USB OTG Host
                                                                           │ (GPIO 19 / 20)
                                                                           │ 250000 baud
                                                                           ▼
┌───────────────────────────┐   Kabel USB-A ↔ Micro-USB     ┌──────────────────────────────┐
│   Creality Ender 3 V2     │ ◄───────────────────────────► │   Płytka przelotowa 2-Port   │
│  • Płyta 4.2.2 (CH340G)   │   (wyłącznie GND, D+, D-)     │  • VBUS (+5V) ROZWARTY       │
│  • MRiscoC BLTUBL-MPC     │                               │  • Brak zasilania wstecznego │
└───────────────────────────┘                               └──────────────────────────────┘
```

### Krytyczne zasady sprzętowe

1. **Izolacja `VBUS` (`+5V`):** Linia `+5V` na 2-portowej płytce przelotowej jest fizycznie przerwana po obu stronach. Układ `CH340G` na płycie drukarki nie jest zasilany pasożytniczo z ESP32 — **USB wykrywa drukarkę dopiero po włączeniu głównego zasilacza 24V**.
2. **Rozdział portów ESP32-S3:**
   - Port **UART** służy wyłącznie do zasilania 5V, flashowania (`esptool`) i logów diagnostycznych (`115200` baud).
   - Port **Native USB OTG (`GPIO 19/20`)** jest dedykowany wyłącznie dla trybu **USB Host** (`-DARDUINO_USB_MODE=1`, `-DARDUINO_USB_CDC_ON_BOOT=0`).
3. **Nienaruszalne parametry PlatformIO:** Platforma `pioarduino/platform-espressif32` (`53.03.11`), tryb pamięci `qio_opi`, partycje `partitions_16mb_littlefs.csv`, prędkość drukarki `250000` baud (lub `115200` dla fabrycznego Marlina).

---

## Szybki start

### 1. Przygotowanie sekretów i wgranie firmware (ESP32-S3)

```bash
# 1. Skopiuj szablon i uzupełnij dane Wi-Fi oraz klucz API/OTA
cp include/secrets.h.example include/secrets.h

# 2. Kompilacja projektu (PlatformIO)
pio run -e esp32s3_n16r8_bridge

# 3. Pierwsze wgranie po kablu UART (zapisuje również tablicę partycji 16 MB)
pio run -e esp32s3_n16r8_bridge -t upload

# 4. Kolejne aktualizacje bezprzewodowo przez Wi-Fi OTA
pio run -e esp32s3_n16r8_ota -t upload
```

> Szczegóły konfiguracji oraz opis pliku `scripts/ota_auth.py` znajdziesz w [docs/INFRASTRUCTURE_AND_API.md](docs/INFRASTRUCTURE_AND_API.md).

### 2. Połączenie w OrcaSlicer (natywny OctoPrint)

1. W ustawieniach połączenia drukarki wybierz **Host Type:** `OctoPrint`.
2. **Hostname / IP:** `ender3v2.local` (lub adres IP mostka w sieci lokalnej).
3. **API Key:** dowolny niepusty ciąg (lub klucz z `include/secrets.h`).
4. Kliknij **Test** — poprawna odpowiedź potwierdzi połączenie z mostkiem.

### 3. Instalacja pluginu `MRiscoC Panel` w OrcaSlicer 2.5.2 (macOS)

Skopiuj pojedynczy plik `mrisoc_ender_bridge.py` (OrcaSlicer dopuszcza tylko **jeden** plik `.py` w katalogu pluginu):

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

Pełny przewodnik po instalacji, uprawnieniach i wszystkich 8 zakładkach znajduje się w **[docs/PLUGIN_GUIDE.md](docs/PLUGIN_GUIDE.md)**.

---

## Struktura repozytorium

```text
├── boards/esp32s3_n16r8.json            # Definicja płytki 16 MB QIO Flash + 8 MB OPI PSRAM
├── partitions_16mb_littlefs.csv         # Partycje: 2× 2 MB OTA + ~11.875 MB LittleFS
├── platformio.ini                       # Środowiska esp32s3_n16r8_bridge (UART) oraz _ota (Wi-Fi)
├── scripts/ota_auth.py                  # Automatyczne przekazywanie hasła OTA z include/secrets.h
├── include/
│   ├── config.h                         # Wersja FW, limity PSRAM/LittleFS, BFT (96 B), timeouty
│   ├── secrets.h.example                # Szablon konfiguracji Wi-Fi / API / OTA
│   ├── usb_printer_host.h               # Interfejs USB OTG Host + liczniki błędów RX
│   ├── marlin_bridge.h                  # Kolejka komend, bufor PSRAM/LittleFS, BFT, konsola
│   └── octoprint_api.h                  # Asynchroniczny serwer HTTP (:80) + blokada OTA
├── src/
│   ├── main.cpp                         # LittleFS, Wi-Fi STA, mDNS (ender3v2.local), ArduinoOTA
│   ├── usb_printer_host.cpp             # Sterownik USB Host (Core 0, 16× URB, 16 KB SPSC)
│   ├── marlin_bridge.cpp                # Spooler M28 B1 / ASCII, M20 L/M23/M24/M30/M524, exec
│   └── octoprint_api.cpp                # Endpointy OctoPrint + /api/bridge/* + DASHBOARD_HTML
├── orca_plugin/
│   ├── README.md                        # Skrócony opis pluginu
│   └── mrisoc_ender_bridge/
│       └── mrisoc_ender_bridge.py       # Kompletny plugin OrcaSlicer 2.5.2 (v1.5.0, PL/EN, stdlib)
├── diagnostics/
│   ├── etap0_mriscoc_diagnostics.md     # Surowe logi M115 / M503 / M420 V / C35 z Etapu 0
│   └── backup_eeprom_c10.gco            # Gotowy skrypt przywracania EEPROM w formacie C10
├── docs/
│   ├── PLUGIN_GUIDE.md                  # Instrukcja użytkownika pluginu OrcaSlicer (8 zakładek)
│   ├── INFRASTRUCTURE_AND_API.md        # Architektura sprzętowa, build/OTA i REST API
│   ├── TROUBLESHOOTING.md               # Diagnostyka, FAQ i zasady bezpieczeństwa
│   └── images/                          # Zrzuty ekranu panelu WWW oraz zakładek pluginu
└── test/
    └── test_plugin_stage6.py            # Testy jednostkowe (JPEG, bbox, AML C29 A, pipeline)
```

---

## Testy automatyczne

```bash
python3 test/test_plugin_stage6.py
```

Wszystkie `14/14` testów jednostkowych (dwujęzyczność PL/EN `v1.5.0`, synchronizacja tabeli SD `sdListSeq`, konwersja miniatur `thumbnail_JPG` → `thumbnail`, kalkulacja `MINX..MAXZ`, automatyzacja `ubl_load` / `aml_c29a` / `adaptive_c29`, ochrona przed duplikacją, tryb CLI `--postprocess`) przechodzą zarówno w Pythonie `3.9`, jak i w interpreterze Python `3.12` wbudowanym w OrcaSlicer.

---

## Bezpieczeństwo operacyjne

- **Brak automatycznego `M500`:** Zapis do EEPROM zawsze wymaga świadomego kliknięcia przez użytkownika; przed zmianą kinematyki zalecany jest eksport kopii zapasowej `C10 .gco`.
- **Ochrona PTFE (`C104`):** Przekroczenie `260°C` na fabrycznym hotendzie z rurką PTFE grozi jej degradacją — plugin blokuje i wymaga jawnego potwierdzenia dla temperatur powyżej `260°C`.
- **Wzajemne wykluczanie (`409 Conflict`):** Podczas trwającego transferu na kartę SD lub aktualizacji OTA ręczne komendy i równoległe uploady są bezpiecznie odrzucane kodem HTTP `409`.
