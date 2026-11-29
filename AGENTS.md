# AGENTS.md — ESP32-S3 Ender 3 V2 Bridge

This document defines the architecture, hardware constraints, safety rules, and pending implementation roadmap for **ESP32_Ender_Bridge** (`Plan_Wdrozenia_ESP32_S3_Ender3.md` v1.1).

---

## 1. Project Overview & Scope

- **Goal:** Autonomous Wi-Fi ↔ USB OTG Host bridge on **ESP32-S3-N16R8** allowing **OrcaSlicer 2.5.2** (macOS, both native OctoPrint upload/print and the planned Python `MRiscoC Panel` plugin) and a minimal built-in web dashboard (`GET /`) to control and print to a **Creality Ender 3 V2** (**BLTouch + Dual-Z + MRiscoC** `mriscoc/Ender3V2S1` @ **250000 baud**; `115200` for stock Marlin) over a single asynchronous HTTP REST API on port `80`.
- **Architecture Principle:** Keep the ESP32-S3 firmware as a lightweight, deterministic communication and SD-spooling bridge. Heavy UI, `M420 V`/`M503` parsing, and calibration workflows live in the **OrcaSlicer 2.5.2 Python plugin** (`orca_plugin/`), while the 16 MB Flash is reserved for dual-slot OTA (`2 x 2 MB`) and LittleFS spooling (`~11.875 MB`) for G-code files `> 6 MB`.
- **Active Roadmap Entry Point:** Start from **Stage 0** in [Plan_Wdrozenia_ESP32_S3_Ender3.md](file:///Users/macmini/Documents/PlatformIO/Projects/ESP32_Ender_Bridge/Plan_Wdrozenia_ESP32_S3_Ender3.md) (Stages 0–6 are pending).

---

## 2. Critical Hardware, Platform & Protocol Constraints

Do not violate these rules when modifying firmware, `platformio.ini`, or tooling:

1. **2-Port USB Breakout with Isolated `VBUS`:**
   - `+5V` (`VBUS`) is physically disconnected on both sides of the breakout; only `GND`, `D+`, and `D-` are connected (consistent with MRiscoC OctoPrint Wiki guidance).
   - The printer's CH340G is **not** parasitically powered by ESP32-S3. **USB enumeration only happens when the Ender 3 V2's 24V PSU is turned ON.**
2. **ESP32-S3 Port Separation & Build Flags:**
   - **UART port:** 5V power, `esptool` flashing, and `Serial` debug logs (`115200` baud).
   - **Native USB OTG port (GPIO 19 / GPIO 20):** Dedicated exclusively to **USB Host**.
   - Keep `-DARDUINO_USB_MODE=1` and `-DARDUINO_USB_CDC_ON_BOOT=0` in `platformio.ini`. Enabling CDC on boot (`1`) breaks USB Host.
3. **Platform, Memory & Serial Rate (`platformio.ini` & `boards/esp32s3_n16r8.json`):**
   - Keep `pioarduino/platform-espressif32` release `53.03.11` (ESP-IDF 5.3 / Arduino 3.1) for reliable CH340G USB Host enumeration.
   - Keep `qio_opi` memory type + `-DBOARD_HAS_PSRAM` for 16 MB QIO Flash + 8 MB OPI PSRAM. Changing `memory_type` causes boot-looping.
   - Printer USB baud rate is `250000` (`BridgeConfig::PRINTER_USB_BAUD` in `include/config.h`), matching MRiscoC's recommended OctoPrint baud rate.
4. **Explicit Non-Goals (Do Not Reintroduce):**
   - **No GPIO `Serial1` bridge** — keep native USB OTG Host (`GPIO 19/20`).
   - **No blocking TCP `:8899` server** — keep the single non-blocking `ESPAsyncWebServer` on port `80`.
   - **No SPIFFS** — use **LittleFS** (`partitions_16mb_littlefs.csv`, Stage 1+), and only for files `> 6 MB`.
   - **No live G-code streaming without printer SD card** — always spool and print autonomously from the printer's SD card (`M28`/`M29` → `M23`/`M24`, cancel via `M524`).
   - **No MeatPack compression** — officially incompatible with MRiscoC.
5. **Secrets:**
   - Wi-Fi credentials and API key live in `include/secrets.h` (gitignored). `src/main.cpp` falls back to `include/secrets.h.example` with a `#warning` if `secrets.h` is missing. Never commit `include/secrets.h`.

---

## 3. Repository Layout & Runtime Invariants

```text
├── boards/esp32s3_n16r8.json            # Custom 16MB QIO Flash + 8MB OPI PSRAM board definition
├── platformio.ini                       # Env: esp32s3_n16r8_bridge (pioarduino 53.03.11)
├── Plan_Wdrozenia_ESP32_S3_Ender3.md    # 7-stage implementation plan v1.1 (ESP32 + MRiscoC + OrcaSlicer)
├── include/
│   ├── config.h                         # Baud rates (250000 printer / 115200 debug), polling, timeouts, PSRAM
│   ├── secrets.h.example                # Template for WIFI_SSID, WIFI_PASS, OCTOPRINT_API_KEY
│   ├── usb_printer_host.h               # UsbPrinterHost interface
│   ├── marlin_bridge.h                  # MarlinBridge, PrinterTemperatures, BridgeUploadState
│   └── octoprint_api.h                  # OctoPrintApiServer interface
└── src/
    ├── main.cpp                         # Wi-Fi STA, mDNS (ender3v2.local), adaptive loop() yielding
    ├── usb_printer_host.cpp             # ESP-IDF usb_host driver (Core 0), CH340G/CP210x/CDC-ACM
    ├── marlin_bridge.cpp                # 6MB PSRAM buffer, M105 polling, pipelined M28/M29 SD stream
    └── octoprint_api.cpp                # AsyncWebServer (:80) OctoPrint API + minimal web UI
```

### Planned File Additions
- **Stage 1:** `partitions_16mb_littlefs.csv` (`ota_0` 2 MB, `ota_1` 2 MB, LittleFS `~11.875 MB`) + `[env:esp32s3_n16r8_ota]` in `platformio.ini`.
- **Stage 3–4:** `orca_plugin/` (versioned OrcaSlicer 2.5.2 Python plugin, deployed to `~/Library/Application Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/`).

### Key Invariants (Do Not Break)
- **USB Host (`src/usb_printer_host.cpp`):** `usbDaemonTask` and `usbClientTask` run pinned to **Core 0** (`stack=6144`, `prio=5`) with `USB_WRAP.otg_conf` clocks forced on. Do not alter the Core 0 isolation or USB driver rewrite during Stages 1–6.
- **SD Streaming Window (`src/marlin_bridge.cpp`):** `SD_MAX_IN_FLIGHT_BYTES = 56`, `SD_MAX_IN_FLIGHT_LINES = 3`, `SD_TX_BATCH_MAX = 240`, `SD_HISTORY_SLOTS = 16`, and 20 ms `Resend:` RX drain delay are tuned for Marlin's 64B/128B serial RX buffer during SD writes. **Do not increase window limits without hardware re-verification.**
- **Existing OctoPrint Compatibility (`src/octoprint_api.cpp`):** Keep `GET /` (`DASHBOARD_HTML` ~4–5 KB in `PROGMEM`), `GET /api/version`, `GET /api/printer`, `GET /api/job`, `POST /api/printer/command`, `POST /api/files/local`, and `GET /api/bridge/status` working across every stage.
- **Planned HTTP Endpoints (Non-Blocking on `ESPAsyncWebServer` `:80`):**
  - **Stage 1:** `POST /api/bridge/ota` (`<Update.h>`, `409` during SD transfer); extend `GET /api/bridge/status` with `fsTotal`, `fsFree`, `fwVersion`.
  - **Stage 2:** `POST` / `GET /api/bridge/exec` (transactional multiline capture until `ok` / `Error:`), `GET /api/bridge/console?since=N` (128-slot PSRAM ring buffer); return `409 Conflict` on `/api/bridge/exec` and `/api/printer/command` while `uploadState != IDLE`.
  - **Stage 4:** Add emergency `C35` and `C108` buttons + OTA upload form to `DASHBOARD_HTML`.
  - **Stage 5:** `GET /api/files` & `GET /api/bridge/sd/files` (`M20 L` / `M20`), `POST /api/bridge/sd/print` (`M23` + `M24`), `POST /api/bridge/sd/cancel` (`M524`), `DELETE /api/files/local/<name>` (`M30`); extend `POST /api/files/local` to route `≤ 6 MB` to PSRAM and `> 6 MB` to LittleFS (`/spool.gcode`).

---

## 4. Build, Flash & Monitor Commands

Use PlatformIO (`pio` / `~/.platformio/penv/bin/pio`):

```bash
# Build firmware
pio run -e esp32s3_n16r8_bridge

# Upload firmware over UART port (required once more in Stage 1 for new partition table)
pio run -e esp32s3_n16r8_bridge -t upload

# Upload firmware over Wi-Fi OTA (available after Stage 1)
pio run -e esp32s3_n16r8_ota -t upload

# Serial monitor (115200 baud on UART debug port)
pio device monitor -b 115200
```

> **Note:** Check if `pio` is in `$PATH` or at `~/.platformio/penv/bin/pio` before running commands.

---

## 5. Coding Conventions, Safety Rules & API Constraints

- **Language:** Code identifiers, commit messages, and documentation may be in English, while serial logs (`[USB]`, `[MARLIN]`, `[SD]`, `[WIFI]`, `[HTTP]`), firmware comments, and the web UI (`DASHBOARD_HTML`) are in **Polish** (ASCII without diacritics in logs/comments). Keep this consistent.
- **Heap & Allocation Discipline:** Avoid `Arduino String` allocations inside hot loops (especially `processSdTransfer()`, console ring buffer, LittleFS read-ahead, and USB RX/TX paths). Prefer fixed `char[]` buffers and PSRAM (`ps_malloc`) for large data.
- **Flash Wear Protection:** Files `≤ 6 MB` must stay strictly in PSRAM (zero Flash writes). LittleFS (`/spool.gcode`, deleted after `M29`) is used only for files `> 6 MB`.
- **Single-Upload & Mutual Exclusion:** `MarlinBridge` holds one 6 MB PSRAM buffer and `octoprint_api.cpp` tracks upload state in file-scope globals (`g_uploadFilename`, `g_uploadStartPrint`, `g_uploadOk`). Reject concurrent uploads, `/api/bridge/exec`, `/api/printer/command`, and `/api/bridge/ota` (`409 Conflict`) while `uploadState != IDLE`; reject HTTP uploads while OTA is active.
- **Thread Safety:** `OctoPrintApiServer` callbacks run in the `AsyncTCP` task context, `MarlinBridge::update()` and `UsbPrinterHost::poll()` run in `loop()` (Core 1), and USB callbacks run on Core 0. Protect shared state (queues, console ring buffer, exec transactions) with FreeRTOS mutexes/semaphores or atomics — never block `AsyncTCP`.
- **Verified MRiscoC (`mriscoc/Ender3V2S1`) Command Rules:**
  - `C10 ` (with mandatory trailing space) marks a `.gco` file as a configuration script.
  - `C100 X_ Y_ Z_` and `C101 X_ Y_ Z_` include `Z` (critical for Dual-Z); `C102 X_ Y_` sets printable bed size inside `C101`.
  - `C125 X_ Y_ Z_` + `G27 P2` requires prior `G28` (avoid `'Head cannot be parked'`).
  - `C35` runs the ProUI Bed Tramming Wizard (after `G28`); `C108` dismisses waiting LCD prompts.
  - `C29 L_ R_ F_ B_ T_ N_ X_ Y_` (and `C29 A` for AML 2.0) configures mesh margins/density/bed temp; `M851 X_ Y_ Z_`, `C851 S_ M_`, `M48 [P_ V_]` handle BLTouch calibration/repeatability.
  - `M503` outputs active `C`-codes in MRiscoC; **never auto-execute `M500`** — EEPROM saves must require explicit user confirmation and a `C10 ` backup first.
  - `C104 U1 T_` unlocks hotend max temp — **must guard with PTFE thermal warning** (`≤ 260°C` for stock PTFE-lined hotend; PCTG prints at `255/85°C`).
  - `M524` is the preferred clean SD print cancel command in MRiscoC (rather than `M25` alone).
- **OrcaSlicer 2.5.2 Plugin API Rules (Stages 3–6):**
  - Use PEP 723 header with `dependencies = []` (no external Python packages), `@orca.plugin`, and `orca.request_permissions(network=["http://*"], threading=True)` (never `network_socket`).
  - UI bridge uses `self.post_message(payload)` and `orca.onMessage(cb)` / `orca.postMessage(obj)`; HTTP calls via `urllib.request` in `daemon=True` worker threads.
  - Explicitly permit `G`, `M`, `T`, and `C` command prefixes in the console.
  - For LCD previews (Stage 6 optional), use **JPEG** (`230x180/JPG`, `< 20 KB`) — never PNG — and only if Stage 0 `M115` confirms `BINARY_FILE_TRANSFER` (`M28 B1`).

---

## 6. Pending Implementation Roadmap (`Plan_Wdrozenia_ESP32_S3_Ender3.md`)

- **Stage 0 — MRiscoC Hardware Diagnostics (No code changes):** Run `M115` (check `CAP:` flags: `AUTOLEVEL`, `BINARY_FILE_TRANSFER`, `HOST_ACTION_COMMANDS`, `EXTENDED_M20`), `M503`, `M420 V`, and `C35` on the physical Ender 3 V2; save full `M503` dump as a `C10 ` backup.
- **Stage 1 — 16 MB Partition Table & Wi-Fi OTA (Last UART flash):** Add `partitions_16mb_littlefs.csv` (`2 x 2 MB` OTA + `~11.875 MB` LittleFS), `LittleFS.begin(true)`, `ArduinoOTA`, `POST /api/bridge/ota`, `[env:esp32s3_n16r8_ota]`, and `fsTotal`/`fsFree`/`fwVersion` in `/api/bridge/status`.
- **Stage 2 — Multiline Command Engine & Console (`MarlinBridge`):** Handle `busy: processing` / `busy: paused` (reset timeout, up to 180s for `G28`/`G29`/`C35`/`G27`/`M48`/`M109`/`M190`, pause `M105` during busy), 128-entry PSRAM console ring buffer (`GET /api/bridge/console?since=N`), and async command transactions (`POST` / `GET /api/bridge/exec`), returning `409` during SD transfer.
- **Stage 3 — OrcaSlicer 2.5.2 Plugin v1.0 (`MRiscoC Panel`):** HTTP client (`http://ender3v2.local` / IP), live telemetry, filament presets (PLA `205/60`, PETG `235/80`, PCTG `255/85`, TPU-87A `225/50`, Cooldown `0/0`), quick actions (`G28`, `M84`, `M115`, `C108`), G/M/T/C console, and `ScriptPluginCapabilityBase` quick action.
- **Stage 4 — MRiscoC Calibration Tools in Plugin (+ Web `C35`/`C108`):** `<canvas>` mesh heatmap (`M420 V` / `G29 T` for ABL & UBL) + `C29`, BLTouch `M48` + `M851`/`C851`, step-by-step `C35` tramming wizard, `M503`-populated `C100–C102` / `C125` + `G27 P2` configurator, `C10 ` backup export, explicit `M500`, and emergency `C35`/`C108` buttons in `DASHBOARD_HTML`.
- **Stage 5 — Printer SD Management & Hybrid PSRAM/LittleFS Spooler:** Add `M20`/`M23`/`M24`/`M30`/`M524` endpoints (`/api/files`, `/api/bridge/sd/*`, `DELETE /api/files/local/<name>`) + plugin SD file table, and `GcodeSource` abstraction routing `≤ 6 MB` to PSRAM and `> 6 MB` to `/spool.gcode` in LittleFS with a 4 KB static read-ahead buffer.
- **Stage 6 (Optional) — LCD JPEG Thumbnails & Slicing Pipeline:** Implement `M28 B1` binary transfer if `BINARY_FILE_TRANSFER` is enabled in `M115`, configure `230x180/JPG` (`< 20 KB`) thumbnails, and optionally add `SlicingPipelineCapabilityBase` (`psGCodePostProcess` / `C29 A` AML 2.0).

### Backlog (Post-Stage 5/6)
- Periodic `M27` polling for real `GET /api/job` progress + `M25`/`M24` pause/resume + host print screen commands (`M75`/`M73`/`M77`).
- Advanced MRiscoC tuning panels if enabled in `M115`/`M503`: MPC (`M306`) / PID (`M303`), Input Shaping (`M593`), Linear Advance (`M900`), Firmware Retraction (`M207`/`M208`).
- Optional `X-Api-Key` header validation against `OCTOPRINT_API_KEY`.
- Optional `/ws` WebSocket console + Wi-Fi RSSI & USB/`Resend:` error counters in `/api/bridge/status`.
