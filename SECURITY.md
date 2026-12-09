# Security Policy / Polityka Bezpieczeństwa

**Language:** [English](#english) • [Polski](#polski)

---

## English

### Supported Versions

Security fixes and stability updates are provided for the latest release series of both the **ESP32-S3 firmware** and the **OrcaSlicer `MRiscoC Panel` plugin**:

| Component | Version | Supported |
| :--- | :--- | :---: |
| **ESP32-S3 Bridge Firmware** | `1.4.x` (`1.4.1-etap6`) | ✅ Yes |
| **ESP32-S3 Bridge Firmware** | `< 1.4.0` | ❌ No |
| **OrcaSlicer `MRiscoC Panel` Plugin** | `1.5.x` (`v1.5.0`) | ✅ Yes |
| **OrcaSlicer `MRiscoC Panel` Plugin** | `< 1.5.0` | ❌ No |

### Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub Issues.

Instead, report them privately using **GitHub Private Vulnerability Reporting**:

1. Open the **[Security](https://github.com/djnrg/ESP32_Ender_Bridge/security)** tab of this repository.
2. Click **Report a vulnerability** (under *Advisories*) and provide:
   - Affected component (`ESP32-S3 firmware`, `HTTP REST API`, `OTA`, or `OrcaSlicer plugin`) and version.
   - Steps to reproduce or proof-of-concept request/payload.
   - Potential impact (e.g. unauthorized G-code execution, OTA abuse, denial of service, or credential exposure).
   - Suggested mitigation, if known.

You can expect an initial acknowledgment within **7 days**, and we will coordinate a fix and disclosure timeline with you.

### Security Model & Operational Scope

Keep the following architectural boundaries in mind when deploying **ESP32_Ender_Bridge**:

- **Trusted Local Network (LAN) Only:** The ESP32-S3 HTTP server (`ESPAsyncWebServer` on port `80`) uses plain HTTP without TLS. **Never expose port `80` or the bridge directly to the public internet.** If remote access is required, use a VPN (e.g. WireGuard / Tailscale) or an authenticated HTTPS reverse proxy on your LAN.
- **Secrets Hygiene:** Wi-Fi credentials, `OCTOPRINT_API_KEY`, and `OTA_PASSWORD` live exclusively in `include/secrets.h` (gitignored). Never commit `include/secrets.h` or compiled `.bin` firmware images containing embedded credentials.
- **OTA Protection:** `ArduinoOTA` uses `OTA_PASSWORD` (defaulting to `OCTOPRINT_API_KEY`). HTTP OTA (`POST /api/bridge/ota`) is mutually excluded (`409 Conflict`) during active SD transfers and OTA updates, and should only be reachable on a trusted LAN.
- **Physical & Thermal Safety:** Because the bridge can send arbitrary G/M/C commands (including heaters and motion), restrict LAN access to trusted users. Never bypass the `260°C` PTFE thermal guard (`C104`) on a stock PTFE-lined hotend, and keep `VBUS (+5V)` isolated on the 2-port USB breakout.

---

## Polski

### Wspierane wersje

Poprawki bezpieczeństwa i stabilności dostarczane są dla aktualnej linii wydań **firmware ESP32-S3** oraz **pluginu `MRiscoC Panel` dla OrcaSlicer**:

| Komponent | Wersja | Wsparcie |
| :--- | :--- | :---: |
| **Firmware mostka ESP32-S3** | `1.4.x` (`1.4.1-etap6`) | ✅ Tak |
| **Firmware mostka ESP32-S3** | `< 1.4.0` | ❌ Nie |
| **Plugin OrcaSlicer `MRiscoC Panel`** | `1.5.x` (`v1.5.0`) | ✅ Tak |
| **Plugin OrcaSlicer `MRiscoC Panel`** | `< 1.5.0` | ❌ Nie |

### Zgłaszanie podatności

Prosimy **nie zgłaszać** luk bezpieczeństwa w publicznych zgłoszeniach (GitHub Issues).

Zamiast tego skorzystaj z **prywatnego zgłaszania podatności na GitHubie**:

1. Otwórz zakładkę **[Security](https://github.com/djnrg/ESP32_Ender_Bridge/security)** w tym repozytorium.
2. Kliknij **Report a vulnerability** (w sekcji *Advisories*) i opisz:
   - Komponent (`firmware ESP32-S3`, `HTTP REST API`, `OTA` lub `plugin OrcaSlicer`) oraz wersję.
   - Kroki reprodukcji lub przykładowe żądanie.
   - Potencjalny wpływ (np. nieautoryzowane wykonanie komend G-code, nadużycie OTA, DoS lub wyciek danych dostępowych).
   - Ewentualną propozycję poprawki.

Potwierdzenie otrzymania zgłoszenia nastąpi w ciągu **7 dni**, po czym wspólnie ustalimy poprawkę i termin publikacji.

### Model bezpieczeństwa i zakres stosowania

Podczas korzystania z **ESP32_Ender_Bridge** należy przestrzegać poniższych zasad:

- **Wyłącznie zaufana sieć lokalna (LAN):** Serwer HTTP na ESP32-S3 (`ESPAsyncWebServer`, port `80`) działa bez szyfrowania TLS. **Nigdy nie wystawiaj portu `80` ani samego mostka bezpośrednio do publicznego Internetu.** Do dostępu zdalnego używaj sieci VPN (np. WireGuard / Tailscale) lub reverse proxy z HTTPS i uwierzytelnianiem.
- **Ochrona sekretów:** Dane Wi-Fi, `OCTOPRINT_API_KEY` i `OTA_PASSWORD` znajdują się wyłącznie w pliku `include/secrets.h` (wykluczonym w `.gitignore`). Nigdy nie commituj `include/secrets.h` ani skompilowanych plików `.bin`.
- **Ochrona OTA:** `ArduinoOTA` wymaga hasła `OTA_PASSWORD` (domyślnie `OCTOPRINT_API_KEY`). Aktualizacja `HTTP OTA` (`POST /api/bridge/ota`) stosuje wzajemne wykluczanie (`409 Conflict`) podczas transferu SD/OTA i powinna być dostępna wyłącznie w zaufanej sieci LAN.
- **Bezpieczeństwo fizyczne i termiczne:** Mostek umożliwia sterowanie grzałkami i ruchem osi drukarki — ogranicz dostęp w sieci lokalnej do zaufanych urządzeń. Nie omijaj ostrzeżenia `260°C` (`C104`) dla fabrycznego hotendu z rurką PTFE i zachowaj fizyczną izolację linii `VBUS (+5V)` na płytce przelotowej USB.
