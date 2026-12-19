# Changelog

## 1.50.0
- **🔌 100 % lokaler Vitocal 250-A CAN-Bus (`open3e_mqtt`) (`vitocal_provider.py`):** Vollständiges Mapping aller lokalen CAN-Bus-Sensoren und -Steuerungen (`MojoOli/open3e-ha` über USB2CAN / `can0`), echter Heizstab-Status-Sensor, automatische `L/h → m³/h`-Umrechnung und `switch`/`water_heater`-Steuerung komplett ohne Viessmann-Cloud.

## 1.49.0
- **🔄 4-Kachel-KPI-Karussell im Solar.web-Klon (`energy_portal.py`, `energy_portal.js`, `styles.css`):** PV, Ertrag, BYD (Lad/Entl + Vollzyklen) und E-Auto & Heizung wechseln alle **7 Sekunden** synchron zwischen **Heute → Monat → Jahr → Gesamt** — inkl. klickbarer `● ○ ○ ○`-Punkte, Tippen auf Kacheln (20 s Pause) und **⏸ / ▶**-Button.

## 1.48.4
- **Fix flackernder Hausverbrauch, Stromnetz & Vitocal-Balken (`energy_portal.py`, `energy_portal.js`):** Physikalische Hausverbrauchs-Bilanz (`PV + Netz + Batterie`, ignoriert das `0 W`-Artefakt von `sensor.solarnet_leistung_verbrauch` bei Symo-Überschuss), einheitliche Datenquelle zwischen `/api/energy/solar` und WebSocket `energy_update` sowie synchrones Update von BYD `charge_w`/`discharge_w`, `rest_house_w` und Autarkie.

## 1.48.3
- **Fix springende PV-Anzeige im Live-Energiefluss (`controllers.py`, `energy_portal.js`):** GEN24- und Symo-12.5-Werte werden vor dem WebSocket-`energy_update`-Broadcast sauber zu `pv_w = gen24_w + symo_w` (ohne Doppelzählung eines WLAN-Doppelgängers) inkl. korrektem Hausverbrauch zusammengeführt, sodass die PV-Anzeige nicht mehr alle paar Sekunden zwischen Einzel- und Gesamtleistung springt.

## 1.48.2
- **Chart-Datumsnavigation begrenzt (`energy_portal.js`, `styles.css`):** `◀`/`▶` (inkl. Vollbild & Rand-Scrollen) und Zeitraum-Wechsel in Solar.web- & ViCare-Klon lassen sich nicht mehr in die Zukunft oder vor den ersten verfügbaren Datensatz (`db_stats`) schalten; Buttons an den Grenzen werden automatisch ausgegraut (`disabled`).

## 1.48.1
- **Vitocal Datenkorrektur April 2026 (`energy_db.py`):** Einmalige, idempotente Ergänzung der 6 fehlenden Wärmezähler-Tage im April 2026 (`01.–05.04.` & `22.04.`) anhand des real gemessenen April-COPs (`2,48`) inkl. Aktualisierung von Monats- und Jahres-JAZ 2026.

## 1.48.0
- **🛡️ Sicherheit & Login-Abwehr (Home-Assistant-Kachel) & HA-2026.12 Log-Fix:** Primäres Auslesen von `system_log/list` & `persistent_notification/get` per WebSocket, Anzeige & Quittieren aktiver HA-Benachrichtigungen (`http-login`), klare Trennung zwischen **🤖 Bot/Scanner** und **🚨 Echter Login-Versuch**, IP-Ban-Status aus `.storage/http` (inkl. Warnung bei `login_attempts_threshold: -1`), Admin-PIN-geschütztes Entsperren aus `ip_bans.yaml`, optionaler Scanner-Auto-Quittieren-Schalter (Standard AUS, lokales Protokoll) sowie Offline-Home-KI- & Hausmeister-Integration.

## 1.47.0
- **⊟ Alle 14 Solar.web- & ViCare-Kacheln einzeln einklappbar (persistent pro Gerät):** Jede Kachel lässt sich per Kopfzeile ein-/ausklappen (inkl. 1-Zeilen-KPI-Vorschau, *Alle ein-/ausklappen*-Button und dauerhafter Speicherung im Browser `localStorage`). Jede zeitabhängige Kachel enthält zusätzlich die synchronisierte `Tag | Monat | Jahr | Gesamt`-Auswahl inkl. `◀ ▶`-Navigation.

## 1.46.0
- **🚗 Solar-BEV vs. Verbrenner (Wattpilot 1 + 2):** Neue Vergleichskarte im Solar.web-Klon + kompakte Ansicht in den Wattpilot-Detail-Sheets mit frei einstellbarem BEV-Verbrauch (`kWh/100 km`), Verbrenner-Verbrauch (`L/100 km`), Kraftstoffart (Diesel/Benzin), Kraftstoffpreis (`€/L`) und Jahresfahrleistung (`km/Jahr`), umschaltbar zwischen *Nur Netz* und *Inkl. entg. Einspeisung* (inkl. €/100 km, Ersparnis, Liter, CO₂ & Jahreshochrechnung).

## 1.45.1
- **EEG-2012 Eigenverbrauchs-Bonus (`EV-Bonus €/kWh`):** Optionales Feld im Tarif-Editor & SQLite (`solar_tariffs.self_consumption_bonus_eur_kwh`) für vergüteten Eigenverbrauch nach § 33 Abs. 2 EEG 2012 — berücksichtigt den echten Cash-Bonus (nach USt auf fiktive Rücklieferung) direkt in der Rentabilitäts- & Einspeisevergütungs-Auswertung.

## 1.45.0
- **Virtueller Solarthermie-Sensor (5 m² Flachkollektoren · 45° Süd-Ost):** Nutzt die dachparallelen GEN24-Strings (schattenkompensiert) + Puffer-/Außentemperatur für Live-Wärmeleistung, Tages-/Monats-/Jahres-/Gesamt-Erträge (`solar_thermal_daily`), Forecast.Solar-Wärmeprognose, Puffer-Plausibilitätsprüfung (UI-Hinweis ohne Push) und Verschiebung der Vitocal-Mittagsladung bei `≥ 800 W` Solarwärme. MaStR-PV-Peak auf `21,89 kWp` aktualisiert.
- **ViCare „⚡ Stromherkunft Heizung“ (`Tag | Monat | Jahr | Gesamt`):** Eigene 4-Tab-Umschaltung direkt in der Karte (Standard `Monat`, auch in *Erweiterte Berichte*).
- **Google-Drive-Backup Inline-Feedback:** *„Jetzt auf Drive sichern“* zeigt sofort Fortschritt, Ergebnis (Dateiname, MB, Uhrzeit) oder klare Fehler-/Einrichtungs-Hinweise direkt in der Karte.

## 1.44.0
- **5-Minuten Solar.web-Komplettarchiv-Importer (`energy_db.py`, `main.py`):** Gzip-fähiger Bulk-Import (`POST /api/energy/migration/solarweb-5min-bulk`) für hochauflösende 5-Minuten-Solar.web-Jahresberichte (2022–2026) inkl. BYD SoC, Wattpilot 1+2, Vitocal (`vitocal_w`) und exakter 5-Minuten-Stromherkunft (`consumer_source_daily`, `estimated = 0`).

## 1.43.0
- **Wattpilot 1 & 2 CSV-Import, Ladehistorie & historische Stromherkunft (`energy_db.py`, `energy_portal.py`, `main.py`, `energy_portal.js`, `app.js`):** Importiert Fronius-Wattpilot-CSV-Exporte in `wallbox_session_history`, füllt historische `ev_kwh`-Balken (2022–2026) & geschätzte PV/BYD/Netz-Bilanzen (ohne Live-10s-Messungen zu überschreiben) und ergänzt eine einklappbare Ladehistorie inkl. CSV-Upload im Solar.web-Klon sowie die letzten 5 Ladungen im Wattpilot-Detail-Sheet.

## 1.42.0
- **Solar.web-Klon Charts im Original-Look inkl. Vitocal & Verbraucher-Ansicht (`energy_db.py`, `energy_portal.py`, `energy_portal.js`, `styles.css`):** Original-Fronius-Farben (Gelb Direkt-PV, Lila Wattpilot, Hellgrün BYD, Grau Netz) plus **Korall-Orange (`#f97316`)** für die Vitocal, gestapelte Tages-Flächenkurven (`Produktion` / `Verbrauch` / `⚡ Verbraucher`), neue Verbraucher-Perspektive in Tag/Monat/Jahr/Gesamt (inkl. Vollbild), vollständige Monats-X-Achse (`1..31`) und gelb schraffierte PV-Prognose-Balken.

## 1.41.0
- **Stromherkunft nach Verbraucher (PV / BYD / Netz) (`energy_db.py`, `energy_portal.py`, `main.py`, `energy_portal.js`, `app.js`):** 10-Sekunden-Proportional-Mix mit SQLite-Persistenz für **Wattpilot 1**, **Wattpilot 2** (inkl. laufender/letzter Ladesession), **Heizung (Vitocal + Vitotrans)** und **Rest-Haushalt** inkl. 3-Farben-Balken, Netzkosten & PV/BYD-Ersparnis im Solar.web-Klon, ViCare-Klon und den Geräte-Detailansichten (`/api/energy/consumer-mix`).
- **Einklappbare ViCare Wochen-Zeitprogramme (`energy_portal.js`, `styles.css`):** Die Wochen-Zeitprogramme für Heizung & Warmwasser starten eingeklappt mit kompakter Sollwert-Zusammenfassung in der Kopfzeile und öffnen per Antippen.

## 1.40.0
- **Diagramm-Vollbild, Zoom & Zeit-Scrollen (`energy_portal.js`, `styles.css`, `help_registry.py`):** Alle 5 Solar.web- & ViCare-Diagramme lassen sich per Doppelklick/Doppeltipp oder `⛶` ins Vollbild vergrößern, mit 2-Finger-Pinch bzw. Mausrad stufenlos zoomen (`1,0×–12×`), per Langdruck + Ziehen (Touch) bzw. Klicken & Ziehen (Maus) zeitlich scrollen, über Ränder hinweg weiterblättern und über den Mini-Zeitbalken steuern.

## 1.39.1
- **Fix Viessmann IoT v2 Geräteauswahl (`vitocal_provider.py`):** Adressiert gezielt Wärmepumpe `id='0'` (`E3_Vitocal_16`) statt `gateway` / `RoomControl-1`, sodass Zeitprogramm- & Hygiene-Befehle direkt greifen.

## 1.39.0
- **Smarte Warmwasser-Automatik & aktiver Heizstab-Wächter (`dhw_automation.py`, `main.py`, `energy_portal.js`, `styles.css`):** Optimiert für 600-l-Vitocell-140-E + Frischwasserstation (`49 °C` Basis, PV-Boost bis `53 °C`, 1× tägliche Mittags-Hauptladung `13:00–15:30`, Notstrom-Pause, UI-Karte im Vitocal-Tab sowie aktiver Schutz gegen versehentliche Heizstab-Starts).

## 1.38.2
- **Backup-Hinweis nur bei aktivem Parallel-Add-on (`gdrive_backup.py`, `app.js`):** Blaue Info-Box erscheint nur noch bei tatsächlich laufendem zweiten Backup-Add-on mit präzisem Hinweistext.

## 1.38.1
- **Bestehender Drive-Ordner „Home Assistant“ & Schutz für `backup_emergency_kit`:** Vollbackups & `.tar`-Rotation nutzen direkt den bestehenden Google-Drive-Ordner `Home Assistant`, lassen Nicht-`.tar`-Dateien (z. B. `backup_emergency_kit`) unangetastet und ergänzen `POST /api/ha/backup/sync-existing` für den einmaligen Upload bestehender Voll-Snapshots.

## 1.38.0
- **Home-Assistant-Kachel: Automatisches Vollbackup, Google Drive Sync & Rotation (`gdrive_backup.py`, `main.py`, `app.js`, `styles.css`):** Persistenter Zeitplan (**Wöchentlich · Montag · 03:00 Uhr**, **2 lokal / 5 Google Drive** sofort aktiv) mit Wöchentlich/Monatlich-Umschaltung, direktem 8-MiB-Streaming nach `HomeAssistant_Full_Backups`, sauberer Vollbackup-Rotation (`type == "full"`) sowie Status-Karten, Fortschrittsbalken & Sofort-Button in der HA-Kachel (`/api/ha/backup/config`, `/api/ha/backup/run-now`).

## 1.37.0
- **ViCare Wochen-Zeitprogramme, Hysterese & Hygieneprogramm (`vitocal_provider.py`, `energy_portal.js`, `main.py`, `styles.css`):** Farbig codierte 24h-Zeitleisten (Mo–So) für Heizung (*Reduziert/Normal/Komfort*) & Warmwasser (*Eco/Komfort/Aus*, Ein-/Ausschalt-Hysterese, Legionellen-Hygieneprogramm) inkl. *Tag kopieren*, *Heizkreis-Übernahme*, IoT-v2-Schreiben und `open3e`-Vorbereitung.
- **Optimistic UI + Cloud-Sync-Lock:** Verhindert Zurückspringen während der 60–90 s ViCare-Cloud-Latenz (`⏳ Cloud-Sync läuft…` + gezielter `update_entity`-Refresh); im Modus `open3e_mqtt` wieder sofort in Echtzeit.

## 1.36.1
- **Fix HA-Recorder Außentemperatur-Import (`cloud_migration.py`):** Korrigiert `fetch_statistics`-Signatur für `sensor.e3_vitocal_aussentemperatur` und schließt verbleibende HA-Lücken (`2025-06..2026-02`) nahtlos über Open-Meteo.

## 1.36.0
- **Solar.web BYD-Perspektiven & 5-Min-SoC (`energy_db.py`, `energy_portal.js`, `styles.css`):** Gestapelte Balken-Perspektiven (*Produktion*, *Verbrauch*, *Rentabilität €*, *Kosten €*) mit BYD Ladung/Entladung sowie eigene rechte SoC-Achse (`0–100 %`) in der 5-Minuten-Tageskurve.
- **ViCare „Erweiterte Berichte“ & Unified Hover-/Touch-Scrubbing (`energy_db.py`, `cloud_migration.py`, `energy_portal.js`, `main.py`):** Freier Zeitraum & 5 Granularitäten (`Stündlich..Jährlich`), schattiertes Außentemperatur-Band (`Min / Ø gestrichelt / Max`), Detail-Ansicht (*Gesamter Zeitraum* vs. *Chart-Ansicht*) und schwebender Live-Cursor auf allen Charts.
- **Google-Drive-Backup (`gdrive_backup.py`, `main.py`, `energy_portal.js`):** Täglicher SQLite-Hot-Snapshot + CSV-Sync um `03:30 Uhr` nach `HomeAssistant_Energy_Backup` mit Status-Anzeige, Sofort-Button & HA-Drive-Backup-Add-on-Integration.

## 1.35.4
- **Vitocal 250-A Historien-Lückenschluss ab IBN 21.09.2023 (`cloud_migration.py`, `main.py`):** Ergänzt fehlende Monate `2023-09..2026-03` exakt nach ViCare-Jahresreferenzen (VDI-2067-gewichtet) in SQLite & CSV und erzeugt Tages-Deltas für Strom & Wärme bis `2023-09-21` in `ohc_history_delta_import.tsv`.

## 1.35.2
- **Direkter `PyViCare`-Export in isolierter `.venv` (`cloud_migration.py`, `energy_db.py`, `main.py`):** Sichert `fetch_all_features()` komplett als `vicare_full_snapshot.json`, exportiert alle `day`/`week`/`month`/`year`-Arrays und Gesamtzähler nach `vicare_historie_zeitreihen.csv` und verankert alle Zeitreihen in SQLite (`vitocal_timeseries`, `vitocal_daily/monthly/yearly`) sowie der HA-Import-TSV.

## 1.35.0
- **⚡ Energie & Heizung — Solar.web-Klon (100 % lokal) & ViCare/Vitocal-Klon (`energy_db.py`, `cloud_migration.py`, `vitocal_provider.py`, `energy_portal.py`, `energy_portal.js`):**
  - 5-Knoten-Live-Energiefluss (PV 22 kWp, GEN24, BYD 20 kWh, Stromnetz, Haus mit Vitocal & Wattpilot 1/2), historische Charts (`Tag` / `Monat` / `Jahr` / `Gesamt`), konfigurierbare Stromtarif-Zeiträume (EUR-Ertrag) und automatische lokale 5-Minuten-Aufzeichnung in `/share/cloud-backup/energy_history.db`.
  - ViCare-Klon mit Kältekreis-Diagnose, COP/JAZ-Statistik, Schnellsteuerung und 1-Klick-Provider-Abstraktion für den späteren Wechsel auf lokalen USB-CAN (`open3e` / MQTT).
  - Eingebaute Export- & Migrations-APIs für Solar.web-CSVs, ViCare-Backups und `import_statistics` (HA-Langzeitstatistik).

## 1.34.2
- **Notstrom-Steuermodus auch in der Familienansicht & auf der Hausmeister-Kachel sichtbar (`caretaker.py`, `app.js`, `styles.css`, `help_registry.py`):** In der Familienansicht bleibt der aktuell gewählte Steuermodus (`🤖 Automatik`, `▶️ Normal (erzwungen)`, `🛑 Not-Standby (erzwungen)`) inkl. Erklärung in der Notstrom-Karte als schreibgeschütztes Badge sichtbar; zusätzlich zeigt die Hausmeister-Kachel auf der Startseite den aktiven Steuermodus (`⚡ 🤖 Auto` / `⚡ ▶️ Normal` / `⚡ 🛑 Not-Standby`) direkt neben dem Status-Badge an.

## 1.34.1
- **Notstrom-Trockentest auf Warmwasser-Standard `Eco` umgestellt (`notstrom.py`, `main.py`, `app.js`):** Alle 4 Presets & Standardwerte der Simulation nutzen jetzt `Eco` (`efficient`) statt `Komfort`; Komfort bleibt als Sonderfall-Test im Dropdown wählbar.
- **Hilfetext & Live-Hinweis für die 3 Notstrom-Steuermodi (`help_registry.py`, `app.js`, `styles.css`):** Eigener Hilfe-Abschnitt erklärt **`🤖 Automatik`**, **`▶️ Normal`** und **`🛑 Not-Standby`** ausführlich für UI und Offline Home KI; zusätzlich erscheint eine direkte Kurz-Erklärung unter den 3 Buttons in der Notstrom-Karte.

## 1.34.0
- **Wetter- & jahreszeitabhängige Notstrom-Prozedur (GEN24 Full-Backup + Vitocal 250-A) (`notstrom.py`, `caretaker.py`, `controllers.py`, `main.py`, `app.js`, `styles.css`):** Lokale Doppel-Erkennung (`BackupMode` + Smart Meter), 20-Sek.-Enforcement-Loop, 3 dynamische Stufen mit +10 % SoC-Hysterese, Praxis-Heizstab-Sperre ab Stufe 0 (Warmwasser `Komfort` → `Effizient`), 4.500-W-Hochlast-Alarm, Cloud-Offline-Fallback inkl. optionalem Shelly-EVU-Kontakt, 5-Min.-Netz-Rückkehr-Hysterese, Override-Steuerung und gefahrloser **Trockentest / Simulation** im Hausmeister.
- **Dauerhafter Fix für „Neu gefunden“-Geräte (`storage.py`, `main.py`, `app.js`, `styles.css`):** System-Kacheln (`Hausmeister`, `Rauchmelder`, `Home Assistant`, `Shelly Button`) werden nicht mehr fälschlich als `NEU` markiert und beim Start bereinigt; Öffnen oder Bearbeiten markiert Geräte sofort als gesehen (`POST /api/devices/{id}/seen`); *„Alle als gesehen markieren“* ist im Filter *„Neu gefunden“* immer sichtbar.
- **Hilfe, KI & Doku (`help_registry.py`, `voice.py`, `DOCS.md`, `test_offline_home.py`):** Alle Hilfetexte, Offline-/Gemini-KI (inkl. *„Ist Notstrom aktiv?“*) und Unit-Tests auf Stand **v1.34.0** aktualisiert.

## 1.33.0
- **Smarte Garagen-Aufnahmen (`recorder.py`, `app.js`, `styles.css`):** 25-Sek.-Tor-Nachweis bleibt erhalten und verlängert sich bei **BLU Garage**-Bewegung (bzw. Tor-Öffnung während BLU-Clip) dynamisch um **+20 Sek. bis max. 60 Sek.**; automatische Archiv-Hochstufung auf **`🚪🏃 Tor + Bewegung`** (`garage_door_motion`); `blu_motion` wird nach einem leeren Tor-Clip nie mehr vom 30-Sek.-Cooldown blockiert.
- **Hausmeister Garagentor-Sicherheit (`caretaker.py`):** Live-**BLU Garage**-Prüfung direkt nach der TTS-Vorwarnung bricht das automatische Schließen bei Betreten sofort (< 1 s) ab; reine leere `garage_door`-Clips werden nicht mehr als Bewegung gewertet.
- **Hilfe, KI & Doku (`help_registry.py`, `DOCS.md`, `test_offline_home.py`):** Alle Hilfetexte, KI-Wissensindex und Unit-Tests auf Stand **v1.33.0** aktualisiert.

## 1.32.0
- **Einheitliches Hilfe-Standardkonzept & Single Source of Truth (`help_registry.py`, `main.py`, `index.html`, `app.js`, `styles.css`):**
  - Neue zentrale **`help_registry.py`** + **`GET /api/help`** (mit `localStorage`-Offline-Cache) als gemeinsame Datenquelle für alle UI-Hilfen und die Offline Home KI.
  - **Einheitlicher `?`-Button in ALLEN Modals** (*Sprach-KI*, *Kamera-Aufnahmen*, *Shelly-Firmware-Center*, *Google Home Freigaben*, *Gerät bearbeiten*, *Kamera*, *Hausmeister*, *alle Gerätedetails*) inkl. dezentem **`Stand: v1.32.0`**-Stempel sowie neues **📖 Hilfe & Handbuch** mit Live-Suche im Menü.
- **Offline Home KI aktualisiert (`voice.py`, `config.py`, `ai_judge.py`, `caretaker.py`):**
  - Standardmodell einheitlich auf `gemini-3.5-flash-lite`; KI kennt jetzt Garagentore (`door_open`), Home Assistant (`ha_system`), Rauchmelder (`ha_smoke`), Hausmeister (`ha_caretaker`), BYD-Reserve & BLU TRVs und beantwortet App-Hilfe-Fragen direkt aus `help_registry.py` (online & offline).
- **Update-Absicherung (`test_offline_home.py`, `AGENTS.md`, `DOCS.md`):**
  - Automatische Wächter-Tests für Version-Sync, Vollständigkeit & KI-Abdeckung sowie verbindliche Release-Checkliste in `AGENTS.md` und aktualisierte `DOCS.md`.

## 1.31.0
- **Garage BLU Motion & Tor-Kontakte (`recorder.py`, `main.py`, `caretaker.py`, `app.js`):** Sofort-Aufnahme der Garagen-Kamera (< 1 Sek.) bei Bewegung am *BLU Garage* oder Öffnen von Garagentor 1/2, 1-Clip-Doppel-Unterdrückung und Hausmeister-Kombi-Timer („jüngste Bewegung gewinnt“).

## 1.30.1
- **Home Assistant Kachel – Hilfe (`?`) & Abschnitt D Fix:** Integrierte Inline-Bestätigung & Admin-PIN statt nativer Browser-Dialoge, aktive Aktions-Buttons und `?`-Hilfe.

## 1.30.0
- **Neue Favoriten-Kachel „Home Assistant“ (Raum Heizungskeller):** Live-Telemetrie (CPU/RAM/Disk/Temp/DB), Updates & Voll-Backups, Add-on-Steuerung, Schnellaktionen (YAML-Check, Reload, Neustart/Reboot mit Admin-PIN) und Diagnose-Logs.

## 1.26.0
- **Vitocal 16 Warmwasser-Überwachung mit HA-Hysterese & Aufheiz-Erkennung (`caretaker.py`, `main.py`, `app.js`):**
  - `vitocal_health` liest nun automatisch die echte HA-Solltemperatur (`number.e3_vitocal_ww_temperatur`, Standard `48 °C`), die Einschalt-Hysterese (`number.e3_vitocal_ww_hystereseschalter_ein`, z. B. `5,0 K`) sowie vorrangig den frischeren Tanksensor (`sensor.e3_vitocal_ww_speichertemperatur`) aus.
  - Die effektive Warnschwelle berechnet sich dynamisch als `WW-Soll − (Einschalt-Hysterese + Puffer)` (Standard: **2,0 K Puffer** → z. B. `48 − 5 − 2 = 41,0 °C`), um im normalen Hysterese-Band keine Fehlalarme zu erzeugen.
  - Neue einstellbare Parameter in *Wächter & Parameter*: **Hysterese-Puffer (K)** (`2,0 K`), **WW-Untertemp.-Karenz (Min.)** (`45 Min.`) und **Fallback-Min. ohne HA-Soll (°C)** (`40,0 °C`) inkl. live berechneter Schwellwert-Anzeige direkt am Wächter.
  - Aktives Nachheizen wird erkannt: Solange Warmwasser sichtbar steigt (`≥ 0,8 K` Fortschritt), bleibt die Meldung ruhig auf `OK` (*„Vitocal 16 lädt Warmwasser nach“*) statt Fehlalarme zu senden.

## 1.25.0
- **Variable Anwesenheits-Indikatoren pro Person**: Unter *Hausmeister → ⚙️ Wächter & Parameter* lassen sich pro aktiviertem Familienmitglied beliebige sinnvolle Indikatoren aus einem kuratierten Katalog (Wearables/Tablets/PCs, TVs & Media-Player, unkritische Raumlichter) flexibel per Checkbox an-/abwählen oder per Chip entfernen. Standard-Vorgabe: Ralf (`Fold 8` + `Watch Ultra`), Ivonne (`S23` + `Wohnzimmer TV` + `Gästezimmer TV Stick`), Marcus (`S24` + `Lichter` + `Capsule` + `PC`), Simon (`leer`).
- **60-Minuten-Lichtimpuls statt Dauer-Blockade**: Als Präsenz-Indikator genutzte Lichter halten beim Einschalten für 60 Minuten („Lebenszeichen“) – auch wenn ein Licht danach versehentlich anbleibt, wird die Heizungsabsenkung nach Ablauf nicht blockiert.
- **Vollständige Geräte-Stummschaltung (außer Sicherheit)**: Sobald ein Gerät als Anwesenheits-Indikator ausgewählt ist, erzeugt es keine Meldungen und keine Auto-Aus-Aktionen mehr in *Lichter bei Abwesenheit*, *Firmware-Updates*, *Dauerlasten*, *Batteriewarnungen* oder *Druckertinte*. Nur der elektrische/thermische Überlast- und Überhitzungsschutz (`shelly_safety`) bleibt aus Sicherheitsgründen aktiv.

## 1.24.0
- **🔕 Hausmeister-Hinweise wischen, stummschalten & archivieren (`caretaker.py`, `main.py`, `app.js`, `styles.css`):**
  - **Nach links wischen & Desktop-Menü (nur Bearbeitungsmodus):** Aktive Hinweise in *„Aktive Hinweise & Meldungen“* lassen sich per Wisch nach links aufklappen (`🔕 24 Std.`, `👁️ Bis behoben`, `📦 Archiv`) oder direkt ganz nach links durchwischen (`24 Std. stumm`). Am PC öffnet ein kleines `🔕`-Icon dieselbe Leiste.
  - **3 intelligente Modi:**
    - `24 Std. stumm`: Blendet den Hinweis für 24 Stunden aus, entfernt ihn aus dem Kachel-Zähler/Badge, aus Pushs und dem Tagesbericht.
    - `Bis behoben`: Bleibt still, bis der betroffene Wächter einmal wieder `OK` meldet, und räumt die Regel danach automatisch weg.
    - `Archivieren`: Berechnet einen stabilen Meldungs-Fingerprint (zählt laufende Minuten wie `seit 317 Min.` und Live-Messwerte heraus). Erst wenn sich die Meldung ändert (z. B. neue Update-Version `1.5.0`, weiterer offline Rauchmelder `2/6`), wacht der Hinweis automatisch wieder auf.
  - **Sicherheits-Guardrails:** Laufende **Rauchalarme** (`Kritisch`) können nie stummgeschaltet werden; andere kritische Meldungen erlauben maximal `24 Std. stumm`. Jede Eskalation auf `Kritisch` durchbricht bestehende Stummschaltungen sofort; Sicherheits-Automationen (Garagentore) laufen unabhängig weiter.
  - **📦 Stumm & Archiviert:** Neuer einklappbarer Bereich mit Restzeit/Status sowie **„↻ Aktivieren“** und **„🗑️“** zum Aufräumen.
  - Neue APIs: `POST /api/caretaker/findings/suppress`, `DELETE /api/caretaker/findings/suppress/{finding_id}`.

## 1.23.0
- **🏠 Anwesenheit mit „Lebenszeichen“-Erkennung (Hausmeister):**
  - **FRITZ!Box + devolo-WLAN zusammengeführt:** Pro Familien-Handy (Ivonne S23, Marcus S24, Ralf Fold 8, opt. Simon A56) zählen jetzt automatisch alle Home-Assistant-Tracker mit derselben MAC-Adresse – ist das Handy im devolo-WLAN statt direkt an der FRITZ!Box, gilt die Person sofort als daheim (`devolo-WLAN`).
  - **Persönliche Lebenszeichen (Standard-Haltezeit 60 Min.):**
    - **Ivonne:** Wohnzimmer-TV & Gästezimmer-/Bügelzimmer-TV (`waipu.tv Stick`, volle Erkennung ab morgen nach Android-TV-Kopplung; bis dahin WLAN-/Start-Erkennung).
    - **Marcus:** Zimmerlicht (`3× Shelly Duo RGBW GU10`), `Capsule 3 Laser` (`Google TV`) sowie Einschalt-Moment von `DESKTOP-Marcus` (kein Dauer-Online).
    - **Ralf:** `Samsung Watch Ultra` (WLAN inkl. Überbrückung der Wear-OS-Schlafphasen) & optional `Fold 8 Standort (HA-App GPS)`.
  - **Hausweite Lebenszeichen (Schutz gegen Fehl-Abwesenheit):** Google-Sprachbefehle (`google_assistant_command`) und manuelles Schalten von Lichtern/Steckdosen (Wandschalter, Offline Home App, HA-App – Automationen & Hausmeister-Aktionen selbst werden ignoriert) pausieren „Alle weg“ für die eingestellte Haltezeit.
- **Hausmeister-UI (`app.js`, `styles.css`):** Live-Checks zeigen pro Person den Erkennungsgrund (`FRITZ!Box WLAN`, `devolo-WLAN`, `💡 Zimmerlicht`, `⌚ Watch Ultra`, etc.) und bei aktivem Schutz das Haus-Lebenszeichen-Banner; im Bearbeitungsmodus lassen sich alle Indikatoren und die Haltezeit einzeln konfigurieren.

## 1.22.1
- **Garagentore schließen ohne PIN:** Haustür und Garagentor 1 & 2 laufen in Google Home jetzt als Tür/Tor (`cover.haustuer` mit `device_class: door`, `cover.garagentor_1`/`cover.garagentor_2` mit `device_class: garage`) statt als Schloss. Google fragt die Sicherheits-PIN **nur beim Öffnen** ab; „Schließe Garagentor 1“ geht ohne PIN.
- **Garagen-Sicherheitslogik (HA-Template):** Der Shelly-Impuls wird nur gesendet, wenn der Torsensor passt (Öffnen nur bei geschlossenem Tor, Schließen nur bei offenem Tor) – ein „Schließen“ kann ein geschlossenes Tor nie öffnen.
- **Haustür „Tür auf“:** Neuer Alias „Tür“ – „Hey Google, Tür auf“ bzw. „Öffne die Haustür“ (mit PIN).
- **Google Home Freigaben:** Tür-/Tor-Covers werden unter „🔒 Schlösser & Tore“ mit Badge „PIN beim Öffnen“ angezeigt; gesperrte Relais verweisen auf die neuen Covers. System-Schalter (FRITZ!Box) bekommen keinen Dauerverbraucher-Hinweis mehr.

## 1.22.0
- **🎙️ Google Home Freigaben & Sicherheits-PIN (neu, nur Bearbeitungsmodus):** Unter *App-Einstellungen* lässt sich jetzt die 4–6-stellige Google-Sicherheits-PIN (mit Anzeigen/Verbergen) setzen und per Schalter auswählen, welche Home-Assistant-Geräte an Google Home / Google Assistant freigegeben werden – inkl. Suche, Typ-/Raum-Filter und „System-Schalter anzeigen“.
- **Namen aus der App:** Die in Offline Home vergebenen Gerätenamen & Räume werden automatisch als Google-Home-`name:`/`room:` übernommen (Zuordnung per `ha_entity_id`, Shelly-MAC oder Schloss-Zuordnung); vorhandene deutsche `aliases` bleiben erhalten.
- **PIN-Schutz für Haustür & Garagentore:** Die rohen Relais `switch.hausture`, `switch.garagentor_1`, `switch.shellyplus1_cc7b5c0bde44` sind fest gesperrt (auch serverseitig) – freigegeben werden nur die PIN-geschützten Schlösser `lock.haustuer`, `lock.garagentor_1`, `lock.garagentor_2`.
- **Sicheres Speichern:** Das Add-on schreibt nur `/config/google_assistant_entities.yaml` und `/config/google_assistant_pin.yaml` (atomar), prüft danach die HA-Konfiguration (`check_config`, bei Fehler automatischer Rollback) und löst `google_assistant.reload` + `google_assistant.request_sync` aus.
- Neue API: `GET/POST /api/google-assistant/config`; Abhängigkeit `PyYAML`.

## 1.21.4
- **Hausmeister Garagen-Abend-Check + Kamera-Schutz:** Auch nach der Abend-Check-Uhrzeit löst der Wächter `Garagentor 1 & 2` jetzt nur noch aus, wenn die Garagenkamera ebenfalls mindestens 5 Min. (bzw. die eingestellte Inaktivitätszeit, falls kürzer) keine Bewegung gesehen hat; aktive Bewegung wird im Karenz-Hinweis angezeigt.
- **Hausmeister PV-Wächter (GEN24 Nacht-Standby):** Harmlose Fronius Nacht-/Schwachlicht-Meldungen (`too_little_dc_power_for_feed_in_operation`, Statuscodes `306`/`307`, `standby`/`sleeping`) werden nicht mehr als Wechselrichter-Störung gewarnt.

## 1.21.3
- **Hausmeister Bugfix (`Kamera-Inaktivität`):** Die Zeit für die Garagenkamera-Inaktivität (sowie die Abend-Check-Uhrzeit) wird jetzt beim Ändern und Speichern sauber zwischen dem Garagen-Bereich und dem `Garagentore offen`-Wächter synchronisiert und springt nicht mehr auf 20 Min. zurück. Mindestwert auf 1 Min. angeglichen; leere Zahlenfelder beim Tippen werden sauber behandelt.

## 1.21.2

- **🕒 Zuverlässige Uhrzeit-Auswahl (Stunde : Minute) im Hausmeister (`app.js`, `styles.css`):**
  - **Fix für Android-App / WebView:** Alle Uhrzeitfelder im Hausmeister (*Tagesbericht*, *Ruhezeit Start/Ende*, *Garagentor Abend-Check*) nutzen jetzt eigene native **Stunde (`00–23`) : Minute (`00–59`)**-Auswahlmenüs statt `<input type="time">` — damit lassen sich Uhrzeiten auf Samsung Fold / Android-App, Windows-App und allen Browsern sofort per Tipp sauber einstellen.
  - **Saubere Spalten bei Push-Empfängern:** Lange `notify.mobile_app_…`-Namen brechen sauber um und überlappen nicht mehr mit benachbarten Checkboxen.

## 1.21.1

- **🧹 Hausmeister-Feinschliff (`main.py`, `caretaker.py`, `app.js`):**
  - **Nur die 4 Familien-Smartphones sichtbar:** In den Hausmeister-Einstellungen unter *Anwesenheit* werden ab sofort ausschließlich **Ralf · Fold 8**, **Ivonne · S23**, **Marcus · S24** und **Simon · A56** (mit deutschem Status `🏠 Daheim` / `🚗 Unterwegs`) angezeigt — alle übrigen FRITZ!Box MAC-/Geräte-Tracker sind sauber ausgeblendet.
  - **Vitocal-Absenkung klar als „Reduzierter Betrieb“ beschriftet:** Alle Anzeigen, Meldungen und das Auswahlmenü zeigen statt technischem `sleep` jetzt direkt **`Reduzierter Betrieb (18 °C)`** (live aus `number.e3_vitocal_reduzierte_heiztemperatur` gelesen).

## 1.21.0

- **🧑‍🔧 Offline Home „Smartphone-Hausmeister“ (`caretaker.py`, `controllers.py`, `main.py`, `index.html`, `app.js`, `styles.css`):**
  - **7 Fachbereiche & 18 konfigurierbare Wächter:** Deterministische Überwachung von *Anwesenheit & Schutz*, *Garagen & Sicherheit*, *Heizung & Klima* (Vitocal 16 & BLU TRVs), *PV & BYD-Speicher* (BYD-Zelldrift Standard `120 mV`), *Gefriertruhe & Geräte* (Notfall-Wächter & Shelly Überhitzung/Überlast), *Updates & Infrastruktur* (Shelly/HA/FRITZ!Box/Pi/Drucker) sowie *Energie-Spürhund* (Wattpilot PV-Leerlauf, Schuhtrockner & Räucherkammer).
  - **Garagentor-Magnetsensoren & sichere Automatik:** Lokale Auswertung von `Garagentor 1` (Gen1 `ext_switch`) und `Garagentor 2` (Gen2 Add-On `input:100`) direkt auf den Kacheln (`🔒 Geschlossen` / `🔓 OFFEN`). Optionales Schließen (*Aus* / *Nur Push* / *Push & Schließen*) mit **Nest Mini / Home-Assistant-TTS-Vorwarnung**, erneuter **Garagen-Kamera-Bewegungsprüfung** und **60-s-Nachprüfung** ohne blinden zweiten Impuls.
  - **Familien-Anwesenheit & automatische Schonung:** Prüft konfigurierbare FRITZ!Box Smartphone-Tracker (*Ivonne S23*, *Marcus S24*, *Ralf Fold 8*, opt. *Simon A56*), schaltet vergessene Lichter nach Abwesenheits-Karenzzeit (15 Min.) ab und senkt *Vitocal 16* (`sleep` / 18 °C) + *BLU TRVs* ab 60 Min. Abwesenheit ab — inklusive sofortiger Wiederherstellung beim Heimkommen.
  - **3-Tab-Zentrale mit strengem Bearbeitungsmodus:** Übersichtliche Favoriten-Kachel & Menü-Eintrag mit Tabs für *Live-Checks*, *Berichte & Log* (Tagesbericht um 20:00 Uhr + 14-Tage-Archiv + optionales Gemini-Briefing) und *Wächter & Parameter* (strikt nur im Bearbeitungsmodus sichtbar und bedienbar; Nacht-Ruhezeit 22:00–07:00 mit Notfall-Ausnahme).

## 1.20.1

- **⚖ BYD Balancing-Nachlauf & Entladesperre-Countdown (`ha_rich.py`, `app.js`, `styles.css`):**
  - **Sofort sichtbar auf der Fronius GEN24-Kachel:** Während der 30-minütigen Nachlaufphase (`Balancing-Nachlauf (Entladesperre)`) zeigt die Kachel neben dem Ladestand **`🔒 Entladesperre`** und ein blaues Badge **`⚖ Nachlauf · noch X Min.`** (statt nur generisch „Kalibrierung“).
  - **Detail-Ansicht mit Restzeit-Balken:** Im Bereich *Kalibrierungsladung* erscheint ein blauer Info-Banner mit voraussichtlicher Endzeit, Fortschrittsbalken und Hinweis auf die anschließende automatische Freigabe; auch Live-Energiefluss, *Speicher-Schnellaktionen* und die **`?`**-Hilfe zeigen die verbleibende Sperrzeit sekundengenau (20-s-Auto-Tick).

## 1.20.0

- **🧩 Vollständiges Shelly-Update-Center für alle ~34 Shellys (`shelly_ota.py`, `shelly_cloud.py`, `ha_rich.py`, `controllers.py`, `app.js`, `styles.css`):**
  - **Alle Gerätetypen abgedeckt:** Neben *Gen1*, *Gen2/3*, *BLU Gateway* und *BLU TRVs* erfasst das Update-Center jetzt auch alle **6× Shelly Plus Smoke**, beide **Shelly Button1** (*Weiß* & *Schwarz*), sämtliche **Shelly BLU / BTHome-Sensoren** (*Door/Window*, *Motion*, *H&T*), **nur in Home Assistant vorhandene Shellys** (z. B. ausgesteckte *Plus Plug S*) sowie **Cloud-Fallback-Stände** für offline/schlafende Gen1- und Gen2-Geräte (inkl. sauberer MAC/IP-Deduplizierung).
  - **Übersichtliche 5er-Gruppierung im Modal:** Unterteilt Ergebnisse in *Verfügbare Updates*, *Aktuelle Shellys*, **💤 Batterie- / Schlafmodus** (mit Akkustand, installierter FW, Wakeup-Hinweis und bernsteinfarbenem **`⬆ FW … · Wecken`**-Badge bei ausstehenden Updates), **📶 Bluetooth-Sensoren / BLU** (`BLE-App`-Hinweis für Updates über die Shelly Smart Control App) sowie *Offline / nicht erreichbar* (mit letztem bekannten FW-Stand).
  - **Sicheres Update-Handling:** Schlafende Geräte zählen nicht fälschlich in die aktive Batch-Update-Anzahl hinein; aufgeweckte *Shelly Plus Smoke* und *Button1* lassen sich direkt über lokale HTTP/RPC-Endpunkte oder Home Assistant aktualisieren.

## 1.19.0

- **📖 Einheitliche „?“-Hilfe-Funktion in allen 10 komplexen Detail-Kacheln & Kameras (`index.html`, `styles.css`, `app.js`):**
  - **Direkt oben im Header (neben `✕`):** Ein Tipp auf **`?`** klappt direkt oben im Fenster ein kompaktes Hilfe-Panel mit 2–4 praxisnahen Blöcken und farblich hervorgehobenen **`⚠`-Warnhinweisen** auf — ohne Scrollen und **flackerfrei bei laufenden Live-Updates**.
  - **Umfangreiche Anlagen-Abdeckung:** *Fronius GEN24 & BYD HVS* (inkl. Modul-Deltas, Kalibrierung, Schnellaktionen, Flash-Schutz & PV-Reserve-Automatik), *Fronius Symo*, *Viessmann Vitocal*, *Shelly BLU TRV*, *FRITZ!Box 6591* (`gmeini-ha.duckdns.org` & Mesh), *Wattpilot*, *Bluetti Powerstation*, *RGB / RGBW2 Farblichter*, *Shelly BLU Gateway*, *Rauchmelder-Sammelkachel*, *Shelly Button1*, *Keller PC (WoL)* sowie die *Kamera-Live-Ansicht* (inkl. automatischem Ausblenden im Vollbildmodus).
  - **Aufgeräumt & für alle nutzbar:** Einfache Schalter & Drucker bleiben bewusst ohne `?`-Symbol; die Hilfe steht in allen Modi (auch im Familien-Modus) zur Verfügung und ersetzt die bisherige Fronius-Kurzanleitung ganz unten.

## 1.18.2

- **🔋 Fix für Shelly Button1 Akku- & Statusdaten aus der Shelly Cloud (`shelly_cloud.py`, `ha_rich.py`):**
  - Gen1 **Shelly Button1** (`SHBTN-1` / `SHBTN-2`) werden in `/device/all_status` jetzt auch dann zuverlässig erkannt, wenn die Cloud keinen `code`-Schlüssel mitliefert (Erkennung über `/interface/device/list`-Typindex, 6-stellige Gen1-IDs sowie Gen1-Telemetrie `bat` + `charger` + `inputs`).
  - Übernimmt für *Zuletzt aktiv* automatisch das genauere `last_time_reachable` der FRITZ!Box.

## 1.18.1

- **🧭 Aufgeräumtes Hamburger-Menü — alle Bereiche ausklappbar (`index.html`, `styles.css`, `app.js`):**
  - **Ansichten**, **Kategorien**, **Räume** und **App-Einstellungen** nutzen ab sofort alle denselben kompakten Ausklapp-Stil mit Pfeil & Zähler-Badge.
  - **Standardzustand beim Öffnen:** Nur **🧭 Ansichten** ist geöffnet; **🏷️ Kategorien**, **🏠 Räume** und **⚙️ App-Einstellungen** sind standardmäßig platzsparend eingeklappt (mit dezentem Rahmen-Highlight, falls die aktuelle Ansicht aus einem eingeklappten Bereich stammt).

## 1.18.0

- **🔥 Sammel-Kachel für alle 6 Shelly Plus Smoke Rauchmelder (automatisch in den ★ Favoriten):**
  - Alle **6 Shelly Plus Smoke** werden gebündelt als eine kompakte **Rauchmelder-Kachel** (`ha_smoke`) mit sofort erkennbarem Gesamtstatus (*Alle X OK*, *⚠ Offline*, *🪫 Batterie* oder pulsierendem *🔥 RAUCHALARM*) und niedrigstem Batteriestand (`🔋 Min. XX %`) angezeigt.
  - **Hybrid-Datenquelle (`shelly_cloud.py`, `ha_rich.py`, `controllers.py`):** Kombiniert automatisch lokale Home-Assistant-Rauchsensoren, **Shelly Cloud `/device/all_status`** (Batterie %, Alarm/Mute, Raum, Name, RSSI, letzter Check-in) und **FRITZ!Box-Tracker** – inkl. **„🔄 Aktualisieren“**-Button im Detail-Sheet.
  - Das **Detail-Sheet** listet alle 6 Melder einzeln mit Raum-Chip, farbcodiertem Batteriebalken, Status-Badge, IP, RSSI und letzter Aktivität.
- **🔘 Shelly Button1 Einzelkacheln (`shelly_button`):**
  - **Shelly Button Weiß** (`192.168.178.175`, Raum *Partykeller*, mit Live-Akkuwarnung aus Home Assistant) und **Shelly Button Schwarz** (`192.168.178.61`, Raum *Garage*) als eigene Kacheln mit Batteriestand, Schlaf-/USB-Lade-Status, letztem Tastendruck (*1×/2×/3× Kurz · Lang*) und direktem Link zur lokalen Weboberfläche.
- **🛡️ Neue Kategorie „Sicherheit & Taster“ (`safety`):**
  - Erweitert die Kategorien in Seitenleiste, Gruppenansicht, Suche und im Bearbeiten-Dialog um **🛡️ Sicherheit & Taster** (ordnet Rauchmelder & Shelly Buttons automatisch zu).

## 1.17.0

- **🎨 Neue Shelly-Farbrad- & RGBW-Lichtsteuerung (`app.js`, `styles.css`, `controllers.py`):**
  - **Dual-Mode RGB-Birnen (*Licht 2 Partykeller*, *3× RGB Marcus*, *Govee*):**
    - Neue Tab-Umschaltung **`FARBE` | `WEISS`** (schaltet bei eingeschalteter Lampe sofort den Hardware-Modus um; bei ausgeschalteter Lampe bleibt sie aus bis zur Farb-/Weißwahl).
    - **Interaktives HSV-Farbrad** (exakte Shelly-Farborientierung) & **Weißtemperatur-Rad** (*Warm ↔ Neutral ↔ Kalt*) per Finger oder Maus direkt ziehbar – **live mitwandernd (~180 ms)** ohne Scroll-Konflikte oder Flackern!
    - Runder **Power-Button (`⏻`)** mit Leuchtring, Farbvorschau-Quadrat, Live-Wattzahl, die **4 klassischen Shelly-Buttons** (*Rot · Grün · Blau · Gelb*) bzw. *Warm · Weiß · Kalt*, getrennte Farb-/Weiß-Helligkeit und ausklappbare **Effekte**.
  - **RGBW2 (*Bar LED RGBW*):**
    - Direktes Farbrad ohne Modus-Tab, **Farb-Helligkeit (`0–100 %`, inkl. `0 %`!)**, separater **Weiß-Kanal (`0–100 %`)** sowie 2 atomare 1-Klick-Buttons **„☀️ Nur Weiß“** (`RGB 0 %, Weiß 100 %`) und **„🎨 Nur Farbe“** (`Weiß 0 %`).
  - **🔗 1-Klick-Raum-Sync:** Bei 2+ RGB-Lampen im selben Raum (z. B. *3× RGB im Raum Marcus*) überträgt **„Auf alle X RGB im Raum anwenden“** Modus, Farbe/Weißtemperatur und Helligkeit auf einen Tipp auf alle Lampen im Raum.

## 1.16.0

- **⚙️ Aufgeräumtes Hamburger-Menü mit Untermenü „App-Einstellungen“ (`index.html`, `styles.css`, `app.js`):**
  - **Design** (*Dunkel / Hell*), **Schriftgröße** (*Klein / Mittel / Groß*), **Shelly-Updates**, **Android-/Windows-App** und **Server-Adresse ändern** sind ab sofort in einem kompakten, ausklappbaren Untermenü **„⚙️ App-Einstellungen“** am unteren Rand gebündelt (standardmäßig eingeklappt → deutlich mehr Platz für *Ansichten*, *Kategorien* & *Räume*!).
  - Verfügbare Shelly-Firmware-Updates werden als Badge auch direkt auf der eingeklappten **App-Einstellungen**-Zeile angezeigt; beim Schließen des Menüs klappt das Untermenü automatisch wieder ordentlich ein.

## 1.15.1

- **🟢 Grüner `● AN`-Schalter für Push-Benachrichtigung (`app.js`, `byd-speicher-steuerung-card.js`):** Der aktive Schalter **„🔔 Push-Benachrichtigung“** leuchtet jetzt im selben Smaragdgrün (`● AN`) wie die *Dynamische Notstromreserve* (in Offline Home Control & Keller Zentrale).
- **⚡ `aiortc` Cold-Start-Vorwärmung (`recorder.py`):** Lädt `aiortc` beim Start im Hintergrund vor, sodass selbst die allererste Kamera-Aufnahme nach einem Neustart sofort in ~1,2 s startet.

## 1.15.0

- **🔔 Push-Benachrichtigung für die PV-Reserve-Automatik (`soc_automation.py`, `controllers.py`, `app.js`, `byd-speicher-steuerung-card.js`):**
  - Sendet automatisch eine verständliche Handy-Push-Meldung (`notify.mobile_app_z_fold_8_ralf`) mit Ziel-Prozent, Reserve in kWh und konkreter Begründung (*„Der Speicher wurde von 70 % auf 50 % (10,2 kWh Reserve) gestellt, weil die PV-Prognose für Morgen … kWh bei ~… kWh Bedarf erwartet“*), sobald die Automatik den BYD-Speicher umstellt (sowie bei manuellem *„Jetzt prüfen & anwenden“* zum sofortigen Testen).
  - Neuer Ein-/Ausschalter **„🔔 Push-Benachrichtigung“** direkt in der **PV-Reserve-Automatik**-Kachel – sowohl in **Offline Home Control** (Fronius GEN24) als auch in der **Keller Zentrale** (`BYD HVS Analyse`).

## 1.14.0

- **⚡ Turbo-Kamera-Aufnahmen & Google-Nest-Vorlauf-Clips (Pre-Roll):**
  - **Option 1 – Automatische Nest-Vorlauf-Clips (Pre-Roll):** Sobald ein Nest-Ereignis (*Klingeln*, *Person*, *Bewegung*) eingeht, archiviert Offline Home Control zusätzlich den originalen Google-Nest-Event-MP4-Clip über `/api/nest/event_media` (inkl. Kameravorlauf ab dem ersten Schritt ins Bild, z. B. an der *Haustüre*), eindeutig gekennzeichnet mit dem Badge **`Vorlauf`** in der Aufnahmen-Liste und gegen Doppel-Events dedupliziert.
  - **Option 2 – Deutlich schnellerer WebRTC-Aufnahmestart (beide Kameras):**
    - Beim Start werden Kamera-`device_id`-Zuordnungen und `camera/webrtc/get_client_config` vorgewärmt und gecacht.
    - `nest_event` löst nun über `device_id` sofort für **beide** Kameras (*Haustüre* & *Garage Camera*) aus, ohne auf das spätere `state_changed`-Event zu warten.
    - WebSocket-Verbindung und WebRTC-Offer laufen parallel; das ICE-Gathering bricht kurz nach dem ersten `srflx`-Kandidaten (max. 0,9 s statt 3,0 s) ab – spart ~3–5 Sekunden beim Aufnahmestart.

## 1.13.2

- **PV-Reserve-Automatik Statussymbol (`app.js`, `styles.css`, `byd-speicher-steuerung-card.js`):**
  - Zeigt im Kopf der **PV-Reserve-Automatik** jetzt ein deutliches Status-Badge mit leuchtendem Statuspunkt an: **🟢 `Automatik aktiv · 06:00 & 17:00`** (grün, pulsierend), **🟡 `Pausiert · Kalibrierung`** (bei aktiver BYD-Kalibrierung) oder **⚪ `Automatik aus`** (deaktiviert) – inkl. farblich passendem `● AN`-Schalter und grünem Kartenrahmen bei aktiver Automatik (Dark & Light Mode).

## 1.13.1

- **Vitocal Tages-Strom & dynamischer Wintervergleich (`ha_rich.py`, `vitocal_history.py`, `app.js`):**
  - **Stromverbrauch heute:** Bevorzugt ab sofort den zuverlässigen lokalen Smart-Meter-Tageszähler (`sensor.e3_vitocal_16_vitocal_energie_heute` bzw. `*_strom_tag_lokal`, ohne Verwechslung mit `*_warmeenergie_heute`) statt des oft bei `0 kWh` hängenden ViCare-Tagesstrom-Sensors (Fallback bleibt aktiv).
  - **Dynamischer Wintervergleich:** Schaltet ab jedem **1. Dezember** automatisch auf den aktuellen Winter vs. Vorwinter weiter (`25/26 vs. 26/27` → `26/27 vs. 27/28` usw.) und entfernt alle statischen Saison-Fallback-Texte in UI und Backend.
  - **Tages-COP nach Mitternacht:** Verhindert eine `COP 0`-Anzeige direkt nach dem Tageswechsel, solange der neue Tag noch keine auswertbare Wärmeerzeugung hat.

## 1.13.0

- **🔍 Blitzschnelle Live-Suche im Header (`Strg+F` / `/`):**
  - Kompaktes Lupen-Symbol oben im Header (im Ruhezustand ohne zusätzlichen Platzbedarf) öffnet eine Live-Suchleiste über **alle** Räume hinweg.
  - Filtert sofort beim Tippen nach **Gerätename**, **Raum**, **IP-Adresse** (z. B. `.128`), **Hersteller/Modell**, **Kategorie** sowie **Status** (`offline`, `aktiv`, `favorit`) inkl. Treffer-Zähler und `Esc`-Schließen.
- **🗂️ Automatische Kategorien & Gruppierung:**
  - 7 smarte Kategorien: **💡 Licht**, **🔌 Schalter & Tore**, **🌡️ Heizung & Klima**, **☀️ Energie & Laden**, **📷 Kameras**, **🌐 Netzwerk & Gateways** und **🖥️ Medien, PC & Drucker**.
  - Eigener Bereich **„Kategorien“** im Hamburger-Menü, horizontal wischbare **Kategorie-Filter-Chips** in *„Alle Geräte“* sowie neuer Umschalter **„🗂️ Gruppiert“** (inkl. **„Alle Lichter aus“**-Button pro aktiver Gruppe).
  - Im Bearbeitungsmodus kann die Kategorie pro Gerät bei Bedarf jederzeit manuell überschrieben werden (`Gerät bearbeiten → Kategorie`).

## 1.12.0

- **🔥 Aufgewertete Shelly-BLU-TRV-Heizkörper-Kacheln (*Partykeller* & *Toilette EG*):**
  - **Hauptkachel:** Zeigt neben Ist-/Soll-Temperatur jetzt live **Ventilstellung (%)**, **`🚀 Boost`**-Badge, **`🪟 Fenster offen`**-Warnung (Toilette EG) und **`🔒`** bei aktiver Tastensperre.
  - **4-Kachel Live-Übersicht & Schnell-Modi:** Live-Status für Raum-/Extern-Temperatur, Ventilstellung, Batterie & Funksignal sowie verknüpften Raumsensor + 1-Klick-Temperatur-Presets (**❄️ 8° · 🌙 16° · 🍃 18° · 🏠 21° · 🔥 23°**).
  - **🚀 Lokaler Boost-Modus (100 % Ventilöffnung):** Start/Stopp für **15 / 30 / 60 Min.** direkt über lokales BLU-Gateway-RPC (`TRV.SetBoost` / `TRV.ClearBoost`) mit Live-Ventilbalken & Restzeitanzeige.
  - **🔗 Verknüpfte Sensoren & Automatik:** Zeigt direkt in der Heizkörper-Kachel den zugehörigen Raum-/Fenstersensor (*Blue HT Kellerbar* bzw. *Fenster WC EG*) inkl. Ein/Aus-Schalter für die passende Home-Assistant-Automation.
  - **⚙️ Ausklappbare Geräteeinstellungen (100 % lokal per RPC):** Tastensperre (Kindersicherung), Leisemodus, Energiesparmodus, Verkalkungsschutz, Auto-Kalibrierung, Display drehen (180°), Ventil-Kalibrierung mit Sicherheitsabfrage sowie TRV-Fehlerdiagnose.

## 1.11.4

- **Server-Adresse ändern nur im Bearbeitungsmodus:** Der Menüpunkt **„⚙️ Server-Adresse ändern“** in der Android- und Windows-App (sowie `F9` / `Strg+,` in `OfflineHome.exe` bei verbundener App) ist ab sofort geschützt und nur noch im entsperrten **Bearbeitungsmodus** sichtbar bzw. nutzbar. Auf der Offline-Fehlerseite bleibt die Einstellung weiterhin direkt zugänglich.

## 1.11.3

- **Shelly BLU Door/Window Lichtstärke-Erkennung (`shelly_blu.py`):** Erkennt neben `Beleuchtungsstärke` jetzt auch die deutsche BTHome-Variante `Lichtstärke` (`*_lichtstarke`) neuerer Shelly-BLU-Sensoren – dadurch wird beim *Fenster WC EG* sowohl der saubere Name (ohne Suffix `Lichtstärke`) als auch der Live-Lux-Wert (`0 lx` usw.) angezeigt.

## 1.11.2

- **💻 Eigenständige Windows-Desktop-App (`OfflineHome.exe`, 64-Bit portabel):**
  - Native Windows-App auf Basis von Microsoft Edge WebView2 – ohne Browser-Leiste, mit eigenem Offline-Home-Icon für Desktop & Taskleiste, dunkler Windows-Titelleiste und automatischer Speicherung von Fenstergröße & Server-Adresse (`%APPDATA%\OfflineHome\config.json`).
  - Direkter 1-Klick-Download im Hamburger-Menü (**„💻 Windows-App (.exe) herunterladen“** bzw. `/download/OfflineHome.exe`).
  - Integrierte Desktop-Bridge (`window.OfflineHomeDesktop`), deutsche Offline-Fehlerseite bei fehlender Verbindung, lokale Mikrofon-Freigabe sowie praktische Tastenkürzel (`F5` Neu laden, `F9` / `Strg+,` Server-Adresse ändern, `F11` Vollbild).

## 1.11.1

- **Bugfix HA-States-Format (`Shelly-Firmware-Center` & BLU-Sensoren):** Verarbeitet die Home-Assistant-`/states`-Liste jetzt korrekt sowohl als Liste als auch als Mapping – dadurch werden alle BTHome-Sensoren inkl. Batterie-Warnungen im BLU Gateway sowie der komplette Shelly-Firmware-Check sauber geladen. Außerdem wird die WLAN-Signalstärke (`RSSI`) des BLU Gateways direkt mit angezeigt.

## 1.11.0

- **📡 Shelly BLU Gateway Gen3 Übersichtskachel & echte Offline-BLU-TRV-Steuerung:**
  - Lokaler BLU-Gateway-RPC-Client (`BluTrv.Call` / `TRV.SetTarget`): Deine **Shelly BLU TRVs** (*Partykeller* & *Toilette EG*) lassen sich jetzt **100 % lokal über das BLU Gateway** auslesen und regeln – auch wenn Home Assistant offline ist (`📡 Lokal`-Badge).
  - Neue **BLU-Gateway-Übersichtskachel:** Zeigt Online-Status, Firmware, WLAN-Signal, alle gekoppelten BLU TRVs (antippbar zum Direktaufruf), alle BTHome/BLU-Sensoren inkl. Live-Messwerten & roten **Batterie-Warnungen** (≤ 20 %) sowie Neustart-Button.
- **🔄 Shelly-Firmware-Center & „Alle Shellys updaten“ im Hamburger-Menü:**
  - Prüft alle Shellys (**Gen1**, **Gen2/Gen3**, **BLU Gateway** und **BLU TRVs**) lokal auf verfügbare **Stable**-Updates (`GET /api/shelly/firmware`, `POST /api/shelly/firmware/check`, `POST /api/shelly/firmware/update`).
  - **In jeder Shelly-Kachel:** Anzeige der installierten Firmware-Version + direkter Einzel-Update-Button mit Sicherheitsabfrage.
  - **Im Hamburger-Menü (`🔄 Shelly-Updates`):** Zähler-Badge bei verfügbaren Updates, sichere Checkbox-Auswahl (Geräte mit Schaltschutz standardmäßig abgewählt & markiert) und gestaffelte Updates in 2er-Wellen (BLU TRVs immer vor BLU Gateway).
- **Fronius Symo Fix:** BYD-HVS-Diagnose und Kalibrierung werden bei Multi-Wechselrichter-Anlagen nur noch am Hybrid-GEN24 (mit Speicher) angezeigt, nicht mehr am String-Symo.

## 1.10.4

- **Bugfix BYD-Steuerungskarte (Keller Zentrale):** Klick-Handler sauber per `shadowRoot.addEventListener("click", ...)` gebunden, sodass alle Buttons (*Entladesperre*, *Notstrom-Mindestreserve*, *Min-/Max-SoC*, *An/Aus* & *Max. Winter-Notstromreserve*) sofort reagieren.
- **📖 Ausklappbare Kurzanleitung:** Direkt in der **BYD HVS Analyse** (Keller Zentrale) sowie in der **Fronius GEN24**-Kachel in Offline Home Control eingebaut – erklärt kompakt *Speicher-Schnellaktionen*, *BYD Ladebereich (GEN24)* und *PV-Reserve-Automatik*.

## 1.10.3

- **Multi-Wechselrichter-Fix (`sensor.fronius_gen24_byd_steuerung`):** Wählt bei mehreren Fronius-Wechselrichtern (z. B. GEN24 + Symo) gezielt den Hybrid-Wechselrichter mit BYD-Speicher aus, sodass Min-/Max-SoC und PV-Reserve-Automatik in der Keller Zentrale zuverlässig die Live-Werte des GEN24 anzeigen.

## 1.10.2

- **🔋 BYD Speicher-Steuerung & PV-Reserve-Automatik direkt in Home Assistant (Keller Zentrale):**
  - Veröffentlicht den Live-Status des Fronius GEN24 Ladebereichs & der PV-Reserve-Automatik automatisch als `sensor.fronius_gen24_byd_steuerung` in Home Assistant (inkl. automatischer Wiederherstellung nach HA-Neustarts).
  - Neue Home-Assistant-Event-Bridge (`offline_home_control`): Änderungen aus der Keller Zentrale (Min/Max SoC speichern, PV-Reserve-Automatik umschalten/ausführen) werden sicher über Home Assistant an das Add-on geleitet und bleiben 100 % synchron mit Offline Home Control.
  - Installiert automatisch die neue Custom Lovelace Card `byd-speicher-steuerung-card.js` nach `/config/www` (*Speicher-Schnellaktionen*, *BYD Ladebereich GEN24* & *PV-Reserve-Automatik*).

## 1.10.1

- **📊 Automatisches ViCare-Langzeitarchiv & Wintervergleich für Viessmann Vitocal:**
  - Liest die bereits in Home Assistant zwischengespeicherten ViCare-Diagnosedaten (0 zusätzliche Cloud-Abrufe) und archiviert alle Monats- und Jahreswerte (Strom Heizung/Warmwasser, erzeugte Wärme, Monats-COP, Heizstab-kWh, JAZ) dauerhaft und verlustfrei in `/data/vitocal_history.json` — so bleibt auch **Dezember 2025** und der komplette **Winter 25/26** nach dem Jahreswechsel dauerhaft erhalten.
  - Veröffentlicht das Archiv automatisch als Home-Assistant-Entität `sensor.vitocal_vicare_archiv` (inkl. automatischer Wiederherstellung nach HA-Neustarts) für interaktive Auswertungen in der Keller Zentrale.
  - **Vitocal-Detail-Sheet in Offline Home:** Neuer ausklappbarer Bereich **„📊 Monats- & Wintervergleich (ViCare)“** mit Tabs für **❄️ Winter 25/26 vs. 26/27**, **📅 Jahresvergleich (inkl. Heizstab & JAZ)** und **📈 Monats-Archiv** sowie manuellem Aktualisieren-Button (`GET /api/vitocal/history`, `POST /api/vitocal/history/sync`) — auch vollständig offline lesbar.

## 1.10.0

- **🤖 Dynamische PV-Reserve-Automatik für Fronius GEN24 & BYD HVS (20,48 kWh):**
  - Berechnet automatisch den optimalen BYD-Mindest-SoC zwischen **5 %** und deiner frei wählbaren **Winter-Notstromreserve (`40 / 50 / 60 / 70 / 80 %`, Standard `70 %` ≈ 14,3 kWh)** aus allen aktiven Forecast.Solar-Dachflächen (*Heute* / *Morgen*) und deinem bereinigten 3-Tage-Basisverbrauch (Vitocal Wärmepumpe + Haushalt, **ohne** Wattpilot-Autoladung).
  - **GEN24-Flash-Schutz:** Läuft automatisch maximal 2× pro Tag (**06:00 Uhr** nach Prognose *Heute*, **17:00 Uhr** nach Prognose *Morgen*) und schreibt nur dann an den GEN24, wenn sich der Ziel-Min-SoC tatsächlich ändert; pausiert automatisch während aktiver BYD-Kalibrierung.
  - **Direkt in der GEN24-Kachel:** Ein/Aus-Schalter, Winter-Reserve-Presets, Live-KPIs (*PV Heute*, *PV Morgen*, *Ø Basislast*), transparente Ziel-Berechnung, `▶ Jetzt prüfen & anwenden`-Button sowie `🤖`-Status-Badge auf der Hauptkachel.
- **UI-Feinschliff:** Die `−5 %` / `+5 %`-Stepper-Buttons für Min-/Max-SoC sind jetzt sauber horizontal im App-Design (Dark & Light) gestylt.

## 1.9.9

- **Fronius GEN24 BYD Min-/Max-SoC lokal anzeigen & ändern (100 % offline):**
  - Neuer lokaler GEN24-Web-API-Client (`/api/config/batteries` mit automatischer MD5/SHA-256-Erkennung über `X-WWW-Authenticate` Digest Auth) – funktioniert vollständig lokal im LAN auch ohne Home Assistant.
  - Neue sichere Add-on-Optionen `fronius_web_user` (`technician` / `customer`) und `fronius_web_password` (maskiert in der HA-Add-on-Konfiguration, niemals im Frontend sichtbar).
  - **GEN24-Kachel & Detail-Sheet:** Kompakter Ladebereichs-Badge (`🔋 40–100 %` / `🔋 Auto`) auf der Kachel, visuelle SoC-Bereichsleiste mit aktuellem BYD-Ladestand, Umschaltung **Manuell / Automatisch**, 5-%-Stepper + Schnell-Presets für **Min SoC (5–95 %)** und **Max SoC (10–100 %)**, expliziter **„💾 Am GEN24 speichern“**-Button mit Sicherheitsabfrage (schont den Wechselrichter-Speicher) und automatische Schutzsperre während aktiver BYD-Kalibrierung.

## 1.9.8

- **FRITZ!Box ausklappbare Mesh-Übersicht (mit eigenen Offline-Home-Gerätenamen):**
  - Neue ausklappbare **🌐 Mesh-Übersicht** direkt in der FRITZ!Box-Kachel im FRITZ!Box-Baum-Design: Mesh Master, alle FRITZ!Repeater / FRITZ!Powerline (inkl. CPU-Temperatur, sofern vorhanden) sowie weitere Heimnetz-Geräte.
  - Automatische Zuordnung zu deinen eigenen Gerätenamen & Räumen aus Offline Home Control (sofort live nach Umbenennungen), Filter-Buttons (*Alle*, *Meine Geräte*, *WLAN*, *LAN*), Verbindungs-Badges (`WLAN`, `LAN`, `PLC`, `Gast`) und direkter Sprung in die Gerätekachel beim Antippen.
- **FRITZ!Box Telefonie & Freigaben verfeinert:**
  - Einzelnummer-Rufsperre (`call_deflection_0`) aus der Ansicht entfernt.
  - **Rufsperre: Anonyme Anrufer** klar benannt inkl. Statusbeschreibung & Bestätigungsdialog.
  - **HTTPS-Portfreigabe** zeigt jetzt automatisch den externen Host (`gmeini-ha.duckdns.org` → internes Ziel) und eine deutliche Sicherheitsabfrage vor dem Sperren/Aktivieren.

## 1.9.7

- **Fix Shelly Color Bulb (`SHCB-1`) Lichteffekte:** `SHCB-1` unterstützt (genau wie der `SHRGBW2`) in der Shelly-Gen1-Firmware nur die Effekte `0–3` (*Aus, Meteor, Übergang, Blitz*). Der nicht unterstützte Effekt „Atem“ (`effect=4`, nur alte `SHBLB-1`), der HTTP 400 auslöste, wird jetzt sauber ausgeblendet und backendseitig abgefangen; zudem schaltet `set_effect` Farblampen bei aktivem Effekt automatisch in den Farbmodus.

## 1.9.6

- **Kamera- & Aufnahmen-Vollbildansicht (Edge-to-Edge):**
  - Echte Vollbildansicht für Live-Kameras und gespeicherte Aufnahmen (funktioniert zuverlässig in der Android-APK, PWA und am Desktop) über den `⛶ Vollbild`-Button, das Vollbild-Icon oben rechts im Videobild oder per **Doppeltipp aufs Kamerabild**.
  - Im Vollbild: Einmal tippen blendet Bedienelemente aus/ein, **`⤢` Einpassen / Ausfüllen** schaltet randloses Zoomen um, und die Android-Zurück-Taste / `Esc` verlässt sauber zuerst den Vollbildmodus.

## 1.9.5

- **Viessmann E3 Vitocal 16 Komplett-Ausbau:**
  - Hauptkachel mit Live-Status-Badge (`● Kompressor aktiv`, `🔥 WW-Boost`, `❄ Frostschutz`, `Standby`), Vorlauf- & Warmwasser-Temperatur sowie Live-Leistung / Tages-COP.
  - Detail-Sheet mit 4-Knoten-Live-Status (Kompressor el./th., Effizienz COP/JAZ, Hydraulik mit farbcodiertem Systemdruck/Volumenstrom/Pumpe, Tagesbilanz Strom/Wärme), Heizprogramm-Presets (`Komfort` / `Normal` / `Reduziert`), Betriebsart (`Heizen` / `Standby`), direkten Steppern für alle 3 Soll-Stufen, aufklappbarem Heizkurven-Feintuning (Steigung & Niveau), Warmwasser-Betriebsart (`Effizient` / `Komfort` / `Aus`), WW-Boost Start & Abbruch sowie Diagnose-KPIs (Pufferspeicher, Kompressor- & Heizstab-Stunden/Starts).
- **FRITZ!Box 6591 Cable Komplett-Ausbau:**
  - Hauptkachel mit `● Online` / `📶 Gast-WLAN AN` / `⬆ FRITZ!OS Update`-Badge, Live-Download-/Upload-Durchsatz und CPU-Temperatur.
  - Detail-Sheet mit 4-Knoten-Status (WAN & Betriebszeit, Live-Traffic, Leitungssync Mbit/s, CPU-Temp & GB-Zähler), WLAN-Zentrale mit direktem **Gast-WLAN QR-Code** (über sicheren HA-Image-Proxy `/api/devices/{id}/guest-wifi-qr`), Haupt-WLAN 2,4 GHz & 5 GHz (mit Bestätigung beim Ausschalten), Wartungsaktionen (`🔄 Neu verbinden`, `⚠ FRITZ!Box neu starten` mit Sicherheitsabfrage), externer IPv4, FRITZ!OS-Status sowie Rufumleitungen & HTTPS-Portfreigabe.

## 1.9.4

- **Wischgeste Rechts/Links für Ansichts- & Raumwechsel (voll rotierend ohne Anschlag):** Einfach im Hauptbereich nach links oder rechts wischen, um flüssig durch **★ Favoriten**, **Alle Geräte** und alle **Räume** (z. B. *Heizungskeller → Kellerflur → Marcus → Partykeller → …*) endlos durchzurotieren – mit sanfter Gleit-Animation, haptischem Feedback, Android-Rand-Schutz (für System-Zurückgeste) und Konfliktschutz für vertikales Scrollen, Energiescrollleiste & Drag-&-Drop-Sortierung.

## 1.9.3

- **Fronius GEN24 Live-Diagnose, BYD HVS Status & Kalibrierungs-Steuerung:**
  - Lokale Fronius Solar API erweitert um MPPT String 1 & 2 (Leistung, Spannung, Strom), AC-Frequenz, Wechselrichter-Status/Fehlercode sowie Speicher-DC-Spannung, Batterietemperatur & Zellstatus (vollständig fehlertolerant & offline-fähig).
  - Optionale Home-Assistant-Bridge für BYD HVS Turm 1 & 2 (SOH, SOC-Diagnose, farbcodierte Modul-Deltas M4–M1, Max-/Min-Zellspannung, Balancing-Zähler & Fehlerstatus).
  - Direkte Steuerung von BYD-3-Stufen-Kalibrierungsladung (`▶ Kalibrierung starten` mit Bestätigung / `⏹ Sofort stoppen`, monatliche Automatik, letzte Vollladung), **Entladesperre (Akku halten)** (mit Sperrschutz während aktiver Kalibrierung) und **Notstrom-Mindestreserve-Presets (5 % / 20 % / 50 %)**.
  - Kompakte Fronius-Hauptkachel mit PV-Leistung, BYD-SOC + Lade-/Entladefluss (`42 % · +3,0 kW`), `⚡ Kalibrierung`-Badge sowie 4-Knoten-Live-Energiefluss im Detail-Sheet (Dark & Light Mode).

## 1.9.2

- **Keller PC 3-Zustands-Anzeige (`🟢 Online · An` / `🌙 Standby` / `Aus`):**
  - Erkennt jetzt automatisch, ob der Keller PC im **Standby** oder komplett **aus (heruntergefahren)** ist – sowohl über einen optionalen HA-Status-Sensor (`sensor.keller_pc_status`) als auch automatisch über die Zeitstempel von `button.keller_pc_standby` vs. `button.keller_pc_herunterfahren` & `switch.keller_pc`.
  - Im **Standby** wird die Kachel deutlich mit eigenem warm-gelbem Mond-Akzent (**`🌙 Standby`**) hervorgehoben, im ausgeschalteten Zustand neutral grau (**`Aus`**).

## 1.9.1

- **Keller PC „Herunterfahren“-Button mit gestochen scharfem SVG-Power-Symbol:** Ersetzt das auf Android nicht dargestellte Unicode-Zeichen (`U+23FB`) durch ein natives Inline-SVG-Powerbutton-Icon.

## 1.9.0

- **Keller PC Kachel (Raum „Partykeller“) mit Wake-on-LAN, Standby & Herunterfahren (`ha_pc`):**
  - Erkennt automatisch Wake-on-LAN-Rechner wie `switch.keller_pc` samt `button.keller_pc_standby` sowie optional `button.keller_pc_shutdown` / `rest_command.keller_pc_shutdown` / `shell_command.keller_pc_shutdown` und legt automatisch die Kachel **„Keller PC“** im Raum **„Partykeller“** an.
  - **Steuerungs-Dialog:** Live-Status (*Online / An* vs. *Standby / Aus*), **⚡ Aufwecken (WoL)** (über Home Assistant + lokales UDP-Magic-Packet), **🌙 Standby** und **⏻ Herunterfahren** (mit Sicherheitsabfrage).
  - **Schaltschutz & KI-Sprachsteuerung:** Unterstützt `Normal` / `Bestätigen` / `Nur Messen` sowie Sprachbefehle wie *„Keller PC aufwecken“*, *„Keller PC in Standby“* und *„Keller PC herunterfahren“*.

## 1.8.10

- **Shelly RGBW2 Lichteffekte bereinigt (kein HTTP-400 bei „Atem“):**
  - Da Shelly RGBW2 (Gen1) per Firmware nur die Effekte `0–3` (*Aus*, *Meteor*, *Übergang*, *Blitz*) unterstützt – im Gegensatz zu Shelly Bulb (`0–4` inkl. *Atem*) –, wird der nicht unterstützte Button **Atem** bei RGBW2-Geräten jetzt automatisch ausgeblendet und im Backend sauber validiert.
  - Doppelten Präfix *„Steuerung fehlgeschlagen: Steuerung fehlgeschlagen:“* in Fehler-Toasts bereinigt.

## 1.8.9

- **Bluetti Einschaltverzögerung & Sprachsteuerung behoben (kein „Geräte lokal nicht erreichbar“ mehr):**
  - Für `ha_powerstation` (Bluetti Elite 200 V2) gilt jetzt wie bei den Shelly BLU TRVs das **30-Sekunden-Timeout mit 2,5-Sekunden-Sofortantwort und Hintergrund-Zustellung**, sodass träge Bluetooth-/Cloud-Schaltbefehle sauber ankommen, ohne dass App oder KI-Sprachsteuerung fälschlich „nicht erreichbar“ melden.
  - Sprachbefehle wie *„Bluetti DC einschalten“* / *„Bluetti AC ausschalten“* funktionieren jetzt sowohl über Gemini KI (inkl. automatischer `on`-Übernahme aus dem Aktionsobjekt) als auch direkt über den Offline-Parser unter Beachtung des AC-/DC-Schaltschutzes.

## 1.8.8

- **Bluetti Powerstation: Getrennter Schaltschutz (`Normal` / `Bestätigen` / `Nur Messen`) für AC (230 V) und DC (12 V / USB):**
  - Im Bearbeiten-Dialog der Bluetti (und per Direktlink im Bluetti-Detail-Dialog im Bearbeitungsmodus) lässt sich der Schaltschutz jetzt unabhängig für **AC-Steckdosen (230 V)** und **DC-Ausgänge (12 V / USB)** zwischen *Normal*, *Bestätigen* und *Nur Messen* einstellen.
  - **Bestätigen (`🛡️`):** Fragt vor jedem Ein-/Ausschalten des jeweiligen Ausgangs explizit mit aktueller Leistungsangabe nach.
  - **Nur Messen (`🔒`):** Sperrt den Ausgang im UI, in der REST-API (HTTP 403) und in der KI-Sprachsteuerung – ideal für USV-Verbraucher am AC-Ausgang.

## 1.8.7

- **Fronius Wattpilot: Echte Lademenge statt verzerrtem Tageszähler & einstellbare Next-Trip-Abfahrtszeit:**
  - **Plausible Lademenge (`Aktuelle Ladung` / `Letzte Ladung` & `Gesamt geladen`):** Verwendet jetzt direkt die Hardware-Zähler des Wattpilot (`connection_charged` und `totally_charged`) statt der Home-Assistant-Riemann-Summe (`energie_heute`), die nach einem Router-Neustart künstlich zu hoch springen konnte.
  - **Next Trip Abfahrtszeit & Ziel-Energie:** Im Wattpilot-Detail-Dialog lässt sich jetzt direkt eine **Abfahrtszeit (`HH:MM`)** über den HA-Dienst `wattpilot.set_next_trip` sowie die **Ziel-Energiemenge in kWh** (`−` / `+` in 5-kWh-Schritten) einstellen – auch per KI-Sprachsteuerung.
  - **Deutsche Statusanzeige** (*Lädt*, *Bereit*, *Fertig*, *Wartet auf Auto*) und Schutz der Zeitauswahl vor Hintergrund-Aktualisierungen.

## 1.8.6

- **Klare Temperatur-Anzeige bei der Viessmann Vitocal Wärmepumpe (Vorlauf statt irreführendem „Aktuell: 32,3 °C“):**
  - Da die Viessmann ViCare-Integration bei witterungsgeführten Wärmepumpen ohne Raumthermostat die Heizkreis-**Vorlauftemperatur** (`32,3 °C`) im Feld `current_temperature` liefert, wird diese jetzt sauber als **`Vorlauf: 32,3 °C`** unter **`Heizkurve (Soll)`** (inkl. aktivem Programm wie *Automatik · Reduziert* und korrekter `1 °C`-Schrittweite) statt als scheinbare Raumtemperatur angezeigt.
  - Exakte Zuordnung der Heizkreis-**Vorlauftemperatur** (ohne Verwechslung mit Kessel-/Primärkreis-Vorlauf), zusätzliche **Rücklauftemperatur**-KPI sowie deutsches Dezimalkomma bei allen Temperaturwerten (`43,3 °C`).
  - Auch die KI-Sprachsteuerung unterscheidet jetzt sauber zwischen Raumtemperatur (`current_temp`), Vorlauf (`flow_temp`) und Rücklauf (`return_temp`).

## 1.8.5

- **Kompakte, dauerhaft fixierte Energie- & Außentemperatur-Statuszeile im Header:**
  - Die Statuszeile (`☀️ PV`, `🏠 Haus`, `🔌 Netz`, `🔋 Akku`, `🌡️ Außen`) sitzt jetzt direkt im fixierten oberen Kopfbereich (`sticky`), sodass PV-Werte, Akkustand und Vitocal-Außentemperatur auch beim Scrollen durch die Kacheln immer im Blick bleiben.
  - Ultra-kompaktes, einzeiliges Pill-Design ohne umschließende Box (auf schmalen Displays horizontal wischbar) — der fixierte Bereich bleibt angenehm flach und spart insgesamt sogar vertikale Bildschirmhöhe für mehr sichtbare Gerätekacheln.

## 1.8.4

- **Fix für Shelly BLU TRV (Bluetooth-Thermostate) ohne „Geräte lokal nicht erreichbar“-Timeout:**
  - Für `ha_climate`-Geräte (Shelly BLU TRV & Viessmann Vitocal) wurde das Home-Assistant-Timeout von 5 s auf **30 Sekunden** erhöht; dauert das Bluetooth-Aufwachen länger als 2,5 s, läuft die Übertragung sauber im Hintergrund weiter, während App und KI-Sprachsteuerung sofort ohne 502-Fehlermeldung reagieren.
  - **600-ms-Sammel-Verzögerung (Debounce)** auf den `−` / `+`-Temperatur-Buttons: Mehrfaches schnelles Tippen aktualisiert die Anzeige sofort und sendet danach nur einen einzigen sauberen Befehl statt konkurrierender Bluetooth-Anfragen.

## 1.8.3

- **Native deutsche Sprachausgabe (TTS) in der Android-App (`OfflineHome.apk` v1.8.3):**
  - Integriert Androids natives `TextToSpeech` (Deutsch, `Locale.GERMANY`) direkt über `window.OfflineHomeAndroid.speak()`, da Android WebView kein Browser-`speechSynthesis` bietet.
  - Automatischer **„⬆️ Android-App aktualisieren (v1.8.3)“**-Button im Hamburger-Menü für 1-Tipp-In-Place-Updates (gleicher Signaturschlüssel – kein Deinstallieren nötig, WG-Tunnel-Einstellung bleibt erhalten).

## 1.8.2

- **Zukunftssichere Gemini-Modell-Erkennung (`gemini-3.5-flash-lite` / `gemini-3.8-flash` + dynamisches `/v1beta/models`-Auto-Discovery):**
  - Da Google ältere Modelle wie `gemini-2.5-flash` / `gemini-2.0-flash` für neue API-Keys abgeschaltet hat, nutzt Offline Home Control jetzt standardmäßig `gemini-3.5-flash-lite` (mit Fallback auf `gemini-3.8-flash` sowie automatischer Abfrage der verfügbaren Google-Modelle bei HTTP 404).

## 1.8.1

- **Großes KI- & Sprachsteuerungs-Upgrade (Gemini Flash 2.5 + Offline-Parser):**
  - **Automatischer Gemini-Modell-Fallback:** Falls ein ungültiges oder veraltetes `gemini_model` konfiguriert ist, weicht das Add-on automatisch auf `gemini-2.5-flash` aus statt stumm abzubrechen.
  - **Gemini KI zuerst (mit Offline-Fallback):** Wenn ein Gemini API-Key hinterlegt ist, interpretiert Gemini Flash 2.5 natürliche deutsche Sätze, Umgangssprache, Sensor- & Temperaturfragen (*„Wie kalt ist es draußen?“*, *„Wie warm ist es in der Garage?“*) sowie **alle Zusatzfunktionen** (Farben, Helligkeit, Timer, Heizung/TRV, Warmwasser-Boost, Wallbox-Modi/Ladestrom, Bluetti, Gast-WLAN). Bei fehlendem Internet übernimmt nahtlos der Offline-Parser.
  - **Präzisere Erkennung im Offline-Parser:** Unterscheidet jetzt sauber Nummern und Schreibweisen (`Garagentor 1` vs. `Garagentor2`, `Wattpilot 1` vs. `2`, `Licht 1` vs. `2`), versteht *„öffne / aufmachen / schließe / zumachen“* und beantwortet Temperatur- & Luftfeuchte-Fragen auch 100 % offline.

## 1.8.0

- **Eigene, native Android-App (`OfflineHome.apk` – komplett ohne Chrome-Symbol & ohne Browser-Leiste!):**
  - Direkter 1-Klick-Download im Hamburger-Menü (**„📱 Android-App (APK) installieren“** bzw. `/download/OfflineHome.apk`).
  - Eigenes adaptives **Offline-Home-App-Icon**, 100 % Vollbild ohne Adressleiste & Tabs, automatische Synchronisierung der Android-Statusleiste mit Hell-/Dunkel-Modus sowie Z-Fold-kompatible Display-Anpassung ohne Neuladen.
  - **Native Android-Spracherkennung integriert:** Das Mikrofon für KI-Sprachbefehle funktioniert in der App jetzt auch direkt über lokales HTTP (`http://192.168.178.195:8099`) ohne HTTPS!
  - **Ideal für WG Tunnel:** Erscheint als eigenständige App **„Offline Home“** (`de.offlinehome.app`) im Split-Tunneling, inkl. automatischer Wiederverbindung und änderbarer Server-Adresse.

## 1.7.2

- **Außentemperatur der Vitocal in der oberen Statusleiste:**
  - Die obere Energie-/Statusleiste zeigt jetzt direkt neben PV, Haus, Netz & Akku auch die Live-**Außentemperatur** der Viessmann Vitocal (`🌡️ Außen 2,3 °C`). Ein Tipp auf den Chip öffnet direkt das Vitocal-Steuerungs-Sheet.
  - Kontrast-Verbesserung aller Status-Chips (*PV*, *Einspeisung*, *Netz*, *Akku*, *Außen*) im **Hell-Modus** für deutlich bessere Lesbarkeit.

## 1.7.1

- **Shelly Add-On Temperatur- & Luftfeuchtigkeits-Sensoren (Gen1 & Gen2/3/4 Plus Add-On):**
  - Externe Shelly-Add-On-Sensoren (`temperature:100+` / `humidity:100+` bei Gen2/3/4 sowie `ext_temperature` / `ext_humidity` bei Gen1, z. B. am Garagentor-Shelly) werden jetzt separat von der internen Chip-Temperatur ausgelesen, in Echtzeit per WebSocket aktualisiert und direkt auf der Gerätekachel (z. B. `7,8 °C · 63 %`) sowie im Detail-Sheet als **„Temperatur (Add-On)“** & **„Luftfeuchtigkeit“** angezeigt.
  - Die interne Shelly-Elektronik-Temperatur (~38 °C) ist im Detail-Sheet nun eindeutig als **„Gerätetemperatur (intern)“** beschriftet.

## 1.7.0

- **Kacheln per Drag-&-Drop im Bearbeitungsmodus sortieren:**
  - Nach Entsperren per PIN im Bearbeitungsmodus genügt ein kurzes Gedrückthalten (~0,25 s) auf einer beliebigen Kachel, um sie mit Finger oder Maus frei an die gewünschte Position zu ziehen – inklusive Echtzeit-Vorschau, automatischem Scrollen am Bildschirmrand und haptischem Feedback.
  - Die gewählte Reihenfolge (`sort_order`) wird dauerhaft serverseitig in `/data/devices.json` gespeichert und per WebSocket sofort an alle verbundenen Smartphones/Tablets synchronisiert (funktioniert in **Favoriten**, **Alle Geräte** und innerhalb einzelner **Räume**, ohne andere Räume zu verstellen).
  - Im **Familien-Modus** bleibt alles geschützt vor versehentlichem Verschieben (langes Drücken öffnet dort wie gewohnt das Detail-Steuerungs-Sheet).
- **Auswärts- & WireGuard-Hinweis in der PWA:**
  - Wenn die direkt installierte lokale PWA (`http://192.168.178.195:8099`) außerhalb des Heimnetzes keine Verbindung bekommt, zeigt die Statusanzeige direkt den Hinweis **„Offline · WireGuard prüfen?“**.

## 1.6.0

- **Zusatzfunktionen & Detail-Steuerungs-Sheets für alle Gerätetypen (Phasen 1–3 komplett!):**
  - **2-Ebenen-Bedienung:** Ein normaler Tipp auf Licht-/Schalterkacheln schaltet weiterhin sofort An/Aus. Das neue **Regler-Icon** oben rechts auf jeder Kachel (oder langes Drücken) öffnet ein maßgeschneidertes Detail-Sheet – auch im Familien-Modus ohne PIN!
  - **Phase 1 (100 % lokal & offline):**
    - **Farb- & Dimm-Lichter (Govee H61A2, Shelly RGBW2, Shelly Duo RGBW GU10):** Helligkeits-Slider, 12 Farb-Presets + freier Farbwähler, Farbtemperatur (Kelvin), Weiß-Kanal, Lichteffekte + Live-Farbpunkt & Helligkeit direkt auf der Kachel.
    - **Shelly Steckdosen & Relais:** Lokaler **Auto-Aus-Timer** (`15 / 30 / 60 Min / 2 Std`) direkt im Shelly-Chip (inkl. Restzeit-Badge `⏱`), Gesamtverbrauch (kWh), Gerätetemperatur (°C) & WLAN-Signal.
    - **Fronius Wechselrichter:** Solar-Detail-Sheet mit PV-Erzeugung, BYD-Akku-SoC, Hausverbrauch, Netz, Tagesertrag & Autarkie + Button zur Web-UI.
  - **Phase 2 (Wallboxen & Heizung über HA-Bridge):**
    - **Fronius Wattpilot 1 & 2 (`ha_wallbox`):** Start/Stopp/Sofortladen, Lademodus (`Standard` / `Eco` / `Next Trip`), Ladestrom-Slider (`6–16 A`), Phasenwahl (`Auto` / `1P` / `3P`), PV-Überschuss & Boost, Tages-/Gesamt-kWh.
    - **Viessmann E3 Vitocal 16 & Shelly BLU TRV (`ha_climate`):** Große `−` / `+` Temperatur-Regler (`0,5 °C`), Ist-/Soll-Temperatur, Ventilöffnung/Batterie (TRV), Außen-/Vorlauftemperatur sowie **Warmwasser-Temperatur & „🔥 Einmalige Aufladung (Boost)“**.
  - **Phase 3 (Komfort-Extras):**
    - **Bluetti Elite 200 V2 (`ha_powerstation`):** Akkustand-Balken (SoC), AC-/DC-Ausgänge schalten, Restlaufzeit & USV-Modus.
    - **EPSON ET-3750 (`printer_ink`):** CMYK-Tintenstände direkt als farbige Balken & Mini-Punkte auf der Kachel.
    - **FRITZ!Box (`router_guest_wifi`):** Gast-WLAN direkt umschaltbar.
  - **Erweiterte Sprachbefehle (lokal offline):** Versteht jetzt auch Farben & Helligkeit (*„Wandbeleuchtung blau auf 50 Prozent“*), Timer (*„Schuhtrockner für 60 Minuten einschalten“*), Temperaturen (*„Heizung im Partykeller auf 21 Grad“*), *„Warmwasser Boost“*, *„Wattpilot auf Eco“* und *„Gast-WLAN an/aus“*.

## 1.5.1

- **PWA- & Browser-Cache-Fix (keine veralteten Stylesheets mehr nach Updates):**
  - Automatische Versionierung (`?v=<version>`) für `styles.css` und `app.js` direkt in `index.html` plus `Cache-Control: no-cache, must-revalidate` für statische Code-Assets, damit Chrome unter `http://192.168.178.195:8099` und installierte PWAs nach einem Add-on-Update sofort das passende CSS & JS laden.
  - Service Worker (`sw.js`) auf **Network-First** (mit Offline-Cache-Fallback) für HTML, CSS & JS umgestellt.

## 1.5.0

- **Hamburger-Menü (Slide-in Navigation Drawer) für Räume & Ansichten:**
  - Die lange horizontale Filterleiste oben wurde durch ein übersichtliches **Hamburger-Menü (`☰`)** ersetzt – deutlich mehr Platz für die Gerätekacheln und kein lästiges Quer-Scrollen mehr.
  - Die aktuelle Ansicht bzw. der gewählte Raum steht direkt im Header (ein Tipp darauf öffnet ebenfalls das Menü); im Menü werden **Favoriten**, **Alle Geräte**, alle **Räume** (inkl. Gerätezähler & gelbem Aktiv-Punkt, wenn etwas eingeschaltet ist) sowie im Bearbeitungsmodus **Neu gefunden** und **Ausgeblendet** übersichtlich untereinander angezeigt.
- **Hell- & Dunkel-Modus (`☀️ Hell` / `🌙 Dunkel`):**
  - Direkt unten im Hamburger-Menü für jedes Gerät einzeln umschaltbar (ohne PIN, dauerhaft gespeichert) – mit hohem Kontrast im Tageslicht-Look.
- **Schriftgröße in 3 Stufen (`Klein` / `Mittel` / `Groß`):**
  - Barrierefreie Schriftgrößen-Auswahl direkt im Hamburger-Menü (`Klein`, `Mittel`, `Groß`), die Kacheln, Menüs und Texte sauber mitskaliert und auf schmalen Displays bei „Groß“ automatisch mehr Raum lässt.

## 1.4.1

- **Fix für KI-Spracheingabe über Mikrofon (Home Assistant App / Android WebView & Browser):**
  - Neuer Endpoint `POST /api/voice/audio` mit direkter **Gemini-Audio-Transkription**: Wenn die Home-Assistant-App (Android WebView) oder ein Browser keine Web Speech API unterstützt oder blockiert, nimmt das Mikrofon automatisch per `MediaRecorder` auf (mit automatischem Stopp nach Sprechpause), transkribiert den deutschen Befehl über Gemini (inkl. bekannter Raum- & Gerätenamen) und führt ihn direkt aus.
  - Android-Chrome-Doppeltext-Fix für Web Speech API sowie klare, kontextbezogene deutsche Hinweise bei fehlender Mikrofon-Berechtigung, HTTP-Aufruf oder fehlendem Gemini API-Key statt lautlosem Abbruch.
  - Govee-LAN-Geräte (`govee_lan`) nun auch im Gemini-KI-Prompt explizit als schaltbar enthalten.

## 1.4.0

- **Nativer Govee-LAN-Support (`govee_lan`, 100 % lokal ohne Cloud):**
  - Automatische Erkennung aller Govee-LED-Leisten/Lampen mit aktivierter „LAN-Steuerung“ direkt über **„Netzwerk scannen“** per UDP-Multicast & Subnetz-Broadcast (Port 4001/4002, inkl. `SO_REUSEPORT`).
  - Sofortiges lokales Ein-/Ausschalten über UDP Port 4003 (`turn`), Live-Status-Abgleich alle 6 Sekunden (`devStatus`), vollständige Unterstützung für Favoriten, Schaltschutz, „Raum ausschalten“ sowie Sprachbefehle (z. B. *„Schalte die Lichter im Partykeller aus“*).

## 1.3.1

- **HTTP-404-Fix beim Schalten von Shelly RGBW2, Shelly Bulb RGBW & Dimmern:**
  - Automatische Endpunkt-Erkennung, 404-Fallback und Caching für alle **Shelly Gen1**-Geräte (`/relay/0`, `/light/0`, `/color/0`, `/white/0`) – u. a. für **Shelly RGBW2** (z. B. *Bar LED RGBW*) und **Shelly Bulb RGBW** (*Licht 2 Partykeller* etc.).
  - Automatische Komponenten-Erkennung & Fallback auch für **Shelly Gen2/3/4** (`Switch`, `Light`, `RGBW`, `RGB`, `CCT`) per WebSocket- und HTTP-RPC.

## 1.3.0

- **Lokaler Kamera-Event-Recorder (WebRTC → MP4 inkl. Ton) mit 30 Tagen Speicher:**
  - Zeichnet bei **Bewegung**, **Person** oder **Klingeln** automatisch vollständige MP4-Clips (Video + AAC-Ton, Standard **25 Sekunden**) direkt per WebRTC (`aiortc` + `PyAV`) lokal nach `/media/offline_home_recordings/` auf – ideal für dauerstrombetriebene Nest-Kameras.
  - Durch den neuen `media:rw`-Mount erscheinen alle Aufnahmen **sowohl direkt in Home Assistant unter „Medien“ als auch in der neuen 🎬 Aufnahmen-Galerie in Offline Home Control** (mit Kamera-Filter, integriertem Video-Player, Download & PIN-geschütztem Löschen).
  - Automatische stündliche Bereinigung löscht Aufnahmen älter als **30 Tage** (frei konfigurierbar in den Add-on-Einstellungen: `recording_enabled`, `recording_duration_seconds`, `recording_retention_days`, `recording_cooldown_seconds`, `recording_triggers`).
  - Neuer Button **„⏺ Aufnehmen“** direkt im Live-Kamera-Modal für manuelle Sofort-Aufnahmen.

## 1.2.2

- **Fix für fehlenden Live-Ton bei Google-Nest-Kameras:**
  - WebRTC-`ontrack` führt jetzt alle eingehenden Audio- und Video-Tracks sauber in einem gemeinsamen `MediaStream` zusammen (zuvor hat der getrennt ankommende Videostream bei Google Nest den Audiostream überschrieben).
  - Manuelles Öffnen einer Kamera-Kachel startet nun direkt mit aktiviertem Live-Ton (mit sauberem Autoplay-Fallback); das automatische Türklingel-Pop-up bleibt weiterhin 100 % lautlos („Nicht stören“-sicher) mit 1-Tipp-Ton-Schalter.
  - Neuer Schnellbutton **„🎙️ Sprechen“** im Kamera-Modal öffnet Google Home für Gegensprechen (da die Google Nest SDM API für Drittanbieter kein 2-Wege-Audio freigibt).

## 1.2.1

- **Push-to-Livebild & Deep-Link-Unterstützung (`?doorbell=1`, `?camera=...`):**
  - Neuer 45-Sekunden-Klingelspeicher (`recent_doorbell` in `/api/devices` und `/ws` `init`): Wenn du nach einem Klingeln auf eine Home-Assistant-Push-Benachrichtigung tippst und sich Offline Home Control über HA Ingress öffnet, startet sofort automatisch der lautlose Live-Stream der Haustürklingel inkl. Türöffner (dedupliziert pro Klingelereignis).
  - Direkte Deep-Links `./?doorbell=1` und `./?camera=camera.haustur_hausture` öffnen das Live-Modal sofort auch bei direktem Browser-/PWA-Aufruf.

## 1.2.0

- **Google Nest Kameras & Live-WebRTC-Ansicht (`ha_camera`):**
  - Automatische Erkennung aller Home-Assistant-Kameras (z. B. **Google Nest Doorbell** und **Google Nest Cam Garage**) direkt beim Add-on-Start sowie bei jedem Netzwerk-Scan/Abgleich
  - Neue Kamera-Kacheln mit **LIVE**-Badge; Tippen öffnet den Live-Stream per **WebRTC-Signaling über Home Assistant** (`/ws/camera/{id}`, inkl. Nest-SDM-`dataSendChannel` & sauberem Stream-Stopp beim Schließen für maximale Akku-Laufzeit) mit automatischem Snapshot-Fallback (`GET /api/cameras/{id}/snapshot`)
- **Lautloses Türklingel-Pop-up (respektiert „Nicht stören“):**
  - Hintergrund-Listener auf Home Assistant WebSocket (`state_changed` für Klingel-Events wie `event.*_klingeln` & `nest_event` `doorbell_chime`) mit 4-Sekunden-Debounce
  - Öffnet automatisch das Live-Kamerabild der Haustüre **vollständig lautlos** (kein Klingelton, keine erzwungene Vibration — Smartphone-„Nicht stören“-Modus wird immer respektiert), optional mit geschütztem **„🔓 Haustüre öffnen“**-Button (1-Tipp-Bestätigung) und Admin-Button **„🔔 Klingel testen“** (`POST /api/doorbell/test`)
- **Standard-Familienmodus mit PIN-Schutz (`admin_pin`):**
  - Die App startet jetzt standardmäßig immer im sicheren **Familien-Modus**
  - Umschalten in die Bearbeitungsansicht erfordert eine **PIN-Eingabe** über Touch-Ziffernblock oder Tastatur (serverseitig geprüft über `POST /api/auth/verify-pin`, konfigurierbar in den Add-on-Einstellungen, Start-PIN: `0601`; Entsperrung gilt nur für die laufende Browser-Sitzung)

## 1.1.0

- **Schaltschutz pro Gerät (`safety_mode`):**
  - Drei Modi pro schaltbarem Gerät: `normal`, `confirm` (Sicherheitsabfrage vor dem Schalten) und `readonly` (Nur Messen — schützt kritische Verbraucher wie Gefrierschrank, Server oder 3D-Drucker auch vor Sprachbefehlen und Raum-Aus, inklusive HTTP-403-Absicherung im Backend)
- **Fronius Live-Energie-Leiste (100 % lokal):**
  - Zeigt PV-Erzeugung, Hausverbrauch, Einspeisung/Netzbezug und ggf. Batterie-SoC live über `GetPowerFlowRealtimeData.fcgi`, `GET /api/energy` und WebSocket (`energy_update`)
- **Verriegelter Familien-Modus, Aktiv-Filter & Raum-Aus:**
  - `?family=1&lock=1` blendet den Umschalter „Familien-Ansicht“ dauerhaft aus (ideal für Wand-Tablets & Kinder-Handys; entsperrbar via `?family=0&lock=0`)
  - Klickbarer **„X aktiv“**-Schnellfilter zeigt sofort nur eingeschaltete Geräte
  - Neuer Button **„Raum ausschalten“** (`POST /api/rooms/turn-off`) schaltet alle aktiven, ungeschützten Geräte im gewählten Raum mit einem Tipp aus
- **KI-Sprach- & Befehlssteuerung (🎤-Button):**
  - 2-stufiger Hybrid (`POST /api/voice/command` & `POST /api/voice/undo`): 100 % lokaler deutscher Offline-Parser (z. B. *„Schalte die Lichter im Keller aus“*, *„Was ist an?“*, *„PV-Status“*, Ausnahmen *„außer …“*, **Rückgängig**-Button) plus optionaler **Gemini-Flash-KI-Fallback** (`gemini_api_key` in den Add-on-Optionen)
  - Live-Spracherkennung via Web Speech API (`de-DE`) unter HTTPS, komfortable Befehlszeile + Tastatur-Mikrofon-Hinweis unter HTTP sowie optionale Sprachausgabe

## 1.0.6

- **Serverseitige Favoriten-Ansicht (`favorite`):**
  - Dauerhafte Speicherung von `favorite: true/false` (Standard `false`) in `/data/devices.json`, Unterstützung für `PATCH` & `PUT /api/devices/{id}` sowie Live-Übertragung über `/ws` (`init`, `device_update`, `devices_sync`)
  - Eigener Filter-Tab **„★ Favoriten“** ganz links vor „Alle“ inkl. Zähler, anklickbarem goldgelbem Stern-Icon (★/☆) auf jeder Kachel sowie Favoriten-Schalter im Bearbeiten-Dialog
  - Optionales Anpinnen von Favoriten oben in der Ansicht **„Alle“** („★ Favoriten oben“) sowie übersichtliche Sortierung nach Raum/Name im Favoriten-Tab
  - **Familien-Modus (`?family=1`):** „★ Favoriten“ wird automatisch als Standard-Tab vorausgewählt (sofern mindestens 1 Favorit existiert, sonst „Alle“); Stern-Umschalter auf Kacheln sind zum Schutz gegen versehentliches Verstellen ausgeblendet

## 1.0.5

- **Shelly Cloud Rate-Limit-Schutz (1 Request/Sekunde):**
  - Feste Pause von `1,5 Sekunden` (`asyncio.sleep(1.5)`) zwischen allen Shelly-Cloud-API-Aufrufen (`/interface/device/list`, `/interface/room/list` sowie sämtlichen Fallback-Requests)
  - Automatische Erkennung von HTTP 401/429 mit `"max_req": "Request limit reached!"` inkl. `2,0 Sekunden` Wartezeit und automatischem 1×-Retry

## 1.0.4

- **Shelly Cloud HTTP 401 behoben:**
  - `POST <server>/interface/device/list` und `POST <server>/interface/room/list` senden jetzt zwingend `Content-Type: application/x-www-form-urlencoded` (`auth_key=...`), `Accept: application/json` sowie einen `User-Agent`-Header (plus automatisches 1,2s-Retry bei HTTP 429 Rate-Limit)
  - Automatischer 401-Fallback auf `POST <server>/interface/device/get_all_lists` (form-urlencoded) sowie auf den Header `Authorization: Bearer <key>`
  - Fehlerantworten enthalten und loggen nun die gekürzte Original-Antwortmeldung des Shelly-Servers

## 1.0.3

- **Automatische Raumzuordnung (ohne Überschreiben manuell gesetzter Räume):**
  - **Shelly Cloud Raum-Import:** Neue optionale Add-on-Optionen `shelly_cloud_server` & `shelly_cloud_key`, Endpunkt `POST /api/devices/import-shelly-cloud` und Frontend-Button **„Räume aus Shelly Cloud laden“** (`/interface/device/list` & `/interface/room/list`)
  - **Home Assistant Areas:** Supervisor-Template prüft zusätzlich zu `device_attr(..., "area_id")` auch alle verknüpften Entities via `device_entities(...)` / `area_name(entity_id)`
  - **Intelligente Namens-Erkennung (Fallback):** Automatische Raumableitung aus Gerätenamen (u. a. Kellerbar, Partykeller, Flur EG, Schuhtrockner → Keller / HWR, Gästezimmer, Haustüre → Eingang / Flur, Wattpilot → Garage / Carport, Fronius → Technikraum)
- **Installierbare PWA & Familien-Modus (`?family=1`):**
  - Lokales `manifest.webmanifest`, generierte PNG-App-Icons (`192×192`, `512×512`), Apple-Touch-Icon und Mobile-Web-App-Meta-Tags
  - Lokaler Service Worker (`sw.js`) cached die App-Shell für sofortigen Offline-Start und leitet `/api/`- und `/ws`-Anfragen direkt ins lokale Netzwerk durch
  - **Familien-Modus:** Aktivierung per `./?family=1` oder über den Umschalter **„Familien-Ansicht“** im Header (`localStorage`); blendet Verwaltungs-Buttons, „Neu gefunden“/„Ausgeblendet“-Filter, rote „NEU“-Badges und Stift-Bearbeitungsicons sauber aus

## 1.0.2

- Mehrstufige automatische Namens- und Raumzuordnung beim Netzwerk-Scan (`POST /api/scan`) ohne Überschreiben manueller Änderungen:
  - Lokale Shelly-Abfrage: `GET http://<IP>/settings` (`name`) bei Gen1 sowie `GET http://<IP>/rpc/Sys.GetConfig` (`device.name`) bei Gen2/3/4
  - Erweiterter Home-Assistant-Registry-Abgleich über `POST /core/api/template` (MAC-Adressen normalisiert ohne Doppelpunkte, IP-Adressen, `name_by_user`/`friendly_name` und `area_name` inkl. Shelly, FRITZ!Box Tools, Fronius, eufy, Viessmann)
  - Lokaler FRITZ!Box Reverse-DNS (PTR) Lookup gegen `192.168.178.1` als Fallback
- Neuer Endpunkt `POST /api/devices/resync-names` und Frontend-Button **„Namen aus HA/Shelly neu abgleichen“** zum nachträglichen Aktualisieren von Standardnamen (`Shelly …`, `Netzwerkgerät …`, `Webui`) und Räumen

## 1.0.1

- Home-Assistant-Supervisor-Kompatibilität an das funktionierende `ai-trading-sim`-Muster angeglichen:
  - Ungültiges `webui`-Feld entfernt und `config.yaml` um `init: true`, `stage: stable`, `map: [share:rw]`, `panel_admin: false`, `watchdog`, `backup: hot`, `log_level` sowie sauber gequotete `schema`-Ausdrücke ergänzt
  - `build.yaml` entfernt und `Dockerfile` direkt auf `FROM python:3.12-slim` mit `HEALTHCHECK`, `io.hass.*`- und OCI-Labels umgestellt
  - Ordnerstruktur bereinigt (`tests/` nach `offline_home/tests/` verschoben, `.dockerignore` und `offline_home/README.md` ergänzt)

## 1.0.0

- Erstveröffentlichung von **Offline Home Control**
- Paralleler Netzwerk-Scanner (`192.168.178.0/24`, Ports `80, 443, 8080, 8123, 8443`) mit automatischer Erkennung von Shelly Gen1, Shelly Gen2/3/4, Fronius Wechselrichtern und lokalen Web-UIs
- Automatische Hersteller-Zuordnung über `/proc/net/arp` (Espressif/Shelly, Fronius, AVM, Raspberry Pi, eufy, Bambu Lab, Viessmann)
- Automatische Vorbenennung und Raumzuordnung über die interne Home Assistant Supervisor API
- Persistente lokale WebSocket-Verbindungen zu Shelly Gen2/3/4 sowie 3-Sekunden-Status-Polling für Shelly Gen1
- Dunkles Google-Home-Kachel-Design komplett ohne externe CDNs oder Schriftarten, kompatibel mit Home Assistant Ingress und Direktzugriff auf Port 8099
