# Instrukcja Pluginu `MRiscoC Panel` dla OrcaSlicer 2.5.2

**Język:** **Polski** • [English](en/PLUGIN_GUIDE.md)

Kompleksowy przewodnik instalacji, konfiguracji i obsługi pluginu **`mrisoc_ender_bridge.py` (`v1.5.0`)** przeznaczonego dla **OrcaSlicer 2.5.2** (macOS) oraz mostka **ESP32-S3-N16R8 ↔ Ender 3 V2 (MRiscoC)**.

← [Powrót do README](../README.md) • [GitHub Wiki](https://github.com/djnrg/ESP32_Ender_Bridge/wiki) • [Infrastruktura i REST API](INFRASTRUCTURE_AND_API.md) • [Rozwiązywanie problemów](TROUBLESHOOTING.md)

---

## 1. Instalacja i aktualizacja (macOS)

OrcaSlicer 2.5.2 wymaga, aby w docelowym katalogu pluginu znajdował się **wyłącznie jeden plik `.py`** (bez zewnętrznych zależności — plugin korzysta wyłącznie ze standardowej biblioteki Pythona).

### Metoda A — Terminal (zalecana)

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

### Metoda B — Przez GUI OrcaSlicer

1. Otwórz menu **Plugins** w OrcaSlicer 2.5.2.
2. Kliknij **Install plugin** i wskaż plik [`orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py`](../orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py).

### Pierwsze uruchomienie i uprawnienia

- **Monit OrcaSlicer:** Przy pierwszym załadowaniu OrcaSlicer poprosi jednorazowo o zgodę na dostęp sieciowy (`http://ender3v2.local`, `http://192.168.0.205`) oraz wielowątkowość (`threading=True`). Zaakceptuj monit.
- **macOS 15+ (Sequoia) — Sieć lokalna:** W *Ustawienia systemowe → Prywatność i ochrona → Sieć lokalna* upewnij się, że aplikacja **OrcaSlicer** ma włączony dostęp do sieci lokalnej.
- **Szybkie rozwiązywanie `.local`:** Plugin wymusza zapytania `IPv4 (AF_INET)`, co eliminuje ~5-sekundowe opóźnienia mDNS `AAAA` na macOS.
- **Wybór języka (`PL` / `EN`, od `v1.5.0`):** W prawym górnym rogu nagłówka znajdują się przyciski **`PL` / `EN`**, które natychmiast przełączają język całego interfejsu oraz komunikatów z backendu i zapamiętują wybór w konfiguracji pluginu.

---

## 2. Konfiguracja profilu drukarki (dla miniatur JPEG na LCD)

Aby ekran LCD drukarki Ender 3 V2 (ProUI) wyświetlał kolorowe podglądy modeli po wysłaniu przez Wi-Fi (`M28 B1`), ustaw w **OrcaSlicer → Ustawienia drukarki → Informacje podstawowe**:

- **Format miniatur G-code:** `JPG`
- **Rozmiar miniatur:** `230x180` (wymagania MRiscoC `hasPreview()`: szerokość `100..230 px`, wysokość `≤ 200 px`, rozmiar strumienia Base64 `≤ 25000` znaków ≈ `18.3 KB` pliku JPG).

---

## 3. Przegląd wszystkich 8 zakładek `MRiscoC Panel`

Po otwarciu zakładki **MRiscoC Panel** na górze widoczny jest wspólny **pasek połączenia i telemetrii**:
- Status mostka (`Mostek Online`), stan USB (`USB: Ender 3 V2 Połączona`), status karty SD, temperatury `T` (dysza) i `B` (stół), aktywny tryb transferu (`BFT M28 B1` / `ASCII`), RSSI Wi-Fi, wolny PSRAM i LittleFS oraz liczniki `Resend` i `USB Drop/Err`.
- Przyciski szybkiego wyboru hosta (`ender3v2.local`, `192.168.0.205`), rozwijane **Opcje** (`Fallback HTTP`, interwał odświeżania `1..10 s`) oraz szybkie akcje globalne: **`Odśwież`**, **`G28`**, **`M84`**, **`C108`** (zamknięcie monitu LCD) i **`Stop Grzania`**.

---

### Zakładka 1: Sterowanie i Wykres

![Zakładka 1 — Sterowanie i Wykres](images/plugin_tab1_main.png)

- **Wykres temperatur na żywo (`<canvas>`):** Rysuje temperatury rzeczywiste oraz nastawy (*setpoint*) dla dyszy i stołu z wyborem okna czasowego (`5 / 15 / 30 min`), auto-skalowaniem osi Y oraz podpowiedzią wartości po najechaniu kursorem.
- **Edytowalne presety filamentów:** Domyślnie `PLA (205/60°C)`, `PETG (235/80°C)`, `PCTG (255/85°C)`, `TPU-87A (225/50°C)` oraz `Schłodź (0/0°C)`. Presety można edytować i zapisywać lokalnie w konfiguracji pluginu.
- **Ochrona termiczna:** Nastawy `> 260°C` wyzwalają ostrzeżenie dla fabrycznego łącznika PTFE.

---

### Zakładka 2: Poziomowanie i Sonda (UBL / Tramming / BLTouch)

![Zakładka 2 — Poziomowanie i Sonda](images/plugin_tab2_leveling.png)

Zakładka integruje wszystkie narzędzia geometrii stołu w **MRiscoC (`BLTUBL`)**:

1. **Auto Build Mesh (`C29` / `G29` / `M420 V`):**
   - Konfiguracja marginesów (`L/R/F/B`), gęstości siatki (`X/Y`), temperatury stołu przy sondowaniu (`T`) oraz `Fade Z`.
   - Opcjonalne sekwencje `M190`, `G28`, `G29 P1`, `G29 P3`, `C108`, `M420 S1/S0`.
   - Interaktywna **heatmapa `<canvas>`** oraz tabela punktów Z ze statystykami (`Min`, `Max`, `Rozstęp`, `Średnia`) i świadomym zapisem do wybranego slotu EEPROM `0..6` (`G29 S<slot>` / `M500`).
2. **Bed Tramming (`4× G30` oraz `C35` / `G35`):**
   - Pomiar 4 narożników (`G28 + 4× G30`) z wizualizacją `<canvas>` oraz podpowiedzią kierunku i liczby obrotów pokręteł **M4** (`CW ↻` / `CCW ↺`, cel `≤ 0.05 mm`).
   - Przyciski kreatora LCD **`C35`** (z przypomnieniem o odczycie wartości z ekranu LCD oraz ewentualnym resecie granic po wcześniejszym `AML`) i **`C108`**.
3. **Tilt Mesh (`G29 L<slot>` + `G29 J`/`J2`/`J3`):**
   - Szybkie pochylanie zapisanej siatki na podstawie 3–4 punktów z tabelą różnic `ΔZ` przed i po operacji.
4. **Probe Test & BLTouch (`M48`, `M851`, `C851`):**
   - Test powtarzalności sondy `M48` z wykresem kolejnych próbek na żywo i obliczeniem odchylenia standardowego.
   - Przy opcji `E` (chowanie/wysuwanie pinu) plugin automatycznie przełącza tryb HS (`M401 S0` na czas testu, a po zakończeniu przywraca `M401 S1`).
   - Edytor offsetów `M851 X/Y/Z` oraz prędkości i wielokrotności sondowania `C851 F/S/M` z wyborem zapisu w RAM lub EEPROM (`M500`).

---

### Zakładka 3: Termika (MPC & Bed PID)

![Zakładka 3 — Termika (MPC & PID)](images/plugin_tab3_thermal.png)

- **Hotend MPC (`M306`):** Odczyt i edycja parametrów `P / C / R / A / F / H` z `M503`, uruchamianie autokalibracji `M306 T` z podglądem fazy oraz wykresem krzywej grzania/chłodzenia i PWM na żywo. Po zakończeniu wyświetla tabelę porównawczą *Przed vs Po (Δ)*.
- **Bed PID (`M304` / `M303 E-1`):** Odczyt `Kp / Ki / Kd`, autotune `M303 E-1 S.. C..` z licznikiem cykli i wykresem oscylacji + mocy `B@`.
- **Zapis:** Oddzielny wybór zapisu wyłącznie w RAM lub trwale w EEPROM (`M500`).
- **Maksymalna temperatura hotendu (`C104 U1 T_`):** Ukryta za przełącznikiem zaawansowanym z obowiązkowym potwierdzeniem dla hotendu all-metal powyżej `260°C`.

---

### Zakładka 4: Kinematyka (`C100–C125`)

![Zakładka 4 — Kinematyka (C100–C125)](images/plugin_tab4_kinematics.png)

- **Odczyt z `M503`:** Automatycznie uzupełnia formularze wartościami `C100` (min X/Y/[Z]), `C101` (max X/Y/Z), `C102` (obszar roboczy stołu X/Y) oraz `C125` (pozycja parkowania X/Y/Z).
- **Walidacja relacji geometrycznych:** Wymusza warunek `C100 < C102 ≤ C101`, chroniąc przed wyjściem poza mechaniczny zakres osi (szczególnie ważne przy modyfikacji Dual-Z).
- **Podgląd obszaru roboczego (`<canvas>`):** Wizualizuje granice fizyczne, pole robocze stołu oraz punkt parkowania.
- **Testuj Parkowanie (`G27 P2`):** Pilnuje wcześniejszego bazowania `G28` (ochrona przed błędem `Head cannot be parked`).

---

### Zakładka 5: Motywy LCD (`C11`)

![Zakładka 5 — Motywy LCD (C11)](images/plugin_tab5_lcd.png)

- **6 gotowych palet kolorów:** `MRiscoC Default`, `Dark Cyan`, `Deep Black & Blue`, `Amber / Orange Dark`, `Emerald Matrix`, `Crimson Graphite`.
- **Podgląd ekranu ProUI (`<canvas>`):** Natychmiastowa wizualizacja wyglądu ekranu Ender 3 V2 przed wysłaniem do drukarki.
- **Pełny edytor DWIN (`E2..E19`):** Suwaki/pola dla 18 elementów interfejsu w natywnym zakresie DWIN (`R: 0..31`, `G: 0..63`, `B: 0..31`), wysyłka na żywo (`C11 E2..E19` + `C11 E0`), opcjonalny zapis `M500` oraz eksport gotowego skryptu `C10/C11 .gco`.

---

### Zakładka 6: Karta SD

![Zakładka 6 — Karta SD](images/plugin_tab6_sd.png)

- **Przeglądarka plików SD (`M20 L`):** Wyświetla pliki `.gcode` i `.gco` z karty SD drukarki (obsługuje podkatalogi oraz mapowanie długich nazw na ścieżki `8.3` Marlina; automatycznie odfiltrowuje ukryte pliki systemowe macOS `._*`, `.Spotlight-V100`, itp.).
- **Akcje na plikach:** Wyszukiwanie, filtrowanie po folderach, uruchamianie wydruku z potwierdzeniem (`M23` + `M24`), bezpieczne anulowanie trwającego druku (`M524`) oraz usuwanie plików (`M30`).
- **Wskaźnik buforowania:** Informuje o aktywnym trybie zapisu na mostku (`PSRAM ≤ 6 MB` lub `LittleFS > 6 MB`).

---

### Zakładka 7: Slicing i Miniatury

![Zakładka 7 — Slicing i Miniatury](images/plugin_tab7_slicing.png)

Zakładka obsługuje pełny przepływ **Etapu 6** (binarny transfer SD `M28 B1`, post-processing OrcaSlicer i miniatury LCD):

1. **Status i przełącznik BFT (`M28 B1`):** Pokazuje wykryte flagi z `M115` (`BINARY_FILE_TRANSFER: 1`, `PROUI_AML: 1`) oraz umożliwia ręczne włączenie/wyłączenie BFT (`POST /api/bridge/bft`).
2. **`SlicingPipeline` (`Step.psGCodePostProcess`) i tryb CLI (`--postprocess`):**
   - Konfiguracja zapisywana w `~/.mrisoc_ender_bridge_pipeline.json` (współdzielona z trybem CLI OrcaSlicer *Post-processing scripts*).
   - **Formatowanie miniatur JPEG (`230×180`):** Konwertuje nagłówki `thumbnail_JPG` → `thumbnail` z długością Base64 wymaganą przez `hasPreview()` (`≤ 25000` znaków Base64), usuwa niekompatybilne miniatury PNG/QOI i wtryskuje metadane MRiscoC (`;FLAVOR:Marlin`, `;TIME`, `;Filament used`, `;Layer height`, `;MINX..MAXZ`, `;POSTPROCESSED`).
   - **Automatyzacja poziomowania po `G28`:** Tryby `ubl_load`, `aml_c29a` (`C29 A` — Adaptive Mesh Leveling 2.0), `adaptive_c29` (`C29 L/R/F/B` dopasowane automatycznie do obrysu `MINX..MAXY` modelu), z automatycznym zamknięciem ekranu Mesh Viewer (`C108`), opcjonalnym zapisem siatki (`G29 S<slot>`) oraz ochroną przed duplikacją komend.
3. **Inspektor lokalnych plików `.gcode`:** Wczytanie pliku z dysku, podgląd wygenerowanej miniatury JPEG i raportu post-processora, wbudowany modal podglądu i zapisu na dysk oraz bezpośrednia wysyłka na kartę SD drukarki przez `M28 B1`.

---

### Zakładka 8: Konsola i Backup C10

![Zakładka 8 — Konsola i Backup C10](images/plugin_tab8_console.png)

- **Konsola szeregowa (`G / M / T / C`):** Podgląd ruchu `TX>` / `RX<` na żywo (`/api/bridge/console`), szybkie przyciski diagnostyczne (`M115`, `M503`, `M420 V`, `M114`, `C108`), filtr cyklicznych `M105` oraz obsługa niestandardowych kodów `C` MRiscoC.
- **Generator kopii zapasowej `C10 .gco`:** Pobiera pełny zrzut `M503` i formatuje gotowy plik konfiguracyjny rozpoczynający się od `C10 ` (z obowiązkową spacją po `C10`), gotowy do skopiowania lub pobrania na dysk.
- **Świadomy zapis EEPROM (`M500`):** Ręczny przycisk zapisu RAM do EEPROM z oknem potwierdzenia.

---

## 4. Szybka akcja w menu `Plugins`

Plugin rejestruje dodatkowo akcję **`MRiscoC Dismiss LCD (C108) & Ping`** (`ScriptPluginCapabilityBase`), która w jednym kliknięciu sprawdza łączność z mostkiem i zamyka czekające komunikaty na ekranie LCD drukarki (np. po `G29` lub `C35`).
