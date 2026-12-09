# Roadmap, Verification & Changelog

**Language:** [Polski](Roadmapa-i-Zmiany) • **English**

← [Troubleshooting & Safety](Troubleshooting-and-Safety) • [Home (EN)](Home-%28EN%29) →

---

## 1. Completed Stages (0–6) — Hardware Verified

| Stage | Status | Scope & Key Outcomes |
| :--- | :---: | :--- |
| **Stage 0** | ✅ Complete | MRiscoC hardware diagnostics (`Ender3V2-422-BLTUBL-MPC`), confirmed `Cap:` flags, `M115`/`M503`/`M420 V`/`G28`/`C35`/`C108` behavior, and saved [`backup_eeprom_c10.gco`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/backup_eeprom_c10.gco). |
| **Stage 1** | ✅ Complete | 16 MB partition table (`2× 2 MB` OTA + `~11.875 MB` LittleFS), `ArduinoOTA` + `scripts/ota_auth.py`, `POST /api/bridge/ota`, HTTP OTA form in `DASHBOARD_HTML`, and `M21` LCD refresh after `print=0` uploads. |
| **Stage 2** | ✅ Complete | Multiline command engine (`10 × 64 KB` PSRAM `/api/bridge/exec`), `busy: processing` timeout refresh (up to `1200 s`), 128-slot PSRAM console ring, Core 0 USB RX hardening (`16× URBs`, `16 KB SPSC`, `10/10` zero-drop `M503` bursts). |
| **Stage 3** | ✅ Complete | OrcaSlicer 2.5.2 `MRiscoC Panel` plugin (stdlib only, fast `.local` IPv4 resolution, `Fallback HTTP` drawer, `<canvas>` temperature chart, editable filament presets, `G/M/T/C` console, `C108 & Ping` quick action). |
| **Stage 4** | ✅ Complete | MRiscoC calibration suite: UBL/Bilinear heatmap + EEPROM slots `0..6`, `4× G30` Bed Tramming + M4 turn advisor + `C35`/`C108`, Tilt Mesh, `M48` Probe Test (`M401 S0/S1`), Hotend MPC `M306 T`, Bed PID `M303 E-1`, Kinematics `C100–C125`/`G27 P2`, LCD Color Themes `C11` (6 palettes + `<canvas>` preview), and `C10 .gco` backup generator. |
| **Stage 5** | ✅ Complete | Printer SD management (`M20 L`, `M23+M24`, `M30`, `M524`), SD Card tab, hybrid PSRAM (`≤ 6 MB`) + LittleFS (`> 6 MB`, `/spool.gcode`) spooler; verified on hardware (`2.13 MB` PSRAM, `7.27 MB` LittleFS, `413` guard, `usbRxDrop=0`). |
| **Stage 6** | ✅ Complete | **Marlin Binary File Transfer (`M28 B1`)** (`96 B`, Fletcher-16, **`12.11–12.61 KB/s`**, `0` resends, 1:1 raw bytes), `SlicingPipeline` + `--postprocess` CLI, **`230×180` JPEG thumbnails** (verified on ProUI LCD!), `ubl_load`/`aml_c29a`/`adaptive_c29` automation, and local `.gcode` inspector. |

---

## 2. Recent Releases & Fixes

### `v1.4.1` (`1.4.1-etap6`) & Plugin `v1.5.0` (Bilingual PL / EN)
- **Firmware `1.4.1-etap6`:**
  - Raised HTTP upload RX inactivity timeout to **`60 s`** (`HTTP_UPLOAD_RX_TIMEOUT_S = 60`) for `/api/files/local` and `/api/bridge/ota`.
  - Added disconnect logging to console and `lastError` (`Przerwano upload HTTP po rozlaczeniu klienta`).
  - Added `sdListSeq`, `sdRefreshing`, and `sdMediaPresent` to `/api/bridge/status` for reliable SD table synchronization.
- **`MRiscoC Panel` Plugin `v1.5.0`:**
  - Full live bilingual (**PL / EN**) UI and Python backend with persistent language selection.
  - Fixed SD table synchronization (`sdListSeq`) and large-file upload timeout handling.
- **Automated tests:** `python3 test/test_plugin_stage6.py` — **`14/14` unit tests passing** (`TestI18nAndVersion150`, `TestStage6ThumbnailsAndBbox`, `TestStage6MeshAutomationAndPipeline`, `TestStage6HttpClient`).

---

## 3. Backlog (Planned Optional Enhancements)

- Periodic **`M27`** polling for live SD print progress in `GET /api/job`, pause/resume (**`M25`/`M24`**), and host print screen commands (**`M75`/`M73`/`M77`**).
- **Firmware Retraction (`M207`/`M208`)** tuning panel in the OrcaSlicer plugin.
- Optional **`X-Api-Key`** header validation against `OCTOPRINT_API_KEY`.
- Optional **`/ws` WebSocket** console stream.

> See the full Polish design plan in [`Plan_Wdrozenia_ESP32_S3_Ender3.md`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/Plan_Wdrozenia_ESP32_S3_Ender3.md).
