# Offline Home Control

Lokale, internetunabhängige Smart-Home-Oberfläche im modernen Kachel-Design — optimiert für Smartphones, Tablets und Desktop, erreichbar über **Home Assistant Ingress** oder lokal auf Port `8099`.

## Funktionsüberblick

- **100 % lokale Steuerung:** Shelly Gen1/Gen2/Gen3/Gen4, Shelly BLU Gateway & TRVs (lokales RPC), Govee LAN, Fronius GEN24/Symo + BYD HVS Speicher und Wake-on-LAN funktionieren auch ohne Internet.
- **Home Assistant Integration:** Google Nest Kameras (WebRTC Live + lokale MP4-Aufnahmen inkl. BLU Garage & Garagentor Sofort-Trigger `< 1 Sek.`, dynamischer Clip-Verlängerung bis max. `60 Sek.`, Cooldown-Bypass nach Tor-Öffnung und `🚪🏃 Tor + Bewegung`-Archiv-Badge), **Solar.web- & ViCare-Klon** (Energiefluss, Original-Solar.web-Farben inkl. Vitocal & Wattpilot in gestapelten Flächen-/Balkendiagrammen, Perspektive *⚡ Verbraucher*, schraffierte PV-Prognose-Balken, Historie ab 2022, **Stromherkunft nach Verbraucher** PV/BYD/Netz inkl. 4-Tab-Umschaltung im ViCare-Klon, Ladesessions & Euro-Kosten, **Solar-BEV vs. Verbrenner Vergleich** mit einstellbarem Verbrauch, Kraftstoffpreis & Jahresfahrleistung, **virtueller Solarthermie-Sensor** für 5 m² Flachkollektoren inkl. Puffer-Plausibilitätsprüfung & Mittagsladungs-Verschiebung, einklappbare Wochen-Zeitprogramme, Erweiterte Berichte, Drive-Backup mit Live-Feedback sowie Vollbild, Zoom & Zeit-Scrollen in allen 5 Diagrammen), Viessmann Vitocal Wärmepumpe (inkl. **Smarter Warmwasser-Automatik** mit PV-Boost ≤ 55 °C, Mittags-Hauptladung & aktivem **Heizstab-Wächter**), Fronius Wattpilot, Bluetti Powerstation, FRITZ!Box 6591, Rauchmelder-Übersicht und die zentrale **Home Assistant Server-Kachel** (Systemstatus, **Sicherheit & Login-Abwehr** inkl. aktiver HA-Benachrichtigungen, Scanner-vs.-Login-Klassifikation, `.storage/http` IP-Ban-Status, PIN-geschütztem `ip_bans.yaml`-Entsperren & optionalem Scanner-Auto-Quittieren, Updates, automatische Vollbackups + Google Drive Sync, Add-ons, Wartung).
- **Smartphone-Hausmeister:** Überwacht 7 Fachbereiche deterministisch, steuert die **wetter- & jahreszeitabhängige Notstrom-Prozedur** für **Fronius GEN24 Full-Backup + Viessmann Vitocal 250-A + BYD HVS** (Dual-Erkennung `BackupMode` + Smart Meter, 20-Sek.-Enforcement-Loop, 3 dynamische Drosselungsstufen mit Heizstab-Komfort-Sperre ab Stufe 0, 5-Min.-Rückkehr-Hysterese, Smart-Meter-Offline-Fallback inkl. optionalem Shelly-EVU-Kontakt & sicherem Trockentest-Simulator), Abwesenheits-Schutz & Garagentor-Sicherheitskette (BLU Garage + Kamera + Nest Mini Sprach-Vorwarnung + Live-BLU-Sicherheitsabbruch), prüft unkritische Warnungen im Stufe-3 KI-Schattenmodus und erstellt tägliche Berichte.
- **Offline Home KI (Sprach- & Befehlssteuerung):** Lokaler deutscher Offline-Parser + optionale Gemini-KI für Steuerung, Live-Statusabfragen (Energie, Notstrom-Status, Temperaturen, Garagentore, Rauchmelder, Hausmeister, Home Assistant) und App-Hilfe-Fragen.
- **Einheitliches Hilfe-Konzept:** Jedes Fenster besitzt oben rechts neben `×` denselben `?`-Hilfe-Button; zusätzlich steht im Menü das durchsuchbare **📖 Hilfe & Handbuch** bereit (gespeist aus `help_registry.py` als Single Source of Truth für UI und KI).
- **Google Home Freigaben & Shelly-Firmware-Center:** Zentrale Verwaltung von Google-Assistant-Freigaben inkl. Sicherheits-PIN sowie lokales Shelly-OTA-Center.

## Konfiguration

| Option | Standard | Beschreibung |
| --- | --- | --- |
| `subnet` | `192.168.178.0/24` | Lokales Subnetz (CIDR) für den Netzwerk-Scan. |
| `scan_timeout` | `1.2` | Timeout pro Verbindungsversuch in Sekunden (`0.3` bis `5.0`). |
| `gen1_poll_interval` | `3` | Abfrageintervall in Sekunden für Shelly Gen1 Geräte (`1` bis `60`). |
| `admin_pin` | `0601` | PIN zum Entsperren des Bearbeitungsmodus sowie für kritische Server-/Add-on-Aktionen. |
| `recording_enabled` | `true` | Aktiviert lokale Kamera-Aufnahmen (MP4 in `/media/offline_home_recordings`). |
| `recording_duration_seconds` | `25` | Länge eines automatisch gestarteten Clips in Sekunden (`10` bis `120`). |
| `recording_retention_days` | `30` | Aufbewahrungsdauer lokaler Clips in Tagen (`1` bis `365`). |
| `recording_cooldown_seconds` | `30` | Sperrzeit gegen Doppel-Clips pro Kamera (`5` bis `300`). |
| `recording_triggers` | `all` | Auslöser-Filter (`all`, `person_doorbell`, `doorbell_only`). |
| `shelly_cloud_server` / `shelly_cloud_key` | *(leer)* | Optionaler Shelly-Cloud-Abgleich für Raum-Import & Batteriestatus schlafender Geräte (Smoke/Button). |
| `gemini_api_key` | *(leer)* | Optionaler Google Gemini API-Key für Sprach-KI, Audio-Transkription, Tagesbericht & KI-Kontextrichter. |
| `gemini_model` | `gemini-3.5-flash-lite` | Bevorzugtes Gemini-Modell (mit automatischem Fallback). |
| `fronius_web_user` / `fronius_web_password` | `technician` / *(leer)* | Optionaler lokaler GEN24-Login für SoC-Reserve-Steuerung und BYD-Kalibrierung. |
| `log_level` | `info` | Protokoll-Detailgrad (`debug`, `info`, `warning`, `error`). |

## Datenspeicherung

Alle Geräte, Namen, Räume, Favoriten, Schaltschutz-Regeln und Hausmeister-Einstellungen liegen dauerhaft in `/data/` (`devices.json`, `caretaker.json`) und bleiben bei Neustarts und Updates erhalten. Kamera-Clips werden unter `/media/offline_home_recordings` gespeichert.
