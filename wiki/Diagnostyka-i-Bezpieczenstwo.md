# Diagnostyka, Rozwiązywanie Problemów i Bezpieczeństwo

**Język:** **Polski** • [English](Troubleshooting-and-Safety)

← [Kalibracja i kody MRiscoC](Kalibracja-i-Kody-MRiscoC) • [Roadmapa i zmiany](Roadmapa-i-Zmiany) →

---

## 1. Problemy z połączeniem USB i wykrywaniem drukarki

### Objawy: `connected: false` mimo podłączonego kabla USB
- **Włącz główny zasilacz 24V drukarki:** Płytka przelotowa ma odciętą linię `VBUS (+5V)`. Układ `CH340G` na płycie `4.2.2` nie jest zasilany przez USB — **ESP32-S3 wykryje drukarkę dopiero po włączeniu 24V Ender 3 V2**.
- **Sprawdź porty na płytce ESP32-S3:** Kabel do drukarki musi być wpięty w port **Native USB OTG (`GPIO 19/20`)**, a zasilacz 5V w port **UART**.
- **Sprawdź prędkość transmisji:** `PRINTER_USB_BAUD` w `include/config.h` wynosi domyślnie **`250000`** (MRiscoC). Dla fabrycznego Marlina Creality zmień wartość na `115200`.
- **Sprawdź flagi kompilacji w `platformio.ini`:** Muszą pozostać `-DARDUINO_USB_MODE=1` i `-DARDUINO_USB_CDC_ON_BOOT=0`.

---

## 2. Problemy z Wi-Fi, mDNS (`.local`) i OrcaSlicer na macOS

### Objawy: `Timeout` lub powolne łączenie z `http://ender3v2.local`
- **macOS 15+ (Sequoia) — Sieć lokalna:** Przejdź do *Ustawienia systemowe → Prywatność i ochrona → Sieć lokalna* i upewnij się, że aplikacja **OrcaSlicer** ma włączony przełącznik dostępu.
- **Fallback IP:** W pasku połączenia pluginu **MRiscoC Panel** rozwiń **Opcje** i wpisz stały adres IP mostka jako `Fallback HTTP` (np. `http://192.168.0.205`).
- **Plugin nie pojawia się w OrcaSlicer:** Upewnij się, że w folderze `~/Library/Application Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/` znajduje się **dokładnie jeden** plik `.py` (`mrisoc_ender_bridge.py`).

---

## 3. Tabela kodów HTTP i komunikatów błędów

| Kod / Komunikat | Przyczyna | Rozwiązanie |
| :--- | :--- | :--- |
| **`HTTP 409 Conflict`** | Trwa zapis pliku na kartę SD (`M28` / `M28 B1`) lub aktualizacja Wi-Fi OTA. | Poczekaj na zakończenie aktywnego transferu/OTA i ponów operację. |
| **`HTTP 413 Payload Too Large`** | Plik G-code `> 6 MB` przekracza wolne miejsce na partycji `LittleFS` (~`11.8 MB` minus `64 KB` marginesu). | Zmniejsz rozmiar pliku lub sprawdź `fsFree` w `/api/bridge/status`. |
| **`Przerwano upload HTTP po rozlaczeniu klienta`** | Klient (OrcaSlicer/przeglądarka) przerwał połączenie w trakcie przesyłania pliku lub przekroczono `HTTP_UPLOAD_RX_TIMEOUT_S` (`60 s`). | Sprawdź zasięg Wi-Fi (`wifiRssi` w `/api/bridge/status`) i zaktualizuj firmware do `1.4.1-etap6` oraz plugin do `v1.5.0`. Mostek automatycznie sprząta bufor i wraca do `IDLE`. |
| **`Brak karty SD lub blad odczytu (No media)`** | W czytniku drukarki brakuje karty microSD lub nie została zamontowana (`sdMediaPresent: false`). | Włóż kartę microSD do drukarki i kliknij **Odśwież** (`M21` + `M20 L`). |
| **`Head cannot be parked`** | Próba uruchomienia `G27 P2` bez wcześniejszego bazowania osi. | Wykonaj najpierw **`G28`** (Home All), a dopiero potem `G27 P2`. |

---

## 4. Specyfika komend MRiscoC i miniatur LCD

- **`C35` nie wypisuje liczb w konsoli:** W MRiscoC `C35` prezentuje odchyłki 4 narożników **wyłącznie na ekranie LCD**. Do odczytu liczbowego i obliczenia obrotów pokręteł M4 użyj **`4× G30`** w zakładce *Poziomowanie i Sonda*, a ekran `C35` zamknij przyciskiem **`C108`**.
- **`M48 E` a tryb BLTouch HS (`M401 S1`):** Opcja `E` (chowanie pinu między próbkami) koliduje z trybem HS. Plugin automatycznie wyłącza HS (`M401 S0`) przed testem i przywraca `M401 S1` po zakończeniu.
- **Brak miniatury na ekranie LCD po wysłaniu G-code:**
  1. W profilu drukarki OrcaSlicer ustaw **`230x180/JPG`** (nie PNG).
  2. W zakładce **Slicing i Miniatury** sprawdź, czy **BFT (`M28 B1`)** jest włączony (`Cap:BINARY_FILE_TRANSFER:1`). Zwykły tryb ASCII usuwa komentarze zawierające miniaturę.
  3. Upewnij się, że strumień Base64 nie przekracza `25000` znaków (`≤ 18.3 KB` JPG) i że plik przeszedł przez `SlicingPipeline` lub `--postprocess`.

---

## 5. Lista kontrolna bezpieczeństwa

1. **Kopia zapasowa EEPROM (`C10 `):** Przed zmianą limitów `C100–C102`, parkowania `C125` lub nastaw MPC/PID wyeksportuj plik `C10 .gco` (gotowa baza: [`diagnostics/backup_eeprom_c10.gco`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/backup_eeprom_c10.gco)).
2. **Brak automatycznego `M500`:** Żadna operacja w firmware ani pluginie nie nadpisuje EEPROM bez wyraźnego kliknięcia i potwierdzenia użytkownika.
3. **Ochrona PTFE (`≤ 260°C`):** Nie przekraczaj `260°C` (`C104 U1 T_`) na fabrycznym hotendzie z rurką PTFE.
4. **Kontrola liczników transmisji:** W pasku statusu i `/api/bridge/status` monitoruj `Resend` oraz `usbRxDrop` / `usbRxErr` — w poprawnej konfiguracji powinny wynosić `0`.
