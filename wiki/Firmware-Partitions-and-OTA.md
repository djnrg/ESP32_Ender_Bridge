# Firmware, 16 MB Partition Table & Wi-Fi OTA

**Language:** [Polski](Firmware-Partycje-i-OTA) • **English**

← [Quick Start & Hardware](Quick-Start-and-Hardware) • [BFT Protocol & Spooling](BFT-Protocol-and-Spooling) →

---

## 1. Platform & `platformio.ini` Configuration

The firmware targets the custom board definition [`boards/esp32s3_n16r8.json`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/boards/esp32s3_n16r8.json) on **`pioarduino/platform-espressif32` release `53.03.11`** (ESP-IDF 5.3 / Arduino 3.1), verified for reliable `CH340G` USB OTG Host enumeration.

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

> **Warning:** Keep `board_build.arduino.memory_type = qio_opi` (changing it causes boot-looping on N16R8 modules) and `-DARDUINO_USB_CDC_ON_BOOT=0` (setting it to `1` breaks USB OTG Host).

---

## 2. 16 MB Partition Table (`partitions_16mb_littlefs.csv`)

[`partitions_16mb_littlefs.csv`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/partitions_16mb_littlefs.csv) maps the full `16 MB` (`0x1000000`) Flash:

| Partition | Type / SubType | Offset | Size | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `nvs` | `data / nvs` | `0x9000` | `20 KB` | Wi-Fi & NVS storage |
| `otadata` | `data / ota` | `0xe000` | `8 KB` | Active OTA slot selector |
| `app0` | `app / ota_0` | `0x10000` | `2 MB` | Firmware slot A |
| `app1` | `app / ota_1` | `0x210000` | `2 MB` | Firmware slot B (dual-slot OTA) |
| `spiffs` | `data / spiffs` | `0x410000` | `~11.875 MB` | **LittleFS** spool partition for G-code `> 6 MB` |
| `coredump` | `data / coredump` | `0xFF0000` | `64 KB` | Crash coredumps |

---

## 3. Key Runtime Constants (`include/config.h`)

Current firmware release: **`1.4.1-etap6`** (tag `v1.4.1`):

| Constant | Value | Description |
| :--- | :--- | :--- |
| `FW_VERSION` | `"1.4.1-etap6"` | Reported by `/api/version` and `/api/bridge/status`. |
| `HTTP_UPLOAD_RX_TIMEOUT_S` | `60` s | RX inactivity timeout for long HTTP uploads (`/api/files/local` and `/api/bridge/ota`). |
| `PRINTER_USB_BAUD` | `250000` | USB Host baud rate for MRiscoC (`115200` for stock Marlin). |
| `DEBUG_SERIAL_BAUD` | `115200` | UART debug console baud rate. |
| `TEMP_POLL_INTERVAL_MS` | `2500` ms | Periodic `M105` polling interval (paused during long commands and uploads). |
| `MARLIN_OK_TIMEOUT_MS` | `10000` ms | Default `ok` timeout for standard commands. |
| `MARLIN_LONG_CMD_TIMEOUT_MS` | `180000` ms | Default timeout for long commands (`G28`, `G29`, `C35`, `M48`, `M303`, `M306`, etc.; overridable up to `1200 s` via `timeoutMs`). |
| `PSRAM_STREAM_BUFFER_BYTES` | `6 MB` | Threshold below which G-code stays purely in PSRAM. |
| `LITTLEFS_SAFETY_MARGIN_BYTES` | `64 KB` | Free-space safety margin for `/spool.gcode` in LittleFS. |
| `BFT_CHUNK_MAX_BYTES` | `96` B | BFT frame payload (`10 B` header + `96 B` = `106 B < 128 B` STM32 RX buffer). |

---

## 4. Dual Wi-Fi OTA Updates

### Option A — `ArduinoOTA` via PlatformIO (recommended)

[`scripts/ota_auth.py`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/scripts/ota_auth.py) automatically reads `OTA_PASSWORD` (falling back to `OCTOPRINT_API_KEY`) from `include/secrets.h` and injects `--auth` into `espota`:

```bash
pio run -e esp32s3_n16r8_ota -t upload
```

If mDNS `ender3v2.local` is unavailable, override with the bridge's IP address:

```bash
pio run -e esp32s3_n16r8_ota -t upload --upload-port 192.168.0.205
```

### Option B — `HTTP OTA` from Browser or `curl`

1. Build the binary: `pio run -e esp32s3_n16r8_bridge` → `.pio/build/esp32s3_n16r8_bridge/firmware.bin`.
2. Open `http://ender3v2.local/`, select `firmware.bin` in the **HTTP OTA** form and upload—or use `curl`:

```bash
curl -X POST -F "firmware=@.pio/build/esp32s3_n16r8_bridge/firmware.bin" \
     http://ender3v2.local/api/bridge/ota
```

### Mutual Exclusion Guard (`409 Conflict`)

- Starting OTA while an SD file transfer is in progress returns **`409 Conflict`**.
- While any OTA update (HTTP or `ArduinoOTA`) is active, concurrent G-code uploads, `/api/printer/command`, and `/api/bridge/exec` are rejected with **`409 Conflict`**.

---

## 5. Built-in Emergency Web Dashboard (`GET /`)

A lightweight (`~5 KB` in `PROGMEM`) web UI served directly by the ESP32-S3 with zero external assets:

- Live telemetry: USB status, hotend/bed temperatures, BFT status, free PSRAM/LittleFS, `Resend` and `USB Drop/Err` counters.
- Quick action buttons: **`G28`**, PLA preheat, heaters off, **`M84`**, **`C35`** (LCD Bed Tramming), **`C108`** (dismiss LCD prompt), and **`Anuluj druk (M524)`** (cancel print).
- Manual G/M/T/C command box and **HTTP OTA** upload form.

![ESP32-S3 Built-in Web Dashboard](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/esp32_dashboard.png)
