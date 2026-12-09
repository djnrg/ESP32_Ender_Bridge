# Quick Start & Hardware Architecture

**Language:** [Polski](Szybki-Start-i-Sprzet) • **English**

← [Home (EN)](Home-%28EN%29) • [Firmware, Partitions & OTA](Firmware-Partitions-and-OTA) →

---

## 1. Required Hardware

- **ESP32-S3-N16R8** board (16 MB QIO Flash + 8 MB OPI PSRAM) with dual USB-C ports:
  - **UART port** — 5V power input, `esptool` flashing, and `115200` baud serial debug logs.
  - **Native USB OTG port (`GPIO 19 / GPIO 20`)** — dedicated exclusively to **USB Host** (`250000` baud).
- **2-Port USB Breakout with Isolated `VBUS` (`+5V`):**
  - The `+5V` line must be **physically cut** on both sides; connect only `GND`, `D+`, and `D-`.
- **Creality Ender 3 V2** (`4.2.2` mainboard with `CH340G`, BLTouch + Dual-Z, **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud; `115200` baud for stock Marlin) with a microSD card inserted.
- **5V USB power supply** powering the ESP32-S3 via its UART port.

---

## 2. Wiring Diagram & `VBUS` Isolation

```text
[5V Power Supply] ══(USB)══> [UART Port: ESP32-S3-N16R8]   (5V power, flashing, 115200 baud logs)
                             [USB OTG Port (GPIO 19/20)]   (USB Host only @ 250000 baud)
                                        │
                                (USB-C ↔ USB-C)
                                        │
                                        ▼
                          ┌───────────────────────────┐
                          │   2-Port USB Breakout     │
                          │   VBUS (+5V) DISCONNECTED │
                          │   GND  ─────────  GND     │
                          │   D+   ─────────  D+      │
                          │   D-   ─────────  D-      │
                          └───────────────────────────┘
                                        │
                              (USB-A ↔ Micro-USB)
                                        │
                                        ▼
                          [Creality Ender 3 V2 (CH340G)]
```

### Non-Negotiable Hardware Rules

1. **No parasitic back-powering (`VBUS` isolated):** The ESP32-S3 never powers the printer's mainboard or LCD (following MRiscoC OctoPrint Wiki guidance). **USB enumeration only occurs when the Ender 3 V2's 24V PSU is turned on.**
2. **Strict port separation:** Never plug the printer cable into the ESP32-S3 UART port, and never change `-DARDUINO_USB_CDC_ON_BOOT=0` to `1` (doing so disables USB Host mode).
3. **No MeatPack:** MRiscoC reports `Cap:MEATPACK:0` — MeatPack compression is permanently disabled.
4. **Autonomous SD printing only:** G-code is always spooled to the printer's microSD card (`M28 B1` / `M28`) and printed locally (`M23` + `M24`).

---

## 3. Step-by-Step Setup

### Step 1: Clone the repository and configure `include/secrets.h`

```bash
git clone https://github.com/djnrg/ESP32_Ender_Bridge.git
cd ESP32_Ender_Bridge
cp include/secrets.h.example include/secrets.h
```

Edit `include/secrets.h` with your Wi-Fi credentials and API/OTA key (gitignored):

```cpp
#pragma once
#define WIFI_SSID        "YourWiFiSSID"
#define WIFI_PASS        "YourWiFiPassword"
#define OCTOPRINT_API_KEY "YourSecretKey"
// Optional (defaults to OCTOPRINT_API_KEY):
// #define OTA_PASSWORD     "YourOTAPassword"
```

### Step 2: Build and perform initial UART flash (PlatformIO)

Connect your computer to the ESP32-S3 **UART** port and run:

```bash
# Build firmware
pio run -e esp32s3_n16r8_bridge

# Initial UART flash (also writes the 16 MB partition table)
pio run -e esp32s3_n16r8_bridge -t upload

# Optional: inspect boot logs (115200 baud)
pio device monitor -b 115200
```

Once the 16 MB partition table is flashed, all subsequent updates can be uploaded wirelessly via Wi-Fi OTA (`pio run -e esp32s3_n16r8_ota -t upload` or the web dashboard at `GET /`).

### Step 3: Verify bridge connectivity

1. Switch on the Ender 3 V2's **24V PSU**.
2. Open `http://ender3v2.local/` (or the IP address shown in the serial monitor).
3. Confirm `USB: Połączona` (connected) along with live hotend `T` and bed `B` temperatures.

### Step 4: Connect OrcaSlicer (native OctoPrint API)

1. In OrcaSlicer, open your printer's network settings (Wi-Fi icon next to the printer profile).
2. Set **Host Type** to `OctoPrint`.
3. **Hostname / IP:** `ender3v2.local` (or your bridge's static local IP).
4. **API Key:** Any non-empty string (or your key from `include/secrets.h`).
5. Click **Test** to verify `/api/version` responds.

### Step 5: Install `MRiscoC Panel` (`v1.5.0`) in OrcaSlicer 2.5.2 (macOS)

OrcaSlicer allows **only one `.py` file** inside a plugin directory (stdlib only, no `pip install` needed):

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

On first launch, accept OrcaSlicer's permission prompt for network access and threading. On macOS 15+ (Sequoia), also verify **OrcaSlicer** is allowed under *System Settings → Privacy & Security → Local Network*.

> See **[OrcaSlicer Plugin Guide](OrcaSlicer-Plugin-Guide)** for `230x180/JPG` thumbnail settings and a full walkthrough of all 8 tabs.
