# BFT Protocol (`M28 B1`), USB Host & Hybrid Spooling

**Language:** [Polski](Protokol-BFT-i-Buforowanie) • **English**

← [Firmware, Partitions & OTA](Firmware-Partitions-and-OTA) • [HTTP REST API (EN)](HTTP-REST-API-%28EN%29) →

---

## 1. Core 0 USB OTG Host Architecture (`src/usb_printer_host.cpp`)

The `CH340G` USB-to-serial chip on the Creality `4.2.2` mainboard has a small hardware FIFO and runs at `250000` baud. To prevent dropped characters during multiline bursts (`M503`, `M420 V`, `M20 L`) under concurrent Wi-Fi traffic:

- `usbDaemonTask` (`prio=20`) and `usbClientTask` (`prio=19`, `stack=6144`) are pinned to **Core 0**, prioritized above LwIP.
- **`16×` concurrent `Bulk IN` URBs** feed a lock-free **`16384 B`** SPSC RX ring buffer.
- `USB_WRAP.otg_conf` forces USB OTG clocks on for stable enumeration.
- UART debug logging (`[ENDER -> ESP]` @ `115200` baud) checks `Serial.availableForWrite() > 80` so slow debug output never stalls Core 1 during `250000`-baud bursts.
- `usbRxDrop` and `usbRxErr` counters are exposed in `/api/bridge/status` (verified at `0` in normal operation).

---

## 2. Hybrid G-code Spooler (`GcodeSource`: PSRAM + LittleFS)

```mermaid
flowchart TD
    UP["POST /api/files/local\n(OrcaSlicer / Plugin)"] --> SIZE{"File size\n≤ 6 MB?"}
    SIZE -->|"YES (≤ 6 MB)"| PSRAM["8 MB OPI PSRAM\n(zero Flash writes)"]
    SIZE -->|"NO (> 6 MB)"| FREE{"LittleFS free space\n- 64 KB margin?"}
    FREE -->|"NO"| ERR["HTTP 413\nPayload Too Large"]
    FREE -->|"YES"| LFS["LittleFS /spool.gcode\n(1 MB PSRAM quiet-window prebuffer\n+ 4 KB static read-ahead)"]
    PSRAM --> MODE{"BFT enabled?\n(Cap:BINARY_FILE_TRANSFER:1)"}
    LFS --> MODE
    MODE -->|"YES"| BFT["Marlin BFT (M28 B1)\n96 B + Fletcher-16\n~12.1–12.6 KB/s, 1:1 raw bytes"]
    MODE -->|"NO / fallback"| ASCII["ASCII M28\n120 B / 4-line window\nResend: recovery"]
    BFT --> END["CONTROL::CLOSE / M29\n+ delete /spool.gcode"]
    ASCII --> END
    END --> PRINT{"print=true?"}
    PRINT -->|"YES"| RUN["M23 + M24\nAutonomous SD print"]
    PRINT -->|"NO"| REF["SD_REFRESHING: M21\nRefresh LCD menu + M20 L"]
```

### Protection & Reliability Mechanisms

1. **Zero Flash wear for typical prints:** Files `≤ 6 MB` (`PSRAM_STREAM_BUFFER_BYTES = 6 * 1024 * 1024`) stay completely in PSRAM.
2. **Quiet-window LittleFS opening:** During `RECEIVING_HTTP`, periodic `M105` and new command dispatches pause, and up to `1 MB` buffers in PSRAM until any in-flight USB command completes—preventing SPI Flash cache stalls from overflowing `CH340G` FIFO.
3. **Automatic cleanup & disconnect logging:** `/spool.gcode` is deleted immediately upon transfer completion or client disconnect (with `HTTP_UPLOAD_RX_TIMEOUT_S = 60` s and console/error logging).
4. **Filename sanitization (`sanitizeSdFilename`):** Generates safe ASCII LFN `.gcode` filenames (max 36 base characters, preserving `.gco` for `C10 ` config scripts).

---

## 3. Marlin Binary File Transfer (`M28 B1`) vs ASCII (`M28`)

On USB connect, the bridge queries `M115` to detect `Cap:BINARY_FILE_TRANSFER:1` and `Cap:PROUI_AML:1`.

| Property | BFT (`M28 B1`) — default | ASCII (`M28`) — automatic fallback |
| :--- | :--- | :--- |
| **Verified throughput** | **`12.11 – 12.61 KB/s`** | `~6–8 KB/s` |
| **Byte fidelity** | **1:1 raw bytes** — preserves comments & **JPEG thumbnails** | Strips comments — **no LCD thumbnails** |
| **Framing / Window** | `96 B` payload + `10 B` header (`0xB5AD`, Fletcher-16, `ss0,96,1`) | `SD_MAX_IN_FLIGHT_BYTES = 120`, `SD_MAX_IN_FLIGHT_LINES = 4` |
| **Error recovery** | `rs<N>` from 16-slot packet history (`0` resends verified) | `Resend:` from 32-slot line history + `20 ms` drain |
| **Transfer close** | `CONTROL::CLOSE` → `Done saving file.` | `M29` → `Done saving file.` |
| **Runtime toggle** | `POST /api/bridge/bft` (`{"enabled": true/false}`) | Auto-fallback if printer rejects `M28 B1` |

> **Note:** `BFT_CHUNK_MAX_BYTES = 96` (`106 B < 128 B` STM32 RX buffer) and ASCII window limits are hardware-verified—do not raise them without re-testing on real hardware.

---

## 4. `230×180` JPEG Thumbnails on the ProUI LCD

MRiscoC's `hasPreview()` accepts **JPEG thumbnails only** with strict constraints:

- **Format:** `JPG` (never `PNG` or `QOI`).
- **Dimensions:** width `100..230 px`, height `≤ 200 px` — recommended **`230x180`**.
- **Size cap:** Base64 payload **`≤ 25000` characters** (`0x61a8`, roughly **`≤ 18750 B`** raw JPEG).
- **G-code header:** `; thumbnail begin 230x180 <base64_char_count>` (OrcaSlicer emits `; thumbnail_JPG begin` with raw byte length; `MRiscoCSlicingPipelineCapability` and `--postprocess` automatically rewrite the header and verify the Base64 count).
- **ProUI metadata:** The post-processor also injects `;FLAVOR:Marlin`, `;TIME`, `;Filament used`, `;Layer height`, `;MINX..MAXZ`, and `;POSTPROCESSED`.
