# **Plan Wdrożenia: Mostek ESP32-S3 ↔ Ender 3 V2 (MRiscoC) i Plugin OrcaSlicer 2.5.2**

**Status:** Wersja 1.1 — zweryfikowana z repozytorium mriscoc/Ender3V2S1  •  **Data:** 2026-11-28  •  **Baza repozytorium:** `ESP32_Ender_Bridge @ 4323d0b`

**Źródła odniesienia:** [Podsumowanie V2](https://docs.google.com/document/d/1e1JQ9CVhD4cEIEvsNIiTyYMymqjnL3F_ocxofw7wEfc/edit)  \|  [mriscoc/Ender3V2S1 Wiki](https://github.com/mriscoc/Ender3V2S1/wiki) ([Custom C-gcodes](https://github.com/mriscoc/Ender3V2S1/wiki/Custom-C-gcodes), [OctoPrint](https://github.com/mriscoc/Ender3V2S1/wiki/Octoprint), [G-code Preview](https://github.com/mriscoc/Ender3V2S1/wiki/How-to-generate-a-gcode-preview)*)  •  Mac mini x86\_64, OrcaSlicer 2.5.2, ESP32-S3-N16R8, Ender 3 V2 (BLTouch \+ Dual-Z \+ MRiscoC @ 250000 bps)*

## **1\. Cel Projektu i Docelowy Podział Odpowiedzialności**

Niniejszy dokument przekłada koncepcje zebrane w notatce wejściowej V2 — po pełnej weryfikacji z oficjalną dokumentacją i kodem projektu mriscoc/Ender3V2S1 oraz aktualnym stanem ESP32\_Ender\_Bridge — na realistyczny, bezpieczny sprzętowo i podzielony na niezależne etapy plan rozwoju. Punktem wyjścia jest działający, zweryfikowany E2E mostek Wi-Fi ↔ USB OTG Host (commit 4323d0b: komunikacja CH340G @ 250000 baud, pipelining zapisu SD M28/M29 z odzyskiwaniem po Resend: oraz emulacja OctoPrint REST API na porcie 80).

Kluczową decyzją architektoniczną jest rygorystyczne rozdzielenie ról pomiędzy mikrokontrolerem a komputerem stacjonarnym z OrcaSlicer 2.5.2. Ponieważ OrcaSlicer 2.5.2 udostępnia natywny silnik pluginów Pythona (PagesPluginCapabilityBase, ScriptPluginCapabilityBase, SlicingPipelineCapabilityBase), cała ciężka warstwa wizualizacji, parsowania raportów MRiscoC i konfiguracji zostaje przeniesiona do aplikacji na macOS. Dzięki temu ESP32-S3-N16R8 pozostaje lekkim, deterministycznym mostkiem komunikacyjnym, a niemal cała jego 16 MB pamięć Flash służy jako rezerwowy bufor LittleFS dla bardzo dużych plików G-code (\> 6 MB) oraz dual-slot OTA.

* **Cel główny (ESP32-S3):** Stabilny USB Host @ 250000 baud (zgodny z zaleceniami MRiscoC), rozszerzone asynchroniczne HTTP REST API (:80), aktualizacja Wi-Fi OTA, zarządzanie SD drukarki (M20/M23/M24/M30/M524) oraz hybrydowe buforowanie PSRAM (≤ 6 MB) \+ LittleFS (\> 6 MB) z autonomicznym drukiem z karty SD drukarki.  
* **Cel główny (OrcaSlicer 2.5.2):** Dedykowana zakładka MRiscoC Panel w Pythonie (bez zewnętrznych zależności) realizująca konsolę szeregową (z pełną obsługą niestandardowych kodów C), mapę ciepła siatki M420 V \+ konfigurację C29, diagnostykę BLTouch (M48, M851/C851), kreator poziomowania C35, bezpieczny konfigurator limitów C100–C102 i parkowania C125/G27 (z odczytem M503 i eksportem backupu C10), przeglądarkę plików SD oraz presety filamentów (PLA, PETG, PCTG, TPU-87A).  
* **Cel pomocniczy (Panel WWW awaryjny):** Utrzymanie ultralekkiego panelu GET / (\~4–5 KB w PROGMEM) na ESP32-S3 jako podglądu statusu/temperatur, szybkich przycisków C35/C108 z telefonu bezpośrednio przy drukarce oraz formularza awaryjnej aktualizacji OTA.  
* **Poza zakresem (Non-Goal):** Rezygnacja z osobnego blokującego serwera TCP :8899, rezygnacja ze sterowania po GPIO UART (Serial1), rezygnacja z przestarzałego SPIFFS, ze strumieniowania druku na żywo z ESP32 bez karty SD drukarki oraz z niekompatybilnego z MRiscoC protokołu MeatPack.

## **2\. Audyt Techniczny: Dokument V2 vs. Repozytorium i Wiki mriscoc/Ender3V2S1**

Konfrontacja dokumentu V2 z kodem repozytorium ESP32\_Ender\_Bridge, dokumentacją OrcaSlicer 2.5.x oraz oficjalnymi stronami projektu mriscoc/Ender3V2S1 wykazała kilka istotnych rozbieżności w sprzęcie, protokole i składni. Kod źródłowy z sekcji 6 dokumentu V2 nie może zostać skopiowany bezpośrednio — poniższa tabela podsumowuje wszystkie korekty oraz potwierdzenia z oficjalnego repozytorium MRiscoC.

| Obszar systemu | Założenie w dokumencie V2 | Weryfikacja (ESP32\_Ender\_Bridge \+ mriscoc/Ender3V2S1) | Werdykt |
| :---- | :---- | :---- | :---- |
| **Łącze z drukarką i platformio.ini** | HardwareSerial Serial1 na GPIO17/18 @ 115200 baud, board esp32-s3-devkitc-1, \-DARDUINO\_USB\_CDC\_ON\_BOOT=1 | Natywny USB OTG Host (GPIO19/20, CH340G @ 250000 bps — zalecane w MRiscoC OctoPrint Wiki; izolacja VBUS), custom board esp32s3\_n16r8, pioarduino 53.03.11, obowiązkowe \-DARDUINO\_USB\_CDC\_ON\_BOOT=0 | **Odrzucić kod V2 (krytyczny błąd)** |
| **Protokół sieciowy ESP32 ↔ Mac** | Blokujący WiFiServer TCP na porcie 8899 (1 klient naraz, utrata OctoPrint API) | Jeden asynchroniczny ESPAsyncWebServer (:80): zachowane OctoPrint API \+ nowe endpointy JSON /api/bridge/\* (konsola, transakcje komend, SD, OTA). Brak MeatPack (oficjalnie niekompatybilny z MRiscoC). | **Zastąpić HTTP REST :80** |
| **Buforowanie i sposób drukowania** | Partycja SPIFFS (\~11.8 MB) \+ queueSenderTask strumieniujące bez checksum i bez Resend: | Hybrydowo: ≤ 6 MB w PSRAM (zero zużycia Flasha), \> 6 MB w LittleFS (\~11.875 MB); zapis na SD drukarki istniejącym pipeliningiem M28/M29 z Resend: i druk autonomiczny M23/M24 (anulowanie: M524 wg MRiscoC Wiki). | **Przebudować (LittleFS \+ SD)** |
| **Plugin OrcaSlicer 2.5.2 (API)** | Wywołania self.post(), window.addEventListener('message'), uprawnienia network\_socket / filesystem | Poprawne API OrcaSlicer 2.5.2: self.post\_message(), orca.onMessage() / orca.postMessage(), orca.request\_permissions(network=\[...\], threading=True), komunikacja przez urllib.request \+ jawna akceptacja kodów C. | **Przejąć kierunek \+ poprawić API** |
| **Komendy MRiscoC (C35, C100–C125, M503)** | C100 tylko X/Y (pominięto Z), brak parsowania M503, założenie zawsze tekstowego raportu C35 po serialu, brak C29/M48/M851 | Potwierdzone na Wiki Custom-C-gcodes: C100 X\_ Y\_ Z\_ (z Z\!), C101 X\_ Y\_ Z\_, C102 X\_ Y\_, C125 X\_ Y\_ Z\_, C108, C35 (ProUI wizard — LCD status bar, serial do testu w E0; uwaga na bug granic po AML), M503 wypisuje C-kody. Dodajemy C29, M48, M851/C851 i backup C10. | **Wdrożyć ze skorygowaną składnią** |
| **Miniatury LCD (Ender 3 V2)** | Skrypt Pythona generujący sztuczny gradient z paskiem warstw w formacie PNG (300x300, 96x96) | Wiki MRiscoC (How-to-generate-a-gcode-preview) wprost potwierdza: wymagany JPEG (base64, maks. 20 KB, 230×180 px; zależne od DWIN/DACAI/TJC), a zwykły M28 przez OctoPrint usuwa miniatury — potrzebny Marlin BFT (M28 B1), często wyłączony w buildach UBL na STM32F401RCT6. | **Odrzucić PNG; etap opcjonalny** |

Poniższe zestawienie porządkuje zweryfikowane komendy niestandardowe C oraz wybrane komendy Marlina obecne w dokumentacji mriscoc/Ender3V2S1, które zostaną obsłużone w naszym planie (bez ryzyka używania nieistniejących lub niekompatybilnych parametrów).

| Komenda MRiscoC | Zweryfikowana składnia | Działanie (wg mriscoc/Ender3V2S1 Wiki) | Etap / Rola |
| :---- | :---- | :---- | :---- |
| **C10** | C10  (wymagana spacja po C10) | Oznacza plik .gco jako konfiguracyjny (pomija monity potwierdzenia i zakończenia druku). | Etap 4 (eksport backupu) |
| **C29** | C29 L\_ R\_ F\_ B\_ T\_ N\_ X\_ Y\_  (AML: A / M / C) | Konfiguruje marginesy siatki (L/R/F/B), gęstość (N lub X/Y) i temperaturę stołu przy sondowaniu (T); w AML 2.0 uruchamia sondowanie adaptacyjne. | Etap 4 (siatka) / Etap 6 (AML) |
| **C35** | C35  (po G28) | Uruchamia ProUI Bed Tramming Wizard (4 narożniki BLTouch względem środka; cel ≤ 0,05 mm). | Etap 0 (test) \+ Etap 4 |
| **C100** | C100 X\_ Y\_ Z\_ | Ustawia minimalne granice fizyczne osi X, Y oraz Z (soft limits). | Etap 4 (kinematyka) |
| **C101** | C101 X\_ Y\_ Z\_ | Ustawia maksymalne granice fizyczne osi X, Y oraz Z (ważne przy Dual-Z). | Etap 4 (kinematyka) |
| **C102** | C102 X\_ Y\_ | Ustawia rozmiar użytkowy stołu roboczego (musi mieścić się wewnątrz C101). | Etap 4 (kinematyka) |
| **C104** | C104 U1 T\_ | Odblokowuje maksymalną temperaturę hotendu (TYLKO dla hotendu all-metal; PTFE ≤ 260°C\!). | Etap 4 (opcja zaaw. z ostrzeż.) |
| **C108** | C108 | Zamyka aktywne ekrany czekające na proste potwierdzenie (po G29 / C35). | Etap 3 \+ Etap 4 |
| **C125 \+ G27** | C125 X\_ Y\_ Z\_  /  G27 P2 | Ustawia punkt parkowania głowicy i wykonuje parkowanie (G27 wymaga wcześniejszego G28). | Etap 4 (parkowanie) |
| **M851 / C851** | M851 X\_ Y\_ Z\_  /  C851 S\_ M\_ | Offsety sondy BLTouch (X/Y/Z) oraz prędkość sondowania Z (S \[mm/min\]) i wielokrotność (M). | Etap 4 (diagnostyka BLTouch) |
| **M48** | M48 \[P\_ V\_\] | Test powtarzalności sondy BLTouch (raportuje odchylenie standardowe). | Etap 4 (diagnostyka BLTouch) |
| **M503 / M500** | M503  /  M500 | M503 w MRiscoC wypisuje również aktualne C-kody; M500 trwale zapisuje zmiany w EEPROM. | Etap 0 \+ Etap 4 |
| **M20 / M30 / M524** | M20 \[L\|F\]  /  M30 \<plik\>  /  M524 | Lista plików SD (F: także .bin przy BFT), usuwanie pliku, czyste anulowanie druku z SD (M524 wg MRiscoC Wiki). | Etap 5 (karta SD) |

**KRYTYCZNE OGRANICZENIA SPRZĘTOWE I PROTOKOŁOWE (NIENARUSZALNE W KAŻDYM ETAPIE):** 1\) Izolacja VBUS (+5V) na płytce 2-portowej (potwierdzona także przez MRiscoC OctoPrint Wiki — USB wykrywa drukarkę dopiero po włączeniu zasilacza 24V); 2\) Flagi \-DARDUINO\_USB\_MODE=1 oraz \-DARDUINO\_USB\_CDC\_ON\_BOOT=0 (zmiana na 1 blokuje USB Host); 3\) Platforma pioarduino/platform-espressif32 w wersji 53.03.11 \+ tryb pamięci qio\_opi \+ 250000 baud (bez MeatPack); 4\) Okno pipeliningu SD\_MAX\_IN\_FLIGHT\_BYTES \= 56 B dopasowane do bufora RX Marlina.

## **3\. Mapa Drogowa Wdrożenia (Podział na 7 Niezależnych Etapów)**

Wdrożenie zostało rozbite na siedem niewielkich, samodzielnie testowalnych etapów. Kolejność nie jest przypadkowa: Etap 0 dostarcza twardych danych z Twojego egzemplarza MRiscoC zanim napiszemy kod, a Etap 1 wprowadza docelową tablicę partycji 16 MB oraz aktualizację OTA po Wi-Fi. Dzięki temu fizyczne podłączenie kabla UART do ESP32-S3 będzie potrzebne wyłącznie raz (w Etapie 1\) — wszystkie późniejsze aktualizacje firmware (Etapy 2 i 5\) wgrasz bezprzewodowo przez Wi-Fi.

| Etap | Zakres funkcjonalny | Warstwa | Wgrywanie | Priorytet |
| :---- | :---- | :---- | :---- | :---- |
| **Etap 0** | Diagnostyka MRiscoC (M115, M503, C35, M420 V) — weryfikacja UBL/ABL, BFT, MPC/PID, IS/LA, AML i backupu C10 | Test na sprzęcie | Brak (obecny FW) | **Obowiązkowy start** |
| **Etap 1** | Tablica partycji 16 MB (LittleFS \~11.875 MB \+ OTA dual-slot 2x2 MB) oraz aktualizacja firmware przez Wi-Fi OTA | ESP32-S3 FW | **UART (ostatni raz\!)** | **Wysoki (Fundament)** |
| **Etap 2** | Silnik komend wieloliniowych w MarlinBridge (busy: processing, bufor konsoli, transakcje /api/bridge/exec) | ESP32-S3 FW | **Wi-Fi OTA** | **Wysoki (Fundament)** |
| **Etap 3** | Plugin OrcaSlicer 2.5.2 (v1.0): zakładka MRiscoC Panel, telemetria HTTP, konsola (G/M/T/C), presety filamentów, C108 | OrcaSlicer Plugin | **Plik .py na Mac** | **Wysoki (Core UI)** |
| **Etap 4** | Narzędzia MRiscoC w pluginie: siatka M420 V \+ C29, test BLTouch M48 \+ M851/C851, kreator C35, limity C100–C102, park C125/G27, eksport C10 | OrcaSlicer Plugin | **Plik .py na Mac** | **Wysoki (Core MRiscoC)** |
| **Etap 5** | Zarządzanie kartą SD (M20/M23/M24/M30/M524) \+ hybrydowy bufor PSRAM (≤6 MB) / LittleFS (\>6 MB) | ESP32-S3 \+ Plugin | **Wi-Fi OTA \+ .py** | **Średni (Skalowanie)** |
| **Etap 6** | Zrealizowany: Miniatury JPEG LCD (BFT M28 B1), `SlicingPipeline` (AML C29 A / C29, C108, G29 S) oraz inspekcja/zapis `.gcode` + dwujęzyczność PL/EN (`v1.5.0`) | ESP32-S3 \+ Plugin | Wi-Fi OTA \+ `.py` | **Ukończony (v1.5.0)** |

Po zakończeniu każdego etapu projekt pozostaje w pełni sprawny do codziennego drukowania z OrcaSlicer przez natywne OctoPrint API. Żaden etap nie wymaga przepisywania działającej transmisji USB Host.

## **4\. Szczegółowa Specyfikacja Poszczególnych Etapów**

### **Etap 0: Diagnostyka Wstępna MRiscoC (Bez Zmian w Kodzie)**

Zanim zaprogramujemy parsery dla M420 V, M503 oraz logikę kreatora C35, należy zebrać rzeczywiste odpowiedzi z Twojego Ender 3 V2 (przez obecny panel WWW i monitor szeregowy PlatformIO 115200 baud). Projekt mriscoc/Ender3V2S1 publikuje wiele wariantów kompilacji (Bilinear ABL vs UBL, płyta 4.2.2 vs 4.2.7, STM32F103 vs STM32F401RCT6, ekrany DWIN/DACAI/TJC), które różnią się m.in. obecnością BINARY\_FILE\_TRANSFER, MPC, Input Shaping i AML.

* **Komendy diagnostyczne:** `M115` (flaga `CAP:` — sprawdzamy `AUTOLEVEL`, `BINARY_FILE_TRANSFER`, `HOST_ACTION_COMMANDS`, `EXTENDED_M20`), `M503` (aktualne `C100 X Y Z`, `C101 X Y Z`, `C102 X Y`, `C125 X Y Z`, `C29`, `M851`, typ sterowania grzałką `M306 MPC` vs `M301 PID`, obecność `M593 IS` i `M900 LA`), `M420 V` (surowy format siatki) oraz test `C35` (weryfikacja, czy wynik 4 narożników pojawia się na porcie szeregowym, czy tylko na pasku statusu LCD).  
* **Kopia zapasowa EEPROM w formacie C10:** Zapisanie pełnego zrzutu `M503` w repozytorium (gotowego do odtworzenia jako plik konfiguracyjny `C10`  przed przyszłą edycją limitów w Etapie 4).  
* **Kryterium ukończenia (DoD):** Mamy potwierdzony wariant poziomowania (UBL vs Bilinear ABL), informację o BFT/AML/MPC, znane granice fizyczne osi i dokładne próbki tekstu z M115 / M503 / M420 V / C35.

### **Etap 1: Fundament ESP32-S3 — Tablica Partycji 16 MB (LittleFS) i Wi-Fi OTA**

Obecny plik firmware.bin zajmuje ok. 1,0 MB, a platformio.ini korzysta z domyślnego układu default\_16MB.csv. W tym etapie wprowadzamy dedykowaną tablicę partycji partitions\_16mb\_littlefs.csv z dwoma slotami OTA po 2 MB (100% zapasu na przyszły kod) oraz partycją danych \~11,875 MB formatowaną jako LittleFS. Zmiana tablicy partycji wymaga jednorazowego wgrania przez kabel UART — jednocześnie uruchamiamy aktualizację OTA, dzięki czemu kolejne etapy będą wgrywane wyłącznie przez sieć Wi-Fi.

`# partitions_16mb_littlefs.csv (suma = 0x1000000 = 16 MB dokładnie)`  
`# Name,   Type, SubType, Offset,   Size,     Flags`  
`nvs,      data, nvs,     0x9000,   0x5000,`  
`otadata,  data, ota,     0xe000,   0x2000,`  
`app0,     app,  ota_0,   0x10000,  0x200000,`  
`app1,     app,  ota_1,   0x210000, 0x200000,`  
`spiffs,   data, spiffs,  0x410000, 0xBE0000,`  
`coredump, data, coredump,0xFF0000, 0x10000,`

* **Konfiguracja PlatformIO:** W `platformio.ini` zmieniamy wyłącznie `board_build.partitions = partitions_16mb_littlefs.csv` i dodajemy `board_build.filesystem = littlefs` oraz osobny profil `[env:esp32s3_n16r8_ota]` z `upload_protocol = espota` i `upload_port = ender3v2.local`. Wszystkie flagi USB Host i `qio_opi` pozostają nietknięte.  
* **Podwójny mechanizm OTA:** 1\) `ArduinoOTA` z obsługą w `loop()` (zabezpieczone hasłem z `secrets.h` i blokowane, gdy `isBusyWithSdTransfer() == true`); 2\) Lekki endpoint `POST /api/bridge/ota` (biblioteka `<Update.h>`) dostępny z awaryjnego panelu WWW oraz z pluginu OrcaSlicer.  
* **Inicjalizacja LittleFS:** Montaż `LittleFS.begin(true)` przy starcie, logowanie pojemności oraz ekspozycja pól `fsTotal`, `fsFree` i `fwVersion` w `GET /api/bridge/status`.  
* **Kryterium ukończenia (DoD):** 1\) Wgranie przez UART raportuje LittleFS \~11,8 MB i pełną pracę USB Host; 2\) Drugie wgranie przechodzi bezprzewodowo przez `pio run -e esp32s3_n16r8_ota -t upload` oraz przez HTTP OTA; 3\) Regresja E2E uploadu z OrcaSlicer przechodzi bez błędów.

### **Etap 2: Silnik Komend Wieloliniowych i Konsola w MarlinBridge (ESP32-S3)**

Obecny MarlinBridge wymaga trzech usprawnień przed obsługą interaktywnych narzędzi MRiscoC: (1) zapisywania odebranych linii dla klientów HTTP zamiast wypisywania wyłącznie na Serial; (2) dynamicznego przedłużania timeoutu dla długich operacji (G28, G29, C35, G27, M48); (3) mechanizmu transakcyjnego zbierania wieloliniowych odpowiedzi kończących się ok bez blokowania wątku AsyncTCP.

* **Obsługa protokołu busy: processing:** W `MarlinBridge::update()` każda linia zawierająca `busy: processing` lub `busy: paused` resetuje licznik czasu `cmdSentMs = now`. Dodatkowo dla komend długich (G28/G29/C35/G27/M48/M109/M190) ustawiamy bezpieczny limit maksymalny (np. 180 s), wstrzymując w tym czasie odpytywanie M105.  
* **Bufor kołowy konsoli (zero alokacji w pętli):** Stały pierścień 128 wpisów (każdy ze stałym `char text[128]`, `uint32_t seq`, `uint32_t tsMs`, kierunek TX/RX) umieszczony w PSRAM i chroniony muteksem. Cykliczne `M105` i odpowiedzi `ok T:...` domyślnie nie zaśmiecają konsoli (opcjonalny filtr).  
* **Asynchroniczne transakcje komend (/api/bridge/exec):** Wywołanie `POST /api/bridge/exec` z dowolną komendą (w tym niestandardowymi kodami `C...`) kolejkuje zadanie w `MarlinBridge` i natychmiast zwraca `{"id": 42, "state": "queued"}`. Po wykonaniu zbiera wszystkie linie RX aż do `ok` (lub `Error:`), a klient pobiera wynik przez `GET /api/bridge/exec?id=42`. To całkowicie eliminuje ryzyko zawieszenia AsyncTCP/Watchdoga.  
* **Blokada kolizji z transferem SD:** Gdy `uploadState != IDLE`, endpointy `/api/bridge/exec` i `/api/printer/command` zwracają HTTP `409 Conflict`, chroniąc trwający zapis M28/M29.  
* **Kryterium ukończenia (DoD):** Test curl dla `M115`, `M503`, `M420 V` i `G28` zwraca kompletny tekst odpowiedzi w JSON bez timeoutu, `GET /api/bridge/console?since=0` zwraca chronologiczną historię, a Wi-Fi/HTTP pozostaje responsywne podczas G28.

### **Etap 3: Plugin OrcaSlicer 2.5.2 (v1.0) — Rdzeń Zakładki MRiscoC Panel**

Po ustabilizowaniu kontraktu HTTP na ESP32-S3 tworzymy pierwszy w pełni działający plugin dla OrcaSlicer 2.5.2 (instalowany w katalogu \~/Library/Application Support/OrcaSlicer/orca\_plugins/mrisoc\_ender\_bridge/ oraz wersjonowany w repozytorium w podkatalogu orca\_plugin/). Kod piszemy w oparciu o zweryfikowane API OrcaSlicer 2.5.2, usuwając wszystkie błędy obecne w szkicu z dokumentu V2.

* **Poprawny szkielet OrcaSlicer 2.5.2:** Nagłówek PEP 723 (`dependencies = []` — zero zewnętrznych pakietów), dekorator `@orca.plugin`, uprawnienia `orca.request_permissions(network=["http://*"], threading=True)` (bez nieistniejącego `network_socket`), komunikacja UI przez `self.post_message(payload)` oraz `orca.onMessage(cb)` / `orca.postMessage(obj)`.  
* **Warstwa transportu HTTP (BridgeHttpClient):** Lekki klient oparty na `urllib.request` z domyślnym hostem `http://ender3v2.local` (lub ręcznym IP) zapisywanym przez `get_config()` / `save_config()`. Wszystkie żądania i odpytywanie statusu działają w wątkach roboczych `daemon=True`, nigdy nie blokując GUI OrcaSlicer.  
* **Funkcje UI v1.0 i pełne wsparcie kodów C:** Pasek połączenia (status USB, wolny PSRAM/LittleFS, wersja FW), live telemetria temperatur dyszy i stołu (co 2 s), presety podgrzewania (PLA 205/60°C, PETG 235/80°C, PCTG 255/85°C, TPU-87A 225/50°C, Schłodź 0/0°C), szybkie akcje (G28, M84, M115, C108) oraz konsola szeregowa (`/api/bridge/console`) jawnie dopuszczająca prefiksy `G`, `M`, `T` oraz niestandardowe `C` MRiscoC (omijając ograniczenie klasycznych hostów opisywane na Wiki MRiscoC).  
* **Akcja szybka (ScriptPluginCapabilityBase):** Skrót w menu Plugins: `MRiscoC Dismiss LCD (C108) & Ping` z natychmiastowym potwierdzeniem stanu drukarki.  
* **Kryterium ukończenia (DoD):** OrcaSlicer 2.5.2 ładuje plugin bez błędów w logu CPython, wyświetla pojedynczy monit o uprawnienia, zakładka MRiscoC Panel łączy się z ESP32-S3, aktualizuje temperatury i poprawnie wysyła komendy G/M/C w konsoli.

### **Etap 4: Narzędzia MRiscoC w Pluginie — Siatka M420 V \+ C29, BLTouch M48/M851, Kreator C35 i Kinematyka C100–C125**

W tym etapie rozbudowujemy plugin (bez dokładania kodu na ESP32-S3\!) o pełen zestaw zweryfikowanych narzędzi kalibracyjnych z mriscoc/Ender3V2S1 — wzbogacony względem dokumentu V2 o oficjalną składnię C100 X\_ Y\_ Z\_, konfigurację siatki C29, test powtarzalności BLTouch M48, offsety M851/C851 oraz eksport kopii zapasowej C10.

* **Mapa ciepła M420 V / G29 T \+ konfiguracja siatki C29:** Uniwersalny parser w Pythonie obsługujący zarówno Bilinear ABL, jak i UBL (wiersze z `|`, nawiasy `[z]`, puste punkty `.`). Interaktywna mapa ciepła na `<canvas>` (Min Z, Max Z, Rozrzut, Średnia), przyciski sondowania (`G29` / UBL `G29 P1` / `G29 L<slot>` / `M420 S1 Z2`) oraz formularz `C29 L_ R_ F_ B_ T_ N_ X_ Y_` do ustawiania marginesów, gęstości siatki i temperatury stołu przy sondowaniu.  
* **Diagnostyka i kalibracja BLTouch (M48, M851, C851):** Przycisk testu powtarzalności sondy `M48` z prezentacją odchylenia standardowego, odczyt/edycja offsetów `M851 X_ Y_ Z_` oraz konfiguracja prędkości i wielokrotności sondowania `C851 S_ M_`.  
* **Kreator Poziomowania Stołu (C35):** Panel prowadzący krok po kroku: przycisk `Home + Kreator C35` (wysyłany przez `/api/bridge/exec` z obsługą `busy: processing`), obsługa komunikatu/odchyłek 4 narożników (cel ≤ 0,05 mm; wyświetlanie raportu serialowego lub jasna wskazówka odczytu z paska LCD — wg wyniku Etapu 0), przypomnienie o ew. resecie granic po wcześniejszym AML oraz wyraźny przycisk `Zamknij komunikat LCD (C108)`. W lekkim panelu WWW ESP32 dodajemy 2 awaryjne przyciski C35 i C108 do obsługi z telefonu stojąc przy pokrętłach stołu.  
* **Bezpieczny Konfigurator Kinematyki (C100–C102), Parkowania (C125 / G27) i Kopii C10:** Przycisk `Odczytaj z drukarki (M503)` parsuje natywnie zwracane przez MRiscoC linie `C100 X_ Y_ Z_`, `C101 X_ Y_ Z_`, `C102 X_ Y_`, `C125 X_ Y_ Z_` i `C29` bezpośrednio do formularza. Walidacja relacji (`X_min < Bed_X ≤ X_max`, `Y_min < Bed_Y ≤ Y_max`, zakres Z dla Dual-Z). Przycisk `Testuj Parkowanie (G27 P2)` pilnuje wcześniejszego `G28` (ochrona przed błędem 'Head cannot be parked'). Opcja eksportu aktualnego stanu do pliku `backup_config.gco` z nagłówkiem `C10`  (z obowiązkową spacją po C10). Zapis do EEPROM (`M500`) jest zawsze osobnym, świadomym przyciskiem z potwierdzeniem (nigdy auto-M500\!). Opcjonalne pole `C104 U1 T_` ukryte za przełącznikiem zaawansowanym z wyraźnym ostrzeżeniem termicznym (limit 260°C dla łącznika z PTFE).  
* **Kryterium ukończenia (DoD):** Mapa ciepła M420 V rysuje rzeczywistą siatkę; M48 zwraca odchylenie standardowe BLTouch; M503 wypełnia formularze C100–C102/C125/C29 i generuje poprawny plik C10; G28 \+ C35 oraz G27 P2 działają bez timeoutów i kolizji.

### **Etap 5: Zarządzanie Kartą SD Drukarki (M20/M23/M30/M524) i Hybrydowy Bufor LittleFS (\> 6 MB)**

Ten etap usuwa dwa główne ograniczenia użytkowe obecnego mostka: brak wglądu w pliki zgromadzone na karcie SD drukarki oraz twardy limit 6 MB wynikający z pojemności bufora PSRAM. Oba rozszerzenia zachowują w 100% autonomiczny druk z karty SD drukarki.

* **Część 5A — Zarządzanie plikami SD (ESP32 \+ Plugin):** Rozszerzenie `MarlinBridge` i `OctoPrintApiServer` o obsługę `GET /api/files` i `/api/bridge/sd/files` (komenda `M20 L` / `M20` z parsowaniem sekcji `Begin file list ... End file list`; obsługa `M20 F` dla .bin jeśli BFT aktywne). Dodanie `POST /api/bridge/sd/print` (`M23 <plik>` \+ `M24`), `POST /api/bridge/sd/cancel` (oficjalnie zalecane przez MRiscoC `M524` zamiast samego M25\!) oraz `DELETE /api/files/local/<plik>` (`M30 <plik>`). W pluginie OrcaSlicer pojawia się tabela plików na SD z przyciskami Odśwież, Drukuj ponownie i Usuń (z potwierdzeniem).  
* **Część 5B — Hybrydowy Bufor PSRAM \+ LittleFS dla plików \> 6 MB (ESP32):** W `MarlinBridge::beginHttpUpload()` wprowadzamy automatyczny wybór źródła bufora: pliki `≤ 6 MB` (90%+ modeli) trafiają bezpośrednio do PSRAM — zero zapisu na Flash\! Pliki `> 6 MB` (do \~11,5 MB) zapisują się do `/spool.gcode` na partycji LittleFS (z marginesem bezpieczeństwa 64 KB i usuwaniem poprzedniego bufora).  
* **Wydajny odczyt z LittleFS w processSdTransfer():** Abstrakcja źródła bajtów (`GcodeSource`): dla PSRAM czyta ze wskaźnika pamięci, a dla LittleFS korzysta ze statycznego bufora read-ahead 4 KB w RAM (zero alokacji sterty w pętli). Po `M29` plik `/spool.gcode` jest automatycznie usuwany.  
* **Kryterium ukończenia (DoD):** 1\) Plugin wyświetla rzeczywistą listę plików SD, uruchamia wybrany plik, poprawnie anuluje testowy druk przez M524 i usuwa plik przez M30; 2\) Plik \~3 MB idzie wyłącznie przez PSRAM; 3\) Plik \~8–10 MB z OrcaSlicer buforuje się w LittleFS, zapisuje na SD drukarki przez M28/M29 i startuje druk.

### **Etap 6 (Zrealizowany — FW `1.4.0-etap6` / Plugin `v1.4.2`): Miniatury JPEG LCD (BFT M28 B1) i Automatyzacja Slicingu (w tym AML 2.0)**

Etap realizowany opcjonalnie po pełnym opanowaniu Etapów 1–5. Oficjalne Wiki mriscoc/Ender3V2S1 (How-to-generate-a-gcode-preview) oraz analiza `libproui_ubl_dwin.a` (`getFileHeader` / `hasPreview`) potwierdzają, że podglądy na ekranie Ender 3 V2 muszą być w formacie JPEG (szer. `100..230 px`, wys. `≤ 200 px`, typowo `230×180 px`, rozmiar strumienia Base64 `≤ 25000` znaków = `≤ 18750 B` binarnego JPG; w nagłówku `; thumbnail begin` należy podać długość ciągu Base64), a klasyczny zapis M28 przez OctoPrint wycina metadane i miniatury.

* **Warunek wstępny — BINARY\_FILE\_TRANSFER (`M28 B1`):** Na podstawie `M115` wykrywamy `BINARY_FILE_TRANSFER:1` i aktywujemy binarny transfer `M28 B1` (chunk `96 B`, sumy Fletcher-16, odzyskiwanie `rs<N>`, przełącznik `/api/bridge/bft` z automatycznym fallbackiem do ASCII `M28`), co przenosi surowe bajty G-code wraz z miniaturą JPEG w stosunku 1:1.
* **Natywne miniatury JPEG i nagłówki MRiscoC:** Konfiguracja w profilu drukarki OrcaSlicer (`G-code thumbnails: 230x180/JPG`, strumień Base64 `≤ 25000 B`) plus konwerter `thumbnail_JPG` → `thumbnail` w pluginie (wpisujący długość Base64 wymaganą przez `hasPreview()`), czyszczenie PNG/QOI oraz wtryskiwanie `;FLAVOR:Marlin`, `;TIME`, `;Filament used`, `;Layer height`, `;MINX..MAXZ`, `;POSTPROCESSED`.
* **SlicingPipelineCapabilityBase (`psGCodePostProcess`) i panel inspekcji/zapisu:** Etap `psGCodePostProcess` (oraz tryb CLI `--postprocess`) ze współdzielonym plikiem konfiguracji JSON i ochroną przed duplikacją komend po `G28` obsługuje `ubl_load`, `aml_c29a` (`C29 A`), `adaptive_c29` (`C29 L/R/F/B`), automatyczne zamykanie ekranu Auto Build Mesh (`C108`), opcjonalny auto-zapis siatki (`G29 S<slot>`, bez automatycznego `M500`) oraz wbudowany modal podglądu i fizycznego zapisu pliku `.gcode` na dysk.
* **Kryterium ukończenia (DoD — spełnione):** Przesłany przez Wi-Fi BFT model wyświetla pełną miniaturę `230×180` JPEG wraz z metadanymi na LCD Ender 3 V2; pipeline generuje poprawny blok startowy bez duplikacji; `11/11` testów w `test/test_plugin_stage6.py` przechodzi poprawnie.

## **5\. Docelowy Kontrakt HTTP REST API (Port 80\)**

Wszystkie komponenty — natywny mechanizm Print/Upload w OrcaSlicer, nowy plugin Pythona MRiscoC Panel oraz lekki awaryjny panel WWW — korzystają z jednego, spójnego serwera ESPAsyncWebServer na porcie 80\. Poniższa tabela definiuje pełny zestaw punktów końcowych z rozróżnieniem na już działające i planowane do dodania.

| Endpoint | Metoda | Etap | Przeznaczenie i zachowanie (bez blokowania AsyncTCP) |
| :---- | :---- | :---- | :---- |
| **/api/version, /api/printer, /api/job** | **GET** | Istnieje | Natywna zgodność z OctoPrint API w OrcaSlicer (test połączenia, temperatury, status). |
| **/api/files/local** | **POST** | Istnieje → E5 | Multipart upload G-code z OrcaSlicer; w E5 automatyczny routing PSRAM (≤6 MB) / LittleFS (\>6 MB). |
| **/api/printer/command** | **POST** | Istnieje → E2 | Kolejkowanie komend G/M/C bez oczekiwania na treść odpowiedzi (HTTP 204; w E2: 409 przy SD busy). |
| **/api/bridge/status** | **GET** | Istnieje → E1 | Telemetria JSON: USB, temperatury, postęp SD, błędy, wolny PSRAM \+ od E1: fsTotal, fsFree, fwVersion. |
| **/api/bridge/ota** | **POST** | **Etap 1** | Upload binarnego firmware.bin przez HTTP (Update.h); odrzuca żądanie (409) podczas aktywnego zapisu SD. |
| **/api/bridge/exec** | **POST / GET** | **Etap 2** | Transakcyjne wykonanie komendy (M420 V, M503, M115, C35, M48) z pełnym przechwytem aż do 'ok'. |
| **/api/bridge/console?since=N** | **GET** | **Etap 2** | Odczyt przyrostowy linii TX/RX z bufora kołowego konsoli w PSRAM dla żywej konsoli w pluginie OrcaSlicer. |
| **/api/files i /api/bridge/sd/files** | **GET** | **Etap 5** | Lista plików z karty SD drukarki (M20 L / M20) w formacie kompatybilnym z OctoPrint i pluginem. |
| **/api/bridge/sd/print** | **POST** | **Etap 5** | Uruchomienie wydruku wskazanego pliku z karty SD drukarki (M23 \<nazwa\> \+ M24). |
| **/api/bridge/sd/cancel** | **POST** | **Etap 5** | Bezpieczne anulowanie druku z karty SD zalecaną przez MRiscoC komendą M524. |
| **/api/files/local/\<nazwa\>** | **DELETE** | **Etap 5** | Usunięcie wskazanego pliku z karty SD drukarki komendą M30 \<nazwa\>. |
| **/api/bridge/bft** | **POST** | **Etap 6** | Włączenie/wyłączenie binarnego transferu SD `M28 B1` (`{"enabled": true/false}`). |

## **6\. Bezpieczeństwo Operacyjne, Ryzyka i Backlog Przyszłych Prac**

Praca z fizyczną drukarką 3D (grzałki do 255°C dla PCTG, silniki osi Dual-Z, zapis parametrów kinematycznych w EEPROM) wymaga wbudowania mechanizmów obronnych bezpośrednio w oprogramowanie. Poniższe zasady obowiązują w każdym etapie:

* **Ochrona kinematyki (C100–C102, C125, G27) i kopie C10:** Nigdy nie wykonujemy automatycznego `M500`. Pierwszy test zmodyfikowanych limitów i parkowania (zawsze po `G28`\!) wykonujemy przy niskiej prędkości z ręką przy wyłączniku 24V, mając zapisany plik kopii zapasowej `C10`  z `M503`.  
* **Bezpieczeństwo termiczne (PCTG 255°C i C104):** Komendy `C104 U1 T_` nie wolno używać do przekraczania 260°C przy fabrycznym hotendzie z rurką PTFE (ryzyko degradacji PTFE). Przy PETG (235/80°C), PCTG (255/85°C) i TPU (225/50°C) stosować wcześniejsze suszenie filamentu.  
* **Ochrona pamięci Flash ESP32-S3:** Pliki ≤ 6 MB nigdy nie trafiają do LittleFS (obsługuje je wyłącznie 8 MB OPI PSRAM). LittleFS włącza się dopiero powyżej 6 MB, co minimalizuje zużycie komórek Flash.  
* **Ochrona aktywnego transferu i aktualizacji OTA:** Podczas transferu M28/M29 blokujemy zarówno OTA, jak i ręczne komendy G/M/C (HTTP 409). Podczas OTA blokujemy nowe uploady HTTP. Nie wdrażamy kompresji MeatPack (oficjalnie niekompatybilna z MRiscoC).  
* **Izolacja pamięci, wątków i stabilność API:** W gorącej ścieżce USB/SD nadal zakazujemy dynamicznych alokacji `Arduino String`, a stan współdzielony chronimy muteksami FreeRTOS. Ponieważ cała logika pluginu OrcaSlicer 2.5.2 rozmawia przez czyste REST API, w razie zmian API przyszłych wersji OrcaSlicer firmware ESP32-S3 pozostaje w pełni stabilne.

**BACKLOG (OPCJONALNE ROZSZERZENIA NA PRZYSZŁOŚĆ — ZALEŻNE OD WYNIKU ETAPU 0):** 1\) Cykliczne odpytywanie postępu druku z SD (M27), sterowanie Pauza/Wznów/Anuluj (M25/M24/M524) oraz komendy ekranu druku hosta (M75/M73/M77); 2\) Panele zaawansowanej kalibracji MRiscoC (jeśli aktywne w M115/M503): MPC (M306) / PID (M303), Input Shaping (M593), Linear Advance (M900) i Firmware Retraction (M207/M208); 3\) Walidacja nagłówka X-Api-Key przeciwko OCTOPRINT\_API\_KEY z secrets.h; 4\) Opcjonalny kanał WebSocket (/ws) dla konsoli oraz diagnostyka RSSI Wi-Fi i liczników błędów Resend/USB.

*ESP32\_Ender\_Bridge • Plan Wdrożenia v1.1 (zweryfikowany z mriscoc/Ender3V2S1) • 2026-11-28*  
