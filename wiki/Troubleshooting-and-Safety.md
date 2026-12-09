# Troubleshooting, FAQ & Operational Safety

**Language:** [Polski](Diagnostyka-i-Bezpieczenstwo) • **English**

← [MRiscoC Calibration & Codes](MRiscoC-Calibration-and-Codes) • [Roadmap & Changelog](Roadmap-and-Changelog) →

---

## 1. USB & Printer Detection Issues

### Symptom: `connected: false` even with the USB cable plugged in
- **Turn on the printer's 24V PSU:** Because `VBUS (+5V)` is isolated on the 2-port breakout, the `CH340G` chip on the `4.2.2` mainboard is never powered over USB. **The ESP32-S3 detects the printer only when the Ender 3 V2's 24V power supply is switched on.**
- **Verify ESP32-S3 port assignment:** The printer cable must be plugged into the **Native USB OTG (`GPIO 19/20`)** port, and the 5V supply into the **UART** port.
- **Verify baud rate:** `PRINTER_USB_BAUD` in `include/config.h` defaults to **`250000`** for MRiscoC. Switch it to `115200` for stock Creality/Marlin firmware.
- **Verify build flags in `platformio.ini`:** Keep `-DARDUINO_USB_MODE=1` and `-DARDUINO_USB_CDC_ON_BOOT=0`.

---

## 2. Wi-Fi, mDNS (`.local`), and OrcaSlicer on macOS

### Symptom: Timeouts or slow connections to `http://ender3v2.local`
- **macOS 15+ (Sequoia) Local Network permission:** Open *System Settings → Privacy & Security → Local Network* and enable **OrcaSlicer**.
- **Fallback IP:** In `MRiscoC Panel`, expand **Options** in the top bar and enter the bridge's static IP under `Fallback HTTP` (e.g. `http://192.168.0.205`).
- **Plugin does not load in OrcaSlicer:** Confirm `~/Library/Application Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/` contains **exactly one** `.py` file (`mrisoc_ender_bridge.py`).

---

## 3. HTTP Status Codes & Error Messages

| Code / Message | Cause | Fix |
| :--- | :--- | :--- |
| **`HTTP 409 Conflict`** | An SD file transfer (`M28` / `M28 B1`) or Wi-Fi OTA update is currently running. | Wait for the active transfer or OTA to finish, then retry. |
| **`HTTP 413 Payload Too Large`** | A G-code file `> 6 MB` exceeds free space on the `LittleFS` partition (~`11.8 MB` minus `64 KB` safety margin). | Slice a smaller file or inspect `fsFree` in `/api/bridge/status`. |
| **`Przerwano upload HTTP po rozlaczeniu klienta`** | Client (OrcaSlicer/browser) closed the connection mid-upload or exceeded `HTTP_UPLOAD_RX_TIMEOUT_S` (`60 s`). | Check Wi-Fi signal (`wifiRssi` in `/api/bridge/status`) and ensure firmware `1.4.1-etap6` + plugin `v1.5.0`. The bridge cleans up its spool buffer and returns to `IDLE` automatically. |
| **`No media` / SD read error** | No microSD card is inserted in the printer or it is unmounted (`sdMediaPresent: false`). | Insert a microSD card and click **Refresh** (`M21` + `M20 L`). |
| **`Head cannot be parked`** | `G27 P2` was invoked before homing. | Run **`G28`** (Home All) first, then run `G27 P2`. |

---

## 4. MRiscoC Quirks & LCD Thumbnails

- **`C35` prints no numbers to the serial console:** MRiscoC shows 4-corner tramming values **only on the printer LCD**. Use **`4× G30`** in *Leveling & Probe* for numeric values and M4 knob turns, and click **`C108`** to dismiss the `C35` LCD screen.
- **`M48 E` with BLTouch HS Mode (`M401 S1`):** Option `E` (stow between probes) conflicts with High-Speed mode. The plugin automatically switches to `M401 S0` for the test and restores `M401 S1` afterward.
- **No thumbnail shown on the LCD after upload:**
  1. Set OrcaSlicer's printer profile to **`230x180/JPG`** (never PNG).
  2. Confirm **BFT (`M28 B1`)** is enabled in **Slicing & Thumbnails** (`Cap:BINARY_FILE_TRANSFER:1`). Standard ASCII `M28` strips comment-based thumbnails.
  3. Keep Base64 thumbnail size `≤ 25000` characters (`≤ 18.3 KB` raw JPG) and run the file through `SlicingPipeline` or `--postprocess`.

---

## 5. Operational Safety Checklist

1. **Keep a `C10 ` EEPROM backup:** Export a `C10 .gco` script before modifying `C100–C102`, `C125`, or MPC/PID values (baseline: [`diagnostics/backup_eeprom_c10.gco`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/backup_eeprom_c10.gco)).
2. **No automatic `M500`:** Neither firmware nor plugin writes to EEPROM without explicit user confirmation.
3. **Respect the `260°C` PTFE limit:** Never exceed `260°C` (`C104 U1 T_`) on a stock PTFE-lined hotend.
4. **Watch transmission counters:** `Resend` and `usbRxDrop` / `usbRxErr` in the top bar (and `/api/bridge/status`) should remain `0` during normal operation.
