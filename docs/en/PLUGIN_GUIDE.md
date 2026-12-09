# `MRiscoC Panel` Plugin Guide for OrcaSlicer 2.5.2

**Language:** [Polski](../PLUGIN_GUIDE.md) • **English**

This guide covers installing, configuring, and using **`mrisoc_ender_bridge.py` (`v1.5.0`)** in **OrcaSlicer 2.5.2** (macOS) with the **ESP32-S3-N16R8 ↔ Ender 3 V2 (MRiscoC)** bridge.

← [Back to README](../../README.en.md) • [GitHub Wiki](https://github.com/djnrg/ESP32_Ender_Bridge/wiki/Home-%28EN%29) • [Infrastructure & REST API](INFRASTRUCTURE_AND_API.md) • [Troubleshooting](TROUBLESHOOTING.md)

---

## 1. Installation & Updates (macOS)

OrcaSlicer 2.5.2 requires **only one `.py` file** inside the plugin directory. The plugin uses Python's standard library exclusively—no `pip install` needed.

### Option A — Terminal (recommended)

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

### Option B — OrcaSlicer GUI

1. Open the **Plugins** menu in OrcaSlicer 2.5.2.
2. Click **Install plugin** and select [`orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py`](../../orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py).

### First launch & permissions

- **OrcaSlicer permission prompt:** On first load, OrcaSlicer asks once for network access (`http://ender3v2.local`, `http://192.168.0.205`) and background threading (`threading=True`). Accept it.
- **macOS 15+ (Sequoia) Local Network:** Go to *System Settings → Privacy & Security → Local Network* and make sure **OrcaSlicer** is allowed.
- **Fast `.local` resolution:** The plugin forces `IPv4 (AF_INET)` lookups so macOS doesn't stall ~5 seconds on mDNS `AAAA` queries.
- **Language switcher (`PL` / `EN`, since `v1.5.0`):** Use the **`PL` / `EN`** buttons in the top-right header bar to switch the entire UI (all 8 tabs, charts, modals, and Python backend notices) between Polish and English. Your selection is persisted in the plugin configuration.

---

## 2. Printer Profile Setup (for LCD JPEG Thumbnails)

To show color model previews on the Ender 3 V2 ProUI LCD after uploading over Wi-Fi (`M28 B1`), set these options in **OrcaSlicer → Printer Settings → Basic Information**:

- **G-code thumbnails format:** `JPG`
- **G-code thumbnails size:** `230x180` (MRiscoC `hasPreview()` requires width `100..230 px`, height `≤ 200 px`, and a Base64 payload `≤ 25000` chars ≈ `18.3 KB` raw JPG).

---

## 3. Walkthrough of All 8 Tabs

At the top of **MRiscoC Panel**, a persistent **connection and telemetry bar** stays visible across every tab:
- Bridge status (`Mostek Online`), USB link (`USB: Ender 3 V2 Połączona`), SD card state, live nozzle `T` and bed `B` temperatures, active transfer mode (`BFT M28 B1` / `ASCII`), Wi-Fi RSSI, free PSRAM/LittleFS, plus `Resend` and `USB Drop/Err` counters.
- Quick host presets (`ender3v2.local`, `192.168.0.205`), expandable **Options** (`Fallback HTTP`, `1..10 s` poll interval), and global quick buttons: **`Odśwież`** (Refresh), **`G28`**, **`M84`**, **`C108`** (dismiss LCD prompt), and **`Stop Grzania`** (Heaters Off).

---

### Tab 1: Control & Chart (`Sterowanie i Wykres`)

![Tab 1 — Control & Chart](../images/plugin_tab1_main.png)

- **Live temperature `<canvas>` chart:** Plots actual and target temperatures for both hotend and bed with `5 / 15 / 30 min` windows, auto-scaled Y axis, and hover tooltips.
- **Editable filament presets:** Ships with `PLA (205/60°C)`, `PETG (235/80°C)`, `PCTG (255/85°C)`, `TPU-87A (225/50°C)`, and `Cooldown (0/0°C)`. You can edit and save presets locally in the plugin config.
- **Thermal guard:** Targets above `260°C` trigger a PTFE safety warning.

---

### Tab 2: Leveling & Probe (`Poziomowanie i Sonda`)

![Tab 2 — Leveling & Probe](../images/plugin_tab2_leveling.png)

All **MRiscoC (`BLTUBL`)** bed geometry tools live here:

1. **Auto Build Mesh (`C29` / `G29` / `M420 V`):**
   - Configure margins (`L/R/F/B`), grid density (`X/Y`), probing bed temperature (`T`), and `Fade Z`.
   - Optional `M190`, `G28`, `G29 P1`, `G29 P3`, `C108`, and `M420 S1/S0` steps.
   - Interactive **`<canvas>` heatmap** and Z-offset table with `Min`, `Max`, `Range`, and `Mean` stats, plus explicit saving to EEPROM slots `0..6` (`G29 S<slot>` / `M500`).
2. **Bed Tramming (`4× G30` and `C35` / `G35`):**
   - Probes all 4 corners (`G28 + 4× G30`), draws a corner `<canvas>` diagram, and calculates exact **M4** knob turns (`CW ↻` / `CCW ↺`, target `≤ 0.05 mm`).
   - Includes the LCD **`C35`** wizard button (with a reminder to read corner values on the printer LCD and reset bounds after `AML`) and **`C108`**.
3. **Tilt Mesh (`G29 L<slot>` + `G29 J`/`J2`/`J3`):**
   - Tilts a saved mesh using 3 or 4 probe points, showing a before/after `ΔZ` comparison table.
4. **Probe Test & BLTouch (`M48`, `M851`, `C851`):**
   - Runs `M48` repeatability tests with a live sample chart and standard deviation readout.
   - When option `E` (stow/deploy between probes) is enabled, the plugin temporarily disables HS mode (`M401 S0`) and restores `M401 S1` afterward.
   - Edit `M851 X/Y/Z` probe offsets and `C851 F/S/M` probing speed/multi-probe settings in RAM or EEPROM (`M500`).

---

### Tab 3: Thermals — MPC & Bed PID (`Termika`)

![Tab 3 — Thermals (MPC & PID)](../images/plugin_tab3_thermal.png)

- **Hotend MPC (`M306`):** Reads and edits `P / C / R / A / F / H` from `M503`, runs `M306 T` autotune with live phase updates and a heating/cooling + PWM chart, and prints a *Before vs After (Δ)* table.
- **Bed PID (`M304` / `M303 E-1`):** Reads `Kp / Ki / Kd`, runs `M303 E-1 S.. C..` autotune with cycle counting and live `B@` power plotting.
- **Save behavior:** Separate buttons for applying to RAM only vs committing to EEPROM (`M500`).
- **Max hotend temperature (`C104 U1 T_`):** Tucked behind an advanced toggle with a mandatory confirmation for all-metal hotends above `260°C`.

---

### Tab 4: Kinematics (`Kinematyka C100–C125`)

![Tab 4 — Kinematics (C100–C125)](../images/plugin_tab4_kinematics.png)

- **Read from `M503`:** Populates `C100` (min X/Y/[Z]), `C101` (max X/Y/Z), `C102` (printable bed X/Y), and `C125` (park position X/Y/Z) directly from the printer.
- **Geometry validation:** Enforces `C100 < C102 ≤ C101` before sending anything, protecting Dual-Z hardware from crashing into physical limits.
- **Envelope `<canvas>` preview:** Shows physical bounds, printable area, and park coordinates.
- **Test Park (`G27 P2`):** Verifies `G28` has been run first to avoid `Head cannot be parked` errors.

---

### Tab 5: LCD Themes (`Motywy LCD C11`)

![Tab 5 — LCD Themes (C11)](../images/plugin_tab5_lcd.png)

- **6 built-in palettes:** `MRiscoC Default`, `Dark Cyan`, `Deep Black & Blue`, `Amber / Orange Dark`, `Emerald Matrix`, and `Crimson Graphite`.
- **ProUI LCD `<canvas>` preview:** See how the Ender 3 V2 screen will look before sending commands.
- **Full DWIN editor (`E2..E19`):** Adjust all 18 UI color slots in native DWIN ranges (`R: 0..31`, `G: 0..63`, `B: 0..31`), apply live over USB (`C11 E2..E19` + `C11 E0`), optionally save with `M500`, or export a `C10/C11 .gco` script.

---

### Tab 6: SD Card (`Karta SD`)

![Tab 6 — SD Card](../images/plugin_tab6_sd.png)

- **SD file browser (`M20 L`):** Lists `.gcode` and `.gco` files on the printer's microSD card (supports subdirectories, maps long filenames to Marlin `8.3` paths, and automatically filters macOS junk like `._*` and `.Spotlight-V100`).
- **File actions:** Search, filter by folder, start print with confirmation (`M23` + `M24`), cancel active print (`M524`), and delete files (`M30`).
- **Spooling indicator:** Shows whether the bridge is buffering in `PSRAM ≤ 6 MB` or `LittleFS > 6 MB`.

---

### Tab 7: Slicing & Thumbnails (`Slicing i Miniatury`)

![Tab 7 — Slicing & Thumbnails](../images/plugin_tab7_slicing.png)

This tab drives the **Stage 6** workflow (binary SD transfer `M28 B1`, OrcaSlicer post-processing, and LCD thumbnails):

1. **BFT (`M28 B1`) status & toggle:** Displays `M115` capability flags (`BINARY_FILE_TRANSFER: 1`, `PROUI_AML: 1`) and lets you toggle BFT (`POST /api/bridge/bft`).
2. **`SlicingPipeline` (`Step.psGCodePostProcess`) & `--postprocess` CLI:**
   - Settings are stored in `~/.mrisoc_ender_bridge_pipeline.json` (shared with OrcaSlicer's CLI *Post-processing scripts* mode).
   - **JPEG thumbnail formatter (`230×180`):** Converts `thumbnail_JPG` blocks into `thumbnail` headers with the exact Base64 length expected by `hasPreview()` (`≤ 25000` chars), strips incompatible PNG/QOI blocks, and injects MRiscoC headers (`;FLAVOR:Marlin`, `;TIME`, `;Filament used`, `;Layer height`, `;MINX..MAXZ`, `;POSTPROCESSED`).
   - **Post-`G28` leveling automation:** Choose `ubl_load`, `aml_c29a` (`C29 A` — Adaptive Mesh Leveling 2.0), or `adaptive_c29` (`C29 L/R/F/B` auto-fitted to the model's `MINX..MAXY` bounding box), with automatic Mesh Viewer dismissal (`C108`), optional mesh slot save (`G29 S<slot>`), and anti-duplication guards.
3. **Local `.gcode` inspector:** Load a sliced file from disk, preview the extracted JPEG thumbnail and post-processor report, inspect/save the processed G-code via the built-in modal, or upload straight to the printer's SD card over `M28 B1`.

---

### Tab 8: Console & `C10` Backup (`Konsola i Backup C10`)

![Tab 8 — Console & C10 Backup](../images/plugin_tab8_console.png)

- **Serial console (`G / M / T / C`):** Live `TX>` / `RX<` stream (`/api/bridge/console`), quick diagnostic buttons (`M115`, `M503`, `M420 V`, `M114`, `C108`), cyclic `M105` filter, and full support for MRiscoC `C` commands.
- **`C10 .gco` backup generator:** Fetches `M503` and formats a ready-to-run configuration script starting with `C10 ` (with the required trailing space), ready to copy or download.
- **Explicit EEPROM save (`M500`):** Manual button with a confirmation prompt.

---

## 4. Quick Action in the `Plugins` Menu

The plugin also registers **`MRiscoC Dismiss LCD (C108) & Ping`** (`ScriptPluginCapabilityBase`), which checks bridge/printer connectivity and dismisses any waiting LCD prompt (such as after `G29` or `C35`) in one click.
