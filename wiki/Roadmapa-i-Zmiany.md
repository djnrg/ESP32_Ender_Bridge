# Roadmapa Wdrożenia, Weryfikacja i Historia Zmian

**Język:** **Polski** • [English](Roadmap-and-Changelog)

← [Diagnostyka i bezpieczeństwo](Diagnostyka-i-Bezpieczenstwo) • [Strona główna](Home) →

---

## 1. Zrealizowane etapy (0–6) — zweryfikowane na sprzęcie

| Etap | Status | Zakres i kluczowe rezultaty |
| :--- | :---: | :--- |
| **Etap 0** | ✅ Ukończony | Diagnostyka sprzętowa MRiscoC (`Ender3V2-422-BLTUBL-MPC`), potwierdzenie flag `Cap:`, formatów `M115`/`M503`/`M420 V`/`G28`/`C35`/`C108` oraz zapis [`backup_eeprom_c10.gco`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/backup_eeprom_c10.gco). |
| **Etap 1** | ✅ Ukończony | Tablica partycji 16 MB (`2× 2 MB` OTA + `~11.875 MB` LittleFS), `ArduinoOTA` + `scripts/ota_auth.py`, `POST /api/bridge/ota`, formularz OTA w `DASHBOARD_HTML`, `M21` LCD refresh po zapisie `print=0`. |
| **Etap 2** | ✅ Ukończony | Silnik komend wieloliniowych (`10 × 64 KB` PSRAM `/api/bridge/exec`), odświeżanie timeoutu przy `busy: processing` (do `1200 s`), 128-slotowa konsola w PSRAM, utwardzenie USB RX na Core 0 (`16× URB`, `16 KB SPSC`, `10/10` bezstratnych `M503`). |
| **Etap 3** | ✅ Ukończony | Plugin `MRiscoC Panel` dla OrcaSlicer 2.5.2 (wyłącznie `stdlib`, szybkie `.local` IPv4, opcje `Fallback HTTP`, wykres `<canvas>`, edytowalne presety filamentów, konsola `G/M/T/C`, akcja `C108 & Ping`). |
| **Etap 4** | ✅ Ukończony | Narzędzia kalibracyjne MRiscoC: UBL/Bilinear Mesh heatmapa + sloty `0..6`, Bed Tramming `4× G30` + M4 + `C35`/`C108`, Tilt Mesh, Probe Test `M48` (`M401 S0/S1`), Hotend MPC `M306 T`, Bed PID `M303 E-1`, Kinematyka `C100–C125`/`G27 P2`, Motywy LCD `C11` (6 palet + podgląd `<canvas>`), generator kopii `C10 .gco`. |
| **Etap 5** | ✅ Ukończony | Zarządzanie kartą SD (`M20 L`, `M23+M24`, `M30`, `M524`), 7. zakładka **Karta SD**, hybrydowy spooler PSRAM (`≤ 6 MB`) + LittleFS (`> 6 MB`, `/spool.gcode`), testy na sprzęcie (`2.13 MB` PSRAM, `7.27 MB` LittleFS, `413` guard, `usbRxDrop=0`). |
| **Etap 6** | ✅ Ukończony | **Marlin Binary File Transfer (`M28 B1`)** (`96 B`, Fletcher-16, **`12.11–12.61 KB/s`**, `0` resendów, 1:1 bajty), `SlicingPipeline` + CLI `--postprocess`, konwersja miniatur **JPEG `230×180`** (potwierdzone na ekranie ProUI LCD!), automatyzacja `ubl_load`/`aml_c29a`/`adaptive_c29`, inspektor `.gcode` w 8. zakładce. |

---

## 2. Najnowsze wydania i poprawki

### `v1.4.1` (`1.4.1-etap6`) & Plugin `v1.5.0` (dwujęzyczny PL / EN)
- **Firmware `1.4.1-etap6`:**
  - Podniesienie timeoutu bezczynności RX dla długich uploadów HTTP (`/api/files/local`, `/api/bridge/ota`) do **`60 s`** (`HTTP_UPLOAD_RX_TIMEOUT_S = 60`).
  - Logowanie przyczyny przerwania uploadu HTTP do konsoli i `lastError` (`Przerwano upload HTTP po rozlaczeniu klienta`).
  - Rozszerzenie `/api/bridge/status` o pola `sdListSeq`, `sdRefreshing` i `sdMediaPresent` dla niezawodnej synchronizacji tabeli SD.
- **Plugin `MRiscoC Panel` `v1.5.0`:**
  - Pełna dwujęzyczność (**PL / EN**) przełączana w nagłówku (wszystkie 8 zakładek, wykresy, podpowiedzi i komunikaty backendu Python z zapisem w konfiguracji).
  - Poprawki synchronizacji tabeli karty SD (`sdListSeq`) i timeoutu uploadu dużych plików.
- **Testy automatyczne:** `python3 test/test_plugin_stage6.py` — **`14/14` testów jednostkowych PASS** (w tym `TestI18nAndVersion150`, `TestStage6ThumbnailsAndBbox`, `TestStage6MeshAutomationAndPipeline`, `TestStage6HttpClient`).

---

## 3. Backlog (planowane opcjonalne rozszerzenia)

- Cykliczne odpytywanie **`M27`** dla rzeczywistego paska postępu druku z SD w `GET /api/job`, obsługa pauzy/wznowienia (**`M25`/`M24`**) oraz komend ekranu druku hosta (**`M75`/`M73`/`M77`**).
- Panel strojenia **Firmware Retraction (`M207`/`M208`)** w pluginie OrcaSlicer.
- Opcjonalna walidacja nagłówka **`X-Api-Key`** względem `OCTOPRINT_API_KEY`.
- Opcjonalny strumień **`/ws` (WebSocket)** dla konsoli w czasie rzeczywistym.

> Pełny oryginalny dokument projektowy znajduje się w [`Plan_Wdrozenia_ESP32_S3_Ender3.md`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/Plan_Wdrozenia_ESP32_S3_Ender3.md).
