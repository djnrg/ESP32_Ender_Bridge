# HTTP REST API Reference (Port `80`)

**Language:** [Polski](HTTP-REST-API) • **English**

← [BFT Protocol & Spooling](BFT-Protocol-and-Spooling) • [OrcaSlicer Plugin Guide](OrcaSlicer-Plugin-Guide) →

All routes run on a single non-blocking **`ESPAsyncWebServer`** instance on port `80` (never blocking the `AsyncTCP` loop). Default mDNS hostname: **`http://ender3v2.local`**.

---

## 1. OctoPrint Compatibility Endpoints

| Method | Path | Behavior & Status Codes |
| :--- | :--- | :--- |
| `GET` | `/` | Built-in web dashboard (`DASHBOARD_HTML`, ~5 KB in `PROGMEM`). |
| `GET` | `/api/version` | Returns `{"api": "0.1", "server": "1.4.1-etap6", "text": "..."}` for OrcaSlicer's connection test. |
| `GET` | `/api/printer` | Printer flags (`operational`, `printing`, `ready`) and `tool0` / `bed` temperatures. |
| `GET` | `/api/job` | Current job status in OctoPrint format. |
| `POST` | `/api/printer/command` | Queues `G`/`M`/`T`/`C` commands (`{"command": "G28"}` or `{"commands": ["G28", "C108"]}`). Returns `204 No Content` or **`409 Conflict`** during SD transfer/OTA. |
| `POST` | `/api/files/local` | Multipart `.gcode` / `.gco` upload with optional `print=true`. RX inactivity timeout: **`60 s`**. Routes `≤ 6 MB` to PSRAM, `> 6 MB` to LittleFS. Returns **`409`** if busy or **`413`** if out of space. |
| `GET` | `/api/files` | Printer SD file list (`M20 L`, filtered to `.gcode` / `.gco`, excluding hidden files). |
| `DELETE` | `/api/files/local/<name>` | Deletes a file from the printer's microSD card via `M30` (`404` if not found). |
| `DELETE` | `/api/files/sdcard/<name>` | Alias for deleting a file from the printer's microSD card (`M30`). |

---

## 2. Bridge Extension Endpoints (`/api/bridge/*`)

| Method | Path | Behavior & Status Codes |
| :--- | :--- | :--- |
| `GET` | `/api/bridge/status` | Full JSON telemetry covering USB, BFT, SD state, temperatures, memory, and transfer stats (schema below). |
| `POST` | `/api/bridge/bft` | Enables or disables `M28 B1` binary transfer (`{"enabled": true/false}`). Returns **`409`** during SD transfer or OTA. |
| `GET` | `/api/bridge/sd/files` | Detailed SD file list (`name`, `path`, `shortPath`, `size`, `dir`). |
| `POST` | `/api/bridge/sd/refresh` | Forces an SD card refresh (`M21` + `M20 L`). |
| `POST` | `/api/bridge/sd/print` | Starts an SD print (`{"path": "FILE.GCO"}` → `M23` + `M24`). |
| `POST` | `/api/bridge/sd/cancel` | Cleanly cancels an active SD print via `M524` (preempting `M105` and handling `//action:cancel`). |
| `POST` | `/api/bridge/exec` | Queues a multiline command (`{"command": "M503", "timeoutMs": 30000}`); returns `{"id": N, "state": "queued"}` or **`409`** if busy. |
| `GET` | `/api/bridge/exec?id=N` | Returns transaction state (`queued`, `running`, `done`, `timeout`, `error`) and collected `output` lines (streamed live while `running`). Backed by a `10 × 64 KB` PSRAM pool. |
| `GET` | `/api/bridge/console?since=N` | Incremental read of the 128-slot PSRAM console ring (`seq`, `tsMs`, `dir`, `text`). Append `&all=1` to include cyclic `M105` / `ok T:...` traffic. |
| `POST` | `/api/bridge/console` | Queues a single console command into the FIFO. |
| `POST` | `/api/bridge/ota` | HTTP firmware `.bin` upload (`<Update.h>`, `rxTimeout = 60 s`). Returns **`409`** during SD transfer or an active OTA. |

---

## 3. `GET /api/bridge/status` Payload

```json
{
  "connected": true,
  "sdBusy": false,
  "sdProgress": 0,
  "sdTotal": 0,
  "spoolSource": "none",
  "lastSpoolSource": "psram",
  "transferMode": "idle",
  "lastTransferMode": "bft",
  "bftDetected": true,
  "bftSupported": true,
  "bftEnabled": true,
  "amlSupported": true,
  "sdFilesCount": 14,
  "sdListSeq": 3,
  "sdRefreshing": false,
  "sdMediaPresent": true,
  "hotendActual": 24.5,
  "hotendTarget": 0.0,
  "bedActual": 23.1,
  "bedTarget": 0.0,
  "freePsram": 8192000,
  "fsTotal": 12451840,
  "fsFree": 12435456,
  "fwVersion": "1.4.1-etap6",
  "wifiRssi": -54,
  "uptimeMs": 421800,
  "resendTotal": 0,
  "lastResendCount": 0,
  "lastTransferBytes": 316086,
  "lastTransferMs": 26100,
  "lastTransferKbps": 12.11,
  "usbRxDrop": 0,
  "usbRxErr": 0,
  "lastError": ""
}
```

---

## 4. `curl` Examples

### Fetch live telemetry
```bash
curl -s http://ender3v2.local/api/bridge/status | python3 -m json.tool
```

### Run `M503` asynchronously and read the output
```bash
# 1. Queue the command
curl -s -X POST http://ender3v2.local/api/bridge/exec \
  -H "Content-Type: application/json" \
  -d '{"command":"M503","timeoutMs":15000}'
# -> {"id":1,"state":"queued"}

# 2. Poll until state == "done"
curl -s "http://ender3v2.local/api/bridge/exec?id=1"
```

### Upload a G-code file to SD without starting print
```bash
curl -X POST http://ender3v2.local/api/files/local \
  -F "file=@model.gcode" \
  -F "print=false"
```

### Toggle BFT (`M28 B1`)
```bash
curl -X POST http://ender3v2.local/api/bridge/bft \
  -H "Content-Type: application/json" \
  -d '{"enabled":true}'
```

### Cancel an active SD print cleanly (`M524`)
```bash
curl -X POST http://ender3v2.local/api/bridge/sd/cancel
```
