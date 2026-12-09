# Firmware, Tablica Partycji 16 MB i Wi-Fi OTA

**Język:** **Polski** • [English](Firmware-Partitions-and-OTA)

← [Szybki start i sprzęt](Szybki-Start-i-Sprzet) • [Protokół BFT i buforowanie](Protokol-BFT-i-Buforowanie) →

---

## 1. Parametry platformy i `platformio.ini`

Projekt używa niestandardowej definicji płytki [`boards/esp32s3_n16r8.json`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/boards/esp32s3_n16r8.json) oraz platformy **`pioarduino/platform-espressif32` w wersji `53.03.11`** (ESP-IDF 5.3 / Arduino 3.1), zweryfikowanej pod kątem niezawodnej enumeracji `CH340G` w trybie USB OTG Host.

```ini
[env:esp32s3_n16r8_bridge]
platform = https://github.com/pioarduino/platform-espressif32/releases/download/53.03.11/platform-espressif32.zip
board = esp32s3_n16r8
framework = arduino

board_build.partitions = partitions_16mb_littlefs.csv
board_build.filesystem = littlefs
board_build.arduino.memory_type = qio_opi
board_build.flash_mode = qio

monitor_speed = 115200
upload_speed = 460800

build_flags =
    -DBOARD_HAS_PSRAM
    -DARDUINO_USB_MODE=1
    -DARDUINO_USB_CDC_ON_BOOT=0
    -DCORE_DEBUG_LEVEL=1

[env:esp32s3_n16r8_ota]
extends = env:esp32s3_n16r8_bridge
upload_protocol = espota
upload_port = ender3v2.local
extra_scripts = post:scripts/ota_auth.py
```

> **Uwaga:** Nie zmieniaj `board_build.arduino.memory_type = qio_opi` (zmiana powoduje boot-loop na modułach N16R8) ani `-DARDUINO_USB_CDC_ON_BOOT=0` (zmiana na `1` wyłącza USB Host).

---

## 2. Tablica partycji 16 MB (`partitions_16mb_littlefs.csv`)

Plik [`partitions_16mb_littlefs.csv`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/partitions_16mb_littlefs.csv) zagospodarowuje pełne `16 MB` (`0x1000000`) pamięci Flash:

| Partycja | Typ / Podtyp | Offset | Rozmiar | Przeznaczenie |
| :--- | :--- | :--- | :--- | :--- |
| `nvs` | `data / nvs` | `0x9000` | `20 KB` | Konfiguracja NVS / Wi-Fi |
| `otadata` | `data / ota` | `0xe000` | `8 KB` | Wskaźnik aktywnego slotu OTA |
| `app0` | `app / ota_0` | `0x10000` | `2 MB` | Slot firmware A |
| `app1` | `app / ota_1` | `0x210000` | `2 MB` | Slot firmware B (bezpieczne dual-slot OTA) |
| `spiffs` | `data / spiffs` | `0x410000` | `~11.875 MB` | System plików **LittleFS** dla G-code `> 6 MB` |
| `coredump` | `data / coredump` | `0xFF0000` | `64 KB` | Zrzuty awaryjne |

---

## 3. Kluczowe stałe konfiguracyjne (`include/config.h`)

Aktualna wersja firmware to **`1.4.1-etap6`** (tag `v1.4.1`):

| Stała | Wartość | Opis |
| :--- | :--- | :--- |
| `FW_VERSION` | `"1.4.1-etap6"` | Wersja raportowana przez `/api/version` i `/api/bridge/status`. |
| `HTTP_UPLOAD_RX_TIMEOUT_S` | `60` s | Timeout bezczynności RX dla długich uploadów `/api/files/local` i `/api/bridge/ota`. |
| `PRINTER_USB_BAUD` | `250000` | Prędkość USB Host dla MRiscoC (`115200` dla fabrycznego Marlina). |
| `DEBUG_SERIAL_BAUD` | `115200` | Prędkość konsoli debugowej na porcie UART. |
| `TEMP_POLL_INTERVAL_MS` | `2500` ms | Interwał cyklicznych zapytań `M105` (wstrzymywany przy długich komendach i uploadach). |
| `MARLIN_OK_TIMEOUT_MS` | `10000` ms | Domyślny timeout oczekiwania na `ok` dla standardowych komend. |
| `MARLIN_LONG_CMD_TIMEOUT_MS` | `180000` ms | Timeout dla komend długich (`G28`, `G29`, `C35`, `M48`, `M303`, `M306` itd.; maks. `1200 s` przez `timeoutMs`). |
| `PSRAM_STREAM_BUFFER_BYTES` | `6 MB` | Próg, do którego pliki G-code pozostają wyłącznie w PSRAM. |
| `LITTLEFS_SAFETY_MARGIN_BYTES` | `64 KB` | Rezerwa bezpieczeństwa dla bufora `/spool.gcode` w LittleFS. |
| `BFT_CHUNK_MAX_BYTES` | `96` B | Rozmiar payloadu ramki BFT (`10 B` nagłówka + `96 B` = `106 B < 128 B` RX STM32). |

---

## 4. Podwójne aktualizacje Wi-Fi OTA

### Metoda A — `ArduinoOTA` przez PlatformIO (zalecana)

Skrypt [`scripts/ota_auth.py`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/scripts/ota_auth.py) automatycznie wczytuje `OTA_PASSWORD` (lub `OCTOPRINT_API_KEY`) z `include/secrets.h` i przekazuje flagę `--auth` do `espota`:

```bash
pio run -e esp32s3_n16r8_ota -t upload
```

Jeśli mDNS `ender3v2.local` jest niedostępny w sieci, nadpisz port docelowy adresem IP:

```bash
pio run -e esp32s3_n16r8_ota -t upload --upload-port 192.168.0.205
```

### Metoda B — `HTTP OTA` z przeglądarki lub `curl`

1. Zbuduj plik binarny: `pio run -e esp32s3_n16r8_bridge` → `.pio/build/esp32s3_n16r8_bridge/firmware.bin`.
2. Otwórz wbudowany panel WWW `http://ender3v2.local/`, wybierz plik `firmware.bin` w sekcji **Aktualizacja Firmware (HTTP OTA)** i kliknij **Wgraj OTA**, **lub** użyj `curl`:

```bash
curl -X POST -F "firmware=@.pio/build/esp32s3_n16r8_bridge/firmware.bin" \
     http://ender3v2.local/api/bridge/ota
```

### Ochrona wzajemnego wykluczania (`409 Conflict`)

- Próba uruchomienia OTA podczas aktywnego transferu pliku na kartę SD drukarki zostaje odrzucona kodem **`409 Conflict`**.
- Podczas aktywnego OTA (HTTP lub `ArduinoOTA`) blokowane są równoległe uploady G-code, komendy `/api/printer/command` oraz `/api/bridge/exec` (`409 Conflict`).

---

## 5. Wbudowany panel WWW (`GET /`)

Ultralekki panel awaryjny (`~5 KB` w pamięci `PROGMEM`) działający bezpośrednio z ESP32-S3 bez żadnych zależności zewnętrznych:

- Telemetria na żywo: stan USB, temperatury dyszy i stołu, status BFT, wolny PSRAM i LittleFS, `Resend` i `USB Drop/Err`.
- Szybkie przyciski: **`G28`**, grzanie PLA, wyłączenie grzałek, **`M84`**, **`C35`** (Bed Tramming LCD), **`C108`** (zamknięcie monitu LCD) oraz **`Anuluj druk (M524)`**.
- Pole ręcznego wysyłania komend G/M/T/C oraz formularz aktualizacji **HTTP OTA**.

![Wbudowany panel WWW ESP32-S3](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/esp32_dashboard.png)
