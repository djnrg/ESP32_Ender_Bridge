# `MRiscoC Panel` (`v1.5.0`) Plugin Guide for OrcaSlicer 2.5.2

**Language:** [Polski](Plugin-OrcaSlicer) • **English**

← [HTTP REST API (EN)](HTTP-REST-API-%28EN%29) • [MRiscoC Calibration & Codes](MRiscoC-Calibration-and-Codes) →

The single-file Python plugin **[`mrisoc_ender_bridge.py`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py)** (`v1.5.0`, Python standard library only, bilingual **PL / EN**) brings full **MRiscoC** control, calibration, SD management, and G-code post-processing straight into **OrcaSlicer 2.5.2**.

---

## 1. Installation & Updates (macOS)

OrcaSlicer 2.5.2 requires **only one `.py` file** inside the plugin folder.

### Option A — Terminal (recommended)
```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

### Option B — OrcaSlicer GUI
1. Open **Plugins** → **Install plugin**.
2. Select `orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py`.

### First launch, permissions & language switcher
- **OrcaSlicer prompt:** Accept the one-time permission request for network access (`http://ender3v2.local`, `http://192.168.0.205`) and `threading=True`.
- **macOS 15+ (Sequoia):** Enable **OrcaSlicer** under *System Settings → Privacy & Security → Local Network*.
- **Fast `.local` lookups:** Forces `IPv4 (AF_INET)` resolution to eliminate ~5-second macOS mDNS `AAAA` stalls.
- **Language switcher (`PL` / `EN`):** Click **`PL` / `EN`** in the top-right header to translate all 8 tabs, charts, modals, and Python backend notices live (persisted in plugin config).

---

## 2. Printer Profile Setup (`230×180` JPEG Thumbnails)

In **OrcaSlicer → Printer Settings → Basic Information**, set:
- **G-code thumbnails format:** `JPG`
- **G-code thumbnails size:** `230x180` (MRiscoC `hasPreview()` requires `100..230 × ≤ 200 px` and `≤ 25000` Base64 chars).

---

## 3. Walkthrough of All 8 Tabs

A persistent **connection and telemetry bar** stays visible across all tabs: bridge/USB/SD status, nozzle `T` and bed `B` temperatures, active transfer mode (`BFT M28 B1` / `ASCII`), Wi-Fi RSSI, free PSRAM/LittleFS, `Resend` and `USB Drop/Err` counters, expandable **Options** (`Fallback HTTP`, `1..10 s` poll interval), and quick buttons (**Refresh**, **`G28`**, **`M84`**, **`C108`**, **Heaters Off**).

### Tab 1: Control & Chart (`Sterowanie i Wykres`)
![Tab 1 — Control & Chart](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab1_main.png)

- **Live temperature `<canvas>` chart:** Plots actual and target temperatures for hotend and bed (`5 / 15 / 30 min` windows), auto-scaled Y axis, and hover tooltips.
- **Editable filament presets:** `PLA (205/60°C)`, `PETG (235/80°C)`, `PCTG (255/85°C)`, `TPU-87A (225/50°C)`, `Cooldown (0/0°C)` — persisted locally with a `> 260°C` PTFE guard.

### Tab 2: Leveling & Probe (`UBL` / `Tramming` / `BLTouch`)
![Tab 2 — Leveling & Probe](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab2_leveling.png)

- **Auto Build Mesh (`C29` / `G29` / `M420 V`):** Configure margins (`L/R/F/B`), density (`X/Y`), probing temperature (`T`), `Fade Z`, interactive **`<canvas>` heatmap** with `Min`/`Max`/`Range`/`Mean` stats, and explicit saving to EEPROM slots `0..6` (`G29 S<slot>` / `M500`).
- **Bed Tramming (`4× G30` and `C35` / `G35`):** Probes all 4 corners with a `<canvas>` diagram and **M4** knob turn advisor (`CW ↻` / `CCW ↺`, target `≤ 0.05 mm`), plus LCD **`C35`** and **`C108`** buttons.
- **Tilt Mesh (`G29 L<slot>` + `G29 J`/`J2`/`J3`):** 3/4-point mesh tilting with a before/after `ΔZ` comparison table.
- **Probe Test & BLTouch (`M48`, `M851`, `C851`):** Live `M48` repeatability chart (auto-toggling HS `M401 S0` / `M401 S1` when `E` is enabled), plus `M851` and `C851` editors.

### Tab 3: Thermals (`MPC` & `Bed PID`)
![Tab 3 — Thermals (MPC & PID)](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab3_thermal.png)

- **Hotend MPC (`M306`):** Reads from `M503`, runs `M306 T` autotune with live phase & heating/cooling + PWM chart, and renders a *Before vs After (Δ)* table.
- **Bed PID (`M304` / `M303 E-1`):** Bed autotune with live cycle count and `B@` power plot.
- **`C104 U1 T_` Thermal Guard:** Hidden behind an advanced toggle with mandatory confirmation above `260°C`.

### Tab 4: Kinematics (`C100–C125`)
![Tab 4 — Kinematics (C100–C125)](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab4_kinematics.png)

- Reads `C100` (optional `Z`), `C101`, `C102`, and `C125` directly from `M503`.
- Enforces `C100 < C102 ≤ C101` relational validation with a live `<canvas>` envelope preview.
- **Test Park (`G27 P2`)** guarded by a prior `G28` check.

### Tab 5: LCD Themes (`C11`)
![Tab 5 — LCD Themes (C11)](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab5_lcd.png)

- **6 built-in palettes:** `MRiscoC Default`, `Dark Cyan`, `Deep Black & Blue`, `Amber / Orange Dark`, `Emerald Matrix`, `Crimson Graphite`.
- Live ProUI `<canvas>` preview, full 18-slot DWIN editor (`E2..E19`, `R:0..31`, `G:0..63`, `B:0..31`), live apply (`C11 E0`), optional `M500`, and `.gco` export.

### Tab 6: SD Card (`Karta SD`)
![Tab 6 — SD Card](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab6_sd.png)

- MicroSD browser (`M20 L`) for `.gcode` and `.gco` files with subdirectory support, `8.3` mapping, and macOS junk filtering (`._*`, `.Spotlight-V100`).
- Search, start print (`M23` + `M24`), clean cancel (`M524`), delete (`M30`), and live spooling mode badge (`PSRAM ≤ 6 MB` / `LittleFS > 6 MB`).

### Tab 7: Slicing & Thumbnails (`Slicing i Miniatury`)
![Tab 7 — Slicing & Thumbnails](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab7_slicing.png)

- **`BFT (M28 B1)` toggle** (`POST /api/bridge/bft`) and live `M115` capability badges (`BINARY_FILE_TRANSFER`, `PROUI_AML`).
- **`SlicingPipeline` (`Step.psGCodePostProcess`) & `--postprocess` CLI:** Persisted in `~/.mrisoc_ender_bridge_pipeline.json`; converts `thumbnail_JPG` → `thumbnail` (`230×180`, `≤ 25000` Base64 chars), injects MRiscoC metadata (`;MINX..MAXZ`), and automates post-`G28` leveling (`ubl_load`, `aml_c29a`, `adaptive_c29` + `C108` + optional `G29 S<slot>`).
- **Local `.gcode` inspector:** Preview extracted JPEG thumbnails and reports, inspect/save processed G-code via the built-in modal (no `blob:` WKWebView navigation), or upload straight to SD over `M28 B1`.

### Tab 8: Console & `C10` Backup (`Konsola i Backup C10`)
![Tab 8 — Console & C10 Backup](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab8_console.png)

- Live `G / M / T / C` serial console (`TX>` / `RX<`), quick diagnostic buttons (`M115`, `M503`, `M420 V`, `M114`, `C108`), and cyclic `M105` filter.
- **`C10 .gco` backup generator** from `M503` (including the mandatory trailing space after `C10`) and explicit `M500` EEPROM save button.

---

## 4. `--postprocess` CLI Mode & `Plugins` Quick Action

- **OrcaSlicer Post-processing Script (CLI):**
  ```bash
  python3 ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py --postprocess
  ```
- **Quick action in the `Plugins` menu:** **`MRiscoC Dismiss LCD (C108) & Ping`** (`ScriptPluginCapabilityBase`) — checks bridge connectivity and dismisses any waiting LCD screen (e.g. after `G29` or `C35`) in one click.
