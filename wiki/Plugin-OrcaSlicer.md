# Przewodnik pluginu `MRiscoC Panel` (`v1.5.0`) dla OrcaSlicer 2.5.2

**Język:** **Polski** • [English](OrcaSlicer-Plugin-Guide)

← [HTTP REST API](HTTP-REST-API) • [Kalibracja i kody MRiscoC](Kalibracja-i-Kody-MRiscoC) →

Plugin **[`mrisoc_ender_bridge.py`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py)** (`v1.5.0`, wyłącznie standardowa biblioteka Pythona, interfejs dwujęzyczny **PL / EN**) integruje pełną kontrolę, kalibrację i post-processing **MRiscoC** bezpośrednio wewnątrz **OrcaSlicer 2.5.2**.

---

## 1. Instalacja i aktualizacja (macOS)

OrcaSlicer 2.5.2 wymaga, aby w docelowym katalogu pluginu znajdował się **wyłącznie jeden plik `.py`**.

### Metoda A — Terminal (zalecana)
```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

### Metoda B — Przez GUI OrcaSlicer
1. Otwórz menu **Plugins** → **Install plugin**.
2. Wskaż plik `orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py`.

### Pierwsze uruchomienie, uprawnienia i język
- **Monit OrcaSlicer:** Jednorazowo zaakceptuj uprawnienia sieciowe (`http://ender3v2.local`, `http://192.168.0.205`) oraz `threading=True`.
- **macOS 15+ (Sequoia):** W *Ustawienia systemowe → Prywatność i ochrona → Sieć lokalna* włącz dostęp dla **OrcaSlicer**.
- **Szybkie `.local`:** Plugin wymusza zapytania `IPv4 (AF_INET)`, eliminując ~5-sekundowe zacięcia mDNS `AAAA`.
- **Przełącznik języka (`PL` / `EN`):** W prawym górnym rogu nagłówka znajdują się przyciski **`PL` / `EN`**, natychmiast tłumaczące wszystkie 8 zakładek, wykresy, modale i komunikaty backendu (wybór jest zapisywany w konfiguracji).

---

## 2. Konfiguracja profilu drukarki (miniatury JPEG `230×180`)

W **OrcaSlicer → Ustawienia drukarki → Informacje podstawowe** ustaw:
- **Format miniatur G-code:** `JPG`
- **Rozmiar miniatur:** `230x180` (wymaganie MRiscoC `hasPreview()`: `100..230 × ≤ 200 px`, `≤ 25000` znaków Base64).

---

## 3. Przegląd wszystkich 8 zakładek `MRiscoC Panel`

Nad zakładkami znajduje się stały **pasek połączenia i telemetrii**: status mostka, USB, karty SD, temperatury `T` / `B`, tryb `BFT M28 B1` / `ASCII`, RSSI Wi-Fi, wolny PSRAM/LittleFS, liczniki `Resend` i `USB Drop/Err`, rozwijane **Opcje** (`Fallback HTTP`, interwał `1..10 s`) oraz szybkie przyciski **`Odśwież`**, **`G28`**, **`M84`**, **`C108`** i **`Stop Grzania`**.

### Zakładka 1: Sterowanie i Wykres
![Zakładka 1 — Sterowanie i Wykres](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab1_main.png)

- **Wykres temperatur `<canvas>`:** Rzeczywiste temperatury i nastawy (*setpoint*) dyszy oraz stołu w oknie `5 / 15 / 30 min`, z auto-skalowaniem osi Y i tooltipem po najechaniu.
- **Edytowalne presety filamentów:** `PLA (205/60°C)`, `PETG (235/80°C)`, `PCTG (255/85°C)`, `TPU-87A (225/50°C)`, `Schłodź (0/0°C)` — z lokalnym zapisem zmian i ostrzeżeniem PTFE `> 260°C`.

### Zakładka 2: Poziomowanie i Sonda (`UBL` / `Tramming` / `BLTouch`)
![Zakładka 2 — Poziomowanie i Sonda](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab2_leveling.png)

- **Auto Build Mesh (`C29` / `G29` / `M420 V`):** Konfiguracja marginesów (`L/R/F/B`), siatki (`X/Y`), temperatury (`T`), `Fade Z`, interaktywna **heatmapa `<canvas>`** ze statystykami (`Min`, `Max`, `Rozstęp`, `Średnia`) oraz świadomy zapis do slotów EEPROM `0..6` (`G29 S<slot>` / `M500`).
- **Bed Tramming (`4× G30` oraz `C35` / `G35`):** Pomiar 4 narożników z diagramem `<canvas>` i kalkulatorem obrotów pokręteł **M4** (`CW ↻` / `CCW ↺`, cel `≤ 0.05 mm`), a także przyciski LCD **`C35`** i **`C108`**.
- **Tilt Mesh (`G29 L<slot>` + `G29 J`/`J2`/`J3`):** Pochylanie zapisanej siatki z tabelą różnic `ΔZ` przed i po.
- **Probe Test & BLTouch (`M48`, `M851`, `C851`):** Wykres powtarzalności `M48` na żywo (z automatycznym przełączaniem HS `M401 S0` / `M401 S1` przy opcji `E`) oraz edytor `M851` i `C851`.

### Zakładka 3: Termika (`MPC` & `Bed PID`)
![Zakładka 3 — Termika (MPC & PID)](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab3_thermal.png)

- **Hotend MPC (`M306`):** Odczyt z `M503`, autokalibracja `M306 T` z fazami i wykresem grzania/chłodzenia + PWM na żywo oraz tabelą *Przed vs Po (Δ)*.
- **Bed PID (`M304` / `M303 E-1`):** Autotune stołu z licznikiem cykli i wykresem oscylacji + mocy `B@`.
- **Ochrona `C104 U1 T_`:** Sekcja zaawansowana z obowiązkowym potwierdzeniem dla temperatur `> 260°C`.

### Zakładka 4: Kinematyka (`C100–C125`)
![Zakładka 4 — Kinematyka (C100–C125)](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab4_kinematics.png)

- Odczyt granic `C100` (opcjonalne `Z`), `C101`, `C102` i parkowania `C125` z `M503`.
- Walidacja relacji `C100 < C102 ≤ C101` + wizualizacja obszaru roboczego `<canvas>`.
- Test parkowania **`G27 P2`** chroniony wymogiem wcześniejszego `G28`.

### Zakładka 5: Motywy LCD (`C11`)
![Zakładka 5 — Motywy LCD (C11)](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab5_lcd.png)

- **6 gotowych palet:** `MRiscoC Default`, `Dark Cyan`, `Deep Black & Blue`, `Amber / Orange Dark`, `Emerald Matrix`, `Crimson Graphite`.
- Podgląd ekranu ProUI `<canvas>`, edytor 18 elementów DWIN (`E2..E19`, `R:0..31`, `G:0..63`, `B:0..31`), wysyłka na żywo (`C11 E0`), zapis `M500` i eksport `.gco`.

### Zakładka 6: Karta SD
![Zakładka 6 — Karta SD](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab6_sd.png)

- Przeglądarka plików `.gcode` i `.gco` (`M20 L`) z obsługą podkatalogów, nazw `8.3` i filtrowaniem ukrytych plików macOS (`._*`, `.Spotlight-V100`).
- Wyszukiwanie, start druku (`M23` + `M24`), bezpieczne anulowanie (`M524`), usuwanie (`M30`) i wskaźnik buforowania (`PSRAM ≤ 6 MB` / `LittleFS > 6 MB`).

### Zakładka 7: Slicing i Miniatury
![Zakładka 7 — Slicing i Miniatury](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab7_slicing.png)

- Przełącznik **`BFT (M28 B1)`** (`POST /api/bridge/bft`) i status flag z `M115` (`BINARY_FILE_TRANSFER`, `PROUI_AML`).
- **`SlicingPipeline` (`Step.psGCodePostProcess`) i tryb CLI (`--postprocess`):** Konfiguracja w `~/.mrisoc_ender_bridge_pipeline.json`, konwersja miniatur `thumbnail_JPG` → `thumbnail` (`230×180`, `≤ 25000` znaków Base64), metadane MRiscoC (`;MINX..MAXZ`) oraz automatyzacja poziomowania po `G28` (`ubl_load`, `aml_c29a`, `adaptive_c29` + `C108` + opcjonalne `G29 S<slot>`).
- **Inspektor lokalnych plików `.gcode`:** Podgląd miniatury i raportu, wbudowany modal podglądu/zapisu na dysk (bez `blob:` w WKWebView) oraz bezpośredni upload na SD drukarki przez `M28 B1`.

### Zakładka 8: Konsola i Backup `C10`
![Zakładka 8 — Konsola i Backup C10](https://raw.githubusercontent.com/djnrg/ESP32_Ender_Bridge/main/docs/images/plugin_tab8_console.png)

- Konsola `G / M / T / C` z podglądem `TX>` / `RX<`, szybkimi przyciskami (`M115`, `M503`, `M420 V`, `M114`, `C108`) i filtrem cyklicznych `M105`.
- Generator kopii zapasowej **`C10 .gco`** z `M503` (z obowiązkową spacją po `C10`) oraz ręczny przycisk zapisu `M500` z potwierdzeniem.

---

## 4. Tryb CLI `--postprocess` i akcja w menu `Plugins`

- **Post-processing script w OrcaSlicer (CLI):**
  ```bash
  python3 ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py --postprocess
  ```
- **Szybka akcja w menu `Plugins`:** **`MRiscoC Dismiss LCD (C108) & Ping`** (`ScriptPluginCapabilityBase`) — w jednym kliknięciu sprawdza status mostka i zamyka czekający komunikat na ekranie LCD (np. po `G29` lub `C35`).
