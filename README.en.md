# ESP32-S3 ↔ Creality Ender 3 V2 Bridge (`MRiscoC`)

**Language:** [Polski](README.md) • **English** • **[📚 GitHub Wiki (EN / PL)](https://github.com/djnrg/ESP32_Ender_Bridge/wiki/Home-%28EN%29)**

An autonomous **Wi-Fi ↔ USB OTG Host** bridge running on an **ESP32-S3-N16R8**, paired with the **MRiscoC Panel** plugin for **OrcaSlicer 2.5.2**. It lets you print wirelessly, run full printer calibrations, and manage your **Creality Ender 3 V2** (BLTouch + Dual-Z + **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud) through a single asynchronous REST API on port `80`.

> **Project status:** Stages **0–6 complete and verified on hardware**  
> ESP32-S3 firmware: `1.4.1-etap6` • OrcaSlicer 2.5.2 plugin: `v1.5.0` (bilingual: **PL / EN**)

---

## What it does

- **Native USB OTG Host (`GPIO 19 / 20`, `250000` baud):** Drives the printer's `CH340G` (as well as `CP210x` / `CDC-ACM`) on a dedicated USB task pinned to Core 0 (`16× Bulk IN URBs`, `16 KB` SPSC ring buffer).
- **OrcaSlicer integration (OctoPrint API + `MRiscoC Panel`):** Supports native OrcaSlicer upload-and-print alongside a bilingual (**PL / EN** header toggle) 8-tab Python plugin (standard library only) that handles `G`, `M`, `T`, and custom **`C` MRiscoC** commands.
- **Hybrid PSRAM + LittleFS spooling:**
  - Files `≤ 6 MB` stay entirely in **8 MB OPI PSRAM**—zero Flash wear.
  - Files `> 6 MB` (up to ~`11.8 MB`) spool to **`LittleFS`** (`/spool.gcode`) and are deleted right after the transfer to the printer's SD card finishes.
- **Marlin Binary File Transfer (`M28 B1`):** Sends raw G-code bytes 1:1 over Fletcher-16 framed `96 B` packets (`~12.1–12.6 KB/s`, `0` resends), preserving **`230×180` JPEG thumbnails** on the Ender 3 V2 LCD (with automatic fallback to ASCII `M28`).
- **Autonomous SD printing:** Every job is written to the printer's microSD card and printed locally (`M23` + `M24`, clean cancel via `M524`, file list refresh `M20 L` / `M21`, delete via `M30`). Dropping Wi-Fi mid-print will not stop the printer.
- **Dual Wi-Fi OTA:** Flash firmware wirelessly either via `ArduinoOTA` (`pio run -e esp32s3_n16r8_ota -t upload`) or HTTP (`POST /api/bridge/ota`) from the built-in web dashboard.

---

## Interface preview

| Built-in ESP32 Web Dashboard (`GET /`) | `MRiscoC Panel` Plugin in OrcaSlicer 2.5.2 |
| :---: | :---: |
| ![ESP32-S3 Web Dashboard](docs/images/esp32_dashboard.png) | ![MRiscoC Panel in OrcaSlicer](docs/images/plugin_tab1_main.png) |

---

## Documentation

| Guide | What's inside |
| :--- | :--- |
| **[📚 GitHub Wiki (EN / PL)](https://github.com/djnrg/ESP32_Ender_Bridge/wiki/Home-%28EN%29)** | Full bilingual knowledge base (9 EN + 9 PL pages, sidebar navigation, Mermaid diagrams, screenshots, MRiscoC command reference, `curl` API examples & roadmap; source files in [`wiki/`](wiki/)). |
| **[OrcaSlicer Plugin User Guide (`MRiscoC Panel`)](docs/en/PLUGIN_GUIDE.md)** | macOS installation, permissions, walkthrough of all **8 tabs** with screenshots, `SlicingPipeline`, and LCD JPEG thumbnails. |
| **[Infrastructure, Hardware & HTTP REST API](docs/en/INFRASTRUCTURE_AND_API.md)** | 2-port `VBUS`-isolated wiring, 16 MB partition table, PlatformIO build/OTA, and the full HTTP `:80` REST API spec. |
| **[Troubleshooting & Safety](docs/en/TROUBLESHOOTING.md)** | USB detection after 24V power-off, macOS Local Network permissions, `409 Conflict`, `C35`/`C108`, `C104` PTFE limits, and `C10` backups. |
| **[Implementation Plan (Stages 0–6, PL)](Plan_Wdrozenia_ESP32_S3_Ender3.md)** | Full architectural notes, completed stages, and post-Stage 6 backlog. |
| **[Stage 0 Hardware Diagnostics (PL)](diagnostics/etap0_mriscoc_diagnostics.md)** | Verified `Cap:` flags, raw `M115`, `M503`, `M420 V`, `G28`/`C35`/`C108` logs, and the [`C10` EEPROM backup](diagnostics/backup_eeprom_c10.gco). |
| **[Plugin Quick Reference (PL)](orca_plugin/README.md)** | Short summary and macOS install snippet for `mrisoc_ender_bridge.py`. |

---

## System architecture

```text
┌───────────────────────────┐        HTTP REST (:80)        ┌──────────────────────────────┐
│   macOS / OrcaSlicer      │ ◄───────────────────────────► │       ESP32-S3-N16R8         │
│                           │   Wi-Fi (ender3v2.local)      │  • ESPAsyncWebServer (:80)   │
│  • Native OctoPrint API   │                               │  • 8 MB PSRAM (≤ 6 MB G-code)│
│  • MRiscoC Panel Plugin   │                               │  • ~11.87 MB LittleFS (>6 MB)│
│  • SlicingPipeline (JPG)  │                               │  • Dual-slot OTA (2× 2 MB)   │
└───────────────────────────┘                               └──────────────┬───────────────┘
                                                                           │ USB OTG Host
                                                                           │ (GPIO 19 / 20)
                                                                           │ 250000 baud
                                                                           ▼
┌───────────────────────────┐   USB-A ↔ Micro-USB Cable     ┌──────────────────────────────┐
│   Creality Ender 3 V2     │ ◄───────────────────────────► │   2-Port USB Breakout        │
│  • 4.2.2 Board (CH340G)   │   (GND, D+, D- only)          │  • VBUS (+5V) DISCONNECTED   │
│  • MRiscoC BLTUBL-MPC     │                               │  • No parasitic back-power   │
└───────────────────────────┘                               └──────────────────────────────┘
```

### Hardware rules you shouldn't break

1. **`VBUS` (`+5V`) isolation:** The `+5V` line is physically cut on both sides of the 2-port breakout. The printer's `CH340G` is not powered by the ESP32—**USB enumeration only happens when the Ender 3 V2's 24V PSU is switched on**.
2. **ESP32-S3 port separation:**
   - **UART port:** 5V power input, `esptool` flashing, and `115200` baud debug logs only.
   - **Native USB OTG (`GPIO 19/20`):** Dedicated to **USB Host** (`-DARDUINO_USB_MODE=1`, `-DARDUINO_USB_CDC_ON_BOOT=0`).
3. **Locked PlatformIO settings:** Keep `pioarduino/platform-espressif32` (`53.03.11`), `qio_opi` memory mode, `partitions_16mb_littlefs.csv`, and `250000` baud (`115200` for stock Marlin).

---

## Quick start

### 1. Configure secrets and flash the ESP32-S3

```bash
# 1. Copy the template and fill in your Wi-Fi credentials and API/OTA key
cp include/secrets.h.example include/secrets.h

# 2. Build the firmware
pio run -e esp32s3_n16r8_bridge

# 3. Initial flash over UART (also writes the 16 MB partition table)
pio run -e esp32s3_n16r8_bridge -t upload

# 4. Subsequent updates over Wi-Fi OTA
pio run -e esp32s3_n16r8_ota -t upload
```

> See [docs/en/INFRASTRUCTURE_AND_API.md](docs/en/INFRASTRUCTURE_AND_API.md) for details on `scripts/ota_auth.py` and HTTP OTA.

### 2. Connect OrcaSlicer (native OctoPrint)

1. Open your printer's network connection settings and set **Host Type** to `OctoPrint`.
2. **Hostname / IP:** `ender3v2.local` (or the bridge's local IP address).
3. **API Key:** Any non-empty string (or your key from `include/secrets.h`).
4. Click **Test** to confirm the bridge responds.

### 3. Install the `MRiscoC Panel` plugin in OrcaSlicer 2.5.2 (macOS)

Copy the single `mrisoc_ender_bridge.py` file (OrcaSlicer allows only **one** `.py` file inside a plugin folder):

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

For permissions, printer thumbnail settings, and all 8 tabs, see **[docs/en/PLUGIN_GUIDE.md](docs/en/PLUGIN_GUIDE.md)**.

---

## Repository layout

```text
├── boards/esp32s3_n16r8.json            # 16 MB QIO Flash + 8 MB OPI PSRAM board definition
├── partitions_16mb_littlefs.csv         # Partitions: 2× 2 MB OTA + ~11.875 MB LittleFS
├── platformio.ini                       # esp32s3_n16r8_bridge (UART) & _ota (Wi-Fi) envs
├── scripts/ota_auth.py                  # Injects OTA password from include/secrets.h
├── include/
│   ├── config.h                         # FW version, PSRAM/LittleFS limits, BFT (96 B), timeouts
│   ├── secrets.h.example                # Wi-Fi / API / OTA credentials template
│   ├── usb_printer_host.h               # USB OTG Host interface + RX drop/error counters
│   ├── marlin_bridge.h                  # Command queue, PSRAM/LittleFS spooler, BFT, console
│   └── octoprint_api.h                  # Async HTTP server (:80) + OTA lock
├── src/
│   ├── main.cpp                         # LittleFS mount, Wi-Fi STA, mDNS (ender3v2.local), OTA
│   ├── usb_printer_host.cpp             # USB Host driver (Core 0, 16× URB, 16 KB SPSC)
│   ├── marlin_bridge.cpp                # M28 B1 / ASCII spooler, M20 L/M23/M24/M30/M524, exec
│   └── octoprint_api.cpp                # OctoPrint + /api/bridge/* endpoints + DASHBOARD_HTML
├── orca_plugin/
│   ├── README.md                        # Short plugin summary (PL)
│   └── mrisoc_ender_bridge/
│       └── mrisoc_ender_bridge.py       # Single-file OrcaSlicer 2.5.2 plugin (v1.5.0, PL/EN, stdlib)
├── diagnostics/
│   ├── etap0_mriscoc_diagnostics.md     # Raw Stage 0 M115 / M503 / M420 V / C35 logs (PL)
│   └── backup_eeprom_c10.gco            # Ready-to-use C10 EEPROM restore script
├── docs/
│   ├── PLUGIN_GUIDE.md                  # Polish OrcaSlicer plugin manual (8 tabs)
│   ├── INFRASTRUCTURE_AND_API.md        # Polish hardware, build/OTA & REST API reference
│   ├── TROUBLESHOOTING.md               # Polish diagnostics, FAQ & safety checklist
│   ├── en/                              # English documentation (PLUGIN_GUIDE, API, TROUBLESHOOTING)
│   └── images/                          # Captured screenshots of Web UI & all 8 plugin tabs
└── test/
    └── test_plugin_stage6.py            # Unit tests (JPEG, bbox, AML C29 A, pipeline)
```

---

## Automated tests

```bash
python3 test/test_plugin_stage6.py
```

All `14/14` unit tests (`v1.5.0` PL/EN i18n, `sdListSeq` SD table sync, `thumbnail_JPG` → `thumbnail` conversion, `MINX..MAXZ` bounding box math, `ubl_load` / `aml_c29a` / `adaptive_c29` start G-code automation, anti-duplication guards, and `--postprocess` CLI mode) pass on both Python `3.9` and OrcaSlicer's bundled Python `3.12`.

---

## Operational safety

- **No automatic `M500`:** Saving to EEPROM always requires an explicit click and confirmation. Export a `C10 .gco` backup before editing kinematics or thermal parameters.
- **PTFE thermal guard (`C104`):** Stock PTFE-lined hotends degrade above `260°C`—the plugin warns and requires explicit confirmation before allowing higher targets.
- **Mutual exclusion (`409 Conflict`):** While an SD file transfer or OTA update is running, manual commands and concurrent uploads are rejected with HTTP `409`.
