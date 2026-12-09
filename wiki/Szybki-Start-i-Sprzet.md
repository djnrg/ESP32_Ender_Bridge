# Szybki start i architektura sprzętowa

**Język:** **Polski** • [English](Quick-Start-and-Hardware)

← [Strona główna](Home) • [Firmware, partycje i OTA](Firmware-Partycje-i-OTA) →

---

## 1. Wymagany sprzęt

- **Moduł ESP32-S3-N16R8** (16 MB QIO Flash + 8 MB OPI PSRAM) z dwoma portami USB-C:
  - **Port UART** — zasilanie 5V, flashowanie (`esptool`) oraz logi szeregowe `115200` baud.
  - **Port Native USB OTG (`GPIO 19 / GPIO 20`)** — dedykowany wyłącznie jako **USB Host** (`250000` baud).
- **2-portowa płytka przelotowa USB z izolacją `VBUS` (`+5V`):**
  - Linia `+5V` musi być **fizycznie przerwana** po obu stronach płytki; łączymy wyłącznie `GND`, `D+` i `D-`.
- **Drukarka Creality Ender 3 V2** (płyta `4.2.2` z konwerterem `CH340G`, BLTouch + Dual-Z, firmware **MRiscoC** `Ender3V2-422-BLTUBL-MPC` @ `250000` baud; dla fabrycznego Marlina `115200` baud) z włożoną kartą microSD.
- **Zasilacz 5V USB** do zasilania samego modułu ESP32-S3 przez port UART.

---

## 2. Schemat okablowania i izolacja `VBUS`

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

### Krytyczne zasady sprzętowe (nienaruszalne)

1. **Brak zasilania wstecznego (`VBUS` izolowany):** ESP32-S3 nie zasila pasożytniczo płyty głównej ani ekranu LCD drukarki (zgodnie z zaleceniami Wiki MRiscoC dla OctoPrint). **Enumeracja USB następuje dopiero po włączeniu głównego zasilacza 24V drukarki.**
2. **Rozdział portów:** Nigdy nie wpinaj kabla drukarki w port UART ESP32-S3, ani nie zmieniaj flagi `-DARDUINO_USB_CDC_ON_BOOT=0` na `1` (zablokuje kontroler USB Host).
3. **Brak MeatPack:** MRiscoC raportuje `Cap:MEATPACK:0` — kompresja MeatPack jest niekompatybilna i wyłączona.
4. **Druk wyłącznie z karty SD drukarki:** Projekt nie streamuje G-code na żywo podczas druku — plik trafia najpierw na microSD drukarki (`M28 B1` / `M28`), a następnie drukuje się autonomicznie (`M23` + `M24`).

---

## 3. Pierwsze uruchomienie krok po kroku

### Krok 1: Klonowanie repozytorium i konfiguracja `include/secrets.h`

```bash
git clone https://github.com/djnrg/ESP32_Ender_Bridge.git
cd ESP32_Ender_Bridge
cp include/secrets.h.example include/secrets.h
```

Uzupełnij w `include/secrets.h` dane swojej sieci Wi-Fi oraz klucz API/OTA (plik jest ignorowany przez Git):

```cpp
#pragma once
#define WIFI_SSID        "TwojaSiecWiFi"
#define WIFI_PASS        "HasloWiFi"
#define OCTOPRINT_API_KEY "TajnyKluczAPI"
// Opcjonalne (domyślnie przyjmuje wartość OCTOPRINT_API_KEY):
// #define OTA_PASSWORD     "HasloOTA"
```

### Krok 2: Kompilacja i pierwsze wgranie po UART (PlatformIO)

Podłącz komputer do portu **UART** płytki ESP32-S3 i wykonaj:

```bash
# Kompilacja firmware
pio run -e esp32s3_n16r8_bridge

# Pierwsze wgranie po UART (wgrywa również tablicę partycji 16 MB)
pio run -e esp32s3_n16r8_bridge -t upload

# Opcjonalnie: podgląd logów startowych (115200 baud)
pio device monitor -b 115200
```

Po pierwszym wgraniu tablicy partycji wszystkie kolejne aktualizacje firmware wykonujesz już bezprzewodowo przez Wi-Fi OTA (`pio run -e esp32s3_n16r8_ota -t upload` lub panel WWW `GET /`).

### Krok 3: Weryfikacja połączenia z mostkiem

1. Włącz główny zasilacz **24V** drukarki Ender 3 V2.
2. Otwórz w przeglądarce `http://ender3v2.local/` (lub adres IP wypisany w monitorze szeregowym).
3. Sprawdź status: `USB: Połączona` oraz temperatury dyszy `T` i stołu `B`.

### Krok 4: Konfiguracja natywnego połączenia w OrcaSlicer

1. W OrcaSlicer otwórz ustawienia połączenia sieciowego drukarki (ikona Wi-Fi przy profilu drukarki).
2. Wybierz **Host Type:** `OctoPrint`.
3. **Hostname / IP:** `ender3v2.local` (lub stały adres IP mostka).
4. **API Key:** dowolny niepusty ciąg (lub wartość z `include/secrets.h`).
5. Kliknij **Test** — poprawna odpowiedź potwierdzi komunikację z endpointem `/api/version`.

### Krok 5: Instalacja pluginu `MRiscoC Panel` (`v1.5.0`) w OrcaSlicer 2.5.2 (macOS)

OrcaSlicer dopuszcza **wyłącznie jeden plik `.py`** w katalogu pluginu (plugin korzysta wyłącznie z biblioteki standardowej Pythona):

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

Po uruchomieniu OrcaSlicer zaakceptuj jednorazowy monit uprawnień sieciowych i wątków oraz (na macOS 15+ Sequoia) upewnij się, że OrcaSlicer ma dostęp w *Ustawienia systemowe → Prywatność i ochrona → Sieć lokalna*.

> Szczegółowy opis wszystkich 8 zakładek i konfiguracji miniatur `230x180/JPG` znajdziesz na stronie **[Plugin OrcaSlicer (`MRiscoC Panel`)](Plugin-OrcaSlicer)**.
