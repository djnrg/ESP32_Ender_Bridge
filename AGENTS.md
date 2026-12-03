# AGENTS.md — ESP32-S3 Ender 3 V2 Bridge

This document defines the architecture, hardware constraints, verified machine capabilities, and implementation roadmap for **ESP32_Ender_Bridge** (`Plan_Wdrozenia_ESP32_S3_Ender3.md` v1.1).

---

## 1. Project Overview & Scope

- **Goal:** Autonomous Wi-Fi ↔ USB OTG Host bridge on **ESP32-S3-N16R8** allowing **OrcaSlicer 2.5.2** (macOS, native OctoPrint upload/print, the Python `MRiscoC Panel` plugin, and `SlicingPipelineCapabilityBase`) and a minimal built-in web dashboard (`GET /`) to control and print to a **Creality Ender 3 V2** (**BLTouch + Dual-Z + MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ **250000 baud**; `115200` for stock Marlin) over a single asynchronous HTTP REST API on port `80`.
- **Architecture Principle:** Keep the ESP32-S3 firmware as a lightweight, deterministic communication and SD-spooling bridge. Heavy UI, `M420 V`/`M503` parsing, JPEG thumbnail formatting (`230x180`), and calibration workflows live in the **OrcaSlicer 2.5.2 Python plugin** (`orca_plugin/`), while the 16 MB Flash is reserved for dual-slot OTA (`2 x 2 MB`) and LittleFS spooling (`~11.875 MB`) for G-code files `> 6 MB`.
- **Active Roadmap Entry Point:** **Stages 0–6** (ESP32 firmware `1.4.0-etap6` with Marlin Binary File Transfer `M28 B1` + hybrid PSRAM/LittleFS spooler, and bilingual `MRiscoC Panel` `v1.5.0` PL/EN in `orca_plugin/`) are implemented and verified. Remaining optional enhancements live in the **Backlog** section of [Plan_Wdrozenia_ESP32_S3_Ender3.md](file:///Users/macmini/Documents/PlatformIO/Projects/ESP32_Ender_Bridge/Plan_Wdrozenia_ESP32_S3_Ender3.md).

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
│   ├── config.h                         # FW_VERSION (1.4.0-etap6), baud rates, polling, timeouts (10s/180s), PSRAM/LittleFS & BFT limits
│   ├── secrets.h.example                # Template for WIFI_SSID, WIFI_PASS, OCTOPRINT_API_KEY, OTA_PASSWORD
│   ├── usb_printer_host.h               # UsbPrinterHost interface + discardPartialRxLine + rxDroppedBytes/rxTransferErrors getters
│   ├── marlin_bridge.h                  # MarlinBridge, BridgeTransferMode, GcodeSource/SdFileEntry types, ConsoleEntry, BridgeExecSnapshot
│   └── octoprint_api.h                  # OctoPrintApiServer interface (REST + OTA lock)
├── orca_plugin/
│   ├── README.md                        # Plugin v1.5.0 (PL/EN) documentation & macOS install instructions
│   └── mrisoc_ender_bridge/
│       └── mrisoc_ender_bridge.py       # Single-file OrcaSlicer 2.5.2 Python plugin (v1.5.0, PL/EN, stdlib only)
├── test/
│   └── test_plugin_stage6.py            # Automated unit tests for JPEG thumbnail, bbox, AML C29 A & SlicingPipeline
└── src/
    ├── main.cpp                         # LittleFS mount, Wi-Fi STA, mDNS (ender3v2.local), ArduinoOTA, loop()
    ├── usb_printer_host.cpp             # ESP-IDF usb_host driver (Core 0, 16x Bulk IN URBs, 16KB SPSC ring), CH340G/CP210x/CDC-ACM
    ├── marlin_bridge.cpp                # 6MB PSRAM + LittleFS >6MB spooler, M28 B1 BFT + ASCII fallback, M20 L/M23+M24/M30/M524, 128-slot console, 10x64KB exec
    └── octoprint_api.cpp                # AsyncWebServer (:80) OctoPrint API, /api/files, /api/bridge/{status,bft,sd/*,exec,console,ota} & web UI
```

### Deployed Plugin Location (macOS)
- `~/Library/Application Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py` (OrcaSlicer allows only **one** `.py` file inside the installed plugin directory).

### Key Invariants (Do Not Break)
- **USB Host (`src/usb_printer_host.cpp`):** `usbDaemonTask` (`prio=20`) and `usbClientTask` (`prio=19`) run pinned to **Core 0** (`stack=6144`, prioritized above LwIP to avoid CH340G FIFO overruns during 250000-baud `M503` bursts) with `USB_IN_TRANSFERS = 16`, a lock-free `16384`-byte SPSC RX ring buffer, and `USB_WRAP.otg_conf` clocks forced on. Track overflows/USB issues via `rxDroppedBytes()` and `rxTransferErrors()`.
- **SD Streaming & BFT (`src/marlin_bridge.cpp`):** ASCII window (`SD_MAX_IN_FLIGHT_BYTES = 120`, `SD_MAX_IN_FLIGHT_LINES = 4`, `SD_TX_BATCH_MAX = 64`, `SD_HISTORY_SLOTS = 32`, 20 ms `Resend:` drain) and **BFT (`M28 B1`)** (`BFT_CHUNK_MAX_BYTES = 96`, `BFT_MAX_IN_FLIGHT = 1`, `BFT_HISTORY_SLOTS = 16`, Fletcher-16 framing over raw PSRAM/LittleFS bytes, `rs<N>` recovery, `CONTROL::CLOSE` exit, auto ASCII fallback) are hardware-verified (`BFT 96B = 12.11 KB/s, 0 resends, 1:1 byte preservation including JPEG thumbnails`). **Do not increase window/chunk limits without hardware re-verification.** `sanitizeSdFilename()` produces safe ASCII LFN `.gcode` names (`LFN_WRITE:1`, max 36 base chars, preserving `.gco` for `C10 ` scripts). After `M29`/`CONTROL::CLOSE` finishes when `print=0`, `BridgeUploadState::SD_REFRESHING` waits for `Done saving file.`/`ok` and sends `M21` so MRiscoC refreshes the LCD SD file menu.
- **Existing Endpoints (`src/octoprint_api.cpp`):** Keep `GET /` (`DASHBOARD_HTML` ~5 KB in `PROGMEM`, includes HTTP OTA form plus emergency `C35`, `C108`, and `Anuluj druk (M524)` buttons), `GET /api/version`, `GET /api/printer`, `GET /api/job`, `POST /api/printer/command` (`409` during SD transfer or OTA), `POST /api/files/local` (routes `≤ 6 MB` to PSRAM and `> 6 MB` to LittleFS `/spool.gcode` with 64 KB safety margin and `413` if too large), `GET /api/files` & `GET /api/bridge/sd/files` (`M20 L`, filtered to `.gcode`/`.gco` without hidden/system files), `POST /api/bridge/sd/refresh`, `POST /api/bridge/sd/print` (`M23` + `M24`), `POST /api/bridge/sd/cancel` (`M524`, preempting `M105` and handling MRiscoC `//action:cancel` + `Count X:` without trailing `ok`), `POST /api/bridge/bft` (`{"enabled": bool}`, `409` during SD transfer or OTA), `DELETE /api/files/local/<name>` & `DELETE /api/files/sdcard/<name>` (`M30`), `GET /api/bridge/status` (includes `spoolSource`, `lastSpoolSource`, `transferMode`, `lastTransferMode`, `bftDetected`, `bftSupported`, `bftEnabled`, `amlSupported`, `sdFilesCount`, `fsTotal`, `fsFree`, `fwVersion`, `wifiRssi`, `uptimeMs`, `resendTotal`, `lastResendCount`, `lastTransferBytes`, `lastTransferMs`, `lastTransferKbps`, `usbRxDrop`, `usbRxErr`), `POST /api/bridge/ota` (`<Update.h>`, `409` during SD transfer or active OTA), `POST` / `GET /api/bridge/exec` (async queued command execution with `10 x 64 KB` PSRAM response pool until `ok` / `Error:`, streaming partial `output` while `state=="running"`, `409` during SD transfer or OTA), and `GET` / `POST /api/bridge/console` (`128`-slot PSRAM ring buffer with `?since=N` and default cyclic `M105`/`ok T:...` filter) working across every stage.
- **Command Execution, LittleFS Upload & Console Invariants (`src/marlin_bridge.cpp`):** Unified 32-entry FIFO `cmdQueue`; `busy: processing` / `busy: paused` and any non-`ok` RX progress lines during long commands reset `cmdLastActivityMs` (always checked with fresh `checkNow = millis()` and signed `int32_t` arithmetic to prevent unsigned underflow); long commands (`G27`/`G28`/`G29`/`G30`/`G35`/`C35`/`M48`/`M109`/`M190`/`M303`/`M306`/`M400`) run with `180 s` default timeout, overridable via `timeoutMs` up to `1200000 ms` (`20 min`, inactivity cap `300 s`), while `M105` polling pauses. During `RECEIVING_HTTP`, dispatching new queued commands and periodic `M105` pauses, and LittleFS file opening defers up to `1 MB` in `psramBuf` until any in-flight USB command finishes (preventing SPI Flash cache stalls from overflowing CH340G FIFO during `250000`-baud bursts). On `[TIMEOUT]`, `discardPartialRxLine()` clears any truncated tail in `rxLineBuf`. Per-line `[ENDER -> ESP]` UART logging checks `Serial.availableForWrite() > 80` so `115200`-baud debug output never stalls Core 1 during `250000`-baud bursts.
- **Planned HTTP Endpoints (Non-Blocking on `ESPAsyncWebServer` `:80`):** All Stage 5 endpoints are live; future backlog covers `M27` progress polling, pause/resume (`M25`/`M24`), `M207`/`M208`, `X-Api-Key`, and `/ws`.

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
  - `C11 En Rn Gn Bn` (`E2..E19`, DWIN `R:0..31`, `G:0..63`, `B:0..31`) + `C11 E0` (preview refresh) sets LCD UI colors over serial (`M500` saves to EEPROM).
  - `C100 X_ Y_ Z_` (note `Z` optional in `M503` output) and `C101 X_ Y_ Z_` set physical limits; `C102 X_ Y_` sets printable bed size inside `C101`.
  - `C125 X_ Y_ Z_` + `G27 P2` requires prior `G28` (avoid `'Head cannot be parked'`).
  - `C35` runs the ProUI Bed Tramming Wizard (after `G28`); `C108` dismisses waiting LCD prompts. `G30 X_ Y_` returns serial `Bed X:.. Y:.. Z:..` for 4-corner tramming visualization in the plugin.
  - `C29 L_ R_ F_ B_ T_ N_ X_ Y_` (and `C29 A` for AML 2.0) configures mesh margins/density/bed temp; `M851 X_ Y_ Z_`, `C851 [F_] S_ M_`, `M48 [P_ V_ E L_]` handle BLTouch calibration/repeatability (`M48 E` conflicts with BLTouch HS Mode `M401 S1`, so temporarily toggle `M401 S0` / `M401 S1` around `M48 E`).
  - `M503` outputs active `C`-codes in MRiscoC; **never auto-execute `M500`** — EEPROM saves must require explicit user confirmation and a `C10 ` backup first.
  - `C104 U1 T_` unlocks hotend max temp — **must guard with PTFE thermal warning** (`≤ 260°C` for stock PTFE-lined hotend; PCTG prints at `255/85°C`).
  - `M524` is the preferred clean SD print cancel command in MRiscoC (rather than `M25` alone).
- **OrcaSlicer 2.5.2 Plugin API Rules (Stages 3–6):**
  - Keep **only one `.py` file** inside the installed plugin folder (`mrisoc_ender_bridge/mrisoc_ender_bridge.py`).
  - Use PEP 723 header with `dependencies = []` (no external Python packages), `@orca.plugin`, and `orca.request_permissions(network=["http://ender3v2.local", "http://192.168.0.205"], threading=True)` — concrete `http(s)://host` entries only (wildcards like `http://*` are rejected and fail silently in worker threads; never use `network_socket`).
  - `get_config()` returns a JSON string (`"{}"` if unset) and `save_config()` expects `json.dumps(cfg)`.
  - UI bridge uses `self.post_message(payload)` and `window.orca.onMessage(cb)` / `window.orca.postMessage(obj)` (trigger `init` on `DOMContentLoaded`). HTTP calls run via `urllib.request` in `daemon=True` worker threads (`socket.AF_INET` IPv4 fast lookup avoids macOS ~5 s `AAAA` `.local` stalls).
  - Explicitly permit `G`, `M`, `T`, and `C` command prefixes in the console.
  - For LCD previews (Stage 6 optional), use **JPEG** (`230x180/JPG`, `100..230 x <=200`, `<= 25000` Base64 chars / `<= 18750 B` raw JPEG per MRiscoC `hasPreview()` `0x61a8`, with `; thumbnail begin WxH <len(b64)>` declaring Base64 character count) — never PNG — via `M28 B1` (`BINARY_FILE_TRANSFER:1` confirmed in Stage 0).

---

## 6. Implementation Roadmap (`Plan_Wdrozenia_ESP32_S3_Ender3.md`)

- **[DONE] Stage 0 — MRiscoC Hardware Diagnostics:** Confirmed `Ender3V2-422-BLTUBL-MPC` (UBL + MPC + `BINARY_FILE_TRANSFER:1` + `PROUI_AML:1` + `EXTENDED_M20:1`), verified `M115`/`M503`/`M420 V`/`G28`/`C35`/`C108` behavior, and saved `diagnostics/etap0_mriscoc_diagnostics.md` + `diagnostics/backup_eeprom_c10.gco`.
- **[DONE] Stage 1 — 16 MB Partition Table & Wi-Fi OTA:** Added `partitions_16mb_littlefs.csv` (`2 x 2 MB` OTA + `~11.875 MB` LittleFS), `LittleFS.begin(true)`, `ArduinoOTA` + `scripts/ota_auth.py`, `POST /api/bridge/ota`, `[env:esp32s3_n16r8_ota]`, `fsTotal`/`fsFree`/`fwVersion` in `/api/bridge/status`, OTA form in `DASHBOARD_HTML`, and `M21` LCD SD refresh (`SD_REFRESHING`) after `print=0` uploads.
- **[DONE] Stage 2 — Multiline Command Engine & Console (`MarlinBridge`) + USB RX Hardening:** Implemented `busy: processing` / `busy: paused` + progress-line timeout refresh (up to `1200 s` via `timeoutMs`, signed clock comparison, `M105` paused), `128`-entry PSRAM console ring buffer (`GET` / `POST /api/bridge/console` with cyclic `M105` filter), `10 x 64 KB` PSRAM async transaction pool (`POST` / `GET /api/bridge/exec`), `409 Conflict` guards during SD transfer/OTA, `16 x Bulk IN` URBs + `16 KB` SPSC RX ring prioritized on Core 0 (`usb_daemon=20`, `usb_client=19`), `usbRxDrop`/`usbRxErr` in `/api/bridge/status`, and non-blocking debug `Serial` (`1.2.2-etap3`, verified with 10/10 zero-drop `M503` bursts under concurrent HTTP polling).
- **[DONE] Stage 3 — OrcaSlicer 2.5.2 Plugin (`MRiscoC Panel`):** HTTP client (`http://ender3v2.local` with IPv4 `.local` resolution, configurable `fallback_host`/`poll_interval` UI drawer, strict URL validation, and `exec_command` transient network retry), live telemetry + auto-clearing/dismissible status banner + `<canvas>` temperature/setpoint history chart, editable & persisted filament presets (`PLA`, `PETG`, `PCTG`, `TPU-87A`, `Cooldown`), quick actions (`G28`, `M84`, `M115`, `C108`), G/M/T/C console, and `MRiscoCDismissScriptCapability`.
- **[DONE] Stage 4 — MRiscoC Calibration Tools, Kinematics & Expansions (`v1.2.2`):** Implemented emergency `C35`/`C108` buttons in `DASHBOARD_HTML`; in plugin `v1.2.2`: UBL/Bilinear Mesh (`C29`/`G29 P1/P3`/`M420` + `<canvas>` heatmap + explicit EEPROM slot `0..6` save), Tilt Mesh (`G29 L/J/J2/J3` + before/after delta table), Bed Tramming (`4× G30` `<canvas>` diagram + M4 knob turn advisor alongside LCD `C35`/AML reminder & `G35`), Probe Test (`M48` live sample counter/progress/`<canvas>`, `M401 S0/S1` swap for `E`, `M851`/`C851`), MPC (`M306 T` live phase/PWM `<canvas>` + diff), Bed PID (`M303 E-1` live cycle counter/`<canvas>` + `M304` diff), collapsible advanced `C104 U1 T_` guard (`≤ 260°C` PTFE warning), Safe Kinematics & Parking configurator (`C100–C102` with optional `C100 Z`, relational geometry validation, live envelope `<canvas>`, `C125` + `G27 P2` guarded by `G28` & `"Head cannot be parked"` detection), LCD Color Themes (`C11 E2..E19` + `C11 E0` live `<canvas>` preview + 6 presets), and `C10 ` `.gco` backup export with explicit `M500` prompts.
- **[DONE] Stage 5 — Printer SD Management & Hybrid PSRAM/LittleFS Spooler (`1.3.0-etap5` / plugin `v1.3.0`):** Added `M20 L` (subdirectories allowed, filtered to `.gcode`/`.gco`, hidden files skipped), `M23`+`M24`, `M30`, and `M524` REST endpoints (`/api/files`, `/api/bridge/sd/{files,refresh,print,cancel}`, `DELETE /api/files/local/<name>`), 7th `Karta SD` tab in plugin, emergency `Anuluj druk (M524)` button on `GET /`, `GcodeSource` routing `≤ 6 MB` to PSRAM and `> 6 MB` to `/spool.gcode` in LittleFS with 4 KB static read-ahead + PSRAM quiet-window prebuffer, `parseSdAckLine` + 3.5 s stall recovery probes, and automatic `/spool.gcode` cleanup + `M21`->`M20 L` sync. Verified end-to-end on hardware (PSRAM `2.13 MB`, LittleFS `7.27 MB`, `413` overflow guard, auto-sync, `M23+M24` -> `M524`, `M30` -> `404`, `usbRxDrop=0`, `usbRxErr=0`).
- **[DONE] Stage 6 — LCD JPEG Thumbnails, BFT (`M28 B1`) & Slicing Pipeline (`1.4.0-etap6` / plugin `v1.4.2`):** Implemented `M28 B1` Marlin Binary File Transfer (`96 B` payload chunk, Fletcher-16 framing, `ss0,96,1` handshake, `rs<N>` recovery, `CONTROL::CLOSE` exit, automatic `M115 Cap:` probe + ASCII `M28` fallback), `POST /api/bridge/bft` & capability telemetry (`bftDetected`, `bftSupported`, `bftEnabled`, `amlSupported`, `lastTransferMode`), `MRiscoCSlicingPipelineCapability` (`Step.psGCodePostProcess`), JPEG `thumbnail_JPG` -> `thumbnail` formatter (`230x180`, Base64 length in `; thumbnail begin` header, `<= 25000 B` Base64 / `<= 18750 B` raw JPEG limit per MRiscoC `hasPreview()`), MRiscoC metadata/bbox injector (`;TIME`, `;Filament used`, `;MINX..MAXZ`), start G-code automation (`ubl_load`, `aml_c29a`, `adaptive_c29` with `C108` Mesh Viewer auto-continue, optional `G29 S<slot>`, optional `G29 L/M420` replacement, and anti-duplication guard), CLI `--postprocess`, 8th `Slicing i Miniatury` tab + in-panel `.gcode` preview & physical disk save modal (without WKWebView `blob:` navigation), and `test/test_plugin_stage6.py` (11/11 passing in Python 3.9 and OrcaSlicer Python 3.12). Verified on hardware (complete `230x180` JPEG model rendered on Ender 3 V2 ProUI LCD; `316086 B` -> `316086 B` exact match over BFT at `12.11 KB/s` with `0` resends, `2.26 MB` live upload at `12.61 KB/s` with `0` resends, and `23385 B` live E2E plugin upload `-> M20 L` exact size `-> M30`).

### Backlog (Post-Stage 6)
- Periodic `M27` polling for real `GET /api/job` progress + `M25`/`M24` pause/resume + host print screen commands (`M75`/`M73`/`M77`).
- Firmware Retraction (`M207`/`M208`) tuning panel in plugin (MPC `M306`, Bed PID `M304`/`M303`, and LCD Color Themes `C11` already implemented).
- Optional `X-Api-Key` header validation against `OCTOPRINT_API_KEY`.
- Optional `/ws` WebSocket console (`usbRxDrop`/`usbRxErr` counters already added to `/api/bridge/status`).
