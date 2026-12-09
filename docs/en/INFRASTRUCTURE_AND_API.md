# Infrastructure, Hardware, Build/OTA & HTTP REST API

**Language:** [Polski](../INFRASTRUCTURE_AND_API.md) • **English**

Technical reference for the **ESP32-S3-N16R8** hardware setup, **PlatformIO** configuration, firmware internals (`1.4.1-etap6`), and the port `80` **HTTP REST API**.

← [Back to README](../../README.en.md) • [GitHub Wiki](https://github.com/djnrg/ESP32_Ender_Bridge/wiki/Home-%28EN%29) • [Plugin User Guide](PLUGIN_GUIDE.md) • [Troubleshooting](TROUBLESHOOTING.md)

---

## 1. Hardware Wiring & `VBUS` Isolation

The bridge runs on an **ESP32-S3-N16R8** (16 MB QIO Flash, 8 MB OPI PSRAM) wired to a **Creality Ender 3 V2** (4.2.2 board with `CH340G`, running **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud) through a 2-port USB breakout where `+5V` (`VBUS`) is physically disconnected on both sides.

```text
[5V Power Supply] ══(USB)══> [UART Port: ESP32-S3-N16R8]   (5V power, flashing, 115200 baud logs)
                             [USB OTG Port (GPIO 19/20)]   (USB Host only @ 250000 baud)
                                        │
                                (USB-C ↔ USB-C)
                                        │
                                        ▼
                          ┌───────────────────────────┐
                          │   2-Port USB Breakout     │
                          │   VBUS (+5V) DISCONNECTED │
                          │   GND  ─────────  GND     │
                          │   D+   ─────────  D+      │
                          │   D-   ─────────  D-      │
                          └───────────────────────────┘
                                        │
                              (USB-A ↔ Micro-USB)
                                        │
                                        ▼
                          [Creality Ender 3 V2 (CH340G)]
```

### Non-negotiable hardware constraints
1. **No parasitic back-powering (`VBUS` isolated):** The ESP32-S3 does not power the printer's mainboard or LCD. USB enumeration only happens when the printer's **24V PSU** is turned on.
2. **USB build flags in `platformio.ini`:** Keep `-DARDUINO_USB_MODE=1` and `-DARDUINO_USB_CDC_ON_BOOT=0`. Setting `CDC_ON_BOOT=1` breaks USB Host mode.
3. **Platform & memory:** `pioarduino/platform-espressif32` (`53.03.11`), custom board `boards/esp32s3_n16r8.json`, `qio_opi` memory mode, and `-DBOARD_HAS_PSRAM`.
4. **No MeatPack:** MRiscoC reports `Cap:MEATPACK:0`, so MeatPack compression is permanently excluded.

---

## 2. 16 MB Partition Table & Hybrid Spooler

[`partitions_16mb_littlefs.csv`](../../partitions_16mb_littlefs.csv) maps the full `16 MB` (`0x1000000`) Flash:

| Partition | Type / SubType | Offset | Size | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `nvs` | `data / nvs` | `0x9000` | `20 KB` | Wi-Fi & NVS storage |
| `otadata` | `data / ota` | `0xe000` | `8 KB` | Active OTA slot selector |
| `app0` | `app / ota_0` | `0x10000` | `2 MB` | Firmware slot A |
| `app1` | `app / ota_1` | `0x210000` | `2 MB` | Firmware slot B (dual-slot OTA) |
| `spiffs` | `data / spiffs` | `0x410000` | `~11.875 MB` | **LittleFS** spool partition for G-code `> 6 MB` |
| `coredump` | `data / coredump` | `0xFF0000` | `64 KB` | Crash coredumps |

### Hybrid G-code Spooler (`GcodeSource`)
- **Files `≤ 6 MB`:** Held completely in **8 MB OPI PSRAM** (`PSRAM_STREAM_BUFFER_BYTES = 6 * 1024 * 1024`). Zero Flash writes.
- **Files `> 6 MB`:** Streamed to `/spool.gcode` on **LittleFS** (enforcing a `64 KB` safety margin; returns HTTP `413` if too large). During SD transfer, `MarlinBridge` reads via a static `4 KB` read-ahead buffer plus a quiet-window PSRAM prebuffer, and deletes `/spool.gcode` once `M29` / `CONTROL::CLOSE` completes.

---

## 3. USB Host, `MarlinBridge`, and `BFT (M28 B1)`

### USB OTG Host (`src/usb_printer_host.cpp`)
- `usbDaemonTask` (`prio=20`) and `usbClientTask` (`prio=19`) run pinned on **Core 0** (`stack=6144`), above LwIP, preventing `CH340G` FIFO overruns during `250000` baud `M503` bursts.
- Uses `16×` concurrent `Bulk IN` URBs and a lock-free `16384 B` SPSC RX ring buffer.
- Exposes `usbRxDrop` and `usbRxErr` in `/api/bridge/status`.

### Command Engine & Console (`src/marlin_bridge.cpp`)
- 32-slot FIFO command queue.
- Long commands (`G27`, `G28`, `G29`, `G30`, `G35`, `C35`, `M48`, `M109`, `M190`, `M303`, `M306`, `M400`) run with a `180 s` default timeout (overridable up to `1200 s` via `timeoutMs`), refreshed on every `busy: processing`, `busy: paused`, or progress line while pausing periodic `M105` polls.
- PSRAM console ring buffer: `128` entries × `128 B` (filters cyclic `M105` / `ok T:...` traffic by default).
- `10 × 64 KB` PSRAM pool for async `/api/bridge/exec` transactions (captures multiline output until `ok` or `Error:`).

### Binary File Transfer (`M28 B1`) vs ASCII (`M28`)
- On USB connect, the bridge probes `M115` for `Cap:BINARY_FILE_TRANSFER:1` and `Cap:PROUI_AML:1`.
- In **BFT (`M28 B1`)** mode, raw bytes are sent in `96 B` Fletcher-16 frames (`ss0,96,1`, `rs<N>` recovery, `CONTROL::CLOSE` exit) at `~12.1–12.6 KB/s` with `0` resends, preserving LCD JPEG thumbnails 1:1.
- In **ASCII** mode, it uses `SD_MAX_IN_FLIGHT_BYTES = 120`, `SD_MAX_IN_FLIGHT_LINES = 4`, and a `32`-line history buffer for `Resend:` recovery.
- After `print=0` uploads finish, `SD_REFRESHING` sends `M21` so the Ender 3 V2 LCD refreshes its SD menu.

---

## 4. Build, Secrets & Wi-Fi OTA

### Secrets (`include/secrets.h`)
Copy [`include/secrets.h.example`](../../include/secrets.h.example) to `include/secrets.h` (gitignored):

```cpp
#pragma once
#define WIFI_SSID        "YourWiFiSSID"
#define WIFI_PASS        "YourWiFiPassword"
#define OCTOPRINT_API_KEY "YourSecretKey"
// Optional (defaults to OCTOPRINT_API_KEY):
// #define OTA_PASSWORD     "YourOTAPassword"
```

### PlatformIO Commands

```bash
# Build firmware
pio run -e esp32s3_n16r8_bridge

# Upload over UART (460800 baud)
pio run -e esp32s3_n16r8_bridge -t upload

# Upload over Wi-Fi OTA (password injected by scripts/ota_auth.py)
pio run -e esp32s3_n16r8_ota -t upload

# UART serial monitor (115200 baud)
pio device monitor -b 115200
```

### Built-in Emergency Web Dashboard (`GET /`)

A lightweight (`~5 KB` in `PROGMEM`) web UI served at `http://ender3v2.local/` with live temperatures, USB/BFT/LittleFS status, quick buttons (`G28`, PLA preheat, heaters off, `M84`, `C35`, `C108`, `Anuluj druk (M524)`), manual G-code input, and an **HTTP OTA** upload form (`POST /api/bridge/ota`).

![ESP32-S3 Built-in Web Dashboard](../images/esp32_dashboard.png)

---

## 5. HTTP REST API Reference (Port `80`)

All routes run on a single non-blocking `ESPAsyncWebServer` instance on port `80`.

### OctoPrint Compatibility

| Method | Path | Behavior |
| :--- | :--- | :--- |
| `GET` | `/` | Built-in web dashboard (`DASHBOARD_HTML`). |
| `GET` | `/api/version` | Returns `api: "0.1"` and `server: "1.4.1-etap6"` for OrcaSlicer's connection test. |
| `GET` | `/api/printer` | Printer state and `tool0` / `bed` temperatures (`operational`/`printing`/`ready`). |
| `GET` | `/api/job` | Current job status in OctoPrint format. |
| `POST` | `/api/printer/command` | Queues G/M/C commands (`{"command": "..."}` or `{"commands": [...]}`). Returns `204` (`409` during SD transfer or OTA). |
| `POST` | `/api/files/local` | Multipart `.gcode` / `.gco` upload with optional `print=true`. Routes `≤ 6 MB` to PSRAM and `> 6 MB` to LittleFS (`409` if busy, `413` if out of space). |
| `GET` | `/api/files` | Printer SD file list (`M20 L`, filtered to `.gcode`/`.gco`, excluding hidden files). |
| `DELETE` | `/api/files/local/<name>` | Deletes a file from the printer's SD card (`M30`). |
| `DELETE` | `/api/files/sdcard/<name>` | Alias for deleting a file from the printer's SD card (`M30`). |

### Bridge Extensions (`/api/bridge/*`)

| Method | Path | Behavior |
| :--- | :--- | :--- |
| `GET` | `/api/bridge/status` | Full JSON telemetry: `connected`, `sdBusy`, `sdProgress`, `sdTotal`, `spoolSource`, `lastSpoolSource`, `transferMode`, `lastTransferMode`, `bftDetected`, `bftSupported`, `bftEnabled`, `amlSupported`, `sdFilesCount`, `sdListSeq`, `sdRefreshing`, `sdMediaPresent`, `hotendActual/Target`, `bedActual/Target`, `freePsram`, `fsTotal`, `fsFree`, `fwVersion`, `wifiRssi`, `uptimeMs`, `resendTotal`, `lastResendCount`, `lastTransferBytes`, `lastTransferMs`, `lastTransferKbps`, `usbRxDrop`, `usbRxErr`, `lastError`. |
| `POST` | `/api/bridge/bft` | Enables or disables `M28 B1` binary transfer (`{"enabled": true/false}`). Returns `409` during SD transfer or OTA. |
| `GET` | `/api/bridge/sd/files` | SD file list with `name`, `path`, `shortPath`, `size`, and `dir` fields. |
| `POST` | `/api/bridge/sd/refresh` | Refreshes the SD file list (`M21` + `M20 L`). |
| `POST` | `/api/bridge/sd/print` | Starts an SD print (`M23 <path>` + `M24`). |
| `POST` | `/api/bridge/sd/cancel` | Cancels an active SD print via `M524` (preempting `M105`). |
| `POST` | `/api/bridge/exec` | Queues a command (`M503`, `M420 V`, `G28`, `C35`, etc.) with optional `timeoutMs`; returns `{"id": N, "state": "queued"}` (`409` if busy). |
| `GET` | `/api/bridge/exec?id=N` | Returns transaction state (`queued`, `running`, `done`, `timeout`, `error`) and `output` lines (streamed live while `running`). |
| `GET` | `/api/bridge/console?since=N` | Incremental console log (`seq`, `tsMs`, `dir`, `text`). Pass `all=1` to include cyclic `M105` lines. |
| `POST` | `/api/bridge/console` | Queues a single command from the console. |
| `POST` | `/api/bridge/ota` | HTTP firmware `.bin` upload (`<Update.h>`). Returns `409` during SD transfer or an active OTA. |
