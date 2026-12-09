# MRiscoC Ender 3 V2 Bridge — Plugin dla OrcaSlicer 2.5.2

Wersjonowany plugin Pythona (`v1.5.0`, wyłącznie biblioteka standardowa Pythona, dwujęzyczny **PL / EN**) współpracujący z mostkiem **ESP32-S3-N16R8 ↔ Ender 3 V2 (MRiscoC)** (`fwVersion >= 1.4.0-etap6`) przez asynchroniczne HTTP REST API na porcie `80`.

> **Pełna dokumentacja użytkownika ze zrzutami ekranu wszystkich 8 zakładek:** [docs/PLUGIN_GUIDE.md](../docs/PLUGIN_GUIDE.md) • [English](../docs/en/PLUGIN_GUIDE.md) • [GitHub Wiki (PL / EN)](https://github.com/djnrg/ESP32_Ender_Bridge/wiki)  
> **Dokumentacja główna projektu i API:** [README.md](../README.md) • [README.en.md](../README.en.md) • [docs/INFRASTRUCTURE_AND_API.md](../docs/INFRASTRUCTURE_AND_API.md)

## Funkcje (`v1.5.0`)
- **Przełącznik języka (`PL` / `EN`):** przyciski wyboru języka w prawym górnym rogu nagłówka natychmiast tłumaczą cały interfejs (8 zakładek, wykresy, podpowiedzi, komunikaty backendu Python) i zapisują wybór w konfiguracji pluginu OrcaSlicer.
- Zakładka **MRiscoC Panel** (`PagesPluginCapabilityBase`, 8 zakładek):
  - **Sterowanie i Wykres:** pasek połączenia z szybkim rozwiązywaniem IPv4 `.local`, telemetria na żywo, wykres `<canvas>` temperatur i nastaw (`5 / 15 / 30 min`), edytowalne presety filamentów (`PLA`, `PETG`, `PCTG`, `TPU-87A`, `Schłodź`) z ochroną PTFE `> 260°C`.
  - **Poziomowanie i Sonda:** Auto Build Mesh (`C29` / `G29 P1` / `P3` / `M420 V` + heatmapa `<canvas>` + zapis do slotów `0..6`), Bed Tramming (`4× G30` + podpowiedź pokręteł M4 + `C35`/`C108`/`G35`), Tilt Mesh (`G29 L/J/J2/J3`), Probe Test & BLTouch (`M48` z automatycznym przełączaniem `M401 S0/S1`, `M851`, `C851`).
  - **Termika (MPC & PID):** Hotend MPC (`M306 T` z wykresem krzywej i tabelą *Przed vs Po*), Bed PID (`M303 E-1` / `M304`), oddzielny zapis RAM vs `M500` oraz zaawansowana osłona `C104 U1 T_`.
  - **Kinematyka (`C100–C125`):** odczyt z `M503`, walidacja relacji `C100 < C102 ≤ C101`, podgląd obszaru roboczego `<canvas>` oraz test parkowania `G27 P2` (z wymogiem `G28`).
  - **Motywy LCD (`C11`):** 6 palet kolorów, podgląd ekranu ProUI `<canvas>`, edytor 18 elementów (`E2..E19`), wysyłka na żywo (`C11 E0`), zapis `M500` i eksport `.gco`.
  - **Karta SD (`M20 L` / `M23+M24` / `M30` / `M524`):** tabela plików `.gcode` i `.gco`, obsługa podkatalogów i nazw 8.3, filtrowanie ukrytych plików macOS, start/anulowanie/usuwanie wydruków oraz wskaźnik buforowania (`PSRAM ≤ 6 MB` / `LittleFS > 6 MB`).
  - **Slicing i Miniatury (Etap 6):** przełącznik binarnego transferu `M28 B1` (`POST /api/bridge/bft`), `MRiscoCSlicingPipelineCapability` (`Step.psGCodePostProcess`) i CLI `--postprocess`, konwerter miniatur **JPEG `230×180`** (`<= 25000 B` Base64), automatyzacja poziomowania po `G28` (`ubl_load`, `aml_c29a`, `adaptive_c29` + `C108` + `G29 S<slot>`) oraz wbudowany inspektor i modal zapisu `.gcode` na dysk.
  - **Konsola i Backup C10:** konsola szeregowa `G / M / T / C` z filtrem `M105`, generator kopii zapasowej `C10 .gco` z `M503` oraz ręczny zapis `M500` z potwierdzeniem.
- Szybka akcja w menu **Plugins** (`ScriptPluginCapabilityBase`):
  - **MRiscoC Dismiss LCD (C108) & Ping** — sprawdza stan mostka i zamyka oczekujące komunikaty na LCD.

## Instalacja / aktualizacja w OrcaSlicer 2.5.2 (macOS)

Skopiuj sam plik `mrisoc_ender_bridge.py` (w katalogu docelowym może być wyłącznie jeden plik `.py`) do:

```bash
mkdir -p ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge
cp orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py \
   ~/Library/Application\ Support/OrcaSlicer/orca_plugins/mrisoc_ender_bridge/mrisoc_ender_bridge.py
```

Alternatywnie w oknie **Plugins** w OrcaSlicer kliknij **Install plugin** i wskaż plik `orca_plugin/mrisoc_ender_bridge/mrisoc_ender_bridge.py`.
Przy pierwszym załadowaniu OrcaSlicer wyświetli pojedynczy monit o uprawnienia sieciowe (`http://ender3v2.local`, `http://192.168.0.205`) i obsługę wątków (`threading=True`).
