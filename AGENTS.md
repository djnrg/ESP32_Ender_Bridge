# AGENTS.md — ESP32-S3 Ender 3 V2 Bridge

This document defines the architecture, hardware constraints, verified machine capabilities, and implementation roadmap for **ESP32_Ender_Bridge** (`Plan_Wdrozenia_ESP32_S3_Ender3.md` v1.1).

---

## 1. Project Overview & Scope

- **Goal:** Autonomous Wi-Fi ↔ USB OTG Host bridge on **ESP32-S3-N16R8** allowing **OrcaSlicer 2.5.2** (macOS, both native OctoPrint upload/print and the planned Python `MRiscoC Panel` plugin) and a minimal built-in web dashboard (`GET /`) to control and print to a **Creality Ender 3 V2** (**BLTouch + Dual-Z + MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ **250000 baud**; `115200` for stock Marlin) over a single asynchronous HTTP REST API on port `80`.
- **Architecture Principle:** Keep the ESP32-S3 firmware as a lightweight, deterministic communication and SD-spooling bridge. Heavy UI, `M420 V`/`M503` parsing, and calibration workflows live in the **OrcaSlicer 2.5.2 Python plugin** (`orca_plugin/`), while the 16 MB Flash is reserved for dual-slot OTA (`2 x 2 MB`) and LittleFS spooling (`~11.875 MB`) for G-code files `> 6 MB`.
- **Active Roadmap Entry Point:** **Stages 0–2 are complete** (verified on hardware). Next up is **Stage 3** in [Plan_Wdrozenia_ESP32_S3_Ender3.md](file:///Users/macmini/Documents/PlatformIO/Projects/ESP32_Ender_Bridge/Plan_Wdrozenia_ESP32_S3_Ender3.md) (Stages 3–6 are pending).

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
   - **No SPIFFS** — use **LittleFS** (`partitions_16mb_littlefs.csv`), and only for files `> 6 MB`.
   - **No live G-code streaming without printer SD card** — always spool and print autonomously from the printer's SD card (`M28`/`M29` → `M23`/`M24`, cancel via `M524`).
   - **No MeatPack compression** — officially incompatible with MRiscoC (`Cap:MEATPACK:0`).
5. **Secrets:**
   - Wi-Fi credentials, `OCTOPRINT_API_KEY`, and optional `OTA_PASSWORD` (defaults to `OCTOPRINT_API_KEY`) live in `include/secrets.h` (gitignored). `src/main.cpp` falls back to `include/secrets.h.example` with a `#warning` if `secrets.h` is missing. Never commit `include/secrets.h` or compiled `.bin` files.

---

## 3. Repository Layout & Runtime Invariants

```text
├── boards/esp32s3_n16r8.json            # Custom 16MB QIO Flash + 8MB OPI PSRAM board definition
├── partitions_16mb_littlefs.csv         # 16MB partition table: 2x 2MB OTA + ~11.875MB LittleFS
├── platformio.ini                       # Envs: esp32s3_n16r8_bridge (UART) & esp32s3_n16r8_ota (espota)
├── Plan_Wdrozenia_ESP32_S3_Ender3.md    # 7-stage implementation plan v1.1 (ESP32 + MRiscoC + OrcaSlicer)
├── diagnostics/
│   ├── etap0_mriscoc_diagnostics.md     # Stage 0 raw M115/M503/M420 V/G28/C35/C108 logs & analysis
│   └── backup_eeprom_c10.gco            # Ready-to-use C10 EEPROM backup from M503
├── scripts/
│   └── ota_auth.py                      # Post-script injecting --auth from include/secrets.h for espota
├── include/
│   ├── config.h                         # FW_VERSION (1.2.0-etap2), baud rates, polling, timeouts (10s/180s), PSRAM
│   ├── secrets.h.example                # Template for WIFI_SSID, WIFI_PASS, OCTOPRINT_API_KEY, OTA_PASSWORD
│   ├── usb_printer_host.h               # UsbPrinterHost interface
│   ├── marlin_bridge.h                  # MarlinBridge, ConsoleEntry, BridgeExecSnapshot, ExecEnqueueStatus, BridgeUploadState
│   └── octoprint_api.h                  # OctoPrintApiServer interface (REST + OTA lock)
└── src/
    ├── main.cpp                         # LittleFS mount, Wi-Fi STA, mDNS (ender3v2.local), ArduinoOTA, loop()
    ├── usb_printer_host.cpp             # ESP-IDF usb_host driver (Core 0), CH340G/CP210x/CDC-ACM
    ├── marlin_bridge.cpp                # 6MB PSRAM buffer, 128-slot console, 16x16KB exec pool, busy:/180s, M28/M29 + M21
    └── octoprint_api.cpp                # AsyncWebServer (:80) OctoPrint API, /api/bridge/{status,exec,console,ota} & web UI
```

### Planned File Additions
- **Stage 3–4:** `orca_plugin/` (versioned OrcaSlicer 2.5.2 Python plugin, deployed to `~/Library/Application Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/`).

### Key Invariants (Do Not Break)
- **USB Host (`src/usb_printer_host.cpp`):** `usbDaemonTask` and `usbClientTask` run pinned to **Core 0** (`stack=6144`, `prio=5`) with `USB_WRAP.otg_conf` clocks forced on. Do not alter the Core 0 isolation or USB driver during Stages 2–6.
- **SD Streaming Window (`src/marlin_bridge.cpp`):** `SD_MAX_IN_FLIGHT_BYTES = 56`, `SD_MAX_IN_FLIGHT_LINES = 3`, `SD_TX_BATCH_MAX = 240`, `SD_HISTORY_SLOTS = 16`, and 20 ms `Resend:` RX drain delay are tuned for Marlin's 64B/128B serial RX buffer during SD writes. **Do not increase window limits without hardware re-verification.** `sanitizeSdFilename()` produces safe ASCII LFN `.gcode` names (`LFN_WRITE:1`, max 36 base chars, preserving `.gco` for `C10 ` scripts). After `M29` finishes when `print=0`, `BridgeUploadState::SD_REFRESHING` waits for `Done saving file.`/`ok` and sends `M21` so MRiscoC refreshes the LCD SD file menu.
- **Existing Endpoints (`src/octoprint_api.cpp`):** Keep `GET /` (`DASHBOARD_HTML` ~4–5 KB in `PROGMEM`, includes HTTP OTA form), `GET /api/version`, `GET /api/printer`, `GET /api/job`, `POST /api/printer/command` (`409` during SD transfer or OTA), `POST /api/files/local`, `GET /api/bridge/status` (includes `fsTotal`, `fsFree`, `fwVersion`, `wifiRssi`, `uptimeMs`, `resendTotal`, `lastResendCount`, `lastTransferBytes`, `lastTransferMs`, `lastTransferKbps`), `POST /api/bridge/ota` (`<Update.h>`, `409` during SD transfer or active OTA), `POST` / `GET /api/bridge/exec` (async queued command execution with `16 x 16 KB` PSRAM response pool until `ok` / `Error:`, `409` during SD transfer or OTA), and `GET` / `POST /api/bridge/console` (`128`-slot PSRAM ring buffer with `?since=N` and default cyclic `M105`/`ok T:...` filter) working across every stage.
- **Command Execution & Console Invariants (`src/marlin_bridge.cpp`):** Unified 32-entry FIFO `cmdQueue`; `busy: processing` / `busy: paused` resets inactivity timer, long commands (`G28`/`G29`/`C35`/`G27`/`M48`/`M109`/`M190`/`M303`/`M306`/`M400`) run with a `180 s` timeout (`MARLIN_LONG_CMD_TIMEOUT_MS`), and `M105` polling pauses while `waitingForCmdOk` is active.
- **Planned HTTP Endpoints (Non-Blocking on `ESPAsyncWebServer` `:80`):**
  - **Stage 4:** Add emergency `C35` and `C108` buttons to `DASHBOARD_HTML`.
  - **Stage 5:** `GET /api/files` & `GET /api/bridge/sd/files` (`M20 L` / `M20`), `POST /api/bridge/sd/print` (`M23` + `M24`), `POST /api/bridge/sd/cancel` (`M524`), `DELETE /api/files/local/<name>` (`M30`); extend `POST /api/files/local` to route `≤ 6 MB` to PSRAM and `> 6 MB` to LittleFS (`/spool.gcode`).

---

## 4. Build, Flash & Monitor Commands

Use PlatformIO (`pio` / `~/.platformio/penv/bin/pio`):

```bash
# Build firmware
pio run -e esp32s3_n16r8_bridge

# Upload firmware over UART port (fallback / recovery only; partition table already flashed)
pio run -e esp32s3_n16r8_bridge -t upload

# Upload firmware over Wi-Fi OTA (default method since Stage 1; auth loaded via scripts/ota_auth.py)
pio run -e esp32s3_n16r8_ota -t upload

# Serial monitor (115200 baud on UART debug port)
pio device monitor -b 115200
```

> **Note:** Check if `pio` is in `$PATH` or at `~/.platformio/penv/bin/pio` before running commands.

---

## 5. Coding Conventions, Safety Rules & API Constraints

- **Language:** Code identifiers, commit messages, and documentation may be in English, while serial logs (`[USB]`, `[MARLIN]`, `[SD]`, `[WIFI]`, `[HTTP]`, `[OTA]`, `[FS]`), firmware comments, and the web UI (`DASHBOARD_HTML`) are in **Polish** (ASCII without diacritics in logs/comments). Keep this consistent.
- **Heap & Allocation Discipline:** Avoid `Arduino String` allocations inside hot loops (especially `processSdTransfer()`, console ring buffer, LittleFS read-ahead, and USB RX/TX paths). Prefer fixed `char[]` buffers and PSRAM (`ps_malloc`) for large data.
- **Flash Wear Protection:** Files `≤ 6 MB` must stay strictly in PSRAM (zero Flash writes). LittleFS (`/spool.gcode`, deleted after `M29`) is used only for files `> 6 MB`.
- **Single-Upload & Mutual Exclusion:** `MarlinBridge` holds one 6 MB PSRAM buffer and `octoprint_api.cpp` tracks upload state in file-scope globals (`g_uploadFilename`, `g_uploadStartPrint`, `g_uploadOk`). Reject concurrent uploads, `/api/bridge/exec`, `/api/printer/command`, and `/api/bridge/ota` (`409 Conflict`) while `uploadState != IDLE`; reject HTTP uploads (`409`) and `ArduinoOTA` while any OTA is active.
- **Thread Safety:** `OctoPrintApiServer` callbacks run in the `AsyncTCP` task context, `MarlinBridge::update()` and `UsbPrinterHost::poll()` run in `loop()` (Core 1), and USB callbacks run on Core 0. Protect shared state (queues, console ring buffer, exec transactions, OTA lock) with FreeRTOS mutexes/critical sections or atomics — never block `AsyncTCP`.
- **Stage 0 Verified Hardware Profile (`diagnostics/etap0_mriscoc_diagnostics.md`):**
  - **Firmware & Board:** `Marlin 2.1.4 MRiscoC Ender3V2-422-BLTUBL-MPC` (Jan 6 2026), board `4.2.2`, **UBL** (`Unified Bed Leveling System v1.01`, 7 EEPROM slots), **MPC** (`M306`) on hotend, **PID** (`M304`) on bed, Firmware Retraction (`M207`/`M208`), no `M593` / `M900`.
  - **Confirmed `Cap:` Flags:** `BINARY_FILE_TRANSFER:1`, `PROUI_AML:1`, `AUTOLEVEL:1`, `Z_PROBE:1`, `LEVELING_DATA:1`, `EXTENDED_M20:1`, `LONG_FILENAME:1`, `LFN_WRITE:1`, `SD_WRITE:1`, `HOST_ACTION_COMMANDS:1`, `PROMPT_SUPPORT:1`, `EMERGENCY_PARSER:1`, `MEATPACK:0`, `CONFIG_EXPORT:0`.
  - **Confirmed Output & Parser Details:**
    - `ADVANCED_OK` enabled: commands terminate with `ok P15 B15` (not bare `ok`).
    - `M503` reports `C100 X0 Y0` (without `Z`), `C101 X248 Y231 Z250`, `C102 X230 Y230`, `C125 X240 Y221 Z20`, `C29 L26 R204 F26 B204 X5 Y5 T50 V1`, `C104 T275`, `M851 X-44.00 Y-6.00 Z-2.26`, `C851 F0.00000 S480 M0`.
    - `M420 V` outputs `Bed Topography Report:` with rows `4..0`, `[+0.050]` bracketed active cell, bounds `( 26,204)..(204, 26)`.
    - `G28` and `C35` emit `echo:busy: processing` periodically; `C35` displays 4-corner tramming values **only on the LCD** (not over serial), and `C108` confirms/returns to HOME.
- **Verified MRiscoC (`mriscoc/Ender3V2S1`) Command Rules:**
  - `C10 ` (with mandatory trailing space) marks a `.gco` file as a configuration script.
  - `C100 X_ Y_ Z_` (note `Z` optional in `M503` output) and `C101 X_ Y_ Z_` set physical limits; `C102 X_ Y_` sets printable bed size inside `C101`.
  - `C125 X_ Y_ Z_` + `G27 P2` requires prior `G28` (avoid `'Head cannot be parked'`).
  - `C35` runs the ProUI Bed Tramming Wizard (after `G28`); `C108` dismisses waiting LCD prompts.
  - `C29 L_ R_ F_ B_ T_ N_ X_ Y_` (and `C29 A` for AML 2.0) configures mesh margins/density/bed temp; `M851 X_ Y_ Z_`, `C851 [F_] S_ M_`, `M48 [P_ V_]` handle BLTouch calibration/repeatability.
  - `M503` outputs active `C`-codes in MRiscoC; **never auto-execute `M500`** — EEPROM saves must require explicit user confirmation and a `C10 ` backup first.
  - `C104 U1 T_` unlocks hotend max temp — **must guard with PTFE thermal warning** (`≤ 260°C` for stock PTFE-lined hotend; PCTG prints at `255/85°C`).
  - `M524` is the preferred clean SD print cancel command in MRiscoC (rather than `M25` alone).
- **OrcaSlicer 2.5.2 Plugin API Rules (Stages 3–6):**
  - Use PEP 723 header with `dependencies = []` (no external Python packages), `@orca.plugin`, and `orca.request_permissions(network=["http://*"], threading=True)` (never `network_socket`).
  - UI bridge uses `self.post_message(payload)` and `orca.onMessage(cb)` / `orca.postMessage(obj)`; HTTP calls via `urllib.request` in `daemon=True` worker threads.
  - Explicitly permit `G`, `M`, `T`, and `C` command prefixes in the console.
  - For LCD previews (Stage 6 optional), use **JPEG** (`230x180/JPG`, `< 20 KB`) — never PNG — via `M28 B1` (`BINARY_FILE_TRANSFER:1` confirmed in Stage 0).

---

## 6. Implementation Roadmap (`Plan_Wdrozenia_ESP32_S3_Ender3.md`)

- **[DONE] Stage 0 — MRiscoC Hardware Diagnostics:** Confirmed `Ender3V2-422-BLTUBL-MPC` (UBL + MPC + `BINARY_FILE_TRANSFER:1` + `PROUI_AML:1` + `EXTENDED_M20:1`), verified `M115`/`M503`/`M420 V`/`G28`/`C35`/`C108` behavior, and saved `diagnostics/etap0_mriscoc_diagnostics.md` + `diagnostics/backup_eeprom_c10.gco`.
- **[DONE] Stage 1 — 16 MB Partition Table & Wi-Fi OTA:** Added `partitions_16mb_littlefs.csv` (`2 x 2 MB` OTA + `~11.875 MB` LittleFS), `LittleFS.begin(true)`, `ArduinoOTA` + `scripts/ota_auth.py`, `POST /api/bridge/ota`, `[env:esp32s3_n16r8_ota]`, `fsTotal`/`fsFree`/`fwVersion` in `/api/bridge/status`, OTA form in `DASHBOARD_HTML`, and `M21` LCD SD refresh (`SD_REFRESHING`) after `print=0` uploads.
- **[DONE] Stage 2 — Multiline Command Engine & Console (`MarlinBridge`):** Implemented `busy: processing` / `busy: paused` timeout reset (`180 s` cap for `G28`/`G29`/`C35`/`G27`/`M48`/`M109`/`M190`/`M303`/`M306`/`M400` with `M105` paused), `128`-entry PSRAM console ring buffer (`GET` / `POST /api/bridge/console` with default cyclic `M105` filter), `16 x 16 KB` PSRAM async transaction pool (`POST` / `GET /api/bridge/exec`), and `409 Conflict` guards during SD transfer/OTA (`1.2.0-etap2`, verified via OTA + live hardware tests).
- **Stage 3 — OrcaSlicer 2.5.2 Plugin v1.0 (`MRiscoC Panel`):** HTTP client (`http://ender3v2.local` / IP), live telemetry, filament presets (PLA `205/60`, PETG `235/80`, PCTG `255/85`, TPU-87A `225/50`, Cooldown `0/0`), quick actions (`G28`, `M84`, `M115`, `C108`), G/M/T/C console, and `ScriptPluginCapabilityBase` quick action.
- **Stage 4 — MRiscoC Calibration Tools in Plugin (+ Web `C35`/`C108`):** `<canvas>` mesh heatmap (`M420 V` UBL parser) + `C29`, BLTouch `M48` + `M851`/`C851` (with `F`/`S`/`M`), step-by-step `C35` tramming wizard (LCD instruction + `C108`), `M503`-populated `C100–C102` (optional `Z` on `C100`) / `C125` + `G27 P2` configurator, `C10 ` backup export, explicit `M500`, and emergency `C35`/`C108` buttons in `DASHBOARD_HTML`.
- **Stage 5 — Printer SD Management & Hybrid PSRAM/LittleFS Spooler:** Add `M20`/`M23`/`M24`/`M30`/`M524` endpoints (`/api/files`, `/api/bridge/sd/*`, `DELETE /api/files/local/<name>`) + plugin SD file table, and `GcodeSource` abstraction routing `≤ 6 MB` to PSRAM and `> 6 MB` to `/spool.gcode` in LittleFS with a 4 KB static read-ahead buffer.
- **Stage 6 (Optional) — LCD JPEG Thumbnails & Slicing Pipeline:** Implement `M28 B1` binary transfer (`BINARY_FILE_TRANSFER:1` confirmed in Stage 0), configure `230x180/JPG` (`< 20 KB`) thumbnails, and optionally add `SlicingPipelineCapabilityBase` (`psGCodePostProcess` / `C29 A` AML 2.0).

### Backlog (Post-Stage 5/6)
- Periodic `M27` polling for real `GET /api/job` progress + `M25`/`M24` pause/resume + host print screen commands (`M75`/`M73`/`M77`).
- Advanced MRiscoC tuning panels matching Stage 0 capabilities: MPC (`M306`) / Bed PID (`M304`) / Firmware Retraction (`M207`/`M208`).
- Optional `X-Api-Key` header validation against `OCTOPRINT_API_KEY`.
- Optional `/ws` WebSocket console + USB transfer error counters in `/api/bridge/status`.
