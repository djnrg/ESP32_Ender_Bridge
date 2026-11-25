# Projekt: Mostek Wi-Fi $\leftrightarrow$ USB OTG (ESP32-S3-N16R8 $\leftrightarrow$ Creality Ender 3 V2)

## 1. Cel Projektu
Zbudowanie autonomicznego modułu komunikacyjnego na bazie mikrokontrolera **ESP32-S3-N16R8**, który umożliwia bezprzewodową komunikację pomiędzy programem **OrcaSlicer** (uruchomionym na macOS 15.8) a drukarką 3D **Creality Ender 3 V2** (płyta główna v4.2.2 / v4.2.7 bez modułu Wi-Fi).

* **Rola ESP32-S3:** Praca w trybie **USB OTG Host** (obsługa układu konwertera USB-Serial CH340G/CP2102 na płycie drukarki) oraz emulacja serwera **OctoPrint REST API** w sieci lokalnej Wi-Fi.
* **Cel użytkowy:** Bezpośrednie wysyłanie plików G-code (funkcja *Upload and Print*), podgląd temperatur (`M105`) oraz sterowanie osiami drukarki z poziomu zakładki *Device* w OrcaSlicer.

---

## 2. Architektura Sprzętowa (Zatwierdzony Wariant 2-Portowy z Izolacją VBUS)

### 2.1. Komponenty
1. **Mikrokontroler:** ESP32-S3-N16R8 (16 MB Flash QIO, 8 MB PSRAM OPI).
2. **Moduł przelotowy USB (Custom Breakout):** Dwa gniazda (USB-C dla ESP32 OTG oraz USB-A dla kabla drukarki) z fizycznie rozwartą linią zasilania `+5V` (`VBUS`).
3. **Zasilanie:** Zewnętrzny zasilacz sieciowy 5V podpięty bezpośrednio do portu **UART** płytki ESP32-S3.

### 2.2. Schemat Połączeń i Izolacji Zasilania
Zastosowanie wariantu 2-portowego eliminuje konieczność dolutowywania rezystorów konfiguracyjnych `CC1/CC2` ($5.1\text{ k}\Omega$) po stronie zasilania oraz całkowicie zapobiega zasilaniu wstecznemu płyty głównej i wyświetlacza LCD drukarki Ender 3 V2 przy wyłączonym zasilaczu głównym 24V.

```text
[Zasilacz 5V] ══(kabel USB)══> [Port UART: ESP32-S3-N16R8]
                               [Port USB OTG (Native): ESP32-S3]
                                          │
                                 (kabel USB-C <-> USB-C)
                                          │
                                          ▼
                            ┌───────────────────────────┐
                            │  Płytka przelotowa 2-Port │
                            │                           │
                            │  Port 1 (USB-C)  Port 2 (USB-A)
                            │   VBUS (wiszący)  VBUS (wiszący)
                            │   GND  ─────────  GND     │
                            │   D+   ─────────  D+      │
                            │   D-   ─────────  D-      │
                            └───────────────────────────┘
                                          │
                               (kabel USB-A <-> Micro-USB)
                                          │
                                          ▼
                            [Creality Ender 3 V2 (CH340G)]
```

### 2.3. Krytyczne Reguły Sprzętowe
* **Izolacja `VBUS` (`+5V`):** Przerwana po obu stronach płytki przelotowej. Pomiędzy ESP32-S3 a drukarką połączone są wyłącznie: `GND`, `D+`, `D-`.
* **Warunek wykrycia drukarki:** Ponieważ układ CH340G na płycie Creality nie jest zasilany pasożytniczo z portu USB, **ESP32-S3 wykryje urządzenie USB dopiero po włączeniu głównego zasilacza 24V drukarki**.
* **Rozdział portów na ESP32-S3:**
  * Port **UART** służy wyłącznie do zasilania 5V, flashowania (`esptool`) oraz odczytu logów debugowania (`Serial`).
  * Port **USB (Native / GPIO 19 & GPIO 20)** pracuje wyłącznie w trybie **USB Host** i obsługuje komunikację z drukarką.

---

## 3. Konfiguracja Środowiska PlatformIO

### 3.1. Definicja Płytki (`boards/esp32s3_n16r8.json`)
Wymagana do poprawnej inicjalizacji 16 MB Flash oraz 8 MB pamięci OPI PSRAM (`qio_opi` – zapobiega pętli restartów przy starcie).

```json
{
  "build": {
    "arduino": {
      "ldscript": "esp32s3_out.ld",
      "memory_type": "qio_opi"
    },
    "core": "esp32",
    "extra_flags": [
      "-DARDUINO_ESP32S3_DEV",
      "-DBOARD_HAS_PSRAM"
    ],
    "f_cpu": "240000000L",
    "f_flash": "80000000L",
    "flash_mode": "qio",
    "mcu": "esp32s3",
    "variant": "esp32s3"
  },
  "connectivity": ["wifi", "bluetooth"],
  "debug": { "default_tool": "esp-builtin" },
  "frameworks": ["arduino", "espidf"],
  "name": "ESP32-S3-N16R8 (16MB Flash, 8MB OPI PSRAM)",
  "upload": {
    "flash_size": "16MB",
    "maximum_ram_size": 327680,
    "maximum_size": 16777216,
    "require_upload_port": true,
    "speed": 460800
  },
  "url": "https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/",
  "vendor": "Espressif"
}
```

### 3.2. Plik Konfiguracyjny (`platformio.ini`)
Kluczowe jest ustawienie `-DARDUINO_USB_CDC_ON_BOOT=0`, aby zwolnić sprzętowy kontroler USB OTG na potrzeby trybu Host, podczas gdy logi diagnostyczne pozostają dostępne na fizycznym porcie UART (`/dev/cu.usbserial-*`).

```ini
[env:esp32s3_n16r8_bridge]
platform = espressif32
board = esp32s3_n16r8
framework = arduino

board_build.partitions = default_16MB.csv
board_build.arduino.memory_type = qio_opi
board_build.flash_mode = qio

monitor_speed = 115200
upload_speed = 460800

build_flags =
    -DBOARD_HAS_PSRAM
    -DARDUINO_USB_MODE=1
    -DARDUINO_USB_CDC_ON_BOOT=0
```

---

## 4. Architektura Oprogramowania i Protokoły

### 4.1. Ścieżki Implementacji
1. **Wariant A – Gotowy firmware (ESP3D v3.0):**
   * Wykorzystuje otwartoźródłowy projekt `ESP3D` (gałąź `3.0`) z włączoną obsługą USB Host (`ESP3D_USE_USB_HOST=1` / biblioteka `PioUSB`) oraz emulacją `OCTOPRINT_SUPPORT`.
   * Zapis plików G-code odbywa się strumieniowo komendami `M28` / `M29` bezpośrednio na kartę SD umieszczoną w czytniku drukarki Ender 3 V2.
2. **Wariant B – Dedykowany lekki mostek C++ (Własny firmware):**
   * **Warstwa USB Host:** Wykorzystanie natywnego stosu ESP-IDF (`usb/usb_host.h` + sterownik `usb_host_cdc_acm` / obsługa CH340) przy prędkości `115200 baud` (standard dla Ender 3 V2).
   * **Warstwa Buforowania:** Wykorzystanie 8 MB OPI PSRAM (`ps_malloc`) jako szybkiego bufora pośredniego dla odbieranych plików `.gcode` przed ich przesłaniem na kartę SD drukarki (`M28 filename.gcode` $\rightarrow$ linie G-code $\rightarrow$ `M29`).
   * **Warstwa Sieciowa (Minimal OctoPrint API):** Asynchroniczny serwer HTTP (`ESPAsyncWebServer`) wystawiający kluczowe punkty końcowe wymagane przez OrcaSlicer:
     * `GET /api/version` – weryfikacja połączenia (*Test* w OrcaSlicer).
     * `GET /api/printer` – raportowanie temperatur ekstrudera i stołu (parsowanie odpowiedzi z `M105`).
     * `POST /api/files/local` – odbiór pliku `multipart/form-data` z OrcaSlicer i opcjonalne uruchomienie druku (`M23` + `M24`).
     * `POST /api/printer/command` – przekazywanie ręcznych komend G-code.

---

## 5. Integracja z OrcaSlicer (macOS 15.8 Sequoia)

1. **Uprawnienia systemowe macOS 15.8:**
   * Przy pierwszym połączeniu należy zaakceptować monit systemowy zezwalający aplikacji **OrcaSlicer** na dostęp do urządzeń w **Sieci lokalnej** (*Ustawienia systemowe $\rightarrow$ Prywatność i ochrona $\rightarrow$ Sieć lokalna*).
2. **Konfiguracja profilu drukarki w OrcaSlicer:**
   * Kliknij ikonę sieci (Wi-Fi) obok nazwy drukarki *Creality Ender 3 V2*.
   * **Typ hosta (Host Type):** `OctoPrint`.
   * **Adres IP / Hostname:** Adres IP przydzielony ESP32-S3 (zalecana rezerwacja statycznego IP w routerze).
   * **Klucz API / Hasło:** Dowolny niepusty ciąg (np. `1234`), jeśli autoryzacja nie jest wymuszona.
   * Kliknij **Test** $\rightarrow$ oczekiwany komunikat: *„Połączenie z OctoPrint powiodło się”*.

---

## 6. Plan Wdrożenia Krok po Kroku (Milestones)

* **Etap 1 (Hardware & Power):** Weryfikacja multimetrem braku ciągłości `VBUS` na płytce 2-portowej oraz potwierdzenie braku podświetlenia LCD w Ender 3 V2 przy wyłączonym zasilaczu 24V.
* **Etap 2 (USB Host Proof-of-Concept):** Wgranie prostego programu inicjującego kontroler USB Host na ESP32-S3, wykrywającego układ CH340G po włączeniu drukarki i wysyłającego cyklicznie komendę `M105\n` z wypisaniem odpowiedzi drukarki na port diagnostyczny UART.
* **Etap 3 (Wi-Fi & OctoPrint API):** Dodanie połączenia Wi-Fi, serwera HTTP oraz obsługi endpointów `/api/version`, `/api/printer` i `/api/files/local` z buforowaniem w PSRAM i zapisem `M28`/`M29` na kartę SD drukarki.
* **Etap 4 (Testy E2E z OrcaSlicer):** Przesłanie testowego modelu z OrcaSlicer (*Upload and Print*) i weryfikacja stabilności transmisji podczas wydruku.