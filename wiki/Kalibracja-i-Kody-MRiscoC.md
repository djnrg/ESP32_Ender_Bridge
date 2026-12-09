# Kalibracja i Referencja Kodów MRiscoC (Ender 3 V2)

**Język:** **Polski** • [English](MRiscoC-Calibration-and-Codes)

← [Plugin OrcaSlicer (`MRiscoC Panel`)](Plugin-OrcaSlicer) • [Diagnostyka i bezpieczeństwo](Diagnostyka-i-Bezpieczenstwo) →

Wszystkie komendy i formaty odpowiedzi na tej stronie zostały **zweryfikowane sprzętowo** na drukarce **Creality Ender 3 V2** z płytą `4.2.2`, BLTouch, Dual-Z i firmware **`Marlin 2.1.4 MRiscoC Ender3V2-422-BLTUBL-MPC`** (szczegóły surowych logów w [`diagnostics/etap0_mriscoc_diagnostics.md`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/etap0_mriscoc_diagnostics.md)).

---

## 1. Zweryfikowany profil sprzętowy (`M115` / `M503`)

| Parametr | Zweryfikowana wartość | Uwagi implementacyjne |
| :--- | :--- | :--- |
| **Firmware** | `Marlin 2.1.4 MRiscoC Ender3V2-422-BLTUBL-MPC` | `ADVANCED_OK` aktywne — komendy kończą się `ok P15 B15`. |
| **Poziomowanie** | **UBL** (`v1.01`, `7` slotów EEPROM, aktywny slot `0`) | `M420 V` zwraca `Bed Topography Report:` z wierszami `4..0` i nawiasami `[...]`. |
| **Sonda BLTouch** | `M851 X-44.00 Y-6.00 Z-2.26`, `C851 F0.00000 S480 M0`, `M401 S1` | HS Mode (`M401 S1`) wymaga tymczasowego `M401 S0` podczas `M48 E`. |
| **Termika** | Hotend: **MPC** (`M306`), Stół: **PID** (`M304`) | Hotend kalibrujemy przez `M306 T`, a nie `M303`. |
| **Granice fizyczne** | `C100 X0 Y0`, `C101 X248 Y231 Z250`, `C102 X230 Y230`, `C125 X240 Y221 Z20` | `M503` wypisuje `C100` bez `Z` (parametr `Z` opcjonalny). |
| **Kluczowe `Cap:`** | `BINARY_FILE_TRANSFER:1`, `PROUI_AML:1`, `EXTENDED_M20:1`, `LONG_FILENAME:1`, `LFN_WRITE:1`, `HOST_ACTION_COMMANDS:1`, `PROMPT_SUPPORT:1`, `EMERGENCY_PARSER:1` | `MEATPACK:0`, `CONFIG_EXPORT:0`. |

---

## 2. Referencja kodów `C` oraz kluczowych kodów `G`/`M` w MRiscoC

| Komenda | Składnia i zastosowanie | Zasady i pułapki |
| :--- | :--- | :--- |
| **`C10 `** | Nagłówek pliku konfiguracyjnego `.gco` (np. `C10 ; Backup`) | **Obowiązkowa spacja po `C10`!** Bez spacji ProUI nie rozpozna pliku jako skryptu konfiguracyjnego. Gotowy wzór: [`diagnostics/backup_eeprom_c10.gco`](https://github.com/djnrg/ESP32_Ender_Bridge/blob/main/diagnostics/backup_eeprom_c10.gco). |
| **`C11`** | `C11 En Rn Gn Bn` (`E2..E19`, `R:0..31`, `G:0..63`, `B:0..31`) + `C11 E0` | Zmienia kolory interfejsu ProUI LCD w locie (`C11 E0` odświeża podgląd; `M500` zapisuje trwale). |
| **`C29`** | `C29 L_ R_ F_ B_ T_ N_ X_ Y_` lub **`C29 A`** (AML 2.0) | Konfiguruje marginesy, gęstość i temperaturę siatki UBL; `C29 A` uruchamia Adaptive Mesh Leveling 2.0. |
| **`C35`** | Kreator poziomowania 4 narożników na LCD | Wymaga wcześniejszego `G28`. **Zwraca wartości wyłącznie na ekranie LCD** (nie po USB). Zamknij ekran przez **`C108`**. Do odczytu liczbowego w pluginie użyj `4× G30`. |
| **`C100` / `C101`** | `C100 X_ Y_ [Z_]` (min), `C101 X_ Y_ Z_` (max) | Fizyczne limity osi drukarki. |
| **`C102`** | `C102 X_ Y_` | Wymiary pola roboczego stołu — musi spełniać warunek **`C100 < C102 ≤ C101`**. |
| **`C104`** | `C104 U1 T_` | Odblokowuje maksymalną temperaturę hotendu. **Uwaga PTFE:** na fabrycznym łączniku nie przekraczaj **`260°C`** (PCTG drukuje się przy `255/85°C`). |
| **`C108`** | `C108` | Zdalne potwierdzenie / zamknięcie aktywnego monitu na ekranie LCD (np. Mesh Viewer po `G29` lub wynik `C35`). |
| **`C125` + `G27 P2`** | `C125 X_ Y_ Z_` (pozycja parkowania) + `G27 P2` (test) | Przed `G27 P2` wykonaj **`G28`**, inaczej Marlin zwróci `Head cannot be parked`. |
| **`C851`** | `C851 [F_] S_ M_` | Parametry sondowania BLTouch (prędkość, wielokrotność próbkowania). |
| **`M48` + `M401`** | `M48 [P_ V_ E L_]` | Test powtarzalności sondy. Opcja `E` koliduje z HS Mode (`M401 S1`) — plugin automatycznie przełącza `M401 S0` na czas testu i wraca do `M401 S1`. |
| **`M306`** | `M306 T` (autotune) / `M306 E0 P_ C_ R_ A_ F_ H_` | Model Predictive Control (MPC) dla hotendu. |
| **`M303` / `M304`** | `M303 E-1 S60 C8` / `M304 P_ I_ D_` | Autotune i parametry PID dla stołu grzewczego. |
| **`M524`** | `M524` | Preferowane, czyste anulowanie aktywnego wydruku z karty SD w MRiscoC (zamiast samego `M25`). |
| **`M500`** | `M500` | Trwały zapis bieżących ustawień RAM do EEPROM. **Nigdy nie jest wywoływane automatycznie** przez mostek ani plugin. |

---

## 3. Zalecana kolejność kalibracji nowej lub zmodyfikowanej maszyny

1. **Kopia zapasowa EEPROM:** W zakładce **Konsola i Backup C10** wygeneruj i zapisz plik `C10 .gco` z `M503`.
2. **Kinematyka i parkowanie (`C100–C125`):** Sprawdź granice osi (szczególnie po montażu Dual-Z) i przetestuj `G28` → `G27 P2`.
3. **Termika (`M306 T` + `M303 E-1`):** Wykonaj autokalibrację MPC hotendu i PID stołu, zweryfikuj tabelę *Przed vs Po* i zapisz `M500`.
4. **Bed Tramming (`4× G30` lub `C35`):** Wyrównaj 4 narożniki pokrętłami M4 do odchyłki `≤ 0.05 mm`.
5. **Test powtarzalności sondy (`M48`) i offset Z (`M851`):** Zweryfikuj stabilność BLTouch (`σ < 0.01 mm`) i wysokość pierwszej warstwy.
6. **Siatka UBL (`C29` + `G29 P1` + `G29 P3` + `G29 S0` + `M500`):** Zbuduj bazową siatkę w slocie `0` i skonfiguruj tryb startowy (`ubl_load`, `aml_c29a` lub `adaptive_c29`) w zakładce **Slicing i Miniatury**.
