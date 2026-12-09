# Specyfikacja HTTP REST API (Port `80`)

**Język:** **Polski** • [English](HTTP-REST-API-%28EN%29)

← [Protokół BFT i buforowanie](Protokol-BFT-i-Buforowanie) • [Plugin OrcaSlicer (`MRiscoC Panel`)](Plugin-OrcaSlicer) →

Wszystkie endpointy działają w ramach jednego asynchronicznego serwera **`ESPAsyncWebServer`** na porcie `80` (bez blokowania pętli `AsyncTCP`). Domyślny adres mDNS mostka to **`http://ender3v2.local`**.

---

## 1. Endpointy zgodne z OctoPrint API

| Metoda | Ścieżka | Opis i kody odpowiedzi |
| :--- | :--- | :--- |
| `GET` | `/` | Wbudowany panel WWW (`DASHBOARD_HTML`, ~5 KB w `PROGMEM`). |
| `GET` | `/api/version` | Wersja API (`{"api": "0.1", "server": "1.4.1-etap6", "text": "..."}`) — używana do testu połączenia w OrcaSlicer. |
| `GET` | `/api/printer` | Status drukarki (`operational`, `printing`, `ready`) oraz temperatury `tool0` i `bed`. |
| `GET` | `/api/job` | Status aktualnego zadania w formacie OctoPrint. |
| `POST` | `/api/printer/command` | Kolejkuje komendy `G`/`M`/`T`/`C` (`{"command": "G28"}` lub `{"commands": ["G28", "C108"]}`). Zwraca `204 No Content` lub **`409 Conflict`** podczas transferu SD / OTA. |
| `POST` | `/api/files/local` | Multipart upload `.gcode` / `.gco` z opcjonalnym `print=true`. Timeout bezczynności RX: **`60 s`**. Automatyczny routing `≤ 6 MB` → PSRAM, `> 6 MB` → LittleFS. Zwraca **`409`** przy zajętości lub **`413`** przy braku miejsca. |
| `GET` | `/api/files` | Lista plików na karcie SD drukarki (`M20 L`, przefiltrowana do `.gcode` / `.gco`, bez plików ukrytych). |
| `DELETE` | `/api/files/local/<nazwa>` | Usuwa wskazany plik z karty SD drukarki komendą `M30` (`404`, jeśli brak pliku). |
| `DELETE` | `/api/files/sdcard/<nazwa>` | Alias usuwania pliku z karty SD drukarki (`M30`). |

---

## 2. Rozszerzone endpointy mostka (`/api/bridge/*`)

| Metoda | Ścieżka | Opis i kody odpowiedzi |
| :--- | :--- | :--- |
| `GET` | `/api/bridge/status` | Pełna telemetria JSON mostka, USB, BFT, karty SD, pamięci i transferów (szczegóły poniżej). |
| `POST` | `/api/bridge/bft` | Włącza lub wyłącza binarny transfer `M28 B1`: `{"enabled": true}` / `{"enabled": false}`. Zwraca **`409`** podczas transferu SD lub OTA. |
| `GET` | `/api/bridge/sd/files` | Szczegółowa lista plików karty SD (`name`, `path`, `shortPath`, `size`, `dir`). |
| `POST` | `/api/bridge/sd/refresh` | Wymusza odświeżenie listy plików na karcie SD (`M21` + `M20 L`). |
| `POST` | `/api/bridge/sd/print` | Uruchamia wydruk z karty SD (`{"path": "NAZWA.GCO"}` → `M23` + `M24`). |
| `POST` | `/api/bridge/sd/cancel` | Bezpiecznie anuluje aktywny wydruk komendą `M524` (z priorytetowym wywłaszczeniem `M105` i obsługą `//action:cancel`). |
| `POST` | `/api/bridge/exec` | Kolejkuje komendę wieloliniową (`{"command": "M503", "timeoutMs": 30000}`). Zwraca `{"id": N, "state": "queued"}` lub **`409`** podczas transferu SD / OTA. |
| `GET` | `/api/bridge/exec?id=N` | Zwraca status transakcji (`queued`, `running`, `done`, `timeout`, `error`) i zebrane linie `output` (strumieniowane na żywo także w stanie `running`). Pula: `10 × 64 KB` w PSRAM. |
| `GET` | `/api/bridge/console?since=N` | Przyrostowy odczyt 128-slotowego bufora konsoli (`seq`, `tsMs`, `dir`, `text`). Dodanie `&all=1` wyłącza domyślny filtr cyklicznych `M105` / `ok T:...`. |
| `POST` | `/api/bridge/console` | Wysyła pojedynczą komendę z konsoli do kolejki FIFO. |
| `POST` | `/api/bridge/ota` | Aktualizacja firmware `.bin` przez HTTP (`<Update.h>`, `rxTimeout = 60 s`). Zwraca **`409`** przy aktywnym transferze SD lub OTA. |

---

## 3. Struktura odpowiedzi `GET /api/bridge/status`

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

## 4. Przykłady użycia (`curl`)

### Odczyt statusu mostka
```bash
curl -s http://ender3v2.local/api/bridge/status | python3 -m json.tool
```

### Asynchroniczne wykonanie `M503` i odczyt odpowiedzi
```bash
# 1. Zakolejkowanie komendy
curl -s -X POST http://ender3v2.local/api/bridge/exec \
  -H "Content-Type: application/json" \
  -d '{"command":"M503","timeoutMs":15000}'
# -> {"id":1,"state":"queued"}

# 2. Odczyt wyniku po zakończeniu (state == "done")
curl -s "http://ender3v2.local/api/bridge/exec?id=1"
```

### Wysłanie pliku G-code na kartę SD (bez uruchamiania druku)
```bash
curl -X POST http://ender3v2.local/api/files/local \
  -F "file=@model.gcode" \
  -F "print=false"
```

### Przełączenie trybu BFT (`M28 B1`)
```bash
curl -X POST http://ender3v2.local/api/bridge/bft \
  -H "Content-Type: application/json" \
  -d '{"enabled":true}'
```

### Bezpieczne anulowanie druku z karty SD (`M524`)
```bash
curl -X POST http://ender3v2.local/api/bridge/sd/cancel
```
