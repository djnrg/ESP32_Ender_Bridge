# Protokół BFT (`M28 B1`), USB Host i hybrydowe buforowanie

**Język:** **Polski** • [English](BFT-Protocol-and-Spooling)

← [Firmware, partycje i OTA](Firmware-Partycje-i-OTA) • [HTTP REST API](HTTP-REST-API) →

---

## 1. Warstwa USB OTG Host na Core 0 (`src/usb_printer_host.cpp`)

Konwerter `CH340G` na płycie Creality `4.2.2` posiada niewielki bufor FIFO i pracuje z prędkością `250000` baud. Aby wyeliminować gubienie znaków podczas intensywnych zrzutów wieloliniowych (`M503`, `M420 V`, `M20 L`) przy jednoczesnym ruchu Wi-Fi:

- Zadania `usbDaemonTask` (`prio=20`) i `usbClientTask` (`prio=19`, `stack=6144`) są przypięte do **rdzenia Core 0** z priorytetem wyższym niż stos LwIP.
- Aktywnych jest równolegle **`16×` transferów `Bulk IN URB`**, przekazujących dane do bezblokadowego bufora kołowego SPSC **`16384 B`**.
- Rejestry `USB_WRAP.otg_conf` wymuszają stabilne taktowanie kontrolera USB OTG.
- Logowanie debugowe `[ENDER -> ESP]` na porcie UART (`115200` baud) sprawdza `Serial.availableForWrite() > 80`, dzięki czemu wolniejszy UART debugowy nigdy nie dławi rdzenia Core 1 podczas zrzutów `250000` baud.
- Liczniki diagnostyczne `usbRxDrop` i `usbRxErr` są dostępne w czasie rzeczywistym pod `/api/bridge/status` (w normalnej pracy wynoszą `0`).

---

## 2. Hybrydowy spooler G-code (`GcodeSource`: PSRAM + LittleFS)

```mermaid
flowchart TD
    UP["POST /api/files/local\n(OrcaSlicer / Plugin)"] --> SIZE{"Rozmiar pliku\n≤ 6 MB?"}
    SIZE -->|"TAK (≤ 6 MB)"| PSRAM["8 MB OPI PSRAM\n(zero zapisu na Flash)"]
    SIZE -->|"NIE (> 6 MB)"| FREE{"Wolne miejsce LittleFS\n- 64 KB marginesu?"}
    FREE -->|"NIE"| ERR["HTTP 413\nPayload Too Large"]
    FREE -->|"TAK"| LFS["LittleFS /spool.gcode\n(bufor 1 MB w PSRAM podczas\nkomendy USB, read-ahead 4 KB)"]
    PSRAM --> MODE{"BFT aktywne?\n(Cap:BINARY_FILE_TRANSFER:1)"}
    LFS --> MODE
    MODE -->|"TAK"| BFT["Marlin BFT (M28 B1)\n96 B + Fletcher-16\n~12.1–12.6 KB/s, 1:1 bajty"]
    MODE -->|"NIE / fallback"| ASCII["ASCII M28\nokno 120 B / 4 linie\nodzyskiwanie Resend:"]
    BFT --> END["CONTROL::CLOSE / M29\n+ usunięcie /spool.gcode"]
    ASCII --> END
    END --> PRINT{"print=true?"}
    PRINT -->|"TAK"| RUN["M23 + M24\nAutonomiczny druk z SD"]
    PRINT -->|"NIE"| REF["SD_REFRESHING: M21\nOdświeżenie menu LCD + M20 L"]
```

### Najważniejsze mechanizmy ochronne

1. **Ochrona pamięci Flash przed zużyciem:** Pliki `≤ 6 MB` (`PSRAM_STREAM_BUFFER_BYTES = 6 * 1024 * 1024`) pozostają wyłącznie w pamięci PSRAM — zero zapisów na Flash.
2. **Opóźnione otwarcie LittleFS (*quiet window*):** Podczas `RECEIVING_HTTP` wstrzymywane są cykliczne `M105` i nowe komendy, a zapis do `/spool.gcode` buforuje do `1 MB` w PSRAM do czasu zakończenia ewentualnej komendy USB — zapobiega to zacięciom SPI Flash blokującym FIFO `CH340G`.
3. **Automatyczne sprzątanie:** Po zakończeniu transmisji (lub w razie przerwania połączenia HTTP — z logowaniem `Przerwano upload HTTP po rozlaczeniu klienta` i `rxTimeout = 60 s`) plik `/spool.gcode` jest natychmiast usuwany.
4. **Sanityzacja nazw plików (`sanitizeSdFilename`):** Tworzy bezpieczne nazwy ASCII LFN `.gcode` (maks. 36 znaków bazowych, z zachowaniem rozszerzenia `.gco` dla skryptów konfiguracyjnych `C10 `).

---

## 3. Marlin Binary File Transfer (`M28 B1`) vs tryb ASCII (`M28`)

Po podłączeniu drukarki mostek wysyła `M115` i wykrywa flagi `Cap:BINARY_FILE_TRANSFER:1` oraz `Cap:PROUI_AML:1`.

| Parametr | BFT (`M28 B1`) — domyślny | ASCII (`M28`) — automatyczny fallback |
| :--- | :--- | :--- |
| **Przepustowość (zweryfikowana)** | **`12.11 – 12.61 KB/s`** | `~6–8 KB/s` |
| **Integralność bajtów** | **1:1 (surowe bajty)** — zachowuje komentarze i **miniatury JPEG** | Stripping komentarzy — **brak miniatur LCD** |
| **Ramkowanie / Okno** | `96 B` payload + `10 B` nagłówka (`0xB5AD`, Fletcher-16, `ss0,96,1`) | `SD_MAX_IN_FLIGHT_BYTES = 120`, `SD_MAX_IN_FLIGHT_LINES = 4` |
| **Odzyskiwanie błędów** | `rs<N>` z 16-slotowej historii pakietów (`0` resendów w testach) | `Resend:` z 32-slotowej historii linii + `20 ms` drain |
| **Zamknięcie transferu** | `CONTROL::CLOSE` → `Done saving file.` | `M29` → `Done saving file.` |
| **Sterowanie przez API** | `POST /api/bridge/bft` (`{"enabled": true/false}`) | Automatyczny powrót, jeśli drukarka odrzuci `M28 B1` |

> **Ważne:** Limity `BFT_CHUNK_MAX_BYTES = 96` (`106 B < 128 B` bufora RX STM32) oraz okna ASCII są zweryfikowane sprzętowo — nie zwiększaj ich bez ponownych testów na drukarce.

---

## 4. Miniatury JPEG `230×180` na ekranie ProUI LCD

Firmware **MRiscoC** (`hasPreview()`) akceptuje na ekranie LCD **wyłącznie miniatury JPEG** spełniające ściśle poniższe wymagania:

- **Format:** `JPG` (nigdy `PNG` ani `QOI`).
- **Wymiary:** szerokość `100..230 px`, wysokość `≤ 200 px` — zalecany rozmiar **`230x180`**.
- **Limit rozmiaru:** strumień Base64 **`≤ 25000` znaków** (`0x61a8`, czyli ok. **`≤ 18750 B`** surowego pliku JPEG).
- **Nagłówek G-code:** `; thumbnail begin 230x180 <długość_Base64>` (OrcaSlicer domyślnie używa `; thumbnail_JPG begin` oraz rozmiaru binarnego — plugin `MRiscoC Panel` automatycznie konwertuje nagłówek i przelicza długość Base64 w `MRiscoCSlicingPipelineCapability` oraz trybie CLI `--postprocess`).
- **Metadane ProUI:** post-processor uzupełnia również `;FLAVOR:Marlin`, `;TIME`, `;Filament used`, `;Layer height`, `;MINX..MAXZ` oraz `;POSTPROCESSED`.
