# MRiscoC Calibration & Command Reference (Ender 3 V2)

**Language:** [Polski](Kalibracja-i-Kody-MRiscoC) • **English**

← [OrcaSlicer Plugin Guide](OrcaSlicer-Plugin-Guide) • [Troubleshooting & Safety](Troubleshooting-and-Safety) →

All commands and response formats on this page are **hardware-verified** on a **Creality Ender 3 V2** (`4.2.2` board, BLTouch, Dual-Z) running **`Marlin 2.1.4 MRiscoC Ender3V2-422-BLTUBL-MPC`** (raw logs in [`diagnostics/etap0_mriscoc_diagnostics.md`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/etap0_mriscoc_diagnostics.md)).

---

## 1. Verified Hardware Profile (`M115` / `M503`)

| Property | Verified Machine Output | Implementation Note |
| :--- | :--- | :--- |
| **Firmware** | `Marlin 2.1.4 MRiscoC Ender3V2-422-BLTUBL-MPC` | `ADVANCED_OK` enabled — responses terminate with `ok P15 B15`. |
| **Bed Leveling** | **UBL** (`v1.01`, `7` EEPROM slots, active slot `0`) | `M420 V` outputs `Bed Topography Report:` (rows `4..0`, bracketed `[...]` active cell). |
| **BLTouch Probe** | `M851 X-44.00 Y-6.00 Z-2.26`, `C851 F0.00000 S480 M0`, `M401 S1` | HS Mode (`M401 S1`) requires temporary `M401 S0` during `M48 E`. |
| **Thermal Control** | Hotend: **MPC** (`M306`), Bed: **PID** (`M304`) | Tune hotend via `M306 T` (not `M303`). |
| **Physical Bounds** | `C100 X0 Y0`, `C101 X248 Y231 Z250`, `C102 X230 Y230`, `C125 X240 Y221 Z20` | `M503` omits `Z` in `C100` (`Z` is optional). |
| **Key `Cap:` Flags** | `BINARY_FILE_TRANSFER:1`, `PROUI_AML:1`, `EXTENDED_M20:1`, `LONG_FILENAME:1`, `LFN_WRITE:1`, `HOST_ACTION_COMMANDS:1`, `PROMPT_SUPPORT:1`, `EMERGENCY_PARSER:1` | `MEATPACK:0`, `CONFIG_EXPORT:0`. |

---

## 2. MRiscoC `C`-Code & Key `G`/`M`-Code Reference

| Command | Syntax & Purpose | Rules & Gotchas |
| :--- | :--- | :--- |
| **`C10 `** | Config script header in `.gco` files (e.g. `C10 ; Backup`) | **Mandatory trailing space after `C10`!** Without it, ProUI will not treat the file as a config script. Reference backup: [`diagnostics/backup_eeprom_c10.gco`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/backup_eeprom_c10.gco). |
| **`C11`** | `C11 En Rn Gn Bn` (`E2..E19`, `R:0..31`, `G:0..63`, `B:0..31`) + `C11 E0` | Updates ProUI LCD colors live (`C11 E0` refreshes preview; `M500` saves to EEPROM). |
| **`C29`** | `C29 L_ R_ F_ B_ T_ N_ X_ Y_` or **`C29 A`** (AML 2.0) | Sets UBL mesh margins, density, and bed temp; `C29 A` triggers Adaptive Mesh Leveling 2.0. |
| **`C35`** | ProUI 4-corner Bed Tramming Wizard on LCD | Requires prior `G28`. **Displays values on the LCD only** (not over serial). Dismiss with **`C108`**. Use `4× G30` in the plugin for numeric readouts. |
| **`C100` / `C101`** | `C100 X_ Y_ [Z_]` (min), `C101 X_ Y_ Z_` (max) | Physical axis travel limits. |
| **`C102`** | `C102 X_ Y_` | Printable bed size — must satisfy **`C100 < C102 ≤ C101`**. |
| **`C104`** | `C104 U1 T_` | Unlocks hotend max temperature. **PTFE warning:** do not exceed **`260°C`** on a stock PTFE-lined hotend (PCTG prints at `255/85°C`). |
| **`C108`** | `C108` | Remotely confirms/dismisses waiting LCD prompts (e.g. Mesh Viewer after `G29` or `C35` screen). |
| **`C125` + `G27 P2`** | `C125 X_ Y_ Z_` (park position) + `G27 P2` (test park) | Run **`G28`** first or Marlin returns `Head cannot be parked`. |
| **`C851`** | `C851 [F_] S_ M_` | BLTouch probing speed and multi-probe settings. |
| **`M48` + `M401`** | `M48 [P_ V_ E L_]` | Probe repeatability test. Option `E` conflicts with HS Mode (`M401 S1`) — the plugin toggles `M401 S0` / `M401 S1` automatically. |
| **`M306`** | `M306 T` (autotune) / `M306 E0 P_ C_ R_ A_ F_ H_` | Model Predictive Control (MPC) for the hotend. |
| **`M303` / `M304`** | `M303 E-1 S60 C8` / `M304 P_ I_ D_` | Heated bed PID autotune and parameters. |
| **`M524`** | `M524` | Preferred clean SD print cancel in MRiscoC (rather than `M25` alone). |
| **`M500`** | `M500` | Commits active RAM settings to EEPROM. **Never auto-executed** by the bridge or plugin. |

---

## 3. Recommended Calibration Workflow

1. **Back up EEPROM:** In **Console & `C10` Backup**, export a `C10 .gco` snapshot from `M503`.
2. **Kinematics & Parking (`C100–C125`):** Verify axis limits (especially with Dual-Z) and test `G28` → `G27 P2`.
3. **Thermals (`M306 T` + `M303 E-1`):** Run hotend MPC and bed PID autotunes, review *Before vs After*, and save with `M500`.
4. **Bed Tramming (`4× G30` or `C35`):** Level all 4 corners using the M4 knob turn advisor down to `≤ 0.05 mm`.
5. **Probe Repeatability (`M48`) & Z-Offset (`M851`):** Confirm BLTouch stability (`σ < 0.01 mm`) and dial in first-layer Z-offset.
6. **UBL Mesh (`C29` + `G29 P1` + `G29 P3` + `G29 S0` + `M500`):** Build a baseline mesh in slot `0` and select your start-G-code leveling mode (`ubl_load`, `aml_c29a`, or `adaptive_c29`) in **Slicing & Thumbnails**.
