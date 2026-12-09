# Diagnostyka, Rozwiązywanie Problemów i Bezpieczeństwo

**Język:** **Polski** • [English](en/TROUBLESHOOTING.md)

Zestawienie najczęstszych sytuacji diagnostycznych, kodów błędów HTTP oraz zasad bezpiecznej pracy z mostkiem **ESP32-S3 ↔ Ender 3 V2 (MRiscoC)**.

← [Powrót do README](../README.md) • [GitHub Wiki](https://github.com/djnrg/ESP32_Ender_Bridge/wiki) • [Instrukcja pluginu OrcaSlicer](PLUGIN_GUIDE.md) • [Infrastruktura i REST API](INFRASTRUCTURE_AND_API.md)

---

## 1. Problemy z połączeniem USB i wykrywaniem drukarki

### Objawy: `connected: false` mimo podpiętego kabla USB
- **Sprawdź główny zasilacz 24V drukarki:** Płytka przelotowa ma odciętą linię `VBUS (+5V)`. Układ `CH340G` na płycie 4.2.2 nie jest zasilany przez port USB — **ESP32-S3 wykryje drukarkę dopiero po włączeniu zasilania 24V Ender 3 V2**.
- **Sprawdź gniazdo na płytce ESP32-S3:** Kabel do drukarki musi być wpięty w port **USB OTG (Native)**, a zasilacz 5V w port **UART**.
- **Sprawdź prędkość transmisji:** Domyślna wartość `PRINTER_USB_BAUD` w [`include/config.h`](../include/config.h) to **`250000`** (standard MRiscoC). Dla fabrycznego firmware Creality/Marlin zmień ją na `115200`.
- **Sprawdź flagi kompilacji:** W [`platformio.ini`](../platformio.ini) muszą pozostać `-DARDUINO_USB_MODE=1` oraz `-DARDUINO_USB_CDC_ON_BOOT=0`.

---

## 2. Problemy z Wi-Fi, mDNS (`.local`) i OrcaSlicer na macOS

### Objawy: `Timeout` lub bardzo wolne łączenie z `http://ender3v2.local`
- **Uprawnienia Sieci lokalnej (macOS Sequoia 15+):** Przejdź do *Ustawienia systemowe → Prywatność i ochrona → Sieć lokalna* i włącz przełącznik przy aplikacji **OrcaSlicer**.
- **Fallback IP:** W pasku połączenia pluginu **MRiscoC Panel** rozwiń **Opcje** i wpisz stały adres IP mostka jako `Fallback HTTP` (np. `http://192.168.0.205`).
- **Plugin nie ładuje się w OrcaSlicer:** Upewnij się, że w katalogu `~/Library/Application Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/` znajduje się **wyłącznie jeden** plik `.py` (`mrisoc_ender_bridge.py`).

---

## 3. Kody odpowiedzi HTTP i komunikaty na karcie SD

| Kod / Komunikat | Przyczyna | Rozwiązanie |
| :--- | :--- | :--- |
| **`HTTP 409 Conflict`** | Trwa zapis pliku na kartę SD (`M28` / `M28 B1`) lub aktualizacja Wi-Fi OTA. | Poczekaj na zakończenie aktywnego transferu/OTA i ponów operację. |
| **`HTTP 413 Payload Too Large`** | Plik G-code `> 6 MB` przekracza wolną przestrzeń na partycji `LittleFS` (ok. `11.8 MB` minus `64 KB` marginesu). | Zmniejsz rozmiar pliku lub wyślij lżejszy G-code; sprawdź `fsFree` w `/api/bridge/status`. |
| **`Brak karty SD lub blad odczytu (No media)`** | W czytniku drukarki Ender 3 V2 brakuje karty microSD lub karta nie została zamontowana. | Włóż kartę microSD do drukarki i kliknij **Odśwież** (`M21` + `M20 L`). |
| **`Head cannot be parked`** | Próba wykonania `G27 P2` (test parkowania) bez wcześniejszego bazowania osi. | Wykonaj najpierw **`G28`** (Home All), a dopiero potem testuj `G27 P2`. |

---

## 4. Specyfika komend MRiscoC (`C35`, `M48`, `AML`, miniatury LCD)

- **Kreator `C35` nie zwraca liczb w konsoli:** W firmware MRiscoC `C35` wyświetla odchyłki 4 narożników **wyłącznie na ekranie LCD** drukarki. Do odczytu wartości liczbowych w pluginie użyj trybu **`4× G30`**, a ekran `C35` zamknij przyciskiem **`C108`**.
- **Test `M48 E` a tryb BLTouch HS (`M401 S1`):** Opcja `E` (chowanie pinu między próbkami) koliduje w Marlin/MRiscoC z trybem High-Speed (`M401 S1`). Plugin automatycznie wyłącza HS (`M401 S0`) przed testem i przywraca `M401 S1` po zakończeniu.
- **Brak miniatury na ekranie LCD po wysłaniu G-code:**
  1. Włącz w profilu drukarki OrcaSlicer miniatury **`230x180/JPG`** (nie PNG).
  2. Sprawdź w zakładce **Slicing i Miniatury**, czy **BFT (`M28 B1`)** jest aktywny (`Cap:BINARY_FILE_TRANSFER:1`). Zwykły tryb ASCII `M28` lub `Strip comments` obcina komentarze z miniaturą.
  3. Upewnij się, że strumień Base64 miniatury nie przekracza `25000` znaków (`≤ 18.3 KB` JPG).

---

## 5. Lista kontrolna bezpieczeństwa

1. **Kopia zapasowa EEPROM (`C10 `):** Przed zmianą limitów `C100–C102`, parkowania `C125` lub parametrów MPC/PID wykonaj eksport pliku `C10 .gco` w zakładce **Konsola i Backup C10**. Gotowy zrzut bazowy znajduje się w [`diagnostics/backup_eeprom_c10.gco`](../diagnostics/backup_eeprom_c10.gco).
2. **Brak automatycznego `M500`:** Żadna akcja w pluginie ani na mostku nie wykonuje samoczynnie zapisu do EEPROM.
3. **Limit temperaturowy PTFE (`260°C`):** Nie przekraczaj `260°C` (`C104 U1 T_`) na fabrycznym hotendzie z rurką PTFE.
4. **Monitorowanie błędów transmisji:** W zakładce **Sterowanie i Wykres** oraz pod `/api/bridge/status` sprawdzaj liczniki `Resend` oraz `USB Drop/Err` — w normalnej pracy powinny wynosić `0`.
