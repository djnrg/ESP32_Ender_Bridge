# ESP32-S3 ↔ Creality Ender 3 V2 Bridge (`MRiscoC`) — Wiki

**Language:** [Polski](Home) • **English**

Welcome to the official Wiki for **ESP32_Ender_Bridge** — an autonomous **Wi-Fi ↔ USB OTG Host** bridge running on an **ESP32-S3-N16R8**, paired with the bilingual **MRiscoC Panel** (`v1.5.0`) plugin for **OrcaSlicer 2.5.2**.

It lets you upload G-code wirelessly (complete with color JPEG thumbnails for the printer LCD), start and cancel autonomous SD prints, and run full printer calibrations on a **Creality Ender 3 V2** (BLTouch + Dual-Z + **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud) through a single asynchronous HTTP REST API on port `80`.

> **Project status:** Stages **0–6 complete and verified on hardware**  
> **ESP32-S3 Firmware:** `1.4.1-etap6` (`v1.4.1`) • **OrcaSlicer 2.5.2 Plugin:** `v1.5.0` (**PL / EN**) • **Unit tests:** `14/14` passing

---

## Key Capabilities

| Area | Implementation |
| :--- | :--- |
| **USB OTG Host (`250000` baud)** | Dedicated USB tasks pinned to **Core 0** (`16× Bulk IN URBs`, `16 KB` SPSC ring buffer), supporting `CH340G` / `CP210x` / `CDC-ACM`, with live `usbRxDrop` and `usbRxErr` counters. |
| **Hybrid Spooler (`GcodeSource`)** | Files `≤ 6 MB` stay entirely in **8 MB OPI PSRAM** (zero Flash wear). Files `> 6 MB` (up to ~`11.8 MB`) spool to **LittleFS** (`/spool.gcode`) and are deleted immediately after SD transfer. |
| **Binary File Transfer (`M28 B1`)** | **Marlin BFT** (`96 B` payload, Fletcher-16 frames, `~12.1–12.6 KB/s`, `0` resends) preserving raw bytes 1:1—including **`230×180` JPEG thumbnails**—with automatic fallback to ASCII `M28`. |
| **Autonomous SD Printing** | Jobs run locally from the printer's microSD card (`M23` + `M24`, clean cancel via `M524`, file listing `M20 L` / `M21`, delete via `M30`). Dropping Wi-Fi mid-print never interrupts the printer. |
| **`MRiscoC Panel` Plugin (`v1.5.0`)** | 8-tab Python plugin (stdlib only, live **PL / EN** switcher) supporting `G / M / T / C` commands, `<canvas>` charts, UBL/Tramming/M48/MPC/PID/Kinematics/LCD `C11` themes, and `SlicingPipeline`. |
| **Dual Wi-Fi OTA** | Wireless firmware updates via `ArduinoOTA` (`PlatformIO`) or HTTP (`POST /api/bridge/ota`) from the built-in web dashboard (`GET /`). |

---

## System Architecture

```mermaid
flowchart LR
    subgraph Host["macOS / OrcaSlicer 2.5.2"]
        OP["Native OctoPrint API"]
        PL["MRiscoC Panel Plugin (8 tabs, PL/EN)"]
        SP["SlicingPipeline (JPEG 230x180 + AML)"]
    end

    subgraph ESP["ESP32-S3-N16R8 (ender3v2.local :80)"]
        HTTP["ESPAsyncWebServer (:80) + DASHBOARD_HTML"]
        SPOOL["Hybrid Spooler\nPSRAM ≤ 6 MB / LittleFS > 6 MB"]
        BRIDGE["MarlinBridge (Core 1)\nM28 B1 BFT / ASCII / Exec / Console"]
        USB["USB OTG Host (Core 0)\n16x Bulk IN URBs + 16 KB SPSC"]
    end

    subgraph HW["VBUS Isolation + Printer"]
        BRK["2-Port USB Breakout\nVBUS (+5V) DISCONNECTED\nGND, D+, D-"]
        PRN["Creality Ender 3 V2\n4.2.2 Board (CH340G @ 250000 baud)\nMRiscoC BLTUBL-MPC + microSD"]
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

## Interface Preview

| Built-in ESP32-S3 Web Dashboard (`GET /`) | `MRiscoC Panel` Plugin in OrcaSlicer 2.5.2 |
| :---: | :---: |
| ![ESP32-S3 Web Dashboard](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/esp32_dashboard.png) | ![MRiscoC Panel in OrcaSlicer](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab1_main.png) |

---

## Wiki Table of Contents

| Page | Topics Covered |
| :--- | :--- |
| **[Quick Start & Hardware](Quick-Start-and-Hardware)** | 2-port `VBUS`-isolated wiring, hardware requirements, PlatformIO setup, OrcaSlicer OctoPrint connection, and plugin install. |
| **[Firmware, Partitions & OTA](Firmware-Partitions-and-OTA)** | `16 MB` partition table, `platformio.ini`, `include/secrets.h`, `ArduinoOTA`, `HTTP OTA`, and the built-in emergency web UI (`GET /`). |
| **[BFT Protocol & Spooling](BFT-Protocol-and-Spooling)** | Core 0 USB OTG Host architecture, PSRAM vs LittleFS routing, `M28 B1` (Fletcher-16) binary framing, and `230×180` JPEG thumbnails. |
| **[HTTP REST API (EN)](HTTP-REST-API-%28EN%29)** | Full OctoPrint and `/api/bridge/*` endpoint reference, error codes (`409`/`413`), and `curl` examples. |
| **[OrcaSlicer Plugin Guide](OrcaSlicer-Plugin-Guide)** | Complete walkthrough of all **8 tabs** (with screenshots), `SlicingPipeline`, and `--postprocess` CLI mode. |
| **[MRiscoC Calibration & Codes](MRiscoC-Calibration-and-Codes)** | Reference for `C10`, `C11`, `C29`, `C35`/`G30`, `C100–C125`, `C104`, `C108`, `M48`, `M306` MPC, `M303`/`M304` PID, and Stage 0 hardware profile. |
| **[Troubleshooting & Safety](Troubleshooting-and-Safety)** | Common issues (24V USB power, macOS Sequoia, `409`/`413`, `C35`, `M48 E`, LCD thumbnails) and operational safety checklist. |
| **[Roadmap & Changelog](Roadmap-and-Changelog)** | Stages 0–6 summary, `v1.4.1` release, plugin `v1.5.0`, automated tests, and post-Stage 6 backlog. |
