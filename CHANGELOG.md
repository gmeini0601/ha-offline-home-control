# Changelog

## 1.50.0
- **🔌 100 % lokaler Vitocal 250-A CAN-Bus über Open3E / MQTT (`vitocal_provider.py`):**
  - Vollständiges Live-Mapping (`DEFAULT_OPEN3E_MAP`) auf die lokalen `open3e`-Entitäten (`vitocal_7471107312373120_*` über Innomaker USB2CAN-C / `can0` + `MojoOli/open3e-ha`) — inkl. Kältekreis-Diagnose, echtem Heizstab-Sensor (`additional_heater_active`), `L/h → m³/h`-Volumenstrom-Normalisierung, `water_heater.set_temperature` & `switch`-basierter Warmwasser-Einmalladung (`i_want_hot_water`).
  - Automatische Erkennung aktiver `open3e`-CAN-Bus-Entitäten (`*_connection_status`); ViCare Cloud bleibt als nahtloser Fallback erhalten.

## 1.49.0
- **🔄 Synchrones 4-Kachel-KPI-Karussell im Solar.web-Live-Energiefluss (`energy_portal.py`, `energy_portal.js`, `styles.css`):**
  - Die 4 unteren KPI-Kacheln (**PV**, **Ertrag**, **BYD Lad/Entl**, **E-Auto & Heizung**) wechseln analog zum Original Fronius Solar.web alle **7 Sekunden** synchron zwischen **Heute → Aktueller Monat → Aktuelles Jahr → Gesamt** (`live_kpis` im `/api/energy/solar`-Payload).
  - **Interaktive Steuerung:** `● ○ ○ ○`-Punkte-Leiste direkt unter den Kacheln zum gezielten Auswählen, Antippen einer Kachel schaltet direkt weiter (mit **20 Sek. Pause**), plus dedizierter **⏸ / ▶**-Toggle.
  - **Kontext-Unterzeilen:** Bei *Heute* unverändert (Prognose, Autarkie, Temp/Volt, WP1+2 · Vitocal); bei *Monat / Jahr / Gesamt* mit Einspeisung (`kWh/MWh`), Autarkie (`%`), BYD-Vollzyklen (`20,48 kWh`) und `WP1+2 · Vitocal`.

## 1.48.4
- **Fix flackernder Hausverbrauch, Stromnetz & Vitocal-Balken im Live-Energiefluss (`energy_portal.py`, `energy_portal.js`):**
  - `extract_solar_live_flow()` berechnet `load_w` nun stets physikalisch konsistent (`PV gesamt + Netz + Batterie`, mindestens Summe bekannter Verbraucher), da `sensor.solarnet_leistung_verbrauch` bei aktivem Symo-AC-Überschuss `0 W` meldete (was den Vitocal-Balken auf `100 %` springen ließ).
  - Bevorzugt frische lokale Fronius-Site-Daten (`latest_energy`, `< 25 s`), damit `/api/energy/solar` und WebSocket `energy_update` exakt dieselbe Quelle nutzen (kein Ping-Pong mehr zwischen HA-Poll und lokalem Fronius-WS).
  - `onEnergyPortalWsTick()` aktualisiert nun auch `battery.charge_w`/`discharge_w`/`net_w`, `load.rest_house_w` und `live_ratios.autarky_pct` synchron.

## 1.48.3
- **Fix springende PV-Leistungsanzeige im Live-Energiefluss (`controllers.py`, `energy_portal.js`):** Bei parallelem Polling von Fronius GEN24 und Fronius Symo 12.5 (inkl. WLAN-Doppelgänger) überschrieben die WebSocket-`energy_update`-Ticks zuvor abwechselnd die Gesamt-PV-Leistung mit dem Einzelwert von GEN24 (~200 W) bzw. Symo (~400 W). `_merge_fronius_site_energy()` aggregiert nun GEN24 + Symo (dedupliziert per `max()`) konsistent inkl. korrigierter `load_w`-Bilanz und synchronisiert `gen24_w`, `symo_w`, `total_w` und `battery_w` atomar in `onEnergyPortalWsTick`.

## 1.48.2
- **Chart-Datumsnavigation auf verfügbaren Datenbereich begrenzt (`energy_portal.js`, `styles.css`):** `◀`/`▶`-Buttons (inkl. Vollbild-Navigation & Zeit-Scrollen über Ränder) sowie Zeitraum-Wechsel (`Tag | Monat | Jahr`) in Solar.web- und ViCare-Klon stoppen nun sauber an **heute** (kein Blättern mehr in die Zukunft) und am **ältesten verfügbaren Datensatz** aus `db_stats` (z. B. `2022` bei Solar.web, `2024` bei ViCare); erreichte Grenzen werden optisch deaktiviert (`disabled`).

## 1.48.1
- **Vitocal Datenkorrektur April 2026 (`energy_db.py`):** Einmalige, idempotente Korrektur der 6 fehlenden Wärmemengen-Tage (`01.–05.04.` & `22.04.2026`) auf Basis des real gemessenen April-COPs (`2,48`) der übrigen 24 Messtage sowie Abgleich der Monats- (`2026-04`) und Jahresbilanz (`2026`).

## 1.48.0
- **🛡️ Sicherheit & Login-Abwehr in der Home-Assistant-Server-Kachel (`ha_client.py`, `ha_system.py`, `main.py`, `voice.py`, `caretaker.py`, `app.js`, `styles.css`, `help_registry.py`):**
  - **HA-2026.12 Error-Log-Fix:** `HASystemManager` liest System-Logs nun primär über Home Assistant WebSocket `system_log/list` (mit Fallback auf `/error_log`), wodurch Fehler, Warnungen und `homeassistant.components.http.ban`-Einträge unter HA 2026.12 wieder zuverlässig geladen werden.
  - **Aktive HA-Benachrichtigungen & Login-/Scanner-Klassifikation:** Lädt offene `persistent_notification`-Meldungen per WebSocket (`persistent_notification/get`, inkl. `http-login`), bietet *„Quittieren“* und *„Alle Login-Meldungen löschen“* (`POST /api/ha-system/notifications/{id}/dismiss`, `POST /api/ha-system/notifications/dismiss-login`) und trennt `http.ban`-Einträge nach IP, Hostname, URL, User-Agent, Anzahl & Zeitstempel eindeutig in **🤖 Bot/Scanner** (`/api/`, `/api/config`, `/media/...`) vs. **🚨 Echter Login-Versuch** (`/auth/login_flow`, `/auth/token`).
  - **IP-Ban-Status & `ip_bans.yaml`-Verwaltung (HA 2026.12 kompatibel):** Liest `ip_ban_enabled` und `login_attempts_threshold` aus `/config/.storage/http` (Fallback `configuration.yaml`), warnt deutlich bei deaktivierter Sperre (`-1`, inkl. Pfadhinweis *Einstellungen → System → Netzwerk → HTTP-Server*), listet gesperrte IPs aus `/config/ip_bans.yaml` und bietet ein Admin-PIN-geschütztes **„🔒 Entsperren“** (`POST /api/ha-system/security/unban`) inkl. Core-Neustart-Hinweis.
  - **Optionaler Scanner-Komfort-Schalter (Standard AUS):** *„Reine Bot-/Scanner-Meldungen (`http-login`) automatisch quittieren“* (`POST /api/ha-system/security/config`) schließt `http-login` fail-safe nur bei positivem Scanner-Match ohne `/auth/login_flow`-Versuch und protokolliert jeden Vorgang lokal in `/data/ha_security.json`.
  - **Offline Home KI & Hausmeister:** Offline-Sprachfragen wie *„Gab es Login-Versuche?“* oder *„Ist IP-Ban aktiv?“* sowie Gemini-Kontext und Hausmeister-Tagesbericht (bei echten Login-Versuchen oder gesperrten IPs) integriert.

## 1.47.0
- **⊟ Alle 14 Kacheln im Solar.web- & ViCare-Klon einzeln einklappbar & persistent (`energy_portal.js`, `styles.css`, `help_registry.py`):**
  - Jede einzelne Kachel im Solar.web-Klon (`Live-Energiefluss`, `Energie-Archiv & Diagramme`, `Stromherkunft nach Verbraucher`, `Solar-BEV vs. Diesel/Benzin`, `Ladehistorie Wattpilot 1 & 2`, `Google-Drive-Sicherung`) und im ViCare-Klon (`Vitocal Live-Status`, `Schnellsteuerung`, `Smarte Warmwasser-Automatik`, `Wochen-Zeitprogramme`, `Heizungs-Archiv & Berichte`, `Solarthermie`, `Stromherkunft Heizung`, `Google-Drive-Sicherung`) lässt sich per Tippen auf die Kopfzeile ein- und ausklappen.
  - **Pro-Gerät-Persistenz (`localStorage` `oh_ep_cards_open_v1`):** Beim Neustart / erneuten Öffnen wird exakt der vorherige Zustand wiederhergestellt; zusätzlich gibt es pro Tab einen Button *„⊟ Alle Kacheln einklappen / ⊞ ausklappen“*.
  - **Kompakte 1-Zeilen-KPI-Vorschau:** Eingeklappte Kacheln zeigen ihre wichtigsten Kennzahlen direkt in der Kopfzeile.
  - **Synchronisierte `Tag | Monat | Jahr | Gesamt`-Auswahl in jeder zeitabhängigen Kachel:** Auch wenn das große Chart eingeklappt ist, bieten *Stromherkunft*, *Solar-BEV vs. Diesel/Benzin*, *Ladehistorie* und *Stromherkunft Heizung* direkt die synchronisierte Zeitraum- & Datums-Navigation (`◀ ▶`).

## 1.46.0
- **🚗 Solar-BEV vs. Verbrenner Vergleich (Wattpilot 1 + 2) (`energy_db.py`, `energy_portal.py`, `main.py`, `energy_portal.js`, `app.js`, `styles.css`, `help_registry.py`):**
  - Vergleicht den realen PV/BYD/Netz-Lademix aus Wattpilot 1 + 2 gegen einen konfigurierbaren Verbrenner (Standard: BEV `20,0 kWh/100 km`, Diesel `6,8 L/100 km`, `1,65 €/L`, Jahresfahrleistung `15.000 km`) über **Tag / Monat / Jahr / Gesamt**.
  - **Einstellbare Parameter (`GET/POST /api/energy/ev-comparison`, `portal_settings`):** BEV-Verbrauch (`kWh/100 km`), Verbrenner-Verbrauch (`L/100 km`), Kraftstoffart (`Diesel` / `Benzin`), Kraftstoffpreis (`€/L`), Jahresfahrleistung (`km/Jahr`) sowie 1-Klick-Toggle **💶 Nur Netz** vs. **⚖️ Inkl. entg. Einspeisung**.
  - **Kennzahlen & UI:** Visueller `€/100 km`-Balkenvergleich, geladene Reichweite (`km`), Ersparnis (`€`), eingesparter Kraftstoff (`L`), CO₂-Ersparnis (`kg`/`t`) sowie Jahresfahrleistungs-Hochrechnung inkl. Heimlade-Abdeckung (`%`) — sowohl als eigene Karte im Solar.web-Klon als auch kompakt in den Wattpilot 1 & 2 Detail-Sheets.

## 1.45.1
- **EEG-2012 Eigenverbrauchs-Bonus (`self_consumption_bonus_eur_kwh`) im Energieportal (`energy_db.py`, `main.py`, `energy_portal.js`, `help_registry.py`):**
  - Neues optionales Tarif-Feld `EV-Bonus €/kWh` in `solar_tariffs`, Tarif-API (`/api/energy/tariffs`) und im Solar.web-Tarif-Editor für vergüteten Eigenverbrauch nach § 33 Abs. 2 EEG 2012 (z. B. `+0,0186 €/kWh` echter Cash-Wert nach USt für PV #1). Fließt automatisch in `ev_bonus_eur`, `feedin_revenue_eur` und `revenue_eur` über Tag/Monat/Jahr/Gesamt ein.

## 1.45.0
- **Virtueller Solarthermie-Sensor (5 m² Flachkollektoren · 45° Süd-Ost) (`solar_thermal.py`, `energy_db.py`, `energy_portal.py`, `dhw_automation.py`, `energy_portal.js`, `styles.css`, `help_registry.py`):**
  - Berechnet die Live-Einstrahlung $G_{\text{SO}}$ schattenkompensiert über die dachparallelen GEN24-Strings (`MPPT 1 = 6,0 kWp`, `MPPT 2 = 3,0 kWp`), schätzt über die Flachkollektor-Kennlinie ($\eta_0 = 0{,}77$, $a_1 = 3{,}8$, $a_2 = 0{,}012$) gegen Puffer- & Außentemperatur die aktuelle Wärmeleistung sowie Heute-/Morgen-Prognosen (Forecast.Solar SE `_4`/`_5`) und speichert Tageserträge in `solar_thermal_daily`.
  - **Puffer-Plausibilitätsprüfung (UI-Hinweis ohne Push):** Bestätigt Puffer-Temperaturanstiege ohne Verdichterlauf und blendet bei starker Süd-Ost-Sonne ohne Temperaturanstieg einen kompakten Wartungshinweis in der ViCare-Karte ein.
  - **Integration in Smarte Warmwasser-Automatik:** Verschiebt die Vitocal-Mittags-Hauptladung (`13:00–15:30`), solange die Dachkollektoren aktiv liefern (`≥ 800 W`) und der Puffer noch `≥ 43,5 °C` hat.
  - Exakte MaStR-Gesamtleistung auf `21,89 kWp` aktualisiert (`5,145 + 9,0 + 7,74 kWp`).
- **ViCare „⚡ Stromherkunft Heizung“ mit 4-Tab-Umschaltung (`energy_portal.py`, `energy_portal.js`):**
  - Direkte Umschaltung `Tag | Monat | Jahr | Gesamt` (Standard `Monat`) direkt in der Karte — auch bei aktiver Ansicht *Erweiterte Berichte*.
- **Google-Drive-Backup Sofort-Feedback (`energy_portal.js`, `styles.css`):**
  - Klick auf *„☁️ Jetzt auf Drive sichern“* zeigt nun ein dauerhaftes Inline-Statusbanner direkt in der Backup-Karte (Fortschritt, Dateiname/Größe/Uhrzeit bei Erfolg, Hinweis bei fehlender OAuth-Verknüpfung oder Fehler).

## 1.44.0
- **5-Minuten Solar.web-Komplettarchiv-Importer (`energy_db.py`, `main.py`):**
  - Neuer gzip-fähiger Bulk-Endpunkt `POST /api/energy/migration/solarweb-5min-bulk` & `EnergyHistoryDB.upsert_solarweb_5min_bulk(...)` für schnellen, transaktionalen Import hochauflösender 5-Minuten-Solar.web-Jahresberichte (`2022–2026`, inkl. `solar_5min` mit `vitocal_w` & `ev_w`, `solar_daily` und exakter 5-Minuten-Stromherkunft in `consumer_source_daily` mit `estimated = 0`).

## 1.43.0
- **Wattpilot 1 & 2 CSV-Import, Ladehistorie & historische Stromherkunft (`energy_db.py`, `energy_portal.py`, `main.py`, `energy_portal.js`, `app.js`, `styles.css`, `help_registry.py`):**
  - **SQLite-Tabelle `wallbox_session_history` & Fronius-CSV-Importer (`POST /api/energy/migration/wattpilot-csv`):** Importiert offizielle Fronius-Wattpilot-CSV-Exporte (automatische Zuordnung WP1 `33053865` / WP2 `91011720`), aktualisiert `solar_daily.ev_kwh` & `solar_monthly.ev_kwh` (sodass Wattpilot-Balken 2022–2026 in Produktion & Verbraucher erscheinen) und schätzt historische PV/BYD/Netz-Anteile (`estimated = 1`) aus Solar-Tagesbilanzen & Eco-Modus-Prozent, ohne echte 10-Sek.-Messungen (`estimated = 0`) anzutasten.
  - **Ladehistorie-UI & Live-Fortschreibung:** Neue einklappbare Karte *„🔌 Ladehistorie Wattpilot 1 & 2“* im Solar.web-Klon (Filter Alle/WP1/WP2, Paginierung, `📤 Wattpilot CSV importieren`) sowie *„📋 Letzte 5 Ladevorgänge“* direkt in den Wattpilot 1 & 2 Detail-Sheets (`GET /api/energy/wallbox/history`). Abgeschlossene Live-Ladungen werden automatisch archiviert.

## 1.42.0
- **Solar.web-Klon Charts im Original-Look inkl. Vitocal & Verbraucher-Ansicht (`energy_db.py`, `energy_portal.py`, `energy_portal.js`, `styles.css`, `help_registry.py`):**
  - **Original-Solar.web-Farbschema + Vitocal Korall-Orange:** Direkt-PV Gelb (`#ecd05b`), Wattpilot 1+2 Lila (`#9b6bb5`), **Heizung / Vitocal + Vitotrans Korall-Orange (`#f97316`)**, BYD Hellgrün (`#82be66`), Netz Grau (`#949494`), Hausverbrauch/Rest-Haus Blau (`#5b9bd5`), BYD SoC Grün (`#5ea844`) und Rentabilität Grün (`#74b451`) + Gelb (`#ecd05b`).
  - **Gestapelte Tages-Flächenkurven:** Umschaltbar direkt am Tag zwischen **☀️ Produktion**, **🏠 Verbrauch** und **⚡ Verbraucher** (inkl. blauer Hausverbrauchslinie & grüner BYD-SoC-Linie, auch im Vollbild & Zoom).
  - **Neue Perspektive „⚡ Verbraucher“ (Tag / Monat / Jahr / Gesamt):** Zeigt Rest-Haushalt, Heizung (Vitocal + Vitotrans) und Wattpilot 1+2 gestapelt — inkl. historischem Fallback auf `vitocal_5min` / `vitocal_daily` / `vitocal_monthly` und `solar_daily.ev_kwh`.
  - **Vollständige Monats-X-Achse & PV-Prognose:** Monats-Chart zeigt wie im Original immer alle Kalendertage (`1..31`) sowie gelb schraffierte PV-Prognose-Balken (`ep-hatch-pv`) für heute/morgen aus `Forecast.Solar`.

## 1.41.0
- **Stromherkunft nach Verbraucher (PV / BYD / Netz) (`energy_db.py`, `energy_portal.py`, `main.py`, `energy_portal.js`, `app.js`, `styles.css`, `help_registry.py`):**
  - **10-Sekunden-Integrator (Proportional-Mix):** Berechnet alle 10 Sekunden anteilig aus ☀️ PV direkt, 🔋 BYD-Entladung und ⚡ Netzbezug den Verbrauch für **Wattpilot 1**, **Wattpilot 2**, **Heizung (Vitocal + Frischwassermodul Vitotrans & Zirkulation via Smart Meter 2)** und **Rest-Haushalt** und speichert tagesgenaue Summen in `consumer_source_daily` (`energy_history.db`) inkl. Shutdown-Flush.
  - **Ladesessions & Kosten/Ersparnis:** Trackt laufende & letzte Wallbox-Ladesessions (`wallbox_sessions`) sowie echte Netzkosten (`Netz-kWh × Tarif`) und PV+BYD-Ersparnis in € für **Tag / Monat / Jahr / Gesamt**.
  - **UI-Integration:** Neue Hauptkarte im **Solar.web-Klon**, kompakte Heizungs-Karte im **ViCare-Klon** sowie Stromherkunft-Sektionen (inkl. Aktuelle/Letzte Ladung, Heute & Monat) in den **Wattpilot 1 & 2**- und **Vitocal**-Detail-Sheets über `GET /api/energy/consumer-mix`.
- **Einklappbare Wochen-Zeitprogramme im ViCare-Klon (`energy_portal.js`, `styles.css`):**
  - Die Karte *„🗓️ Wochen-Zeitprogramme (Heizung & Warmwasser)“* startet standardmäßig eingeklappt mit kompakter Sollwert-Zusammenfassung in der Kopfzeile (`Heizung 18/20/22 °C · WW 49 °C · Hysterese … K`) und klappt per Antippen auf.

## 1.40.0
- **Vollbild, Zoom & Zeit-Scrollen für alle 5 Diagramme im Solar.web- & ViCare-Klon (`energy_portal.js`, `styles.css`, `help_registry.py`):**
  - **Vollbild-Umschaltung:** Doppelklick / Doppeltipp auf jedes der 5 Diagramme (Solar-Tageskurve, Solar-Balkendiagramm, Vitocal-Tageskurve, Vitocal-Balkendiagramm, Erweiterte Berichte) sowie `⛶`-Button oben rechts am Chart (`×` oder `Esc` schließt). Auf anklickbaren Solar-Balken entprellt (~245 ms), sodass Doppeltipp sauber ins Vollbild statt in den Tag springt.
  - **Touch- & Maus-Gesten:** 2-Finger-Pinch bzw. Mausrad (nur im Vollbild, auf Cursor zentriert) für Zoom `1,0×–12×` sowie `−`/`+`/`↺` + Tasten `+`/`-`/`0`. Touch-Langdruck (~300 ms + Haptik + `↔ Ziehen zum Scrollen`) und PC-Maus-Ziehen bzw. Pfeiltasten für horizontales Zeit-Scrollen.
  - **Dynamische Y-Achsen, Clipping & Mini-Zeitbalken:** Leistungs-/Energie- und Außentemperatur-Skalen passen sich dem sichtbaren Ausschnitt an (BYD SoC `0–100 %` & COP `0–6,0` bleiben fest); Überziehen über Ränder blättert automatisch zum vorigen/nächsten Zeitraum, unten steuerbar über einen ziehbaren Mini-Zeitbalken.

## 1.39.1
- **Fix Viessmann IoT v2 Geräteauswahl für Zeitprogramme & Hygiene (`vitocal_provider.py`):** `_select_vitocal_iot_target()` überspringt `gateway` (`E3_TCU10_x16`) sowie virtuelle Raumregler (`RoomControl-*`) und adressiert gezielt das Wärmepumpen-Gerät `id='0'` (`E3_Vitocal_16`), sodass `heating.dhw.schedule` und `heating.dhw.hygiene` zuverlässig geschrieben werden.

## 1.39.0
- **Smarte Warmwasser-Automatik & aktiver Heizstab-Wächter (`dhw_automation.py`, `main.py`, `energy_portal.js`, `styles.css`, `help_registry.py`):**
  - **Datenbasierte WW-Optimierung (600-l-Vitocell-140-E + Frischwasserstation + Schichtbetrieb):** Basisbetrieb auf `49 °C`, breite Hysterese (`7,0 K Ein / 1,0 K Aus` → `42–50 °C`), 24/7-Zeitfenster (`00:00–24:00`) und vollständige Deaktivierung des wöchentlichen 60-°C-Hygieneprogramms (Kalk- & Wärmetauscherschutz).
  - **PV-Überschuss-Boost & tägliche Mittags-Hauptladung:** `evaluate_dhw_automation(...)` (deterministisch im 60-s-Loop `_dhw_auto_loop`) hebt bei echtem PV-Überschuss (`BYD >= 85 %` & `PV >= 1400 W`, Aus `< 78 %` / `< 600 W`) auf `53 °C` (Kalkschutz-Limit `<= 55 °C`) und startet im Mittagsfenster (`13:00–15:30`) bei Puffer `< 46,5 °C` 1× täglich eine Einmalladung. Notstrom-sicher und `open3e`-ready.
  - **Aktiver Heizstab-Wächter:** Überwacht `sensor.e3_vitocal_16_heizstab_starts` bei jedem automatischen Boost-/Mittagslauf; steigt der Zähler oder verlässt WW den `Eco`-Modus (`efficient`), stoppt der Wächter den Lauf sofort (`ww_boost_stop` + Rückkehr auf Basis `49 °C`), aktiviert die Schutzsperre und warnt per Push an `mobile_app_z_fold_8_ralf`.

## 1.38.2
- **Backup-Hinweis nur bei tatsächlich aktivem Parallel-Add-on (`gdrive_backup.py`, `app.js`):** Blendet die blaue Info-Box in der Home-Assistant-Kachel im Normalbetrieb komplett aus (`collision_info.parallel_addon_active = False`, `note = None`) und zeigt sie nur dann mit dem Text *„Hinweis: Paralleles Backup-Add-on erkannt – Offline Home Control verwaltet und rotiert lokal ausschließlich eigene Vollbackups.“*, wenn tatsächlich ein zweites Backup-Add-on aktiv läuft.

## 1.38.1
- **Zielordner „Home Assistant“, Schutz für `backup_emergency_kit` & Bestands-Sync (`gdrive_backup.py`, `main.py`, `app.js`, `help_registry.py`):**
  - Verwendet für Vollbackups direkt den bereits vorhandenen Google-Drive-Ordner **`Home Assistant`** (kein neuer Ordner; cached Folder-IDs werden explizit gegen den Ordnernamen geprüft und automatisch migriert).
  - Filtert und löscht bei der Google-Drive-Rotation ausschließlich `.tar`-Snapshot-Dateien — sonstige Dateien wie `home_assistant_backup_emergency_kit_*.txt` werden weder mitgezählt noch angetastet.
  - Neuer Endpunkt `POST /api/ha/backup/sync-existing` inkl. `prune_local_all_snapshots` zum einmaligen Hochladen des aktuellsten vorhandenen Voll-Snapshots in den Ordner `Home Assistant` und anschließender Bereinigung älterer lokaler Snapshots.

## 1.38.0
- **Home-Assistant-Kachel: Automatisches Vollbackup, Google Drive Sync & Rotation (`gdrive_backup.py`, `main.py`, `app.js`, `styles.css`, `help_registry.py`):**
  - **Persistenter Backup-Zeitplan & Async-Scheduler (`HAFullBackupManager`):** Standardwerte sofort aktiv (**Wöchentlich**, **Montag**, **03:00 Uhr**, Aufbewahrung **2 lokal** / **5 Google Drive**). Unterstützt **Wöchentlich** (*Montag–Sonntag*) und **Monatlich** (*1.–28.*) sowie manuelle Auslösung per API (`GET /api/ha/backup/config`, `POST /api/ha/backup/config`, `POST /api/ha/backup/run-now`).
  - **Direkter Streaming-Upload & sichere Rotation:** Erstellt über Supervisor `POST /backups/new/full` ein vollständiges System-Snapshot, streamt das `.tar`-Archiv in 8-MiB-Chunks direkt in den Google-Drive-Ordner `HomeAssistant_Full_Backups` und rotiert anschließend sowohl lokale Vollbackups (`type == "full"`, schützt Teilbackups) als auch alte Drive-Snapshots.
  - **UI & Kollisionshinweis in der HA-Kachel:** Status-Karten (*Letztes Vollbackup*, *Nächster Lauf*, *Lokal X / max. 2*, *Google Drive Y / max. 5*), Live-Fortschrittsbalken während `run-now`, Hinweis zu `sabeechen/hassio_google_drive_backup`, Zeitplan-Formular mit **„Zeitplan speichern“** und Sofort-Button **„☁️ Vollbackup jetzt starten“**.

## 1.37.0
- **ViCare-Klon: Wochen-Zeitprogramme Heizung & Warmwasser, Hysterese & Hygieneprogramm (`vitocal_provider.py`, `energy_portal.js`, `main.py`, `styles.css`):**
  - **Zeitprogramm Heizung (Mo–So, 24h-Zeitleiste):** Temperatur-Stufen **Reduziert** (`18 °C`), **Normal** (`20 °C`) und **Komfort** (`22 °C`), farbig codierte 24h-Zeitbalken im 10-Minuten-Raster (bis zu 4 Fenster/Tag), Tages-Editor, **Tag kopieren** (*Mo–Fr / Sa–So / Alle / Einzeltage*) sowie **Zurücksetzen** über `heating.circuits.1.heating.schedule`.
  - **Zeitprogramm Warmwasser, Hysterese & Hygiene (Mo–So):** Wunschtemperatur, Betriebsart (`Eco` / `Komfort` / `Aus`), **Ein- & Ausschalt-Hysterese** (`number.e3_vitocal_ww_hystereseschalter_ein/aus`), **Hygieneprogramm / Legionellenschutz** (`heating.dhw.hygiene`, `.trigger`, `.temperature.hygiene` wöchentlich/täglich), **Tag kopieren** sowie **„Zeitprogramm für Heizkreis übernehmen“** (wandelt Heizfenster automatisch in kombinierte WW-Freigaben um).
  - Sauber gekapselt über `VitocalScheduleService` — liest/schreibt im Übergangsbetrieb über die Viessmann IoT v2 API und schaltet beim späteren Wechsel auf **Lokal CAN (`open3e` / MQTT)** nahtlos um.
- **Optimistic UI & Cloud-Sync-Lock gegen 60–90 s ViCare-Verzögerung (`vitocal_provider.py`, `energy_portal.py`, `main.py`, `energy_portal.js`):**
  - `VitocalSyncLock` hält neu gesetzte Zielwerte (Modi, Temperaturen, Hysterese, Hygiene, Zeitprogramme) im `vicare_cloud`-Betrieb bis zur echten Bestätigung (max. 110 s) aktiv gegen ältere Polling-Werte und stößt im Hintergrund gezielte `homeassistant.update_entity`-Refreshes an.
  - Zeigt am betroffenen Regler/Zeitprogramm ein dezentes **`⏳ Cloud-Sync läuft…`**-Badge; im Modus **`open3e_mqtt`** greift sofort wieder Echtzeit-Bestätigung ohne Cloud-Sperrzeit.

## 1.36.1
- **Fix HA-Recorder Außentemperatur-Backfill (`cloud_migration.py`):** Korrigiert den Signatur-Aufruf an `HomeAssistantClient.fetch_statistics(...)` für `sensor.e3_vitocal_aussentemperatur` (Stunden- & Tageswerte ab `2025-05-31`) und füllt verbleibende HA-Aufzeichnungslücken (`2025-06` sowie `2025-09..2026-02`) lückenlos aus dem Open-Meteo-Archiv auf.

## 1.36.0
- **Solar.web BYD-Perspektiven & 5-Minuten-SoC-Achse (`energy_db.py`, `energy_portal.js`, `styles.css`):**
  - 4 umschaltbare Analyse-Perspektiven für Monats-, Jahres- und Gesamt-Balkendiagramme mit gestapelter BYD-Speicher-Aufschlüsselung: **Produktion** (`Direkt` + `In BYD gespeichert` + `Einspeisung`), **Verbrauch** (`Direkt` + `Aus BYD bezogen` + `Netzbezug`), **Rentabilität (€)** (`Einspeise-Ertrag` + `Eigenverbrauchs-Ersparnis`) und **Kosten (€)** (`Ersparnis` + `Netzbezugskosten`).
  - Tageskurve (5-Minuten-Auflösung) ergänzt um eigene rechte **Y-Achse (0–100 %)** für die durchgehende grüne BYD-Ladezustandslinie sowie BYD-Laden/-Entladen und Wattpilot 1+2.
- **ViCare „Erweiterte Berichte“ & Einheitliches Hover-/Touch-Scrubbing (`energy_db.py`, `cloud_migration.py`, `energy_portal.js`, `main.py`):**
  - Neuer Bereich **📊 Erweiterte Berichte** mit freier Von–Bis-Zeitspanne ab `21.09.2023`, 5 Granularitäten (`Stündlich`, `Täglich`, `Wöchentlich`, `Monatlich`, `Jährlich`), Kennzahl-Umschalter (`Strom` vs. `Wärme`), schattiertem Außentemperatur-Band (**Max**, **Ø gestrichelt**, **Min °C**) sowie **Datenreihen-Details** (*Aktuelle Chart-Ansicht* vs. *Gesamter Zeitraum* × *Energie* vs. *Außentemperatur*).
  - Rückwirkender Außentemperatur-Import (`POST /api/energy/migration/outdoor-temps` über Open-Meteo `2023-09-21..2025-05-30` + lokalen HA-Recorder `sensor.e3_vitocal_aussentemperatur`) inkl. laufender stündlicher/täglicher Mitschrift im 5-Minuten-Sampler.
  - Einheitliches Maus-Hover (`mousemove`) und Touch-Scrubbing (`pointermove`) mit folgendem Vertikal-Cursor und schwebender Detail-Box auf **allen** Solar.web- und ViCare-Charts (kurzes Antippen zoomt weiterhin bzw. pinnt die Detail-Box).
- **Automatische Sicherung nach Google Drive (`gdrive_backup.py`, `main.py`, `energy_portal.js`):**
  - Crash-sicherer SQLite-Hot-Snapshot (`sqlite3.Connection.backup()`) + Archivierung von `energy_history.db` und allen CSV/TSV-Exporten täglich um `03:30 Uhr` + Google-Drive-v3-Upload nach `HomeAssistant_Energy_Backup` (inkl. Status-Karte, **„☁️ Jetzt auf Drive sichern“**-Button & OAuth2-Setup in *⚡ Energie & Heizung*) sowie Supervisor-Integration für *Home Assistant Google Drive Backup* (`sabeechen`).

## 1.35.4
- **Vitocal 250-A Historien-Lückenschluss (21.09.2023–2026) & HA-Statistik-Import (`cloud_migration.py`, `main.py`):**
  - Verteilte VDI-2067-Heizgradtage + Warmwasser-Basislast ergänzen fehlende Monate `2023-09..2025-11` (Strom) sowie `2023-09..2026-03` (Wärme) exakt auf die abgelesenen ViCare-Jahressummen (`2023: 1.520 / 6.090 kWh`, `2024: 3.850 / 15.900 kWh`, `2025: 5.070 / 18.300 kWh`, `2026: ~4.310 / ~15.200 kWh`) unter voller Erhaltung realer ViCare-Monatswerte.
  - `build_ha_import_tsv_files()` verteilt jetzt beide Vitocal-Zähler (`energie_heute` & `warmeenergie_heute`) lückenlos und überschneidungsfrei bis zurück zum IBN-Datum `2023-09-21` in `ohc_history_delta_import.tsv`.

## 1.35.2
- **Direkter `PyViCare`-Export in isolierter `.venv` (`/share/cloud-backup/vicare/.venv`) & vollständige Zeitreihen-Sicherung (`cloud_migration.py`, `energy_db.py`, `main.py`):**
  - Neuer Endpunkt `POST /api/energy/migration/vicare-pyvicare` legt eine isolierte Python-`.venv` mit `PyViCare` an, meldet sich über temporäre Umgebungsvariablen (`VICARE_USER`, `VICARE_PASS`, `VICARE_CLIENT_ID` — niemals gespeichert/geloggt) an, sichert `fetch_all_features()` vollständig als `vicare_full_snapshot.json` und exportiert alle `day`/`week`/`month`/`year`-Zeitreihen, Summen und Zählerstände nach `vicare_historie_zeitreihen.csv` sowie in die neue SQLite-Tabelle `vitocal_timeseries` + `vitocal_daily/monthly/yearly` und aktualisiert die HA-Langzeitstatistik-Importdatei.
  - Solar.web 5-Minuten-Resume überspringt jetzt bereits importierte Tages-/Monatsläufe sofort.

## 1.35.0
- **Solar.web- & ViCare-Klon in Offline Home Control („⚡ Energie & Heizung“) inkl. Cloud-Migration & `open3e`-CAN-Vorbereitung (`energy_db.py`, `cloud_migration.py`, `vitocal_provider.py`, `energy_portal.py`, `energy_portal.js`, `main.py`, `index.html`, `app.js`, `styles.css`, `help_registry.py`):**
  - **Neues persistentes SQLite-Langzeitarchiv (`/share/cloud-backup/energy_history.db`):** Speichert 5-Minuten-Kurven, Tages-, Monats- und Jahresbilanzen für PV/Solar.web und Vitocal/ViCare sowie konfigurierbare Stromtarif-Zeiträume — inklusive automatischem lokalen 5-Minuten-Hintergrund-Sampler.
  - **Resumable Cloud-Export- & HA-Import-Pipeline (`cloud_migration.py`):**
    - Fronius Solar.web Export (WSO2 OIDC + Chart-API, ohne gespeicherte Zugangsdaten) für Monats-, Tages- und jahresweise 5-Minuten-Daten ab `2022-01-01` nach `/share/cloud-backup/solarweb/` + SQLite.
    - Viessmann ViCare Export (HA Diagnostics + `vitocal_history.json` + komplette HA-Recorder-Langzeitstatistik) nach `/share/cloud-backup/vicare/` + SQLite.
    - Vorbereiter & Auslöser für `klausj1/homeassistant-statistics` (`import_statistics`) mit exakter Übergangs-Prüfung vor den bestehenden HA-Statistik-Starts (`2026-03-31` / `2026-02-28`).
  - **Solar.web-Klon (100 % lokal, Tab 1):** Animierter 5-Knoten-Live-Energiefluss (PV 22 kWp [GEN24 + Symo], GEN24 Hub, BYD HVS 20 kWh + SoC %, Stromnetz, Hausverbrauch mit Live-Aufschlüsselung für Vitocal, Wattpilot 1, Wattpilot 2 & Rest-Haus), interaktive Offline-SVG-Charts (`Tag` / `Monat` / `Jahr` / `Gesamt` mit Reinzoomen) sowie konfigurierbare Tarif-Zeiträume für die Ertragsformel `(Eigenverbrauch × Bezugspreis) + (Einspeisung × Vergütung)`.
  - **ViCare / Vitocal-Klon (Tab 2, bereit für `open3e` CAN-Bus):** Live-Status, Kältekreis- & Inverter-Diagnose, Live-/Tages-COP & SCOP/JAZ, Schnellsteuerung (Betriebsmodus, Heizkreis-/WW-Soll, WW-Betriebsart, Einmalladung), historische Strom-vs.-Wärme-Charts (`Tag` / `Monat` / `Jahr` / `Gesamt`) sowie gekapselter `VitocalProviderConfig`-Umschalter (`☁️ ViCare Cloud` ↔ `🔌 Lokal CAN / open3e MQTT`).
  - **Navigation & Hilfe:** Erreichbar über Menü-Drawer (*⚡ Energie & Heizung*), direkten Klick auf die obere Live-PV-Leiste sowie Schnelllinks in den Fronius- und Vitocal-Detailansichten; vollständige `?`-Hilfe in `help_registry.py` und Unit-Tests ergänzt.

## 1.34.2
- **Notstrom-Steuermodus jederzeit sichtbar — auch in der Familienansicht & direkt auf der Hausmeister-Kachel (`caretaker.py`, `app.js`, `styles.css`, `help_registry.py`):**
  - **Hausmeister-Notstrom-Karte (Familienansicht):** Die Zeile *„Steuer-Modus (im Notstrom)“* wird außerhalb des Bearbeitungsmodus nicht mehr ausgeblendet, sondern zeigt den aktuell eingestellten Modus als farblich hervorgehobenes Status-Badge (`🤖 Automatik`, `▶️ Normal (erzwungen)` oder `🛑 Not-Standby (erzwungen)`) inklusive Live-Erklärung (schreibgeschützt, änderbar im Bearbeitungsmodus).
  - **Hausmeister-Kachel (Startseite):** Zeigt den aktuellen Notstrom-Steuermodus (`⚡ 🤖 Auto`, `⚡ ▶️ Normal`, `⚡ 🛑 Not-Standby`) bzw. einen aktiven Notstromfall (`🚨 NOTSTROM`) direkt als kompaktes Badge neben dem Hausmeister-Status an — sowohl in der Familien- als auch in der Bearbeitungsansicht.
  - **Sofort-Sync & Fallback-Fix:** Beim Umschalten des Steuermodus aktualisiert sich die Hausmeister-Kachel im Hintergrund sofort mit; das letzte verbleibende Komfort-Fallback in `CaretakerEngine.simulate_notstrom()` wurde ebenfalls auf `Eco` (`efficient`) vereinheitlicht.

## 1.34.1
- **Notstrom-Trockentest & Warmwasser-Standard (`notstrom.py`, `main.py`, `app.js`):**
  - Standard-Warmwasser-Modus in der Notstrom-Simulation und in allen 4 Trockentest-Presets auf **`Eco` (`efficient`)** umgestellt (entspricht dem realen Dauerbetrieb der Vitocal 250-A). *Komfort* bleibt als optionaler Sonderfall im Dropdown zum Testen des Heizstab-Sicherheitsnetzes auswählbar.
  - Vitocal-KPI-Untertitel zeigt klar `🔒 Heizstab aus` bei Eco/Aus bzw. `⚠️ Heizstab möglich` bei Komfort.
- **Ausführliche Erklärung der 3 Notstrom-Steuermodi (`help_registry.py`, `app.js`, `styles.css`):**
  - Neuer eigener Hilfe-Abschnitt **„🎛️ Die 3 Notstrom-Steuermodi (Automatik · Normal · Not-Standby)“** in `help_registry.py` (UI-`?`-Hilfe & Offline Home KI) mit klarer Abgrenzung, Wirkungsbereich (greift nur im aktiven Notstromfall), Folgen für BYD-Akku/EVU-Sperre und Einsatzempfehlung.
  - Direkte kontextuelle Kurz-Erklärung unter den 3 Steuermodus-Buttons (`🤖 Automatik`, `▶️ Normal`, `🛑 Not-Standby`) plus Tooltips direkt in der Hausmeister-Notstrom-Karte.

## 1.34.0
- **Wetter- & jahreszeitabhängige Notstrom-Prozedur für Fronius GEN24 Full-Backup & Viessmann Vitocal 250-A (`notstrom.py`, `caretaker.py`, `controllers.py`, `main.py`, `app.js`, `styles.css`):**
  - **100 % lokale Doppel-Erkennung & Zustandsautomat:** Erkennt Netzausfälle über `GEN24 BackupMode` (lokale Solar-API & HA) plausibilisiert mit Netzfrequenz/Netzleistung am Smart Meter (`≥ 15 s`), zeigt während der 90–120-Sek.-Umschaltpause den Vorwarnzustand `UMSCHALTUNG`, beschleunigt den Hausmeister-Loop im Notstromfall automatisch auf **20 Sek.** (Enforcement-Loop gegen Vitocal-Neustart) und setzt nach **5 Min. stabilem Netz** (`RUECKKEHR_HYSTERESE`) alle gespeicherten Originalwerte sauber zurück.
  - **Dynamisches 3-Stufen-Modell + Praxis-Heizstab-Schutz:**
    - **Stufe 0 (Normal / Sonne):** Bei ausreichendem BYD-SoC (≥ 65 %) und PV-Leistung/Prognose läuft die Heizung normal weiter — aber **Warmwasser `Komfort` (`efficient_with_min_comfort`) wird bereits in Stufe 0 auf `Effizient` (`efficient`) heruntergestuft**, um den 8-kW-Heizstab dieser Vitocal 250-A zuverlässig zu verhindern.
    - **Stufe 1 (Sparen):** Raumprogramm `reduced` + Warmwasser `off` + Abbruch einer laufenden Einmal-Aufladung (mit +10 % SoC-Hysterese).
    - **Stufe 2 (Frostschutz):** Bei kritischem BYD-SoC (≤ 35 %) oder strengem Frost (`≤ 0 °C` + `≤ 50 %` SoC + schwacher PV-Prognose) → Vitocal `standby` + Warmwasser `off`.
    - **Hochlast-Alarm:** Zieht die Vitocal im Notstrombetrieb laut lokalem Smart Meter Heizung `≥ 4.500 W` (Vorzeichen per `abs()` normiert), warnt der Hausmeister sofort per kritischem Push.
  - **Lokaler Cloud-Offline-Fallback & EVU-Vorbereitung:** Ist beim Blackout die ViCare-Cloud nicht erreichbar und zieht die Vitocal `> 400 W`, sendet der Hausmeister einen dringenden Push mit Handlungsanweisung; ein optionaler lokaler Shelly-EVU-Sperrkontakt (`evu_shelly_device_id`, standardmäßig inaktiv) ist komplett vorbereitet.
  - **Strikte Priorität & Wattpilot-Hinweis:** Solange Notstrom aktiv ist, pausiert die Anwesenheits-Heizungsabsenkung (`presence_heating`) automatisch; aktive Wattpiloten erzeugen einen passiven Warnhinweis.
  - **Hausmeister-UI, Overrides & gefahrloser Trockentest:** Neue Live-Statuskarte mit 4 KPIs (BYD-SoC & Restlaufzeit, Vitocal-Last, Außentemperatur, PV-Prognose), 3 Override-Buttons im Bearbeitungsmodus (`Automatik`, `Heizen erzwingen`, `Standby erzwingen`), vollständige Parameter in den Hausmeister-Einstellungen sowie ein einklappbarer **Trockentest / Simulation**-Bereich (4 Presets + eigene Werte, 100 % ohne echte Schaltvorgänge). Neue APIs: `POST /api/caretaker/notstrom/override`, `POST /api/caretaker/notstrom/simulate`.
- **Dauerhafter Fix für „Neu gefunden“-Geräte (`storage.py`, `ha_system.py`, `caretaker.py`, `controllers.py`, `main.py`, `app.js`, `styles.css`):**
  - Virtuelle/automatische System-Kacheln (`ha_caretaker`, `ha_smoke`, `ha_system`, `shelly_button`) erhalten beim Anlegen/Aktualisieren kein `is_new = True` mehr; bestehende fehlerhafte `NEU`-Markierungen werden beim Start automatisch bereinigt.
  - Schlafende `shelly_button`-Geräte werden bei lokalen Netzwerk-Scans nicht mehr auf `shelly_gen1` zurückgestuft.
  - Jedes Öffnen einer Kachel (Detail/Kamera/Hausmeister) sowie jede Bearbeitung (inkl. Favorit, Kategorie, Schaltschutz) markiert das Gerät sofort über `POST /api/devices/{id}/seen` als gesehen; der Button **„✓ Alle als gesehen markieren“** ist im Filter *„Neu gefunden“* jederzeit sichtbar und klar hervorgehoben.
- **Hilfe, Offline Home KI, Doku & Tests synchronisiert (`help_registry.py`, `voice.py`, `DOCS.md`, `test_offline_home.py`):**
  - Hilfetexte (`app_guide`, `voice`, `caretaker`, `fronius_hybrid`, `vitocal`), Offline- & Gemini-KI (inkl. Live-Abfrage *„Ist Notstrom aktiv?“* und Hilfe-Erklärung *„Wie funktioniert die Notstrom-Prozedur?“*), `DOCS.md` und 5 neue Unit-Tests auf Stand **v1.34.0** aktualisiert.

## 1.33.0
- **Smarte Garagen-Aufnahmen — dynamische Clip-Verlängerung, Cooldown-Bypass & Archiv-Badge (`recorder.py`, `app.js`, `styles.css`):**
  - **Dynamische Verlängerung (+20 s bis max. 60 s):** Jeder `garage_door`-Clip bleibt als 25-Sek.-Öffnungsnachweis erhalten. Erkennt **BLU Garage** während der laufenden Aufnahme echte Bewegung (oder öffnet das Tor während einer laufenden `blu_motion`-Aufnahme), verlängert sich der laufende Clip nahtlos um **+20 Sek. ab Ereignis** bis maximal **60 Sek.** — kein Abreißen mehr beim späten Einfahren oder Aussteigen.
  - **Kein Cooldown-Blocker nach leerem Tor-Clip:** Betritt jemand die Garage erst nach Ende des 25-Sek.-Tor-Clips innerhalb der 30-Sek.-Sperrzeit, überspringt `blu_motion` den `garage_door`-Cooldown und startet sofort (< 1 s) eine neue Aufnahme. Regulärer Cooldown zwischen gleichartigen Events sowie Nest-Duplikat-Unterdrückung bleiben aktiv.
  - **Klare Archiv-Kennzeichnung (`🚪🏃 Tor + Bewegung`):** Wird ein Tor-Clip durch **BLU Garage** verlängert (oder ein BLU-Clip durch Tor-Öffnung), wird der gespeicherte Clip automatisch als **`garage_door_motion`** (`🚪🏃 Tor + Bewegung`) mit eigener Akzent-Badge im Archiv gespeichert — leere Öffnungsnachweise bleiben auf einen Blick als `🚪 Garagentor` erkennbar.
- **Hausmeister Garagentor-Automatik — BLU-Garage-Sicherheitsabbruch & Aktivitätstrennung (`caretaker.py`):**
  - **Sofort-Abbruch bei Bewegung während der Vorwarnung:** Unmittelbar vor dem Schließimpuls (nach der TTS-Vorwarnung) prüft `_safe_close_garage_door` zusätzlich zur Nest-Kamera nun auch **BLU Garage** live über die HA-API (`< 1 Sek.` Reaktionszeit) und bricht das Schließen sofort mit Notfall-Push ab, falls jemand die Garage betritt.
  - **Saubere Trennung von Tor-Nachweis und Bewegung:** `_get_last_garage_recording_ts()` wertet reine `garage_door`-Öffnungsnachweise nicht mehr fälschlich als Bewegung — nur bestätigte Bewegungs-Clips (`blu_motion`, `garage_door_motion`, `motion`, `person`, `preroll_*`) zählen für die Ruhezeit.
- **Hilfe, KI, Doku & Tests synchronisiert (`help_registry.py`, `DOCS.md`, `test_offline_home.py`):**
  - Hilfetexte (`camera`, `recordings`, `caretaker`, `garage_door_shelly`), Offline- & Gemini-KI-Wissensindex, `DOCS.md` und 5 neue Unit-Tests auf Stand **v1.33.0** aktualisiert.

## 1.32.0
- **Einheitliches Hilfe-Standardkonzept & Single Source of Truth (`help_registry.py`, `main.py`, `index.html`, `app.js`, `styles.css`):**
  - Neue zentrale **`help_registry.py`** + **`GET /api/help`** (mit `localStorage`-Offline-Cache) als gemeinsame Datenquelle für alle UI-Hilfen und die Offline Home KI — alle älteren, verstreuten Hilfetexte in `app.js` abgelöst und auf Stand **v1.32.0** gebracht (inkl. *BLU Garage* Sofort-Aufnahme, Hausmeister Kombi-Timer, Stufe-3 KI-Richter, 14-Tage-Berichts-Bereinigung).
  - **Einheitlicher `?`-Button in ALLEN Modals:** Ergänzt bei *Sprach- & Befehlssteuerung*, *Kamera-Aufnahmen*, *Shelly-Firmware-Center*, *Google Home Freigaben* und *Gerät bearbeiten* — sowie vollständige Geräte-Hilfen inkl. *Garagentor-Shelly*, *Standard-Shelly*, *3D-Drucker* und *Fallback* (kein Gerät bleibt mehr ohne `?`).
  - **Globales „📖 Hilfe & Handbuch“** im Navigations-Menü mit Live-Suche, Themen-Tabs und dezentem **`Stand: v1.32.0`**-Stempel in jedem Hilfe-Panel.
- **Offline Home KI auf aktuellen Stand gebracht (`voice.py`, `config.py`, `ai_judge.py`, `caretaker.py`):**
  - Standard-Gemini-Modell in `config.py` & `voice.py` einheitlich auf **`gemini-3.5-flash-lite`** angehoben.
  - Sprach-KI (online & offline) kennt jetzt alle neuen Zustände: **Garagentore (`door_open`)**, **Home Assistant Server (`ha_system`)**, **Rauchmelder (`ha_smoke`)**, **Hausmeister (`ha_caretaker`)**, BYD-Reserve, BLU TRV & 3D-Drucker.
  - **Neuer App-Hilfe-Modus in der KI:** Fragen wie *„Wie funktioniert die Garagentor-Automatik?“* oder *„Was macht der Schaltschutz?“* beantwortet die KI direkt aus der zentralen `help_registry.py` (auch 100 % offline!). Kritische Server-Neustarts bleiben bewusst rein manuell mit Admin-PIN.
- **Zukunftssicherheit für alle kommenden Updates (`test_offline_home.py`, `AGENTS.md`, `DOCS.md`):**
  - Neue automatische Wächter-Tests prüfen Version-Sync (`HELP_VERSION == __version__ == config.yaml`), Modal-/Geräte-Hilfe-Vollständigkeit und KI-Abdeckung.
  - Verbindliche Release-Checkliste in **`AGENTS.md`** und grundlegend aktualisierte **`offline_home/DOCS.md`**.

## 1.31.0
- **Garage BLU Motion & Tor-Kontakte: Sofort-Aufnahme (< 1 Sek.) & präziser Hausmeister-Kombi-Timer (`recorder.py`, `main.py`, `caretaker.py`, `app.js`):**
  - **Sofortige Kamera-Aufnahme ohne Cloud-Verzögerung:** Sobald der **Shelly BLU Motion (Reserve)** (`binary_sensor.bthome_sensor_2019_bewegung`) von `off` auf `on` wechselt (unabhängig vom Torstatus) oder **Garagentor 1/2** öffnet (`binary_sensor.garagentor_1_kontakt` / `binary_sensor.garagentor_2_kontakt`), startet der lokale 25-Sekunden-WebRTC-Clip der Garagen-Kamera sofort in unter 1 Sekunde statt erst nach 10–30 Sekunden Nest-Cloud-Latenz.
  - **1 sauberer Clip pro Ereignis (Doppel-Clip-Unterdrückung):** Welcher lokale Trigger zuerst auslöst (Tor oder BLU Motion), startet den Clip; direkt nachfolgende BLU-/Tor- oder nachzüglerische Nest-Events (inkl. Nest-Pre-Roll) werden während aktiver Aufnahme bzw. innerhalb des 30-Sekunden-Cooldowns unterdrückt.
  - **Hausmeister `garage_doors` Kombi-Timer („jüngste Bewegung gewinnt“):**
    - Solange BLU Motion aktiv (`on`) ist, bleibt die Ruhezeit auf `0 Min.` — das automatische Schließen wird zuverlässig blockiert.
    - Ist BLU Motion wieder `off`, zählt das Minimum aus BLU-Ruhezeit, Nest-Kamera-Bewegung und letzter lokaler Garagen-Aufnahme.
    - Fail-Safe: Bei `unavailable`/`unknown` des BLU Motion übernimmt nahtlos die Kamera allein.
  - **UI-Erweiterungen:** Neues Einstellungsfeld *„Bewegungssensor (Garage)“* in den Hausmeister-Einstellungen (`garage.motion_entity_id`) sowie neue Trigger-Badges (`📡 BLU Bewegung`, `🚪 Garagentor`) in der Aufnahmen-Liste.

## 1.30.1
- **Home Assistant Kachel – Hilfe (`?`) & Fix für Abschnitt D „Schnellaktionen & Wartung“ (`app.js`, `styles.css`):**
  - **Hilfe-Button (`?`) neben dem Schließen-`X`:** Vollständige integrierte Hilfe für die Home-Assistant-Kachel (erklärt alle Bereiche A–E, den Direktlink `https://gmeini-ha.duckdns.org/` sowie den Admin-PIN-Schutz).
  - **Abschnitt D nicht mehr ausgegraut & voll funktionsfähig (auch in HA-Ingress & App-WebViews):**
    - Native `window.confirm()`/`window.prompt()`-Dialoge (die in HA-Ingress-Iframes & Mobile-WebViews blockiert werden können) durch eine **integrierte Bestätigungs- & PIN-Eingabe** direkt im Modal ersetzt.
    - Laufende Aktionen (z. B. ein Voll-Backup) sperren nicht mehr alle Buttons in Abschnitt D, sondern nur noch den jeweils aktiven Button.
    - Deutlich hervorgehobene, klar anklickbare Aktions-Buttons (`.is-action`) plus direkte Inline-Ergebnisanzeige für Konfigurationsprüfung und Reloads.

## 1.30.0
- **Neue Kachel „Home Assistant“ in den Favoriten (Raum: Heizungskeller) (`ha_system.py`, `config.yaml`, `storage.py`, `main.py`, `app.js`, `styles.css`):**
  - Virtuelle Favoriten-Kachel (`ha_system:home_assistant`) im Raum **Heizungskeller** mit Live-Kompaktanzeige (Core-Version, CPU %, RAM %, CPU-Temperatur, Speicher/DB-Badge, Update-Badge) und Direkt-Button zur Weboberfläche (`https://gmeini-ha.duckdns.org/`).
  - Aktiviert `hassio_api: true` (`hassio_role: manager`) für direkten Zugriff auf Host-Telemetrie, Add-ons, Supervisor-Updates, Voll-Backups und Host-Neustart.
  - Vollständiges Detail-Modal (A–E): System- & Gesundheitsstatus (CPU/RAM/Disk/CPU-Temp/Uptime/DB-Größe + nicht verfügbare Entitäten), Updates & Voll-Backup, Add-on-Übersicht mit Start/Stopp/Neustart, Schnellaktionen (Konfigurationsprüfung, YAML-/Automationen-/Skripte-/Szenen-/Templates-Reload, Core-Neustart, Host-Reboot) sowie Diagnose (Error-Log & letzte Automationen).
  - Abgestufter Schutz über die bestehende `admin_pin`: Core-Neustart, Host-Reboot sowie Add-on-Stopp/-Neustart verlangen Bestätigung + Admin-PIN; Config-Check, Reloads und Voll-Backup funktionieren direkt per Klick.

## 1.29.3
- **Google Home Freigaben – Speicher-Leiste fest unten verankert (`index.html`, `styles.css`, `app.js`):**
  - `.ga-sheet` nutzt nun ein echtes 3-Zonen-Flex-Layout (Kopfzeile oben fix, `.ga-modal-body` scrollt dazwischen allein, `#ga-footer` liegt außerhalb des Scroll-Bereichs fest am unteren Rand) — komplett ohne `position: sticky`, sodass der Button *„💾 Speichern & mit Google synchronisieren“* nicht mehr mitten im Bild hängen bleibt.
- **Hausmeister Berichte-Tab – Auto-Bereinigung & Kompakt-Ansicht (`ai_judge.py`, `caretaker.py`, `main.py`, `app.js`, `styles.css`):**
  - Normale Einträge in *KI-Einschätzung*, *Gesendete Push-Meldungen* und *Ereignis- & Aktionsprotokoll* verfallen automatisch nach **14 Tagen** (zusätzlich zu den festen Grenzen 60 / 60 / 150), **Testmeldungen** (`test_push`, `ai_judge_test`, Test-Push-Ereignisse) schon nach **24 Stunden**.
  - Synthetische KI-Testläufe (`🧪 Jetzt testen`) werden aus den **7-Tage-KI-Zählern** herausgehalten, damit die Statistik nur echte Warnungen abbildet (im Verlauf bleiben sie 24 Std. sichtbar).
  - Pro Bereich werden nur die **neuesten 5 Einträge** direkt angezeigt; ältere Einträge liegen eingeklappt in *„Ältere anzeigen (X weitere)“*.

## 1.29.2
- **Nacht-Bereinigung für schlafende Fronius-Wechselrichter (`controllers.py`, `caretaker.py`):**
  - Da klassische Symo-Wechselrichter nach Sonnenuntergang komplett abschalten (`last_seen` bleibt vom Vortag, z. B. 16:01 Uhr), setzt `_clear_stale_sleeping_fronius_day_kwh()` am Folgetag einen noch gespeicherten Vortages-`day_kwh`-Wert auf `0,0 kWh` zurück und merkt ihn für den ersten Aufwach-Poll vor, ohne `online` oder `last_seen` anzufassen.
  - `resolve_pv_day_kwh()` ignoriert im Offline-Fallback ebenfalls Wechselrichter, deren `last_seen` von einem früheren Kalendertag stammt (`is_timestamp_before_today`).

## 1.29.1
- **Nacht-Fix für PV-Tagesertrag & getrennte BYD-Tageswerte (`caretaker.py`, `controllers.py`, `app.js`):**
  - **Ursache behoben:** Der klassische `Fronius Symo 12.5-3-m` setzt `E_Day` um Mitternacht nicht zurück, sondern meldet nachts noch den Vortageswert (z. B. `3,2 kWh`), während der `GEN24` über die lokale Solar-API `E_Day: null` liefert. Dadurch wirkte es im Morgenbericht so, als hätte die PV-Anlage nachts schon Strom erzeugt.
  - `resolve_pv_day_kwh()` im Hausmeister nutzt nun vorrangig den kombinierten, reinen PV-Tageszähler aus Home Assistant (`sensor.solarnet_pv_erzeugung_heute`, um 00:00 Uhr auf `0` zurückgesetzt) und unterdrückt vor Sonnenaufgang (`sun.sun`) bei ≤ 15 W PV-Leistung den veralteten Nachtwert als Fallback.
  - `sanitize_fronius_day_kwh()` im Fronius-Poller unterdrückt den veralteten `day_kwh`-Wert des Symo direkt beim Tageswechsel bzw. Start vor Sonnenaufgang, bis der Wechselrichter morgens zurücksetzt.
  - Tagesbericht & Gemini-Prompt weisen `byd_discharge_day_kwh` (`sensor.byd_..._batterie_entladung_tag`) und `byd_charge_day_kwh` jetzt getrennt aus und stellen klar, dass `pv_day_kwh == 0.0` nachts normal ist.

## 1.29.0
- **3-Stufen-Meldungsmodell – Stufe 3: KI-Kontextrichter im Schattenmodus (`ai_judge.py`, `caretaker.py`, `main.py`, `app.js`, `styles.css`):**
  - Geht eine **Warnung** per Push raus, bewertet Gemini sie danach im Hintergrund anhand reiner Fakten (Meldung, gelernte Normalwerte aus Stufe 2, Push-/Ereignis-Verlauf der letzten 7 Tage, frühere Urteile): **📲 Push sinnvoll**, **📝 Nur Tagesbericht** oder **🔁 Bekanntes Muster** – inkl. Begründung & Sicherheit.
  - Halluzinationsarm: `temperature 0`, erzwungenes JSON-Schema mit festem Enum, strikte Validierung; ungültige Antworten werden verworfen.
  - **Schattenmodus:** Es wird **nichts stummgeschaltet und nichts verzögert** – das Urteil erscheint nur im Ereignisprotokoll, am gesendeten Push und in der neuen Sektion *„🤖 KI-Einschätzung“* (Berichte-Tab, mit 7-Tage-Statistik).
  - **Fail-safe:** Kritische/Notfall-Meldungen sowie Rauchmelder, Shelly-Schutz, Gefriertruhe und Garage gehen nie an die KI. Timeout, offline oder Tageslimit → der Algorithmus entscheidet.
  - Kostenbremse: gleiche Meldung wird 6 Std. aus dem Cache beurteilt, Tageslimit einstellbar (Standard 40 Abfragen), Modell wählbar (Standard `gemini-3.5-flash-lite`).
  - Einstellungen: *Hausmeister → Einstellungen → 🤖 KI-Richter* (an/aus, Modell, Tageslimit, **🧪 Jetzt testen**); API `POST /api/caretaker/ai-judge/test`.

## 1.28.0
- **3-Stufen-Meldungsmodell – Stufe 2: gelernte Normalwerte aus dem HA-Verlauf (`baseline.py`, `caretaker.py`, `ha_client.py`, `main.py`, `app.js`):**
  - Neues Modul `baseline.py` lernt alle 6 Std. aus den HA-Recorder-Langzeitstatistiken der letzten **30 Tage** (rein statistisch, keine KI, 0 €):
    - **Warmwasser-Stundenprofil**: übliche Untergrenze (10.-Perzentil des Stundenminimums) je Uhrzeit – z. B. die nächtlichen Einbrüche 02–04 Uhr auf ~31 °C.
    - **Tages-COP abhängig von der Außentemperatur**: lineare Regression `COP ≈ a + b × T` aus Wärme/Strom pro Tag (nur volle Tage, Steigung nie negativ, keine wilde Extrapolation).
  - `vitocal_health`: Unterschreitet das Warmwasser die feste Schwelle, liegt aber im für **diese Uhrzeit üblichen Bereich** (Toleranz 1 K), gibt es **keine Meldung** mehr (OK „um 03 Uhr üblich“). Ungewöhnliche Werte (z. B. mittags 31 °C) werden weiterhin gemeldet – mit Hinweis auf die gelernte Untergrenze. Unter der **absoluten Untergrenze (25 °C)** wird immer gemeldet.
  - `vitocal_cop`: Ein niedriger COP bei Kälte gilt als normal, wenn er zum Wetter passt (Erwartung ± max(0,4; 2σ) bei Ø-Außentemperatur des Tages). Gemeldet wird nur, was **fürs Wetter auffällig** ist. Live-COP jetzt nach derselben Definition (Wärme/Strom des Tages).
  - **Fail-Safe**: Ohne Verlaufsdaten oder bei Fehlern gelten unverändert die festen Regeln (Stufe 1); Frostschutz/Pumpe werden nie durch Baselines beeinflusst.
  - Neue Parameter: *Gelernte Normalwerte nutzen*, *Toleranz unter gelernter Untergrenze (K)*, *Absolute WW-Untergrenze (°C)*. Im Wächter-Karte: 24-Stunden-Balkenprofil bzw. COP-Formel mit heutiger Erwartung und Button **„↻ Neu lernen“** (`POST /api/caretaker/baselines/refresh`).

## 1.27.0
- **Push-Deep-Links: Antippen einer Hausmeister-Meldung öffnet den Verursacher (`caretaker.py`, `main.py`, `app.js`, `styles.css`):**
  - Jede Push-Benachrichtigung erhält eine eindeutige ID und wird im neuen **Push-Verlauf** (`runtime.push_log`, max. 60 Einträge) mit Wächter, Finding-ID, Gerät, Schweregrad und Uhrzeit gespeichert.
  - Die HA-Companion-App bekommt `clickAction` (Android) bzw. `url` (iOS) = `/<add-on-panel>/ct/<push-id>` – der Tipp auf die Meldung öffnet direkt das Offline-Home-Panel statt der HA-Startseite. Der Panel-Slug wird automatisch über den Supervisor (`/addons/self/info`) bzw. den Container-Hostnamen ermittelt.
  - Das Frontend abonniert das offizielle HA-Panel-Protokoll (`home-assistant/subscribe-properties`), liest die Route und öffnet den **Hausmeister** mit einem Banner **„📲 Angetippte Meldung“**: Originaltext + Uhrzeit, aktueller Status (*noch aktiv* / *inzwischen erledigt* / *stummgeschaltet*), Ereignisse ±30 Min. („Was war los“) sowie Buttons *Gerät öffnen* und *Zum Log*. Die betroffene Meldungskarte wird markiert und in den Blick gescrollt.
  - Danach wird die HA-URL auf das normale Panel zurückgesetzt (kein erneutes Öffnen bei Reload). Fallback ohne HA-Rahmen: `#ct=<push-id>`.
  - Neuer Abschnitt **„📲 Gesendete Push-Meldungen“** unter *Berichte & Log* – auch weggewischte Meldungen lassen sich dort jederzeit nachträglich öffnen.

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

- **Keller PC 3-Zustands-Status (`Online · An` / `🌙 Standby` / `Aus`):** Unterscheidet jetzt auf der Kachel (mit eigenem Standby-Akzent) und im Dialog klar zwischen **An**, **🌙 Standby** und **Aus (Heruntergefahren)**.

## 1.9.1

- **Keller PC Power-Button-Icon:** Gestochen scharfes Inline-SVG-Power-Symbol für den „Herunterfahren“-Button (ersetzt das unter Android fehlende Unicode-Zeichen).

## 1.9.0

- **Keller PC Kachel im Raum Partykeller (WoL, Standby & Herunterfahren):** Automatische Erkennung von `switch.keller_pc` + `button.keller_pc_standby` (sowie automatische Aktivierung von **Herunterfahren** sobald `button.keller_pc_shutdown` oder `rest_command.keller_pc_shutdown` in HA vorhanden ist), inkl. Schaltschutz & KI-Sprachsteuerung.

## 1.8.10

- **Shelly RGBW2 Lichteffekte-Fix:** Blendet den vom Shelly RGBW2 nicht unterstützten Effekt *„Atem“* (Effekt-ID 4, HTTP 400) aus und zeigt die 4 unterstützten RGBW2-Effekte (*Aus*, *Meteor*, *Übergang*, *Blitz*) sauber auf einer Zeile an.

## 1.8.9

- **Bluetti Verzögerungs- & Sprachsteuerungs-Fix:** 30-Sekunden-Hintergrund-Zustellung (2,5 s Schnell-Antwort) jetzt auch für Bluetti (`ha_powerstation`), plus robuster Offline-/Gemini-Sprachbefehl für AC/DC (*„Bluetti DC einschalten“*) ohne falsche „nicht erreichbar“-Meldung.

## 1.8.8

- **Bluetti AC- & DC-Schaltschutz (`Normal` / `Bestätigen` / `Nur Messen`):** AC-Steckdosen (230 V) und DC-Ausgänge (12 V / USB) der Bluetti lassen sich jetzt unabhängig gegen versehentliches Schalten schützen – inkl. Sicherheitsabfrage, Nur-Messen-Sperre (UI, API & KI-Sprache) und Status-Badges.

## 1.8.7

- **Wattpilot-Fix & Next-Trip-Zeitsteuerung:** Zeigt jetzt die echte Hardware-Lademenge des Wattpilot (`connection_charged` als *Aktuelle Ladung* / *Letzte Ladung* & `totally_charged` als *Gesamt geladen*) statt des fehleranfälligen HA-Tageszählers und ermöglicht die direkte Einstellung von **Next Trip Abfahrtszeit** (`wattpilot.set_next_trip`) und **Ziel-Energiemenge (kWh)**.

## 1.8.6

- **Viessmann Vitocal Temperatur-Fix:** Zeigt die von ViCare gelieferte Vorlauftemperatur (`32,3 °C`) jetzt eindeutig als **Vorlauf** unter **Heizkurve (Soll)** (mit aktivem Programm, `1 °C`-Schritten & Rücklauftemperatur-KPI) statt irreführend als Raumtemperatur an.

## 1.8.5

- **Kompakte, fixierte Statuszeile im oberen Header:** PV-, Haus-, Netz-, Akku- und Außentemperatur-Chips sind jetzt als schlanke, einzeilige Leiste direkt in den fixierten Kopfbereich integriert — immer sichtbar beim Scrollen bei minimaler Kopfhöhe.

## 1.8.4

- **Shelly BLU TRV Bluetooth-Verzögerungs-Fix:** 30-Sekunden-Hintergrund-Zustellung für träge Bluetooth-/Heizungsthermostate (keine falschen 502-/„nicht erreichbar“-Meldungen mehr bei Spracheingabe oder Regler) plus 600-ms-Debounce für schnelle `−`/`+`-Klicks.

## 1.8.3

- **Native deutsche Sprachausgabe (TTS) in `OfflineHome.apk` (v1.8.3):** Antworten der KI werden jetzt direkt über Androids native `TextToSpeech`-Engine vorgelesen, inkl. 1-Tipp-In-Place-Update-Button im Hamburger-Menü.

## 1.8.2

- **Zukunftssichere Gemini-Modell-Erkennung:** Wechsel auf aktuelle Flash-Modelle (`gemini-3.5-flash-lite` / `gemini-3.8-flash`) plus automatische Live-Abfrage verfügbarer Gemini-Modelle bei HTTP 404.

## 1.8.1

- **KI- & Sprachsteuerungs-Upgrade:** Gemini Flash 2.5 wird bei hinterlegtem API-Key bevorzugt (inkl. automatischem Modell-Fallback bei Tippfehlern/404, Sensor-/Temperaturfragen & aller Zusatzfunktionen wie Heizung, Warmwasser, Wallbox, Farben & Timer); der Offline-Parser erkennt jetzt auch Nummern (`Garagentor 1` vs. `Garagentor2`), *öffnen/schließen* sowie Temperaturfragen.

## 1.8.0

- **Native Android-App (`OfflineHome.apk`) direkt im Add-on integriert:** Vollbild-App mit eigenem Icon (ohne Chrome-Symbol & ohne Adressleiste), Hell-/Dunkel-Statusleiste, nativer Android-Spracherkennung auch über lokales HTTP, WG-Tunnel-Auswahl als eigene App sowie 1-Klick-Download im Hamburger-Menü (`/download/OfflineHome.apk`).

## 1.7.2

- **Vitocal-Außentemperatur in der oberen Statusleiste** (`🌡️ Außen … °C`, antippbar für direktes Öffnen der Vitocal-Steuerung) sowie verbesserter **Hell-Modus-Kontrast** für alle Energie- & Status-Chips.

## 1.7.1

- **Shelly Add-On Temperatur- & Luftfeuchtigkeitssensoren:** Externe Add-On-Sensoren (Gen1 & Gen2/3/4 Plus Add-On, z. B. DS18B20/DHT22) werden jetzt direkt auf der Kachel (Temperatur & Luftfeuchtigkeit) sowie getrennt von der internen Shelly-Chip-Temperatur im Detail-Sheet angezeigt.

## 1.7.0

- **Drag-&-Drop Kachel-Sortierung im Bearbeitungsmodus:** Kacheln lassen sich nach PIN-Entsperrung per langem Drücken & Ziehen (Touch & Maus, mit Auto-Scroll) frei anordnen; die Reihenfolge wird serverseitig gespeichert und per WebSocket an alle Familien-Geräte synchronisiert (im Familien-Modus geschützt). Zusätzlich zeigt die lokale PWA außerhalb des Heimnetzes einen direkten **WireGuard-Tunnel-Hinweis**, falls keine Verbindung besteht.

## 1.6.0

- Komplett-Integration aller Zusatzfunktionen (Phasen 1–3) mit Detail-Steuerungs-Sheets & Live-Kachel-Indikatoren: Govee & Shelly RGBW/Duo Lichtsteuerung (Helligkeit, RGB, Kelvin, Effekte), lokale Shelly Auto-Aus-Timer & kWh/Temperatur, Fronius Energie-Detail, Fronius Wattpilot Wallboxen, Viessmann Vitocal + Shelly BLU TRV Heizung/Warmwasser-Boost, Bluetti Powerstation, Epson CMYK-Tintenstände, FRITZ!Box Gast-WLAN sowie erweiterte deutsche Sprachbefehle.

## 1.5.1

- Fix für veraltetes CSS/JS in der PWA und im direkten Chrome-Zugriff (`http://192.168.178.195:8099`): automatisches `?v=<version>`-Cache-Busting, `no-cache`-Revalidierung und Network-First Service Worker.

## 1.5.0

- Neues **Hamburger-Menü (`☰`)** für Favoriten, Alle Geräte & alle Räume (inkl. Aktiv-Indikator & mehr Platz auf dem Bildschirm), umschaltbarer **Hell- & Dunkel-Modus** sowie **3-stufige Schriftgröße (Klein / Mittel / Groß)** für bessere Lesbarkeit.

## 1.4.1

- Fix für KI-Spracheingabe über Mikrofon in Home Assistant App (Android WebView) & Browsern: automatischer `MediaRecorder` + Gemini-Audio-Fallback (`POST /api/voice/audio`) mit Pausen-Erkennung, Android-Chrome-Transkript-Fix und klaren deutschen Mikrofon-/Berechtigungs-Hinweisen.

## 1.4.0

- Nativer 100 % lokaler Govee-LAN-Support (`govee_lan`, UDP 4001/4002/4003): automatische Erkennung im Netzwerk-Scan, direktes Schalten, Live-Status-Polling sowie Einbindung in Raum-Aus und Sprachsteuerung.

## 1.3.1

- HTTP-404-Fix für Shelly Gen1 RGBW2 (`/color/0`, `/white/0`), Shelly Bulb RGBW & Dimmer (`/light/0`) sowie Gen2/3/4 Light/RGBW/RGB/CCT-Komponenten (inkl. automatischem Fallback & Caching).

## 1.3.0

- Lokaler WebRTC-zu-MP4 Kamera-Event-Recorder (Bewegung, Person & Klingeln, inkl. Ton, Standard 25s, 30 Tage automatische Aufbewahrung in `/media/offline_home_recordings/`) plus **🎬 Aufnahmen**-Galerie mit Video-Player und **⏺ Aufnehmen**-Button im Live-Modal.

## 1.2.2

- Fix für fehlenden Live-Ton bei Google-Nest-WebRTC-Kameras (gemeinsamer Audio+Video-`MediaStream`, Ton direkt beim manuellen Öffnen, Klingel-Pop-up weiterhin lautlos) plus **„🎙️ Sprechen“**-Schnelllink zu Google Home für Gegensprechen.

## 1.2.1

- Push-to-Livebild für Home Assistant Companion App (45-Sekunden-`recent_doorbell`-Erkennung beim Öffnen über HA Ingress) sowie direkte Deep-Links `?doorbell=1` und `?camera=<entity_id>`.

## 1.2.0

- Google Nest & Home Assistant Kameras (`ha_camera`) mit Live-WebRTC-Stream (`/ws/camera/{id}`) & Snapshot-Fallback, lautloses Türklingel-Pop-up (respektiert Smartphone-„Nicht stören“-Modus, inkl. optionalem Türöffner & Test-Button) sowie Standard-Start im Familien-Modus mit konfigurierbarer PIN-Abfrage (`admin_pin`, Standard `0601`).

## 1.1.0

- Schaltschutz pro Gerät (`normal`/`confirm`/`readonly`), lokale Fronius Live-Energie-Leiste, verriegelter Familien-Modus (`?family=1&lock=1`), „Nur aktive Geräte“-Filter, „Raum ausschalten“ sowie hybride Sprach- & Befehlssteuerung (Offline-Parser + optionaler Gemini-Flash-Fallback).

## 1.0.6

- Serverseitige Favoriten-Ansicht (`favorite` in `/data/devices.json`, `PATCH`/`PUT /api/devices/{id}`, WebSocket-Sync, Tab „★ Favoriten“, Kachel-Stern-Icon, Favoriten-Anpinnen in „Alle“ sowie automatische Favoriten-Vorauswahl im Familien-Modus).

## 1.0.5

- Shelly Cloud Rate-Limit-Pacing (`1,5s` zwischen allen API-Aufrufen) und automatischer 2-Sekunden-Retry bei `"max_req": "Request limit reached!"`.

## 1.0.4

- Fix für Shelly Cloud HTTP 401: striktes `application/x-www-form-urlencoded` mit `User-Agent`, automatischer Fallback auf `POST /interface/device/get_all_lists` & `Authorization: Bearer` sowie ausführlicheres Server-Fehler-Logging.

## 1.0.3

- Automatische Raumzuordnung (Shelly Cloud Raum-Import, HA Entity-Areas, intelligente Namens-Erkennung) sowie installierbare Offline-PWA (`manifest.webmanifest`, `sw.js`, PNG-Icons) und Familien-Modus (`?family=1` + Header-Umschalter).

## 1.0.2

- Mehrstufige automatische Namens- und Raumzuordnung (Shelly `/settings` & `Sys.GetConfig`, Home Assistant Device-/Area-Registry, FRITZ!Box Reverse-DNS PTR) sowie Frontend-Button **„Namen aus HA/Shelly neu abgleichen“**.

## 1.0.1

- Home-Assistant-Supervisor-Kompatibilität an das funktionierende `ai-trading-sim`-Add-on-Muster angeglichen (`repository.yaml`, `offline_home/config.yaml`, `offline_home/Dockerfile`, bereinigte Ordnerstruktur).

## 1.0.0

- Erstveröffentlichung des Home Assistant Add-ons **Offline Home Control**.
