# Troubleshooting & Operational Safety

**Language:** [Polski](../TROUBLESHOOTING.md) • **English**

Common issues, HTTP error codes, MRiscoC quirks, and safety checks for the **ESP32-S3 ↔ Ender 3 V2 (MRiscoC)** bridge.

← [Back to README](../../README.en.md) • [GitHub Wiki](https://github.com/djnrg/ESP32_Ender_Bridge/wiki/Home-%28EN%29) • [Plugin User Guide](PLUGIN_GUIDE.md) • [Infrastructure & REST API](INFRASTRUCTURE_AND_API.md)

---

## 1. USB & Printer Detection Issues

### Symptom: `connected: false` even with the USB cable plugged in
- **Check the printer's 24V PSU:** Because `VBUS (+5V)` is isolated on the 2-port breakout, the printer's `CH340G` chip is not powered by USB. **The ESP32-S3 only sees the printer when the Ender 3 V2's 24V power supply is switched on.**
- **Check the ESP32-S3 ports:** The printer cable must go into the **Native USB OTG** port (`GPIO 19/20`), and the 5V power supply into the **UART** port.
- **Check the baud rate:** `PRINTER_USB_BAUD` in [`include/config.h`](../../include/config.h) defaults to **`250000`** for MRiscoC. Switch it to `115200` if you are running stock Creality/Marlin firmware.
- **Check build flags:** [`platformio.ini`](../../platformio.ini) must keep `-DARDUINO_USB_MODE=1` and `-DARDUINO_USB_CDC_ON_BOOT=0`.

---

## 2. Wi-Fi, mDNS (`.local`), and OrcaSlicer on macOS

### Symptom: Timeouts or slow connections to `http://ender3v2.local`
- **macOS Sequoia (15+) Local Network permission:** Open *System Settings → Privacy & Security → Local Network* and enable **OrcaSlicer**.
- **Use a Fallback IP:** In `MRiscoC Panel`, expand **Options** in the connection bar and set `Fallback HTTP` to the bridge's static IP (e.g. `http://192.168.0.205`).
- **Plugin doesn't appear in OrcaSlicer:** Make sure `~/Library/Application Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/` contains **only one** `.py` file (`mrisoc_ender_bridge.py`).

---

## 3. HTTP Status Codes & SD Card Messages

| Code / Message | Cause | Fix |
| :--- | :--- | :--- |
| **`HTTP 409 Conflict`** | An SD file transfer (`M28` / `M28 B1`) or Wi-Fi OTA update is currently running. | Wait for the active transfer or OTA to finish, then retry. |
| **`HTTP 413 Payload Too Large`** | A G-code file `> 6 MB` exceeds free space on the `LittleFS` partition (~`11.8 MB` minus `64 KB` margin). | Slice a smaller file or check `fsFree` in `/api/bridge/status`. |
| **`No media` / SD read error** | No microSD card is inserted in the Ender 3 V2's card slot, or it isn't mounted. | Insert a microSD card into the printer and click **Refresh** (`M21` + `M20 L`). |
| **`Head cannot be parked`** | `G27 P2` was sent before homing the axes. | Run **`G28`** (Home All) first, then run `G27 P2`. |

---

## 4. MRiscoC Quirks (`C35`, `M48`, `AML`, LCD Thumbnails)

- **`C35` doesn't print corner numbers in the serial console:** MRiscoC renders the 4-corner tramming wizard results **only on the printer's LCD**. Use **`4× G30`** in the plugin if you want numeric corner data and M4 knob turn calculations, and use **`C108`** to dismiss the `C35` LCD screen.
- **`M48 E` with BLTouch HS Mode (`M401 S1`):** Probing with `E` (stow between probes) conflicts with High-Speed mode in Marlin/MRiscoC. The plugin automatically turns HS off (`M401 S0`) for the test and restores `M401 S1` afterward.
- **No thumbnail on the LCD after upload:**
  1. Set OrcaSlicer's printer profile to **`230x180/JPG`** (never PNG).
  2. Check the **Slicing & Thumbnails** tab to confirm **BFT (`M28 B1`)** is active (`Cap:BINARY_FILE_TRANSFER:1`). Standard ASCII `M28` strips comment-based thumbnails.
  3. Keep the Base64 thumbnail size at or below `25000` characters (`≤ 18.3 KB` raw JPG).

---

## 5. Safety Checklist

1. **Keep a `C10 ` EEPROM backup:** Before editing `C100–C102`, `C125`, or MPC/PID values, export a `C10 .gco` script from the **Console & C10 Backup** tab. A baseline backup is saved in [`diagnostics/backup_eeprom_c10.gco`](../../diagnostics/backup_eeprom_c10.gco).
2. **Never rely on auto-`M500`:** Neither the firmware nor the plugin writes to EEPROM automatically.
3. **Respect the `260°C` PTFE limit:** Do not push `C104 U1 T_` past `260°C` on a stock PTFE-lined hotend.
4. **Watch transmission counters:** `Resend` and `USB Drop/Err` in the top bar (and `/api/bridge/status`) should stay at `0` during normal operation.
