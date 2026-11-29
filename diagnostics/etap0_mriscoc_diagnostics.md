# Etap 0: Raport Diagnostyczny MRiscoC (Ender 3 V2)

**Data testu:** 2026-11-29  
**Stanowisko:** ESP32-S3-N16R8 ↔ Creality Ender 3 V2 (24V PSU, izolacja VBUS, USB OTG @ `250000` baud)  
**Cel:** Weryfikacja wariantu kompilacji MRiscoC, flag `Cap:`, formatów wyjściowych `M503`/`M420 V`, zachowania `G28`/`C35`/`C108` oraz utworzenie kopii zapasowej EEPROM (`backup_eeprom_c10.gco`).

---

## 1. Podsumowanie wyników (Kryterium ukończenia Etapu 0 — SPEŁNIONE)

| Obszar | Zweryfikowany wynik z maszyny | Implikacja dla kolejnych etapów |
| :--- | :--- | :--- |
| **Firmware / Płyta** | `Marlin 2.1.4 MRiscoC Ender3V2-422-BLTUBL-MPC` (Jan 6 2026), płyta `4.2.2` | Kompletna identyfikacja wersji; odpowiedzi kończą się `ok P15 B15` (`ADVANCED_OK`). |
| **Poziomowanie** | **UBL** (`Unified Bed Leveling System v1.01`, `BLTUBL`, 7 slotów EEPROM, aktywny slot `0`, `M420 S0 Z10.00`, `C29 L26 R204 F26 B204 X5 Y5 T50 V1`, `M401 S1`) | Etap 4 i Etap 6 muszą wspierać komendy UBL (`G29 L0`, `G29 P1`, `M420 V` z tabelą `Bed Topography Report:` oraz nawiasami `[...]`). |
| **BLTouch / Sonda** | `AUTOLEVEL:1`, `Z_PROBE:1`, `M851 X-44.00 Y-6.00 Z-2.26`, `C851 F0.00000 S480 M0` | Parser `C851` w Etapie 4 musi uwzględniać również parametr `F` obok `S` i `M`. |
| **Sterowanie grzałką** | **MPC** dla hotendu (`M306 E0 P40.00 C13.27 R1.0633 A0.0918 F0.1008 H0.0056`), **PID** dla stołu (`M304 P105.60 I20.00 D371.70`) | W backlogu (po Etapie 5) ewentualny tuning hotendu przez `M306` (MPC), nie `M303` (PID). |
| **Limit temp. hotendu** | `C104 T275` | Softwarowy limit to `275°C` — w pluginie zachowujemy ostrzeżenie termiczne (`≤ 260°C` dla fabrycznego PTFE). |
| **Granice fizyczne** | `C100 X0 Y0`, `C101 X248 Y231 Z250`, `C102 X230 Y230`, `C125 X240 Y221 Z20`; `M115 area` potwierdza `full min(0,0,0) max(248,231,250)`, `work max(230,230,250)` | **Ważne dla parsera Etapu 4:** `M503` wypisuje `C100 X0 Y0` bez `Z` — parser musi traktować `Z` w `C100` jako opcjonalne. |
| **BFT (`M28 B1`)** | `Cap:BINARY_FILE_TRANSFER:1` | **TAK** — opcjonalny Etap 6 (miniatury JPEG na LCD przez `M28 B1` oraz `M20 F`) jest technicznie możliwy. |
| **AML 2.0** | `Cap:PROUI_AML:1` | **TAK** — Adaptive Mesh Leveling (`C29 A`) jest wspierane przez firmware. |
| **Karta SD i M20** | `SDCARD:1`, `SD_WRITE:1`, `LONG_FILENAME:1`, `LFN_WRITE:1`, `EXTENDED_M20:1` | Pełne wsparcie długich nazw i rozmiarów dla Etapu 5 (`M20 L`, `M23`/`M24`, `M30`, `M524`). |
| **Kontrola i prompt** | `HOST_ACTION_COMMANDS:1`, `PROMPT_SUPPORT:1`, `EMERGENCY_PARSER:1`, `MEATPACK:0`, `CONFIG_EXPORT:0` | Brak MeatPack; `CONFIG_EXPORT:0` potwierdza potrzebę eksportu `C10 ` w Etapie 4. |
| **Input Shaping / LA** | Brak `M593` oraz brak `M900` w zrzucie `M503` (jest Firmware Retract `M207`/`M208`) | Nie dodajemy kontrolek `M593`/`M900`; ewentualnie w przyszłości można rozważyć `M207`/`M208`. |
| **Zachowanie `G28` / `C35` / `C108`** | `G28` i `C35` wysyłają `echo:busy: processing` co ~2 s aż do `ok P15 B14`. **`C35` wyświetla odchyłki 4 narożników wyłącznie na ekranie LCD** (brak wartości w logu szeregowym). `C108` natychmiast potwierdza i zamyka ekran kalibracji do HOME (`ok P15 B15`). | Etap 2 **musi** resetować timeout przy `busy: processing`; Etap 4 przy `C35` musi kierować użytkownika na LCD i udostępnić przycisk `C108` (również w panelu WWW). |

---

## 2. Surowe logi z diagnostyki

### 2.1. `M115`

```text
[ESP -> ENDER] M115
[ENDER -> ESP] FIRMWARE_NAME:Marlin 2.1.4 MRiscoC Ender3V2-422-BLTUBL-MPC, based on bugfix-2.1.x (Jan  6 2026 01:58:55) SOURCE_CODE_URL:github.com/mriscoc/Ender3V2S1 PROTOCOL_VERSION:1.0 MACHINE_TYPE:Ender3V2-422-BLTUBL-MPC KINEMATICS:Cartesian EXTRUDER_COUNT:1 UUID:cede2a2f-41a2-4748-9b12-c55c62f367ff
[ENDER -> ESP] Cap:SERIAL_XON_XOFF:0
[ENDER -> ESP] Cap:BINARY_FILE_TRANSFER:1
[ENDER -> ESP] Cap:EEPROM:1
[ENDER -> ESP] Cap:VOLUMETRIC:1
[ENDER -> ESP] Cap:AUTOREPORT_POS:0
[ENDER -> ESP] Cap:AUTOREPORT_TEMP:1
[ENDER -> ESP] Cap:PROGRESS:0
[ENDER -> ESP] Cap:PRINT_JOB:1
[ENDER -> ESP] Cap:AUTOLEVEL:1
[ENDER -> ESP] Cap:RUNOUT:1
[ENDER -> ESP] Cap:Z_PROBE:1
[ENDER -> ESP] Cap:LEVELING_DATA:1
[ENDER -> ESP] Cap:BUILD_PERCENT:1
[ENDER -> ESP] Cap:SOFTWARE_POWER:0
[ENDER -> ESP] Cap:TOGGLE_LIGHTS:0
[ENDER -> ESP] Cap:CASE_LIGHT_BRIGHTNESS:0
[ENDER -> ESP] Cap:EMERGENCY_PARSER:1
[ENDER -> ESP] Cap:HOST_ACTION_COMMANDS:1
[ENDER -> ESP] Cap:PROMPT_SUPPORT:1
[ENDER -> ESP] Cap:SDCARD:1
[ENDER -> ESP] Cap:MULTI_VOLUME:0
[ENDER -> ESP] Cap:REPEAT:0
[ENDER -> ESP] Cap:SD_WRITE:1
[ENDER -> ESP] Cap:AUTOREPORT_SD_STATUS:0
[ENDER -> ESP] Cap:LONG_FILENAME:1
[ENDER -> ESP] Cap:LFN_WRITE:1
[ENDER -> ESP] Cap:CUSTOM_FIRMWARE_UPLOAD:1
[ENDER -> ESP] Cap:EXTENDED_M20:1
[ENDER -> ESP] Cap:THERMAL_PROTECTION:1
[ENDER -> ESP] Cap:MOTION_MODES:0
[ENDER -> ESP] Cap:ARCS:1
[ENDER -> ESP] Cap:BABYSTEPPING:1
[ENDER -> ESP] Cap:EP_BABYSTEP:0
[ENDER -> ESP] Cap:CHAMBER_TEMPERATURE:0
[ENDER -> ESP] Cap:COOLER_TEMPERATURE:0
[ENDER -> ESP] Cap:MEATPACK:0
[ENDER -> ESP] Cap:CONFIG_EXPORT:0
[ENDER -> ESP] Cap:PROUI_AML:1
[ENDER -> ESP] area:{full:{min:{x:0.00,y:0.00,z:0.00},max:{x:248.00,y:231.00,z:250.00}},work:{min:{x:0.00,y:0.00,z:0.00},max:{x:230.00,y:230.00,z:250.00}}}
[ENDER -> ESP] ok P15 B15
```

### 2.2. `M503`

```text
[ESP -> ENDER] M503
[ENDER -> ESP] echo:; Linear Units:
[ENDER -> ESP] echo:  G21 ; (mm)
[ENDER -> ESP] echo:; Auto Temp Control:
[ENDER -> ESP] echo:  M104 S210 B250 F0.00
[ENDER -> ESP] echo:; Temperature Units:
[ENDER -> ESP] echo:  M149 C ; Units in Celsius
[ENDER -> ESP] echo:; Filament settings (Disabled):
[ENDER -> ESP] echo:  M200 S0 D1.75
[ENDER -> ESP] echo:; Steps per unit:
[ENDER -> ESP] echo:  M92 X80.00 Y80.00 Z400.00 E140.00
[ENDER -> ESP] echo:; Max feedrates (units/s):
[ENDER -> ESP] echo:  M203 X500.00 Y500.00 Z10.00 E60.00
[ENDER -> ESP] echo:; Max Acceleration (units/s2):
[ENDER -> ESP] echo:  M201 X500.00 Y500.00 Z500.00 E5000.00
[ENDER -> ESP] echo:; Acceleration (units/s2) (P<print-accel> R<retract-accel> T<travel-accel>):
[ENDER -> ESP] echo:  M204 P1000.00 R1000.00 T1000.00
[ENDER -> ESP] echo:; Advanced (B<min_segment_time_us> S<min_feedrate> T<min_travel_feedrate> J<junc_dev>):
[ENDER -> ESP] echo:  M205 B20000.00 S0.00 T0.00 J0.10
[ENDER -> ESP] echo:; Unified Bed Leveling:
[ENDER -> ESP] echo:  M420 S0 Z10.00 ; Leveling OFF
[ENDER -> ESP] Unified Bed Leveling System v1.01 inactive
[ENDER -> ESP] echo:Active Mesh Slot 0
[ENDER -> ESP] echo:EEPROM can hold 7 meshes.
[ENDER -> ESP] echo:; BLTouch HS mode:
[ENDER -> ESP] echo:  M401 S1 ; ON
[ENDER -> ESP] echo:; Material heatup parameters:
[ENDER -> ESP] echo:  M145 S0 H195.00 B60.00 F0
[ENDER -> ESP] echo:  M145 S1 H240.00 B90.00 F0
[ENDER -> ESP] echo:  M145 S2 H230.00 B80.00 F40
[ENDER -> ESP] echo:  M145 S3 H210.00 B50.00 F10
[ENDER -> ESP] echo:; Bed PID:
[ENDER -> ESP] echo:  M304 P105.60 I20.00 D371.70
[ENDER -> ESP] echo:; Display Sleep:
[ENDER -> ESP] echo:  M255 S5 ; (minutes)
[ENDER -> ESP] echo:; LCD Brightness:
[ENDER -> ESP] echo:  M256 B127
[ENDER -> ESP] echo:; Power-loss recovery:
[ENDER -> ESP] echo:  M413 S0 ; OFF
[ENDER -> ESP] echo:; Retract (S<length> F<feedrate> Z<lift>):
[ENDER -> ESP] echo:  M207 S5.00 W13.00 F2400.00 Z0.20
[ENDER -> ESP] echo:; Recover (S<length> F<feedrate>):
[ENDER -> ESP] echo:  M208 S0.00 W0.00 F2400.00 R480.00
[ENDER -> ESP] echo:; Homing Feedrate:
[ENDER -> ESP] echo:  M210 X3000.00 Y3000.00 Z300.00
[ENDER -> ESP] echo:; Z-Probe Offset:
[ENDER -> ESP] echo:  M851 X-44.00 Y-6.00 Z-2.26 ; (mm)
[ENDER -> ESP] echo:; Hotend Idle Timeout:
[ENDER -> ESP] echo:  M86 B0 E0 S600 T170
[ENDER -> ESP] echo:; Filament load/unload:
[ENDER -> ESP] echo:  M603 L0.00 U100.00 ; (mm)
[ENDER -> ESP] echo:; Filament runout sensor:
[ENDER -> ESP] echo:  M412 S0 D25.00 ; Sensor OFF
[ENDER -> ESP] echo:; Model predictive control:
[ENDER -> ESP] echo:  M306 E0 P40.00 C13.27 R1.0633 A0.0918 F0.1008 H0.0056
[ENDER -> ESP] echo:; Physical minimums:
[ENDER -> ESP] echo:  C100 X0 Y0
[ENDER -> ESP] echo:; Physical maximums:
[ENDER -> ESP] echo:  C101 X248 Y231 Z250
[ENDER -> ESP] echo:; Bed size:
[ENDER -> ESP] echo:  C102 X230 Y230
[ENDER -> ESP] echo:; Mesh inset and leveling settings:
[ENDER -> ESP] echo:  C29 L26 R204 F26 B204 X5 Y5 T50 V1 ; 5x5 T=50 C
[ENDER -> ESP] echo:; Max Extruder temperature:
[ENDER -> ESP] echo:  C104 T275
[ENDER -> ESP] echo:; Park Head:
[ENDER -> ESP] echo:  C125 X240 Y221 Z20
[ENDER -> ESP] echo:; Filament runout sensor:
[ENDER -> ESP] echo:  C412 M0 ; Active mode: LOW
[ENDER -> ESP] echo:; Invert Extruder:
[ENDER -> ESP] echo:  C562 E0 ; No inverted
[ENDER -> ESP] echo:; Probe Z Fix, Speed and Multiple Probing:
[ENDER -> ESP] echo:  C851 F0.00000 S480 M0
[ENDER -> ESP] ok P15 B15
```

### 2.3. `M420 V`

```text
[ESP -> ENDER] M420 V
[ENDER -> ESP] Bed Topography Report:
[ENDER -> ESP]     ( 26,204)                      (204,204)
[ENDER -> ESP]         0       1       2       3       4      
[ENDER -> ESP]  4 |[+0.050] +0.003  -0.010  -0.003  +0.037 
[ENDER -> ESP]    |
[ENDER -> ESP]  3 | +0.087  +0.027  +0.013  +0.023  +0.067 
[ENDER -> ESP]    |
[ENDER -> ESP]  2 | +0.095  +0.033  +0.005  +0.005  +0.053 
[ENDER -> ESP]    |
[ENDER -> ESP]  1 | +0.077  +0.013   0.000  +0.020  +0.065 
[ENDER -> ESP]    |
[ENDER -> ESP]  0 | +0.050  -0.003  -0.017  -0.003  +0.035 
[ENDER -> ESP]         0       1       2       3       4      
[ENDER -> ESP]     ( 26, 26)                      (204, 26)
[ENDER -> ESP] Mesh is valid
[ENDER -> ESP] Storage slot: 0
[ENDER -> ESP] echo:Bed Leveling OFF
[ENDER -> ESP] echo:Fade Height 10.00
[ENDER -> ESP] ok P15 B15
```

### 2.4. `G28`, `C35` i `C108`

```text
[ESP -> ENDER] G28
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] X:159.00 Y:121.00 Z:5.00 E:0.00 Count X:12720 Y:9680 Z:2000
[ENDER -> ESP] ok P15 B14

[ESP -> ENDER] C35
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] echo:busy: processing
[ENDER -> ESP] ok P15 B14

[ESP -> ENDER] C108
[ENDER -> ESP] ok P15 B15
```

**Obserwacja z LCD:** Po `C35` pojawił się ekran kalibracyjny z wartościami narożników na LCD; `C108` potwierdziło i wróciło do ekranu HOME.
