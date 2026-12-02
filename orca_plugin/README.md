# MRiscoC Ender 3 V2 Bridge — Plugin dla OrcaSlicer 2.5.2

Wersjonowany plugin Pythona (`v1.4.2`, wyłącznie biblioteka standardowa Pythona) współpracujący z mostkiem **ESP32-S3-N16R8 ↔ Ender 3 V2 (MRiscoC)** (`fwVersion >= 1.4.0-etap6`) przez asynchroniczne HTTP REST API na porcie `80`.

## Funkcje (`v1.4.2`)
- Zakładka **MRiscoC Panel** (`PagesPluginCapabilityBase`, 8 zakładek):
  - **Sterowanie i Wykres:**
    - Pasek połączenia z hostem (`http://ender3v2.local` z szybkim rozwiązywaniem IPv4, rozwijanymi opcjami `Fallback HTTP` i interwału odświeżania `1..10 s`, odpornością na chwilowe przerwy Wi-Fi w `exec_command` oraz samoznikającym/zamykalnym banerem statusu; zapis konfiguracji przez `get_config()` / `save_config()`).
    - Telemetria na żywo co 2 s: status USB drukarki, temperatury dyszy i stołu, postęp zapisu SD, wersja FW, RSSI Wi-Fi, wolny PSRAM/LittleFS, licznik `Resend`, liczniki USB `Drop/Err`.
    - Interaktywny wykres `<canvas>` temperatur rzeczywistych i nastaw (setpoint) z oknami `5 / 15 / 30 min`, auto-skalowaniem osi Y i podpowiedzią po najechaniu.
    - Edytowalne i zapisywane lokalnie presety grzania filamentów (domyślnie `PLA 205/60`, `PETG 235/80`, `PCTG 255/85`, `TPU-87A 225/50`, `Schłodź 0/0`) z ostrzeżeniem termicznym `> 260°C` (PTFE).
  - **Poziomowanie i Sonda (UBL / Tramming / BLTouch):**
    - **Auto Build Mesh (UBL / Bilinear):** konfiguracja `C29` (`L/R/F/B/X/Y/T`), `Fade Z`, opcjonalne `M190`, `G28`, `G29 P1`, `G29 P3`, `C108`, `M420 S1/S0`, parser `M420 V` (wiersze UBL z `|` oraz Bilinear), interaktywna heatmapa `<canvas>` + tabela wartości + świadomy zapis do wybranego slotu EEPROM `0..6` (`G29 S` / `M500`).
    - **Bed Tramming:** pomiar 4 narożników (`G28 + 4× G30`) z wykresem `<canvas>` i wyliczaniem kierunku/obrotów pokręteł M4 (`CW ↻` / `CCW ↺`), a także kreator LCD `C35` (z przypomnieniem o odczycie LCD oraz resecie granic po wcześniejszym `AML`) + `C108` i `G35`.
    - **Tilt Mesh:** szybkie pochylanie siatki (`G29 L<slot>` + `G29 J`/`J2`/`J3`) z tabelą różnic Δ Z przed/po i opcjonalnym zapisem do slotu EEPROM.
    - **Probe Test & BLTouch (`M48` + `M851`/`C851`):** test powtarzalności sondy z licznikiem wykonanych pomiarów i wykresem próbek na żywo, wyborem szczegółowości `V (0..4)`, ruchów XY `L (0..10)`, automatycznym tymczasowym wyłączaniem `HS Mode (M401 S0/S1)` przy opcji `E` oraz edytorem offsetów `M851` i parametrów `C851` z wyborem RAM vs EEPROM (`M500`).
  - **Termika (MPC & Bed PID):**
    - **MPC (`M306`):** odczyt i edycja `P/C/R/A/F/H` z `M503`, autotune `M306 T` z podglądem fazy i wykresem krzywej grzania/chłodzenia + PWM na żywo, tabela porównawcza *Przed vs Po (Δ)* oraz osobny wybór RAM vs `M500`.
    - **Bed PID (`M304 / M303`):** odczyt `Kp/Ki/Kd` z `M503`, autotune `M303 E-1 S.. C..` z licznikiem cykli i wykresem oscylacji + mocy `B@` na żywo, tabela porównawcza oraz wybór RAM (`M304`) vs `M500`.
    - **Maks. temperatura hotendu (`C104 U1 T_`):** opcja ukryta za przełącznikiem zaawansowanym z ochronnym ostrzeżeniem PTFE (`≤ 260°C`, wymagane potwierdzenie all-metal powyżej `260°C`).
  - **Kinematyka i Parkowanie (`C100–C125`):**
    - Odczyt z `M503` i bezpieczna edycja granic fizycznych (`C100 X/Y/[Z]`, `C101 X/Y/Z`), rozmiaru stołu (`C102 X/Y`) oraz punktu parkowania (`C125 X/Y/Z`) z walidacją relacji `C100 < C102 ≤ C101` i podglądem obszaru roboczego na `<canvas>`.
    - Przycisk **Testuj Parkowanie (`G27 P2`)** pilnujący wcześniejszego `G28` (ochrona przed błędem `Head cannot be parked`), z osobnym wyborem RAM vs `M500` i skrótem do kopii `C10`.
  - **Motywy LCD (`C11`):**
    - 6 gotowych palet kolorów (`MRiscoC Default`, `Dark Cyan`, `Deep Black & Blue`, `Amber / Orange Dark`, `Emerald Matrix`, `Crimson Graphite`), interaktywny podgląd ekranu LCD ProUI na `<canvas>`, edytor wszystkich 18 elementów (`E2..E19`) w zakresie DWIN (`R: 0..31`, `G: 0..63`, `B: 0..31`), wysyłka na żywo po USB (`C11 E2..E19` + `C11 E0`), opcjonalny zapis w EEPROM (`M500`) oraz eksport skryptu `C10/C11` `.gco`.
  - **Karta SD (`M20 L` / `M23+M24` / `M30` / `M524`):**
    - Tabela plików `.gcode` i `.gco` na karcie SD drukarki (obsługa podkatalogów projektów, mapowanie długich nazw na ścieżki 8.3 Marlina, automatyczne odfiltrowywanie ukrytych plików systemowych macOS jak `.Spotlight-V100` i `._*`).
    - Wyszukiwanie, filtrowanie po folderach, uruchamianie wydruku z potwierdzeniem (`M23` + `M24`), bezpieczne anulowanie wydruku (`M524`), usuwanie plików (`M30`) oraz wskaźnik aktywnego trybu buforowania (`PSRAM ≤ 6 MB` / `LittleFS > 6 MB`).
  - **Konsola i Backup C10:**
    - Konsola szeregowa (`/api/bridge/console` + `/api/bridge/exec`) z obsługą prefiksów `G`, `M`, `T` i `C`, historią komend, filtrem cyklicznych `M105`, generatorem backupu `C10 .gco` z `M503` i ręcznym zapisem `M500` z potwierdzeniem.
- Szybka akcja w menu **Plugins** (`ScriptPluginCapabilityBase`):
  - **MRiscoC Dismiss LCD (C108) & Ping** — sprawdza stan mostka i drukarki oraz zamyka oczekujące komunikaty na LCD przez `C108`.
- **Etap 6 — SlicingPipeline, miniatury JPEG LCD i BFT (`M28 B1`):**
  - 8. zakładka **`Slicing i Miniatury`**: status binarnego transferu SD (`M28 B1` / `Cap:BINARY_FILE_TRANSFER` / `Cap:PROUI_AML`), przełącznik trybu BFT (`POST /api/bridge/bft`), konfigurator `MRiscoCSlicingPipelineCapability` (`Step.psGCodePostProcess`) oraz trybu CLI `--postprocess` zapisywany w `~/.mrisoc_ender_bridge_pipeline.json`.
  - Formatowanie miniatur **JPEG (`230x180`, `<= 25000 B Base64` / `<= 18.3 KB JPG`)**: konwersja znaczników `thumbnail_JPG` → `thumbnail` z długością Base64 wymaganą przez `GPreview`/`hasPreview()`, ostrzeżenie i czyszczenie niekompatybilnych miniatur PNG/QOI, wtryskiwanie nagłówków `;FLAVOR:Marlin`, `;TIME`, `;Filament used`, `;Layer height`, `;MINX..MAXZ`, `;POSTPROCESSED`.
  - Automatyzacja poziomowania po `G28` (`ubl_load`, `aml_c29a` z `C29 A`, `adaptive_c29` pod obrys modelu z `C29 L/R/F/B`) z automatycznym zamykaniem ekranu Mesh Viewer po `G29 P1` (`C108`), opcjonalnym auto-zapisem siatki (`G29 S<slot>`, zalecany slot pomocniczy np. `6`), opcjonalnym zastępowaniem statycznego `G29 L` / `M420` oraz ochroną przed duplikacją i bez automatycznego `M500`.
  - Inspektor lokalnych plików `.gcode` z podglądem JPEG, wbudowanym oknem podglądu i fizycznego zapisu na dysk (wybór ścieżki macOS / szybkie foldery + przycisk powrotu do pluginu) oraz bezpośrednią wysyłką na kartę SD przez `M28 B1` (PSRAM `<= 6 MB` lub LittleFS `> 6 MB`).

## Instalacja / aktualizacja w OrcaSlicer 2.5.2 (macOS)

Skopiuj sam plik `mrisoc_ender_bridge.py` (w katalogu docelowym może być wyłącznie jeden plik `.py`) do:

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

Alternatywnie w oknie **Plugins** w OrcaSlicer kliknij **Install plugin** i wskaż plik `orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py`.
Przy pierwszym załadowaniu OrcaSlicer wyświetli pojedynczy monit o uprawnienia sieciowe (`http://ender3v2.local`, `http://192.168.0.205`) i obsługę wątków (`threading=True`).
