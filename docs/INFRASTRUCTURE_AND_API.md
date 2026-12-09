# Infrastruktura, Sprzęt, Build/OTA i HTTP REST API

**Język:** **Polski** • [English](en/INFRASTRUCTURE_AND_API.md)

Dokument opisuje warstwę sprzętową, konfigurację **PlatformIO**, architekturę oprogramowania układowego **ESP32-S3-N16R8** (`1.4.1-etap6`) oraz pełny kontrakt **HTTP REST API** na porcie `80`.

← [Powrót do README](../README.md) • [GitHub Wiki](https://github.com/djnrg/ESP32_Ender_Bridge/wiki) • [Instrukcja pluginu OrcaSlicer](PLUGIN_GUIDE.md) • [Rozwiązywanie problemów](TROUBLESHOOTING.md)

---

## 1. Architektura sprzętowa i izolacja `VBUS`

Moduł komunikacyjny bazuje na płytce **ESP32-S3-N16R8** (16 MB QIO Flash, 8 MB OPI PSRAM) połączonej z **Creality Ender 3 V2** (płyta 4.2.2 z układem `CH340G` i firmware **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud) poprzez 2-portową płytkę przelotową USB z fizycznie rozwartą linią zasilania `+5V` (`VBUS`).

```text
[Zasilacz 5V] ══(USB)══> [Port UART: ESP32-S3-N16R8]   (zasilanie 5V, flashowanie, logi 115200 baud)
                         [Port USB OTG (GPIO 19/20)]   (wyłącznie USB Host @ 250000 baud)
                                    │
                            (USB-C ↔ USB-C)
                                    │
                                    ▼
                      ┌───────────────────────────┐
                      │  Płytka przelotowa 2-Port │
                      │   VBUS (+5V) ROZWARTY     │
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

### Zasady nienaruszalne
1. **Brak zasilania wstecznego (`VBUS` izolowany):** ESP32-S3 nie zasila płyty głównej ani ekranu LCD drukarki. Enumeracja USB następuje dopiero po włączeniu głównego zasilacza **24V** drukarki.
2. **Flagi USB w `platformio.ini`:** `-DARDUINO_USB_MODE=1` oraz `-DARDUINO_USB_CDC_ON_BOOT=0`. Zmiana `CDC_ON_BOOT` na `1` blokuje kontroler USB OTG Host.
3. **Platforma i pamięć:** `pioarduino/platform-espressif32` (`53.03.11`), definicja `boards/esp32s3_n16r8.json`, tryb pamięci `qio_opi` + `-DBOARD_HAS_PSRAM`.
4. **Brak MeatPack:** Firmware MRiscoC raportuje `Cap:MEATPACK:0` — kompresja MeatPack jest trwale wyłączona.

---

## 2. Tablica partycji 16 MB i zarządzanie pamięcią

Plik [`partitions_16mb_littlefs.csv`](../partitions_16mb_littlefs.csv) dzieli dokładnie `16 MB` (`0x1000000`) pamięci Flash:

| Partycja | Typ / Podtyp | Offset | Rozmiar | Przeznaczenie |
| :--- | :--- | :--- | :--- | :--- |
| `nvs` | `data / nvs` | `0x9000` | `20 KB` | Konfiguracja NVS / Wi-Fi |
| `otadata` | `data / ota` | `0xe000` | `8 KB` | Wskaźnik aktywnego slotu OTA |
| `app0` | `app / ota_0` | `0x10000` | `2 MB` | Slot firmware A |
| `app1` | `app / ota_1` | `0x210000` | `2 MB` | Slot firmware B (dual-slot OTA) |
| `spiffs` | `data / spiffs` | `0x410000` | `~11.875 MB` | System plików **LittleFS** dla G-code `> 6 MB` |
| `coredump` | `data / coredump` | `0xFF0000` | `64 KB` | Zrzuty awaryjne |

### Hybrydowy bufor G-code (`GcodeSource`)
- **Pliki `≤ 6 MB`:** Buforowane w całości w **8 MB OPI PSRAM** (`PSRAM_STREAM_BUFFER_BYTES = 6 * 1024 * 1024`). Zero zapisów na pamięć Flash.
- **Pliki `> 6 MB`:** Zapisywane tymczasowo do `/spool.gcode` w **LittleFS** (z marginesem bezpieczeństwa `64 KB`; przekroczenie wolnego miejsca zwraca HTTP `413`). Podczas transmisji na SD drukarki `MarlinBridge` czyta plik ze statycznym buforem *read-ahead* `4 KB` oraz buforem wyprzedzającym w PSRAM, a po zakończeniu (`M29` / `CONTROL::CLOSE`) automatycznie usuwa `/spool.gcode`.

---

## 3. Warstwa USB Host, `MarlinBridge` i protokół `BFT (M28 B1)`

### USB OTG Host (`src/usb_printer_host.cpp`)
- Zadania `usbDaemonTask` (`prio=20`) i `usbClientTask` (`prio=19`) przypięte do **Core 0** (`stack=6144`), ponad stosem LwIP, co zapobiega przepełnieniom FIFO układu `CH340G` przy zrzutach `M503` z prędkością `250000` baud.
- `16×` równoległych transferów `Bulk IN URB` + bezblokadowy bufor kołowy RX SPSC `16384 B`.
- Liczniki diagnostyczne `usbRxDrop` i `usbRxErr` udostępniane w `/api/bridge/status`.

### Silnik komend i konsola (`src/marlin_bridge.cpp`)
- Kolejka FIFO na `32` komendy.
- Komendy długie (`G27`, `G28`, `G29`, `G30`, `G35`, `C35`, `M48`, `M109`, `M190`, `M303`, `M306`, `M400`) używają domyślnego timeoutu `180 s` (z możliwością nadpisania przez `timeoutMs` do `1200 s`), wznawianego każdą linią `busy: processing` / `busy: paused` oraz liniami postępu, przy czasowym wstrzymaniu cyklicznego `M105`.
- Bufor kołowy konsoli w PSRAM: `128` wpisów × `128 B` (domyślne filtrowanie cyklicznych `M105` / `ok T:...`).
- Pula `10 × 64 KB` w PSRAM dla asynchronicznych transakcji `/api/bridge/exec` (zbieranie wieloliniowej odpowiedzi aż do `ok` lub `Error:`).

### Marlin Binary File Transfer (`M28 B1`) vs ASCII (`M28`)
- Po podłączeniu drukarki mostek automatycznie sprawdza `M115` pod kątem `Cap:BINARY_FILE_TRANSFER:1` oraz `Cap:PROUI_AML:1`.
- W trybie **BFT (`M28 B1`)** transfer wykorzystuje pakietowanie `96 B` payloadu (`ss0,96,1`, suma kontrolna Fletcher-16, odzyskiwanie `rs<N>`, wyjście `CONTROL::CLOSE`), przesyłając surowe bajty G-code w skali 1:1 (w tym miniatury JPEG dla ekranu LCD) z prędkością ok. `12.1–12.6 KB/s` i `0` resendami.
- W trybie **ASCII** używane jest okno `SD_MAX_IN_FLIGHT_BYTES = 120`, `SD_MAX_IN_FLIGHT_LINES = 4`, historia `32` linii z automatycznym odzyskiwaniem po `Resend:`.
- Po zakończeniu zapisu z `print=0` stan `SD_REFRESHING` wysyła `M21`, aby ekran LCD drukarki odświeżył listę plików.

---

## 4. Konfiguracja, kompilacja i aktualizacja OTA

### Plik sekretów (`include/secrets.h`)
Skopiuj [`include/secrets.h.example`](../include/secrets.h.example) do `include/secrets.h` (plik jest wykluczony w `.gitignore`):

```cpp
#pragma once
#define WIFI_SSID        "TwojaSiecWiFi"
#define WIFI_PASS        "HasloWiFi"
#define OCTOPRINT_API_KEY "TajnyKluczAPI"
// Opcjonalne (domyślnie przyjmuje wartość OCTOPRINT_API_KEY):
// #define OTA_PASSWORD     "HasloOTA"
```

### Polecenia PlatformIO

```bash
# Kompilacja
pio run -e esp32s3_n16r8_bridge

# Wgranie po kablu UART (port debugowy, 460800 baud)
pio run -e esp32s3_n16r8_bridge -t upload

# Wgranie bezprzewodowe Wi-Fi OTA (hasło wczytywane przez scripts/ota_auth.py)
pio run -e esp32s3_n16r8_ota -t upload

# Monitor szeregowy UART (115200 baud)
pio device monitor -b 115200
```

### Wbudowany panel WWW (`GET /`)

Ultralekki interfejs (`~5 KB` w `PROGMEM`) dostępny bezpośrednio pod adresem `http://ender3v2.local/` (lub IP mostka). Zawiera podgląd temperatur i statusu USB/BFT/LittleFS, szybkie przyciski (`G28`, grzanie PLA, wyłączenie grzałek, `M84`, `C35`, `C108`, `Anuluj druk (M524)`), pole ręcznych komend oraz formularz **HTTP OTA** (`POST /api/bridge/ota`).

![Wbudowany panel WWW ESP32-S3](images/esp32_dashboard.png)

---

## 5. Specyfikacja HTTP REST API (Port `80`)

Wszystkie endpointy działają w ramach jednego asynchronicznego serwera `ESPAsyncWebServer` na porcie `80` (bez blokowania pętli `AsyncTCP`).

### Zgodność z OctoPrint API

| Metoda | Ścieżka | Opis |
| :--- | :--- | :--- |
| `GET` | `/` | Wbudowany panel WWW (`DASHBOARD_HTML`). |
| `GET` | `/api/version` | Wersja API (`api: "0.1"`, `server: "1.4.1-etap6"`) do testu połączenia w OrcaSlicer. |
| `GET` | `/api/printer` | Status drukarki i temperatury (`tool0`, `bed`, flagi `operational`/`printing`/`ready`). |
| `GET` | `/api/job` | Status aktualnego zadania w formacie OctoPrint. |
| `POST` | `/api/printer/command` | Kolejkowanie komend G/M/C (`{"command": "..."}` lub `{"commands": [...]}`). Zwraca `204` (lub `409` podczas transferu SD / OTA). |
| `POST` | `/api/files/local` | Multipart upload pliku `.gcode` / `.gco` z opcjonalnym parametrem `print=true`. Automatyczny routing PSRAM (`≤ 6 MB`) / LittleFS (`> 6 MB`). Zwraca `409` przy zajętości lub `413` przy braku miejsca. |
| `GET` | `/api/files` | Lista plików na karcie SD drukarki (`M20 L`, przefiltrowana do `.gcode`/`.gco`, bez plików ukrytych). |
| `DELETE` | `/api/files/local/<nazwa>` | Usuwa wskazany plik z karty SD drukarki komendą `M30`. |
| `DELETE` | `/api/files/sdcard/<nazwa>` | Alias usuwania pliku z karty SD (`M30`). |

### Rozszerzone endpointy mostka (`/api/bridge/*`)

| Metoda | Ścieżka | Opis |
| :--- | :--- | :--- |
| `GET` | `/api/bridge/status` | Pełna telemetria JSON: `connected`, `sdBusy`, `sdProgress`, `sdTotal`, `spoolSource`, `lastSpoolSource`, `transferMode`, `lastTransferMode`, `bftDetected`, `bftSupported`, `bftEnabled`, `amlSupported`, `sdFilesCount`, `sdListSeq`, `sdRefreshing`, `sdMediaPresent`, `hotendActual/Target`, `bedActual/Target`, `freePsram`, `fsTotal`, `fsFree`, `fwVersion`, `wifiRssi`, `uptimeMs`, `resendTotal`, `lastResendCount`, `lastTransferBytes`, `lastTransferMs`, `lastTransferKbps`, `usbRxDrop`, `usbRxErr`, `lastError`. |
| `POST` | `/api/bridge/bft` | Włącza lub wyłącza binarny transfer `M28 B1` (`{"enabled": true/false}`). Zwraca `409` w trakcie transferu SD lub OTA. |
| `GET` | `/api/bridge/sd/files` | Lista plików karty SD z polami `name`, `path`, `shortPath`, `size`, `dir`. |
| `POST` | `/api/bridge/sd/refresh` | Wymusza odświeżenie listy plików SD (`M21` + `M20 L`). |
| `POST` | `/api/bridge/sd/print` | Uruchamia wydruk z karty SD (`M23 <ścieżka>` + `M24`). |
| `POST` | `/api/bridge/sd/cancel` | Bezpiecznie anuluje aktywny wydruk z SD komendą `M524` (z priorytetowym wywłaszczeniem `M105`). |
| `POST` | `/api/bridge/exec` | Kolejkuje komendę (np. `M503`, `M420 V`, `G28`, `C35`) z opcjonalnym `timeoutMs` i zwraca `{"id": N, "state": "queued"}`. Zwraca `409` podczas transferu SD / OTA. |
| `GET` | `/api/bridge/exec?id=N` | Zwraca stan transakcji (`queued`, `running`, `done`, `timeout`, `error`) oraz zebrane linie `output` (strumieniowane na żywo również w trakcie `running`). |
| `GET` | `/api/bridge/console?since=N` | Przyrostowy odczyt bufora konsoli (`seq`, `tsMs`, `dir`, `text`). Obsługuje parametr `all=1` (wyłącza domyślny filtr `M105`). |
| `POST` | `/api/bridge/console` | Wysyła pojedynczą komendę do kolejki konsoli. |
| `POST` | `/api/bridge/ota` | Aktualizacja firmware `.bin` przez HTTP (`<Update.h>`). Zwraca `409`, jeśli trwa transfer SD lub inna aktualizacja OTA. |
