"""Central Help & Knowledge Registry (Single Source of Truth) for Offline Home Control.

All modal help panels, device detail help panels, the global App Handbook, and the
Offline Home AI (both offline keyword lookup and Gemini prompt context) read from this
module so UI documentation and AI knowledge never drift apart.
"""

from __future__ import annotations

import re
from typing import Any

from . import __version__

HELP_VERSION: str = __version__

REQUIRED_MODAL_HELP_KEYS: tuple[str, ...] = (
    "app_guide",
    "voice",
    "camera",
    "recordings",
    "caretaker",
    "shelly_fw",
    "google_assistant",
    "edit_device",
)

REQUIRED_DEVICE_HELP_KEYS: tuple[str, ...] = (
    "ha_system",
    "fronius_hybrid",
    "fronius_symo",
    "vitocal",
    "blu_trv",
    "fritzbox",
    "wattpilot",
    "powerstation",
    "rgbw2",
    "rgb_light",
    "blu_gateway",
    "ha_smoke",
    "shelly_button",
    "ha_pc",
    "garage_door_shelly",
    "shelly_switch",
    "ha_printer",
    "ha_entity_generic",
)


MODAL_HELP: dict[str, dict[str, Any]] = {
    "app_guide": {
        "title": "Offline Home – Handbuch & Kurzanleitung",
        "intro": (
            "Offline Home Control steuert dein Zuhause im modernen Kachel-Design — lokal und "
            "internetunabhängig für Shelly, Govee LAN, Fronius & BLU-Gateways sowie nahtlos erweitert "
            "durch Home Assistant (Nest-Kameras, Vitocal, Wattpilot, Bluetti, FRITZ!Box, Hausmeister & KI)."
        ),
        "keywords": [
            "app",
            "anleitung",
            "handbuch",
            "grundlagen",
            "menü",
            "favoriten",
            "räume",
            "kategorien",
            "bearbeitungsmodus",
            "admin pin",
            "offline",
            "wireguard",
            "übersicht",
        ],
        "blocks": [
            {
                "heading": "🧭 Navigation, Favoriten & Ansichten",
                "items": [
                    "<strong>Seitenmenü (☰):</strong> Wechsle zwischen <em>Favoriten</em>, <em>Alle Geräte</em>, <em>Kategorien</em> (Lichter, Energie, Klima, Sicherheit …) und deinen <em>Räumen</em>.",
                    "<strong>Schnell-Werkzeuge im Menü:</strong> Direkter Zugriff auf <em>🎙️ Sprach- &amp; Befehlssteuerung</em>, <em>🧑‍🔧 Smartphone-Hausmeister</em>, <em>🎬 Kamera-Aufnahmen</em>, <em>🔄 Shelly-Firmware-Center</em> und (im Bearbeitungsmodus) <em>🎙️ Google Home Freigaben</em>.",
                    "<strong>Netzwerk scannen &amp; „Neu gefunden“:</strong> Sucht dein lokales Subnetz nach neuen Shellys, Govee-Lampen, Fronius-Wechselrichtern und Home-Assistant-Geräten ab. Virtuelle System-Kacheln (Hausmeister, Rauchmelder, Home Assistant) und schlafende Shelly Buttons werden nicht fälschlich als „NEU“ markiert; beim Öffnen oder Bearbeiten einer Kachel verschwindet das <em>NEU</em>-Badge automatisch.",
                ],
            },
            {
                "heading": "🔒 Familienmodus, Bearbeitungsmodus & Schaltschutz",
                "items": [
                    "<strong>Familienmodus (Standard):</strong> Schützt alle Einstellungen, Hausmeister-Parameter und Admin-Aktionen vor versehentlichen Änderungen.",
                    "<strong>Bearbeitungsmodus entsperren:</strong> Tippe auf das Schloss-Symbol und gib deine <code>admin_pin</code> ein, um Kacheln zu bearbeiten, Räume/Favoriten zu ändern oder Hausmeister-Regeln anzupassen.",
                    "<strong>Schaltschutz pro Gerät:</strong> Wähle im Bearbeiten-Dialog zwischen <em>Normal</em>, <em>Bestätigung fragen</em> (Sicherheitsabfrage vor jedem Schalten) oder <em>Nur Messen</em> (Schalten komplett gesperrt).",
                ],
            },
            {
                "heading": "❓ Einheitliches Hilfe-Prinzip",
                "items": [
                    "<strong>? in jedem Fenster:</strong> Jedes Dialogfenster und jede geöffnete Gerätekachel besitzt oben rechts neben dem <strong>×</strong> denselben <strong>?</strong>-Button mit der passenden Anleitung.",
                    "<strong>Offline Home KI fragen:</strong> Du kannst auch direkt in der <em>Sprach- &amp; Befehlssteuerung</em> Fragen zur App stellen (z. B. <em>„Wie funktioniert die Garagentor-Automatik?“</em>) — die Antworten stammen aus demselben Handbuch.",
                ],
            },
        ],
        "warning": (
            "<strong>📡 Unterwegs nutzen:</strong> Im Heimnetz läuft alles direkt lokal. Unterwegs funktioniert "
            "die App über Home Assistant (<code>https://gmeini-ha.duckdns.org/</code>) oder deinen WireGuard-VPN-Tunnel."
        ),
    },
    "voice": {
        "title": "Sprach- & Befehlssteuerung (Offline Home KI)",
        "intro": (
            "Steuere Geräte, frage Live-Werte ab oder lass dir App-Funktionen erklären — 100 % offline über "
            "den lokalen Sprach-Parser und bei Internetzugang noch flexibler mit Gemini-KI."
        ),
        "keywords": [
            "ki",
            "sprachsteuerung",
            "sprache",
            "befehl",
            "mikrofon",
            "gemini",
            "offline parser",
            "rückgängig",
            "sprachbefehl",
            "assistent",
        ],
        "blocks": [
            {
                "heading": "⚡ Was du steuern & abfragen kannst",
                "items": [
                    "<strong>Lichter &amp; Schalter:</strong> <em>„Schalte alle Lichter im Keller aus“</em>, <em>„Bar auf warmweiß 60 %“</em>, <em>„Flurlicht in 15 Minuten aus“</em>.",
                    "<strong>Heizung, Wallbox &amp; Energie:</strong> <em>„Heizung im Bad auf 21 Grad“</em>, <em>„Warmwasser Boost starten“</em>, <em>„Wattpilot auf Eco stellen“</em>, <em>„Wie viel PV-Strom erzeugen wir gerade?“</em>.",
                    "<strong>Sicherheit &amp; Status:</strong> <em>„Sind die Garagentore geschlossen?“</em>, <em>„Wie geht es den Rauchmeldern?“</em>, <em>„Wie ist der Status von Home Assistant?“</em>, <em>„Ist Notstrom aktiv?“</em>, <em>„Was meldet der Hausmeister?“</em>.",
                    "<strong>App-Hilfe fragen:</strong> <em>„Wie funktioniert die Notstrom-Prozedur?“</em>, <em>„Wie funktioniert die Garagentor-Automatik?“</em>, <em>„Was macht der Schaltschutz?“</em> oder <em>„Erkläre die BYD-Kalibrierung“</em> — funktioniert auch komplett offline!",
                ],
            },
            {
                "heading": "🛡️ Sicherheit, Bestätigung & Rückgängig",
                "items": [
                    "<strong>Schaltschutz wird immer beachtet:</strong> Geräte mit <em>Nur Messen</em> schaltet die KI niemals; Geräte mit <em>Bestätigung</em> oder Massenbefehle (&gt; 4 Geräte) fragen vor Ausführung nach.",
                    "<strong>Keine kritischen Server-Neustarts per Sprache:</strong> Home-Assistant-Neustarts und Host-Reboots bleiben aus Sicherheitsgründen rein manuell mit Admin-PIN in der Home-Assistant-Kachel.",
                    "<strong>Rückgängig-Button:</strong> Direkt nach einem Schaltbefehl kannst du den vorherigen Zustand mit einem Tipp wiederherstellen.",
                ],
            },
            {
                "heading": "🎤 Mikrofon & Sprachausgabe",
                "items": [
                    "<strong>Mikrofon-Taste:</strong> Sprich deinen Befehl direkt ein (über HTTPS bzw. Gemini-Audio-Transkription). Bei reinem HTTP im LAN nutze alternativ die Mikrofon-Taste deiner Smartphone-Tastatur.",
                    "<strong>Lautsprecher-Symbol oben rechts:</strong> Schaltet das Vorlesen der KI-Antworten ein oder aus.",
                ],
            },
        ],
        "warning": (
            "<strong>💡 Offline-Garantie:</strong> Fällt das Internet oder die Gemini-API aus, übernimmt automatisch "
            "der lokale Offline-Parser ohne Verzögerung — inklusive Status-Abfragen und Handbuch-Suche."
        ),
    },
    "camera": {
        "title": "Kamera-Live-Ansicht & Sofort-Aufnahmen",
        "intro": (
            "Alle Funktionen für WebRTC-Live-Stream, Sofort-Aufnahme per BLU Garage &amp; Tor-Kontakt, "
            "Vollbild, Ton und Türklingel auf einen Blick."
        ),
        "keywords": [
            "kamera",
            "live",
            "webrtc",
            "nest",
            "klingel",
            "türklingel",
            "haustür",
            "vollbild",
            "blu garage",
            "garagenkamera",
            "sofortaufnahme",
            "vorlauf",
        ],
        "blocks": [
            {
                "heading": "🎥 Live-Bild, Vollbild & Zoom",
                "items": [
                    "<strong>Vollbild (⛶):</strong> Vergrößert das Kamerabild auf den gesamten Bildschirm (Querformat optimal).",
                    "<strong>Einpassen / Ausfüllen (⤢ / ⊡):</strong> Im Vollbild oben rechts umschaltbar zwischen vollständigem Bild und bildschirmfüllendem Zuschnitt.",
                    "<strong>↻ Neu verbinden:</strong> Baut den WebRTC-Live-Stream bei Verbindungsabbruch oder Netzwechsel sofort neu auf.",
                ],
            },
            {
                "heading": "⏺ Sofort-Aufnahme (< 1 Sek.) & Doppel-Clip-Schutz",
                "items": [
                    "<strong>⏺ Manuell aufnehmen:</strong> Speichert sofort einen MP4-Clip lokal in der Galerie <em>🎬 Kamera-Aufnahmen</em>.",
                    "<strong>Garage Sofort-Trigger &amp; dynamische Verlängerung:</strong> Erkennt <em>BLU Garage</em> Bewegung oder öffnet Garagentor 1/2, startet der 25-Sek.-Clip in <strong>unter 1 Sekunde</strong>. Tritt während des Clips weitere Bewegung am <em>BLU Garage</em> auf (oder öffnet das Tor während eines BLU-Clips), verlängert sich der laufende Clip automatisch um <strong>+20 Sek. bis max. 60 Sek.</strong>",
                    "<strong>Kein Cooldown-Blocker &amp; Doppel-Clip-Schutz:</strong> Folgt nach einem leeren 25-Sek.-Tor-Clip direkt Bewegung am <em>BLU Garage</em> (auch innerhalb der 30-Sek.-Sperrzeit), startet sofort ein neuer Clip. Verspätete Nest-Events (inkl. Nest-Pre-Roll) werden während aktiver/verlängerter Aufnahme zuverlässig unterdrückt.",
                    "<strong>Automatisches Vorlauf-Archiv:</strong> Bei Bewegung, Person oder Türklingeln an anderen Nest-Kameras sichert Offline Home automatisch einen Clip inklusive Vorlauf.",
                ],
            },
            {
                "heading": "🔊 Ton, Sprechen & Klingel-Pop-up",
                "items": [
                    "<strong>Ton ein/aus:</strong> Beim Öffnen von Hand startet der Live-Ton; bei automatischem Klingel-Pop-up bleibt der Ton stumm (respektiert „Nicht stören“).",
                    "<strong>🎙️ Sprechen (Google Nest):</strong> Live-Ton hören direkt hier — echtes Gegensprechen erlaubt Google Nest aus API-Gründen nur über den Sprung in die Google Home App.",
                    "<strong>🔓 Haustüre öffnen:</strong> Falls ein Türöffner verknüpft ist, lässt sich dieser direkt aus der Kamera-Ansicht betätigen.",
                ],
            },
        ],
        "warning": None,
    },
    "recordings": {
        "title": "Kamera-Aufnahmen & Clip-Archiv",
        "intro": (
            "Alle lokal gespeicherten MP4-Clips deiner Kameras — sortiert nach Datum, filterbar nach Kamera "
            "und klar markiert nach Auslöser."
        ),
        "keywords": [
            "aufnahmen",
            "clips",
            "video",
            "mp4",
            "archiv",
            "badge",
            "auslöser",
            "speicher",
            "aufbewahrung",
            "löschen",
            "download",
            "verlängerung",
            "tor + bewegung",
            "ferngesteuert",
            "blu garage",
        ],
        "blocks": [
            {
                "heading": "🏷️ Auslöser-Badges verstehen",
                "items": [
                    "<strong>🚪🏃 Tor + Bewegung:</strong> Garagentor-Clip, während dessen echte Bewegung über <em>BLU Garage</em> erkannt wurde — dynamisch verlängert (+20 Sek. ab Bewegung, bis max. 60 Sek.).",
                    "<strong>🚪 Garagentor:</strong> Reiner 25-Sek.-Öffnungsnachweis von Garagentor 1 oder 2 (z. B. ferngesteuert geöffnet, ohne dass während des Clips jemand die Garage betrat).",
                    "<strong>📡 BLU Bewegung:</strong> Sofort-Clip der Garagen-Kamera ausgelöst durch den lokalen Sensor <em>BLU Garage</em> (&lt; 1 Sek. Reaktionszeit, bei anhaltender Bewegung bis max. 60 Sek. verlängert; startet nach einem leeren Tor-Clip ohne Cooldown-Pause).",
                    "<strong>🔔 Klingel / 🚶 Person / ⚡ Bewegung:</strong> Clips durch Nest-Türklingel, Personen- oder Bewegungserkennung (inkl. Vorlauf-Archiv).",
                    "<strong>⏺ Manuell:</strong> Von dir per Hand aus der Kamera-Live-Ansicht gestarteter Clip.",
                ],
            },
            {
                "heading": "💾 Wiedergabe, Download & Aufbewahrung",
                "items": [
                    "<strong>Kamera-Filter:</strong> Über die Filter-Leiste oben wählst du gezielt eine einzelne Kamera oder <em>Alle Kameras</em>.",
                    "<strong>Speichern &amp; Löschen:</strong> Jeder ausgewählte Clip kann direkt als MP4 heruntergeladen oder einzeln gelöscht werden.",
                    "<strong>Automatische Bereinigung:</strong> Clips werden standardmäßig <strong>30 Tage</strong> lokal in <code>/media/offline_home_recordings</code> aufbewahrt und danach automatisch aufgeräumt.",
                ],
            },
        ],
        "warning": None,
    },
    "caretaker": {
        "title": "Smartphone-Hausmeister (7 Fachbereiche & KI)",
        "intro": (
            "Der Hausmeister überwacht rund um die Uhr 7 Fachbereiche deterministisch, steuert die "
            "wetter- &amp; jahreszeitabhängige Notstrom-Prozedur (GEN24 + Vitocal 250-A), kombiniert BLU Garage "
            "&amp; Kamera für sichere Garagentore, prüft Warnungen per KI-Kontextrichter und erstellt abends deinen Tagesbericht."
        ),
        "keywords": [
            "hausmeister",
            "caretaker",
            "notstrom",
            "notstrom prozedur",
            "ersatzstrom",
            "stromausfall",
            "blackout",
            "gen24",
            "vitocal",
            "heizstab",
            "steuermodus",
            "steuermodi",
            "override",
            "automatik",
            "normal erzwingen",
            "not standby",
            "trockentest",
            "simulation",
            "evu",
            "garagentor",
            "automatik",
            "anwesenheit",
            "lebenszeichen",
            "tagesbericht",
            "ki richter",
            "schattenmodus",
            "ruhezeit",
            "blu garage",
            "push",
            "stumm",
        ],
        "blocks": [
            {
                "heading": "⚡ Wetter- & Jahreszeit-Notstrom-Prozedur (GEN24 + Vitocal 250-A)",
                "items": [
                    "<strong>Doppel-Erkennung &amp; Zustandsautomat:</strong> Erkennt Netzausfälle 100 % lokal über <em>Fronius GEN24 BackupMode</em> sowie Netzfrequenz/Netzleistung am Smart Meter (≥ 15 s). Nach der 90–120-Sek.-Umschaltpause (<code>UMSCHALTUNG</code>) hält der Hausmeister eine 20-Sek.-Durchsetzungsschleife (<code>NOTSTROM_AKTIV</code>), wartet auf den Neustart der Vitocal und setzt erst nach <strong>5 Min. stabilem Netz</strong> (<code>RUECKKEHR_HYSTERESE</code>) alle Werte sauber zurück.",
                    "<strong>Dynamisches 3-Stufen-Modell &amp; Heizstab-Sicherheitsnetz:</strong> <em>Stufe 0 (Normal / Sonne)</em> lässt die Heizung normal laufen — da deine Warmwasserbereitung standardmäßig auf <em>Eco</em> (<code>efficient</code>) steht, bleibt der 8-kW-Heizstab ohnehin aus; sollte Warmwasser jemals manuell auf <em>Komfort</em> gestellt sein, stuft Stufe 0 es als Sicherheitsnetz automatisch auf <em>Eco</em> zurück. <em>Stufe 1 (Sparbetrieb)</em> schaltet Warmwasser auf <em>Aus</em> und Heizung auf <em>Reduziert</em> (<code>sleep</code>). <em>Stufe 2 (Not-Standby)</em> schaltet die Vitocal auf <em>Standby</em> (Kompressor aus, Frostschutz aktiv) und Warmwasser auf <em>Aus</em>. Rückstufungen erfolgen mit +10 % SoC-Hysterese; bei ≥ 4.500 W Heizlast warnt sofort ein Hochlast-Alarm.",
                    "<strong>Offline-Fallback, Priorität &amp; Trockentest:</strong> Fällt beim Blackout die ViCare-Cloud aus und zieht die Vitocal laut lokalem Smart Meter Heizung &gt; 400 W, warnt der Hausmeister per dringendem Push (ein lokaler Shelly-EVU-Sperrkontakt ist optional vorbereitet). Im Notstromfall pausiert die Abwesenheits-Heizungsabsenkung automatisch. Im einklappbaren <strong>Trockentest / Simulation</strong> (Standard: Warmwasser <em>Eco</em>) prüfst du beliebige Szenarien ohne echte Schaltvorgänge.",
                ],
            },
            {
                "heading": "🎛️ Die 3 Notstrom-Steuermodi (Automatik · Normal · Not-Standby)",
                "items": [
                    "<strong>Wirkungsbereich &amp; Sichtbarkeit:</strong> Die 3 Steuermodi greifen <strong>ausschließlich im aktiven Notstromfall</strong> — im normalen Netzbetrieb bleibt deine Vitocal immer unangetastet. Der aktuell eingestellte Modus ist jederzeit (auch in der Familienansicht) sowohl auf der Hausmeister-Kachel als auch in der Notstrom-Karte sichtbar; zum Umschalten kurz in den Bearbeitungsmodus wechseln.",
                    "<strong>🤖 Automatik (Standard):</strong> Der Hausmeister entscheidet im Notstromfall vollautomatisch zwischen Stufe 0, 1 und 2 anhand von BYD-SoC, PV-Leistung/Prognose, Außentemperatur und +10 %-Hysterese und stellt nach 5 Min. stabilem Stromnetz automatisch den Zustand vor dem Ausfall wieder her.",
                    "<strong>▶️ Normal (Normalbetrieb erzwingen):</strong> Übersteuert die Automatik und hält die Vitocal im Notstromfall fest in <strong>Stufe 0 (regulärer Heiz- &amp; Warmwasserbetrieb)</strong> — selbst bei niedrigem BYD-SoC oder Frost. Eine aktive Drosselung (Stufe 1/2) wird sofort aufgehoben und eine ggf. gesetzte Shelly-EVU-Sperre gelöst. Gedacht für bewusste Ausnahmen (z. B. kurzes Aufheizen); <em>Achtung:</em> ohne PV entleert die Wärmepumpe den BYD-Speicher deutlich schneller. Danach wieder auf <em>🤖 Automatik</em> stellen.",
                    "<strong>🛑 Not-Standby (Not-Standby erzwingen):</strong> Schaltet die Vitocal im Notstromfall sofort fest in <strong>Stufe 2 (Standby: Kompressor aus, Warmwasser Aus, Einmalladung abgebrochen)</strong> — unabhängig von BYD-SoC, PV-Leistung oder Wetter. Der interne Frostschutz der Vitocal bleibt aktiv; ein konfigurierter Shelly-EVU-Kontakt wird ausgelöst. Ideal bei absehbar langem Blackout, um maximale BYD-Laufzeit für Licht, Gefriertruhe und Router/USV zu sichern.",
                ],
            },
            {
                "heading": "📊 Live-Checks, Anwesenheit & Stummschalten",
                "items": [
                    "<strong>Familien-Anwesenheit:</strong> Kombiniert FRITZ!Box- und devolo-WLAN pro Smartphone mit frei wählbaren <em>Lebenszeichen</em> (TVs, Media-Player, PCs/Tablets, Watch, GPS, Google-Sprachbefehle &amp; manuelles Schalten). Als Indikator gewählte Geräte erzeugen keine Fehl-Warnungen.",
                    "<strong>Live-Befunde &amp; Wischen (Bearbeitungsmodus):</strong> Aktive Hinweise nach links wischen (ganz durchwischen = <em>24 Std. stumm</em>) oder 🔕 antippen, um sie für 24 Stunden zu pausieren oder zu archivieren. Rauchalarme sind aus Sicherheitsgründen nie stummschaltbar.",
                ],
            },
            {
                "heading": "🛡️ Garagentor-Sicherheitskette (BLU Garage + Kamera + Nest Mini)",
                "items": [
                    "<strong>Magnetsensoren:</strong> Beide Tore melden lokal über die Shelly-Add-ons <em>Geschlossen</em> oder <em>OFFEN</em> (bei vertauschter Polarität im Einstellungs-Tab <em>Kontakt invertieren</em> aktivieren).",
                    "<strong>Kombi-Timer „Jüngste Bewegung gewinnt“:</strong> Solange der <em>BLU Garage</em> (<code>binary_sensor.bthome_sensor_2019_bewegung</code>) Bewegung meldet, bleibt die Ruhezeit auf <strong>0 Min.</strong> und das Schließen ist blockiert. Danach zählt die kürzeste Ruhezeit aus BLU Garage, Nest-Kamera und echten Bewegungs-Clips (reine leere <code>Garagentor</code>-Öffnungsnachweise setzen den Timer nicht fälschlich zurück) — fällt BLU aus, übernimmt automatisch die Kamera allein.",
                    "<strong>Sprach-Vorwarnung, BLU-Abbruch &amp; Reversierschutz:</strong> Vor dem Schließimpuls warnt optional Nest Mini / Flur Hub per Ansage. Unmittelbar vor dem Impuls prüft der Hausmeister sowohl <em>BLU Garage</em> (&lt; 1 Sek.) als auch die Nest-Kamera live — ein Betreten während der Vorwarnung bricht das Schließen sofort ab. Nach dem Impuls prüft der Hausmeister nach der Nachprüfzeit (Standard 60 s) erneut — bleibt das Tor wegen eines Hindernisses offen, folgt ein Notfall-Push statt eines blinden zweiten Impulses.",
                ],
            },
            {
                "heading": "🧠 Stufe-3 KI-Kontextrichter & Berichte-Tab",
                "items": [
                    "<strong>KI-Einschätzung (Schattenmodus):</strong> Bewertet unkritische Warnungen rein anhand gemessener Fakten und 7-Tage-Verläufe (<em>Push sinnvoll</em> / <em>Nur Tagesbericht</em> / <em>Bekanntes Muster</em>). Sicherheits-Wächter (Rauch, Gefriertruhe, Garagentor, Shelly-Hitze) bleiben immer 100 % deterministisch.",
                    "<strong>Kompakt-Ansicht &amp; Auto-Bereinigung:</strong> Im Berichte-Tab werden pro Bereich die neuesten <strong>5 Einträge</strong> direkt gezeigt (ältere eingeklappt). Normale Einträge verfallen automatisch nach <strong>14 Tagen</strong>, Testmeldungen schon nach <strong>24 Stunden</strong>.",
                ],
            },
            {
                "heading": "⚙️ Bearbeitungs-Schutz & Ruhezeit (22:00–07:00)",
                "items": [
                    "<strong>Strenger Bearbeitungsmodus:</strong> Alle Schwellenwerte, Push-Ziele, der Garagen-Bewegungssensor und Aktions-Buttons sind nur im entsperrten Bearbeitungsmodus sichtbar und änderbar.",
                    "<strong>Nachtruhe:</strong> Normale Hinweise warten bis morgens; nur echte Notfälle (Rauchalarm, Gefriertruhe, Garagentor, Shelly-Überlast/Hitze) durchbrechen die Ruhezeit.",
                ],
            },
        ],
        "warning": (
            "<strong>💡 Tipp:</strong> Im Abschnitt <em>Garagentore &amp; Nest Mini Sprach-Vorwarnung</em> kannst "
            "du jederzeit die Entity-ID des Garagen-Bewegungssensors (Standard: <code>binary_sensor.bthome_sensor_2019_bewegung</code>) "
            "und die gewünschte <em>Ruhezeit ohne Bewegung</em> anpassen."
        ),
    },
    "energy_portal": {
        "title": "⚡ Energie & Heizung (Solar.web & ViCare Klon)",
        "intro": (
            "Ersetzt Fronius Solar.web Premium (100 % lokal) und Viessmann ViCare (aktuell Cloud, "
            "per 1-Klick bereit für lokalen USB-CAN / open3e) direkt in Offline Home Control — "
            "inklusive Stromherkunft pro Verbraucher (PV / BYD / Netz), Langzeit-Historie ab 2022 und lokaler 5-Minuten-Aufzeichnung in "
            "<code>/share/cloud-backup/energy_history.db</code>."
        ),
        "keywords": [
            "solarweb",
            "solar.web",
            "energieportal",
            "energiefluss",
            "ertrag",
            "autarkie",
            "eigenverbrauch",
            "tarif",
            "stromtarif",
            "vicare",
            "vitocal",
            "open3e",
            "can-bus",
            "kältekreis",
            "cop",
            "jaz",
            "vollbild",
            "zoom",
            "scrollen",
            "pinch",
            "stromherkunft",
            "strommix",
            "ladesession",
            "zeitprogramm",
            "vitotrans",
            "verbraucher",
            "prognose",
            "flächenkurve",
            "ladehistorie",
            "csv",
            "solarthermie",
            "flachkollektor",
            "solarkollektor",
            "verbrenner",
            "diesel",
            "bev",
            "jahresfahrleistung",
        ],
        "sections": [
            {
                "heading": "☀️ Tab 1: Solar.web (100 % lokal)",
                "items": [
                    "<strong>5-Knoten-Live-Energiefluss:</strong> Animierte Echtzeit-Darstellung zwischen PV-Anlage (21,89 kWp = GEN24 + Symo), GEN24 Wechselrichter, BYD HVS 20 kWh Speicher (inkl. SoC %), öffentlichem Stromnetz und Hausverbrauch (mit Live-Aufschlüsselung für Vitocal, Wattpilot 1, Wattpilot 2 und Rest-Haus).",
                    "<strong>Original-Solar.web-Farben &amp; 5 Analyse-Perspektiven:</strong> Gelb = Direkt-PV, Lila = Wattpilot 1+2, Korall-Orange = Heizung (Vitocal + Vitotrans), Hellgrün = BYD Speicher, Grau = Netz (Einspeisung/Bezug), Blau = Hausverbrauch/Rest-Haus. Wechsle zwischen <em>☀️ Produktion</em>, <em>🏠 Verbrauch</em>, <em>⚡ Verbraucher</em> (neu: Rest-Haus + Vitocal + Wattpilot), <em>💶 Rentabilität</em> und <em>🔌 Kosten</em>.",
                    "<strong>Tages-Flächenkurve mit BYD SoC (%):</strong> Gestapelte Solar.web-Flächenkurven am Tag (umschaltbar zwischen <em>Produktion</em>, <em>Verbrauch</em> und <em>Verbraucher</em>) inkl. blauer Hausverbrauchslinie und grüner BYD-SoC-Linie (0–100 %, rechte Achse).",
                    "<strong>Vollständige Monats-X-Achse &amp; PV-Prognose:</strong> Im Monats-Chart werden alle Kalendertage (1–31) sowie gelb schraffierte PV-Prognose-Balken (aus Forecast.Solar) angezeigt.",
                    "<strong>Hover &amp; Finger-Scrubbing + Reinzoomen:</strong> Fahre mit Maus oder Finger über jeden Balken bzw. jede Kurve, um eine Detail-Box mit exakten Einzelwerten abzulesen; kurzes Antippen zoomt in den Tag hinein.",
                    "<strong>Ertragsformel (EUR) &amp; Tarife:</strong> Berechnet <code>Eigenverbrauch × (Bezugspreis + EV-Bonus) + (Einspeisung × Vergütung)</code> anhand konfigurierbarer Tarif-Zeiträume (im Bearbeitungsmodus über <em>💶 Tarife</em> pflegbar — inkl. optionalem Eigenverbrauchs-Bonus für EEG-2012-Altanlagen).",
                    "<strong>⚡ Stromherkunft nach Verbraucher (PV / BYD / Netz):</strong> Berechnet alle 10 Sek. per proportionalem Haus-Strommix den Anteil aus ☀️ PV direkt, 🔋 BYD-Entladung und ⚡ Netzbezug für <em>Wattpilot 1</em>, <em>Wattpilot 2</em> (inkl. aktueller/letzter Ladesession), <em>Heizung (Vitocal + Vitotrans)</em> und <em>Rest-Haushalt</em> — inkl. Netzkosten &amp; Ersparnis in € für Tag, Monat, Jahr und Gesamt (historische Tage ab 2022 aus 5-Min.-Solar.web-Archiv).",
                    "<strong>🚗 Solar-BEV vs. Verbrenner (Wattpilot 1 + 2):</strong> Vergleicht den realen PV/BYD/Netz-Lademix gegen deinen vorherigen Verbrenner — mit einstellbarem BEV-Verbrauch (<code>kWh/100 km</code>), Verbrenner-Verbrauch (<code>L/100 km</code>), Kraftstoffart (Diesel/Benzin), Kraftstoffpreis (<code>€/L</code>) und Jahresfahrleistung (<code>km/Jahr</code>), umschaltbar zwischen <em>Nur Netz</em> und <em>Inkl. entg. Einspeisung</em> (inkl. €/100 km, Ersparnis, Liter, CO₂ &amp; Jahreshochrechnung; auch kompakt in den Wattpilot-Detail-Sheets).",
                    "<strong>🔌 Ladehistorie Wattpilot 1 &amp; 2 &amp; CSV-Import:</strong> Einklappbare Historie aller Ladevorgänge (mit Filter WP1/WP2/Alle, Ladezeit, Max-kW, Eco-%, PV/BYD/Netz-% und Kosten/Ersparnis) sowie direktem CSV-Upload für Fronius-Wattpilot-Exporte; abgeschlossene Live-Ladungen werden automatisch fortgeschrieben.",
                    "<strong>⊟ Alle Kacheln einzeln einklappbar &amp; synchronisierte Zeitauswahl:</strong> Jede einzelne Kachel im Solar.web- und ViCare-Klon lässt sich per Tippen auf die Kopfzeile ein-/ausklappen (inkl. kompakter 1-Zeilen-KPI-Vorschau und Button <em>Alle Kacheln ein-/ausklappen</em>) und merkt sich ihren Zustand pro Gerät dauerhaft im Browser (<code>localStorage</code>). Jede zeitabhängige Kachel enthält zudem die synchronisierte <code>Tag | Monat | Jahr | Gesamt</code>-Leiste inkl. <code>◀ ▶</code>-Navigation.",
                ],
            },
            {
                "heading": "🔍 Vollbild, Zoom &amp; Zeit-Scrollen (alle 5 Diagramme)",
                "items": [
                    "<strong>Vollbild umschalten:</strong> Doppelklick (Maus) bzw. Doppeltipp (Touch) auf jedes beliebige Diagramm — oder direkt über den kleinen Button <code>⛶</code> oben rechts am Chart; <code>×</code> oder <code>Esc</code> schließt die Vollbildansicht wieder.",
                    "<strong>Stufenloser Zoom (1,0× bis 12×):</strong> Am Touchscreen mit <strong>2-Finger-Pinch</strong>, am PC mit dem <strong>Mausrad</strong> (auf den Cursor zentriert) sowie über die Kopfzeilen-Buttons <code>−</code> / <code>+</code> / <code>↺</code> (Tastatur: <code>+</code>, <code>-</code>, <code>0</code>). Leistungs-/Energie- und Temperatur-Y-Achsen skalieren sich dynamisch auf den sichtbaren Ausschnitt (BYD SoC und COP bleiben fest).",
                    "<strong>Zeitliches Scrollen (Links/Rechts):</strong> Am Touchscreen <strong>kurz gedrückt halten</strong> (~300 ms, Haptik-Feedback + Hinweis <em>↔ Ziehen zum Scrollen</em>) und dann links/rechts ziehen; am PC <strong>Linksklick halten &amp; ziehen</strong>, Pfeiltasten <code>◀</code>/<code>▶</code> nutzen oder über den interaktiven <strong>Mini-Zeitbalken</strong> unten schieben.",
                    "<strong>Nahtloser Periodenwechsel:</strong> Weiteres Ziehen über den linken bzw. rechten Diagrammrand hinaus blättert automatisch zum vorherigen/nächsten Tag, Monat, Jahr oder Berichtszeitraum.",
                ],
            },
            {
                "heading": "🔥 Tab 2: Vitocal / ViCare &amp; Erweiterte Berichte",
                "items": [
                    "<strong>Live-Status &amp; Kältekreis:</strong> Verdichterstatus/-stunden, elektrische &amp; thermische Leistung, Live-/Tages-COP, SCOP/JAZ, Vorlauf/Rücklauf/ΔT/Puffer/Warmwasser, Volumenstrom, Druck, Pumpenmodulation, Heizstab-Status sowie einklappbare Kältekreis-Diagnose (Heißgas, Sauggas, Verdampfer, Inverter).",
                    "<strong>Schnellsteuerung (Bearbeitungsmodus):</strong> Betriebsmodus, Heizkreis-Soll, Warmwasser-Soll, Warmwasser-Betriebsart (Standard <em>Eco</em> – Heizstab aus) und Einmalige Warmwasser-Aufladung (Boost Start/Stopp). Im ViCare-Cloud-Betrieb zeigt ein <em>⏳ Cloud-Sync läuft…</em>-Badge den optimistisch übernommenen Zielwert bis zur Cloud-Bestätigung.",
                    "<strong>🗓️ Einklappbare Wochen-Zeitprogramme, Hysterese &amp; Hygiene:</strong> Startet kompakt eingeklappt mit Sollwert-Zusammenfassung in der Kopfzeile und öffnet per Antippen die 7-Tage-Zeitleisten (Mo–So, 10-Min-Raster, max. 4 Fenster/Tag) für Heizung (<em>Reduziert</em> / <em>Normal</em> / <em>Komfort</em>) und Warmwasser inkl. <em>Tag kopieren</em>, <em>Zeitprogramm für Heizkreis übernehmen</em>, Hysterese sowie Legionellen-Hygieneprogramm.",
                    "<strong>☀️ Virtueller Solarthermie-Sensor (5 m² Flachkollektoren · 45° Süd-Ost):</strong> Nutzt die dachparallelen GEN24-Strings schattenkompensiert als Einstrahlungssensor, schätzt Live-Wärmeleistung &amp; Tages-/Monats-/Jahres-/Gesamtertrag inkl. Forecast.Solar-Prognose, prüft den Puffer-Temperaturanstieg ohne Verdichter (UI-Hinweis ohne Push) und verschiebt bei ≥ 0,8 kW Solarwärme die Vitocal-Mittagsladung.",
                    "<strong>⚡ Stromherkunft Heizung (Tag | Monat | Jahr | Gesamt):</strong> Eigene 4-Tab-Umschaltung direkt in der Karte (Standard <em>Monat</em>, auch bei aktiver Ansicht <em>Erweiterte Berichte</em>) für die PV/BYD/Netz-Aufteilung samt Netzkosten und Ersparnis auf Basis des Heizungs-Smart-Meters (Vitocal + Vitotrans &amp; Zirkulation).",
                    "<strong>📊 Erweiterte Berichte (Energie vs. Außentemperatur):</strong> Freie Von–Bis-Zeitspanne ab <code>21.09.2023</code> in 5 Granularitäten (Stündlich / Täglich / Wöchentlich / Monatlich / Jährlich) — korreliert Strom- bzw. Wärmebalken mit dem schattierten Außentemperatur-Band (Max, Ø gestrichelt, Min °C) sowie Gesamtwerten vs. aktueller Ansicht.",
                    "<strong>Nahtloser CAN-Bus-Wechsel (open3e):</strong> Über <em>⚙️ Quelle</em> kann nach Einbau des USB-CAN-Adapters von <em>ViCare Cloud</em> auf <em>Lokal CAN (open3e / MQTT)</em> umgestellt werden, ohne Charts oder Historie zu verlieren.",
                ],
            },
        ],
        "warning": (
            "<strong>☁️ Doppelte Google-Drive-Sicherung:</strong> Alle exportierten CSVs "
            "(<code>/share/cloud-backup/solarweb</code> &amp; <code>/share/cloud-backup/vicare</code>) "
            "und <code>energy_history.db</code> werden täglich um 03:30 Uhr automatisch gepackt "
            "(Hot-Snapshot) und bei verknüpftem OAuth2 nach <code>HomeAssistant_Energy_Backup</code> "
            "auf Google Drive hochgeladen — zusätzlich zu den kompletten HA-Snapshots über das Add-on "
            "<em>Home Assistant Google Drive Backup</em>."
        ),
    },
    "shelly_fw": {
        "title": "Shelly-Firmware-Center",
        "intro": (
            "Prüft alle lokal erreichbaren Shelly Gen1/Gen2/Gen3/Gen4-Geräte auf verfügbare Firmware-Updates "
            "und startet Updates kontrolliert direkt über dein lokales Netzwerk."
        ),
        "keywords": [
            "shelly",
            "firmware",
            "ota",
            "update",
            "beta",
            "stable",
            "aktualisieren",
        ],
        "blocks": [
            {
                "heading": "🔄 Prüfen & sicher aktualisieren",
                "items": [
                    "<strong>Nach Updates suchen:</strong> Fragt alle online erreichbaren Shellys parallel nach ihrer aktuellen und verfügbaren Firmware-Version ab.",
                    "<strong>Einzel- oder Sammel-Update:</strong> Du kannst einzelne Geräte gezielt aktualisieren oder alle ausstehenden Updates nacheinander anstoßen.",
                    "<strong>Batterie- &amp; Schlafgeräte:</strong> Batteriebetriebene Geräte (z. B. <em>Shelly Plus Smoke</em> oder <em>Button1</em>) schlafen im Normalbetrieb und nehmen Updates erst beim nächsten Aufwachen oder per Tastendruck an.",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Während eines Firmware-Updates:</strong> Schalte das Gerät nicht stromlos! Ein Shelly "
            "startet nach dem Update automatisch neu und ist für ca. 15–30 Sekunden kurz offline."
        ),
    },
    "google_assistant": {
        "title": "Google Home Freigaben & Sprach-PIN",
        "intro": (
            "Lege zentral fest, welche Geräte über Google Assistant / Google Home per Sprache erreichbar "
            "sind, vergib optionale Sprach-Aliase und verwalte die Sicherheits-PIN für Tore &amp; Schlösser."
        ),
        "keywords": [
            "google home",
            "google assistant",
            "freigaben",
            "pin",
            "sprach pin",
            "synchronisieren",
            "alias",
            "sicherheits pin",
        ],
        "blocks": [
            {
                "heading": "🎙️ Freigaben, Namen & Räume",
                "items": [
                    "<strong>Haken setzen = freigegeben:</strong> Nur aktivierte Geräte werden in <code>google_assistant_entities.yaml</code> für Google Assistant veröffentlicht.",
                    "<strong>Alias &amp; Raum:</strong> Passe den gesprochenen Namen oder Raum gezielt für Google Home an, ohne deine Offline-Home-Kachel umzubenennen.",
                    "<strong>Speichern &amp; Synchronisieren:</strong> Die feste Leiste am unteren Rand schreibt die YAML-Dateien sauber nach Home Assistant und stößt direkt den Google-Sync an.",
                ],
            },
            {
                "heading": "🔐 Sicherheits-PIN für Tore & Schlösser",
                "items": [
                    "<strong>4–6-stellige Google-PIN:</strong> Google Assistant fragt diese PIN ab, bevor sicherheitsrelevante Geräte (z. B. Garagentore oder Türöffner) per Sprache geöffnet werden.",
                ],
            },
        ],
        "warning": (
            "<strong>🔒 Nur im Bearbeitungsmodus:</strong> Änderungen an den Google-Home-Freigaben sind "
            "ausschließlich im entsperrten Bearbeitungsmodus (Admin-PIN) möglich."
        ),
    },
    "edit_device": {
        "title": "Gerät bearbeiten & Schaltschutz",
        "intro": (
            "Passe Anzeigename, Raumzuordnung, Favoriten-Status, Sichtbarkeit und den Schaltschutz "
            "dauerhaft für diese Kachel an."
        ),
        "keywords": [
            "bearbeiten",
            "umbenennen",
            "raum",
            "favorit",
            "ausblenden",
            "schaltschutz",
            "readonly",
            "nur messen",
            "bestätigung",
            "kachel",
        ],
        "blocks": [
            {
                "heading": "✏️ Darstellung & Zuordnung",
                "items": [
                    "<strong>Name &amp; Raum:</strong> Änderungen bleiben dauerhaft in <code>/data/devices.json</code> gespeichert und überstehen Neustarts sowie Netzwerk-Scans.",
                    "<strong>Favorit (★):</strong> Pinnt die Kachel auf die Startansicht <em>Favoriten</em>.",
                    "<strong>Sichtbarkeit:</strong> Versteckte Geräte tauchen in der normalen Ansicht nicht auf, können aber über den Filter für ausgeblendete Geräte jederzeit wieder eingeblendet werden.",
                ],
            },
            {
                "heading": "🛡️ Schaltschutz-Stufen",
                "items": [
                    "<strong>Normal:</strong> Direktes Schalten per Einzeltipp auf die Kachel.",
                    "<strong>Bestätigung fragen:</strong> Zeigt vor jedem Schaltvorgang (auch per Sprach-KI) eine Sicherheitsabfrage an — ideal für PC, Gefriertruhe oder wichtige Verbraucher.",
                    "<strong>Nur Messen (Read-only):</strong> Sperrt das Schalten komplett in UI und KI, während Leistung und Sensordaten weiter live angezeigt werden (bei Powerstations getrennt für AC und DC einstellbar).",
                ],
            },
        ],
        "warning": None,
    },
}


DEVICE_HELP: dict[str, dict[str, Any]] = {
    "ha_system": {
        "title": "Home Assistant Server (Heizungskeller)",
        "intro": (
            "Zentrale Übersicht und Wartung deiner Home-Assistant-Instanz direkt in Offline Home — "
            "inklusive System-Telemetrie, Updates, Backups, Add-on-Steuerung und Schnellaktionen."
        ),
        "keywords": [
            "home assistant",
            "server",
            "cpu",
            "ram",
            "backup",
            "addon",
            "neustart",
            "reboot",
            "reload",
            "konfiguration",
            "datenbank",
            "duckdns",
            "login",
            "scanner",
            "bot",
            "ip-ban",
            "ip_ban",
            "sicherheit",
            "benachrichtigung",
            "entsperren",
        ],
        "blocks": [
            {
                "heading": "📊 A · System- & Gesundheitsstatus",
                "items": [
                    "<strong>Live-Werte:</strong> Zeigt CPU-, RAM- und Speicherauslastung, CPU-Temperatur, Server-Laufzeit sowie die Größe der Datenbank (<code>home-assistant_v2.db</code>).",
                    "<strong>Entitäten-Check:</strong> Listet nicht erreichbare Entitäten (<code>unavailable</code>) übersichtlich auf, um ausgefallene Sensoren schnell zu finden.",
                    "<strong>Weboberfläche ↗:</strong> Öffnet deine Home-Assistant-Oberfläche direkt über <code>https://gmeini-ha.duckdns.org/</code> (auch per kleinem Button direkt auf der Kachel).",
                ],
            },
            {
                "heading": "🛡️ Sicherheit & Login-Abwehr",
                "items": [
                    "<strong>Aktive HA-Benachrichtigungen:</strong> Lädt offene <code>persistent_notification</code>-Meldungen (inkl. <em>Login attempt failed</em>) direkt per WebSocket und erlaubt das einzelne Quittieren oder <em>Alle Login-Meldungen löschen</em>.",
                    "<strong>Scanner vs. echter Login-Versuch:</strong> Wertet <code>homeassistant.components.http.ban</code>-Einträge mit IP, Hostname, aufgerufener URL, User-Agent, Anzahl und Zeitstempel aus und trennt eindeutig zwischen <em>🤖 Bot/Scanner</em> (z. B. <code>/api/</code>, <code>/api/config</code>, <code>/media/...</code>) und <em>🚨 Echter Login-Versuch</em> (<code>/auth/login_flow</code>, <code>/auth/token</code>).",
                    "<strong>IP-Ban-Status &amp; <code>ip_bans.yaml</code>:</strong> Liest <code>ip_ban_enabled</code> und <code>login_attempts_threshold</code> aus <code>/config/.storage/http</code> (Fallback <code>configuration.yaml</code>), warnt bei deaktivierter Sperre (<code>-1</code>) und ermöglicht das <strong>Entsperren (🔒 Admin-PIN)</strong> einzelner IPs direkt aus <code>ip_bans.yaml</code> (inkl. Hinweis auf Core-Neustart).",
                    "<strong>Optionaler Scanner-Komfort-Schalter (Standard AUS):</strong> Quittiert reine Bot-/Scanner-Meldungen (<code>http-login</code>) automatisch, wenn die zugehörige IP ausschließlich harmlose Scanner-Pfade und niemals <code>/auth/login_flow</code> aufgerufen hat — jeder Vorgang bleibt im lokalen Sicherheitsprotokoll nachvollziehbar.",
                ],
            },
            {
                "heading": "⬆️ B · Updates & Automatische Vollbackups",
                "items": [
                    "<strong>Update-Übersicht:</strong> Fasst offene Updates für HA Core, HA OS, Supervisor, Add-ons und Integrationen zusammen.",
                    "<strong>Zeitplan &amp; Rotation:</strong> Steuert automatische Vollbackups (Standard: <em>Wöchentlich · Montag · 03:00 Uhr</em>), lädt fertige Snapshots direkt in den bestehenden Google-Drive-Ordner <code>Home Assistant</code> hoch und bereinigt alte <code>.tar</code>-Vollbackups (Standard: lokal max. <code>2</code>, Google Drive max. <code>5</code> — Teilbackups und andere Dateien wie das <code>backup_emergency_kit</code> bleiben unberührt).",
                    "<strong>Vollbackup jetzt starten:</strong> Startet sofort ein komplettes Supervisor-Backup inklusive Google-Drive-Upload und Rotation (einfache Inline-Bestätigung, ohne PIN).",
                ],
            },
            {
                "heading": "🧩 C · Add-ons im Überblick",
                "items": [
                    "<strong>Status &amp; Steuerung:</strong> Zeigt alle installierten Add-ons (aktiv/gestoppt). Gestoppte Add-ons lassen sich direkt starten; <strong>Neustart (🔒 ↻)</strong> und <strong>Stopp (🔒 ■)</strong> sind per Admin-PIN geschützt.",
                    "<strong>Selbstschutz:</strong> <em>Offline Home Control</em> selbst kann hier nicht versehentlich gestoppt werden.",
                ],
            },
            {
                "heading": "⚡ D · Schnellaktionen & Wartung",
                "items": [
                    "<strong>Konfiguration prüfen:</strong> Prüft deine YAML-Konfiguration vor einem Neustart und zeigt eventuelle Fehler direkt inline an.",
                    "<strong>Schnell-Reload:</strong> Lädt alle YAML-Bereiche oder gezielt Automationen, Skripte, Szenen bzw. Templates ohne kompletten Neustart neu.",
                    "<strong>Neustarts (🔒 Admin-PIN):</strong> <em>HA Core neu starten</em> startet nur Home Assistant neu; <em>Host / Server neu starten</em> startet den gesamten Rechner neu (mit integrierter Inline-PIN-Abfrage).",
                ],
            },
            {
                "heading": "🩺 E · Diagnose & Logs",
                "items": [
                    "<strong>Fehler &amp; Warnungen:</strong> Zeigt die letzten 25 <code>ERROR</code>- und <code>WARNING</code>-Einträge direkt über Home Assistant WebSocket <code>system_log/list</code> (HA-2026.12-kompatibel).",
                    "<strong>Letzte Automationen:</strong> Zeigt die 10 zuletzt ausgelösten Automationen mit Zeitstempel.",
                ],
            },
        ],
        "warning": (
            "<strong>🔒 Admin-PIN Schutz:</strong> Kritische Aktionen (Core-Neustart, Host-Neustart, "
            "Add-on Stopp/Neustart sowie IP-Entsperrung aus <code>ip_bans.yaml</code>) verlangen vor Ausführung eine Inline-Bestätigung und deine konfigurierte <code>admin_pin</code>."
        ),
    },
    "fronius_symo": {
        "title": "Fronius Wechselrichter (Live-Diagnose)",
        "intro": (
            "Zeigt die aktuelle PV-Erzeugung, Einspeisung bzw. Netzbezug sowie die einzelnen DC-Strings "
            "direkt lokal vom Wechselrichter."
        ),
        "keywords": ["fronius", "symo", "wechselrichter", "pv", "solar", "string", "mppt"],
        "blocks": [
            {
                "heading": "☀️ Energiefluss & MPPT-Strings",
                "items": [
                    "<strong>4-Knoten-Fluss:</strong> PV-Erzeugung, aktueller Hausverbrauch und Netz (positiv = Bezug, negativ = Einspeisung).",
                    "<strong>MPPT String 1 &amp; 2:</strong> Zeigt Spannung (V), Stromstärke (A) und Leistung (W) getrennt je Dachfläche — hilfreich bei Teilverschattung.",
                    "<strong>Statuscode &amp; Nacht-Bereinigung:</strong> Zeigt Betrieb, Nacht/Standby oder eventuelle Fehlercodes; Vortages-Erträge schlafender Symo-Wechselrichter werden am nächsten Morgen sauber genullt.",
                ],
            },
        ],
        "warning": None,
    },
    "fronius_hybrid": {
        "title": "Fronius GEN24 & BYD HVS Speicher",
        "intro": (
            "Kombinierte Live-Steuerung deines Hybrid-Wechselrichters und beider BYD-Batterietürme — "
            "funktioniert bei lokalem WLAN auch komplett offline."
        ),
        "keywords": [
            "fronius",
            "gen24",
            "byd",
            "speicher",
            "akku",
            "batterie",
            "kalibrierung",
            "balancing",
            "entladesperre",
            "notstrom",
            "pv reserve",
            "min soc",
        ],
        "blocks": [
            {
                "heading": "☀️ 1. Live-Fluss, MPPT-Strings & BYD-Türme",
                "items": [
                    "<strong>MPPT String 1 &amp; 2:</strong> Zeigt Leistung, Spannung (V) und Strom (A) beider PV-Strings sowie Batteriezell-Temperatur und DC-Spannung.",
                    "<strong>BYD Turm 1 &amp; 2 (Modul-Deltas M1–M4):</strong> Zellspannungs-Differenz pro Modul farbcodiert — <strong>Grün ≤ 5 mV</strong> (top), <strong>Orange 6–11 mV</strong>, <strong>Rot ≥ 12 mV</strong>.",
                    "<strong>3-Stufen-Kalibrierung &amp; Nachlauf:</strong> Lädt gezielt auf 100 % und hält danach im <strong>30-Min.-Balancing-Nachlauf</strong> kurz die Entladesperre für den Zellausgleich aktiv, bevor der Speicher automatisch wieder entlädt.",
                ],
            },
            {
                "heading": "⚡ 2. Speicher-Schnellaktionen",
                "items": [
                    "<strong>Entladesperre (Akku halten):</strong> Setzt die Akku-Entladung sofort auf 0 W und friert den Ladestand ein (z. B. vor angekündigtem Unwetter).",
                    "<strong>Notstrom-Mindestreserve (5 / 20 / 50 %):</strong> Schnelle Reserve-Grenze über Home Assistant ohne Flash-Schreibvorgang am GEN24.",
                    "<strong>Zusammenspiel:</strong> Im Betrieb gilt immer der <strong>höhere</strong> Wert aus Notstrom-Mindestreserve und GEN24 Min SoC.",
                ],
            },
            {
                "heading": "🔋 3. GEN24 Ladebereich & PV-Reserve-Automatik",
                "items": [
                    "<strong>Manuell vs. Automatisch:</strong> <em>Manuell</em> hält feste Min/Max-SoC-Grenzen im GEN24; <em>Automatisch</em> übergibt wieder der Fronius-Standardsteuerung.",
                    "<strong>PV-Reserve-Automatik (06:00 &amp; 17:00 Uhr):</strong> Vergleicht PV-Prognose (morgens <em>Heute</em>, abends <em>Morgen</em>) mit deiner 3-Tage-Basislast (Vitocal + Haus, ohne Wattpilot).",
                    "<strong>Winter vs. Sonne:</strong> Bei wenig Sonne bleibt die <strong>Max. Winter-Notstromreserve</strong> erhalten; bei guter Prognose öffnet sich Min SoC schrittweise bis 5 % (inkl. optionalem Handy-Push).",
                    "<strong>Full-Backup Notstrom-Prozedur (Hausmeister):</strong> Bei echtem Netzausfall erkennt der Hausmeister lokal <em>BackupMode</em> + Smart Meter und schützt den 20,48-kWh-BYD-Speicher automatisch durch dynamische 3-Stufen-Drosselung der Vitocal (inkl. Heizstab-Schutz und Trockentest im Hausmeister).",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Flash-Schutz &amp; Kalibrierung:</strong> Änderungen im Ladebereich werden erst nach "
            "Tipp auf <strong>„💾 Am GEN24 speichern“</strong> geschrieben, um den Speicher zu schonen. Während "
            "aktiver BYD-Kalibrierung sind Entladesperre und Automatik automatisch gesperrt."
        ),
    },
    "vitocal": {
        "title": "Viessmann Vitocal Wärmepumpe",
        "intro": (
            "Steuert Raumheizung, Warmwasserbereitung und Heizkurve direkt über die Viessmann-/HA-Anbindung "
            "und zeigt dein Langzeit-Archiv."
        ),
        "keywords": [
            "vitocal",
            "viessmann",
            "wärmepumpe",
            "heizung",
            "warmwasser",
            "heizkurve",
            "steigung",
            "niveau",
            "cop",
            "jaz",
            "boost",
            "pv boost",
            "mittagsladung",
            "frischwasserstation",
            "hysterese",
            "hygieneprogramm",
            "heizstab-wächter",
            "stromherkunft",
            "vitotrans",
        ],
        "blocks": [
            {
                "heading": "🌡️ Heizung, Programme & Heizkurve",
                "items": [
                    "<strong>Raum-Soll &amp; Programme:</strong> Wechsel zwischen <em>Komfort</em>, <em>Normal</em> und <em>Reduziert</em>; Betriebsart <em>Heizen</em> oder <em>Standby</em>.",
                    "<strong>Steigung (0,2–3,5):</strong> Bestimmt, wie stark die Vorlauftemperatur bei fallender Außentemperatur ansteigt.",
                    "<strong>Niveau (−13 bis +40 K):</strong> Hebt oder senkt die gesamte Heizkurve gleichmäßig über alle Außentemperaturen an.",
                    "<strong>⚡ Stromherkunft Heizung (inkl. Vitotrans):</strong> Zeigt direkt im Detail-Sheet für Heute &amp; Monat die PV/BYD/Netz-Aufteilung samt Netzkosten und Ersparnis (über den Heizungs-Smart-Meter inkl. Frischwassermodul &amp; Zirkulation).",
                ],
            },
            {
                "heading": "🚿 Warmwasser, Smarte Automatik & Auswertung",
                "items": [
                    "<strong>Smarte Warmwasser-Automatik (600-l-Vitocell-140-E &amp; Frischwasserstation):</strong> Hält die Basis-Zieltemperatur (Standard <code>49 °C</code>, Hysterese <code>7,0 K Ein / 1,0 K Aus</code>, Zeitfenster <code>00:00–24:00</code>) im Modus <em>Eco</em>, startet bei gutem Wetter mittags (<code>13:00–15:30</code>) bei Puffer <code>&lt; 46,5 °C</code> eine effiziente Einmalladung und hebt bei echtem PV-Überschuss (<code>BYD ≥ 85 %</code> &amp; <code>PV ≥ 1400 W</code>) auf bis zu <code>53 °C</code> (Kalkschutz ≤ 55 °C, Notstrom-sicher).",
                    "<strong>Heizstab-Wächter &amp; Eco-Schutz:</strong> Überwacht aktiv <code>sensor.e3_vitocal_16_heizstab_starts</code> — läuft bei einem automatischen Boost/Mittagslauf wider Erwarten der Heizstab an, stoppt der Wächter den Lauf sofort, stellt auf <em>Eco</em>/Basis zurück, sperrt weitere Boosts und sendet eine Push-Warnung.",
                    "<strong>Notstrom-Schutz &amp; Auswertung:</strong> Im Hausmeister überwacht die <em>Notstrom-Prozedur</em> lokal den Smart Meter Heizung (inkl. 4.500-W-Hochlast-Alarm und Cloud-Offline-Warnung) und regelt die Vitocal je nach BYD-SoC, Außentemperatur und PV-Prognose. Unten vergleicht die Auswertung Strom, Wärme und COP/JAZ zwischen aktuellem und letztem Winter.",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Geduld bei der Heizkurve:</strong> Fußboden-/Gebäudeheizungen reagieren sehr träge. "
            "Steigung oder Niveau immer nur in kleinen Schritten (0,1 bzw. 1 K) ändern und <strong>24–48 Stunden</strong> beobachten."
        ),
    },
    "blu_trv": {
        "title": "Shelly BLU TRV Heizkörper-Thermostat",
        "intro": (
            "Regelt deinen Heizkörper direkt lokal per RPC-Befehl über das Shelly BLU Gateway — auch ohne Internetverbindung."
        ),
        "keywords": [
            "trv",
            "thermostat",
            "heizkörper",
            "ventil",
            "kalibrierung",
            "boost",
            "kindersicherung",
            "fenster",
        ],
        "blocks": [
            {
                "heading": "🔥 Temperatur, Boost & Fenster-Automatik",
                "items": [
                    "<strong>Soll-Temperatur (+ / −):</strong> Sendet den Zielwert mit kurzer Sammelverzögerung direkt ans Ventil (mit Live-Bestätigung).",
                    "<strong>Boost (100 % Ventil):</strong> Öffnet das Ventil zeitlich begrenzt voll, um den Raum schnell aufzuheizen.",
                    "<strong>Fenster-auf-Automatik:</strong> Fährt den Thermostat automatisch herunter, solange ein verknüpfter Tür-/Fenstersensor geöffnet meldet.",
                ],
            },
            {
                "heading": "⚙️ Geräteeinstellungen (Lokal RPC)",
                "items": [
                    "<strong>Leisemodus &amp; Energiesparmodus:</strong> Reduziert Motorgeräusche bzw. verlängert die Batterielaufzeit.",
                    "<strong>Verkalkungsschutz &amp; Kindersicherung:</strong> Bewegt das Ventil regelmäßig gegen Festsetzen; Kindersicherung sperrt die Tasten am Gerät; <strong>Display 180°</strong> dreht die Anzeige.",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Ventil-Kalibrierung (~10 Sek.):</strong> Der Motor fährt das Ventil einmal komplett auf "
            "und zu. Nur nach Neumontage, Batteriewechsel oder wenn der Heizkörper nicht richtig schließt starten."
        ),
    },
    "fritzbox": {
        "title": "FRITZ!Box 6591 Router & Heimnetz",
        "intro": (
            "Diagnose, WLAN-Schalter, Besucher-QR-Code, dein komplettes Mesh-Heimnetz und Sicherheitsfunktionen in einer Ansicht."
        ),
        "keywords": [
            "fritzbox",
            "router",
            "wlan",
            "gast wlan",
            "mesh",
            "qr code",
            "portfreigabe",
            "anrufsperre",
        ],
        "blocks": [
            {
                "heading": "📶 WLAN, Gastzugang & Mesh",
                "items": [
                    "<strong>2,4 GHz &amp; 5 GHz:</strong> Beide WLAN-Bänder getrennt ein-/ausschaltbar (z. B. 5 GHz sparen oder zum Koppeln von Smart-Home-Geräten kurz nur 2,4 GHz nutzen).",
                    "<strong>Gast-WLAN &amp; QR-Code:</strong> Eigenes Besuchernetz mit direktem QR-Code zum Abscannen.",
                    "<strong>Mesh-Heimnetz (ausklappbar):</strong> Zeigt alle verbundenen Teilnehmer und Repeater direkt mit deinen vergebenen Gerätenamen aus Offline Home.",
                ],
            },
            {
                "heading": "🛡️ Anrufsperre & HTTPS-Portfreigabe",
                "items": [
                    "<strong>Anonyme Anrufer:</strong> Weist eingehende Anrufe mit unterdrückter Rufnummer direkt ab.",
                    "<strong>HTTPS-Portfreigabe (Port 443):</strong> Steuert die externe Erreichbarkeit von Home Assistant über <code>gmeini-ha.duckdns.org</code>.",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Wichtige Sicherheitshinweise:</strong> Wird die <strong>HTTPS-Portfreigabe</strong> gesperrt, "
            "ist Home Assistant von unterwegs nicht mehr über DuckDNS erreichbar (Zugriff nur noch im Heimnetz oder "
            "per WireGuard-VPN). Ein <strong>FRITZ!Box-Neustart</strong> trennt Internet, WLAN und Telefon für ca. 2–3 Minuten."
        ),
    },
    "wattpilot": {
        "title": "Fronius Wattpilot Wallbox",
        "intro": (
            "Steuert Lademodus, Phasenwahl und Ladestrom für dein E-Auto inkl. PV-Überschussladen."
        ),
        "keywords": [
            "wattpilot",
            "wallbox",
            "auto",
            "e-auto",
            "laden",
            "eco",
            "next trip",
            "phasen",
            "überschuss",
            "stromherkunft",
            "ladesession",
            "kosten",
        ],
        "blocks": [
            {
                "heading": "⚡ Lademodi & Stromstärke",
                "items": [
                    "<strong>Standard:</strong> Lädt direkt mit der eingestellten Stromstärke bis zum Ziel.",
                    "<strong>Eco (PV-Überschuss):</strong> Nutzt bevorzugt kostenlosen Solarstrom vom Dach bzw. günstige Phasen.",
                    "<strong>Next Trip:</strong> Plant die gewünschte Energiemenge (kWh) pünktlich zur eingestellten Abfahrtszeit.",
                    "<strong>⚡ Stromherkunft (PV / BYD / Netz):</strong> Zeigt für die aktuelle/letzte Ladung sowie Heute &amp; Monat, wie viel Strom direkt von der PV, aus dem BYD-Speicher oder aus dem Netz kam — inkl. Netzkosten und Ersparnis in €.",
                ],
            },
            {
                "heading": "🔌 Phasen, PV-Überschuss & Boost",
                "items": [
                    "<strong>Phasen (Auto / 1P / 3P):</strong> 1-phasig startet bereits ab ca. 1,4 kW PV-Überschuss; 3-phasig lädt mit bis zu 11 kW; <em>Auto</em> schaltet automatisch um.",
                    "<strong>Ladestrom (6–16 A) &amp; Sofortladen:</strong> Passt die maximale Ladeleistung an oder startet den Ladevorgang sofort.",
                ],
            },
        ],
        "warning": (
            "<strong>ℹ Zusammenspiel mit der PV-Reserve:</strong> Hohe Wallbox-Ladevorgänge werden von der "
            "PV-Reserve-Automatik automatisch aus der Haus-Basislast herausgerechnet, damit die BYD-Notstromreserve "
            "nicht verfälscht wird."
        ),
    },
    "powerstation": {
        "title": "Bluetti Powerstation",
        "intro": (
            "Überwacht Akkustand, Ein-/Ausgangsleistung und steuert AC- und DC-Ausgänge unabhängig voneinander."
        ),
        "keywords": ["bluetti", "powerstation", "ac", "dc", "akku", "silent", "turbo"],
        "blocks": [
            {
                "heading": "🔌 Ausgänge & Schaltschutz",
                "items": [
                    "<strong>AC-Ausgang (230 V):</strong> Schaltet den eingebauten Wechselrichter für normale Steckdosen-Verbraucher.",
                    "<strong>DC-Ausgang (12 V / USB):</strong> Versorgt Kleinverbraucher und USB-Geräte verlustarm ohne Wechselrichter.",
                    "<strong>Getrennter Schaltschutz:</strong> Im Bearbeiten-Dialog kannst du AC und DC unabhängig schützen (z. B. DC nur messen, AC schaltbar).",
                ],
            },
            {
                "heading": "⚙️ Arbeitsmodi",
                "items": [
                    "<strong>Standard / Silent / Turbo:</strong> Regelt die Ladegeschwindigkeit und Lüfterlautstärke je nach Situation (<em>Silent</em> = besonders leise nachts).",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Tipp zum Eigenverbrauch:</strong> Schalte den <strong>AC-Ausgang</strong> bei "
            "Nichtgebrauch ab — der 230-V-Wechselrichter verbraucht auch im Leerlauf kontinuierlich Strom."
        ),
    },
    "rgbw2": {
        "title": "RGBW2 Farb- & Weißkanal-Steuerung",
        "intro": (
            "Steuert deinen RGBW2-Controller (z. B. Barbeleuchtung) mit getrenntem Farb- und Weiß-LED-Kanal lokal im WLAN."
        ),
        "keywords": ["rgbw2", "farblicht", "weißkanal", "bar", "led", "effekte", "timer"],
        "blocks": [
            {
                "heading": "🎨 Farbrad, Weißkanal & Schnell-Buttons",
                "items": [
                    "<strong>Power-Kreis &amp; Farbrad:</strong> Oben links direkt schalten; im Farbrad jeden Farbton stufenlos ziehen.",
                    "<strong>Farb-Helligkeit (0–100 %):</strong> Regelt die RGB-Farben — funktioniert bis komplett <strong>0 %</strong> herunter.",
                    "<strong>Weiß-Kanal &amp; 1-Klick-Buttons:</strong> Separater Regler für warmes Weiß plus <strong>„☀️ Nur Weiß“</strong> (RGB 0 %, Weiß 100 %) und <strong>„🎨 Nur Farbe“</strong> (Weiß 0 %).",
                ],
            },
            {
                "heading": "✨ Effekte & Timer",
                "items": [
                    "<strong>Effekte &amp; Ausschalt-Timer:</strong> Farbwechsel-Effekte im eingeklappten Bereich wählen oder automatisches Ausschalten per Timer setzen.",
                ],
            },
        ],
        "warning": None,
    },
    "rgb_light": {
        "title": "RGB- & Weißlicht-Steuerung",
        "intro": (
            "Steuert Farblicht und Weißtemperatur (z. B. Shelly Color Bulb oder Govee LAN) direkt lokal über Farbrad &amp; Weißrad."
        ),
        "keywords": ["rgb", "govee", "farbe", "farbtemperatur", "licht", "raum sync", "lampe"],
        "blocks": [
            {
                "heading": "🎨 Tabs FARBE | WEISS & Ringe",
                "items": [
                    "<strong>Modus-Tabs:</strong> Wechsel zwischen buntem <strong>FARBE</strong>-Rad und <strong>WEISS</strong>-Temperaturrad (Warm ↔ Neutral ↔ Kalt). Wenn die Lampe an ist, schaltet sie sofort um.",
                    "<strong>Power-Ring &amp; Helligkeit:</strong> Runder Power-Button mit Leuchtring; getrennte Helligkeitsregelung je Modus.",
                    "<strong>Schnellfarben:</strong> Die 4 klassischen Shelly-Tasten (<em>Rot · Grün · Blau · Gelb</em>) bzw. <em>Warm · Weiß · Kalt</em> auf einen Tipp.",
                ],
            },
            {
                "heading": "🔗 Raum-Sync, Effekte & Timer",
                "items": [
                    "<strong>1-Klick-Raum-Sync:</strong> Überträgt bei mehreren RGB-Lampen im selben Raum Modus, Farbe und Helligkeit sofort auf alle Lampen im Raum.",
                    "<strong>Effekte &amp; Timer:</strong> Ausklappbare Lichteffekte sowie automatischer Ausschalt-Timer direkt darunter.",
                ],
            },
        ],
        "warning": None,
    },
    "blu_gateway": {
        "title": "Shelly BLU Gateway (Lokale Brücke)",
        "intro": (
            "Verbindet deine Bluetooth-Heizkörperthermostate und BTHome-Sensoren (z. B. BLU Garage, "
            "Tür-/Fensterkontakte, H&amp;T) per WLAN mit Home Assistant und Offline Home."
        ),
        "keywords": ["blu gateway", "bluetooth", "bthome", "blu garage", "gateway", "sensor"],
        "blocks": [
            {
                "heading": "📡 Gekoppelte TRVs & BTHome-Sensoren",
                "items": [
                    "<strong>100 % Offlinefähig:</strong> Befehle an deine <strong>Shelly BLU TRVs</strong> laufen direkt lokal über das Gateway per RPC-Schnittstelle.",
                    "<strong>Sensor-Übersicht:</strong> Zeigt Temperatur, Luftfeuchte, Tür-/Fensterkontakt, Helligkeit (Lux) und Bewegung (inkl. <em>BLU Garage</em>) samt direkter Batterie-Warnungen (&lt; 20 %).",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Bei Gateway-Neustart:</strong> Die Bluetooth-Verbindung zu gekoppelten TRVs und Sensoren "
            "ist während des Neustarts für ca. 10–15 Sekunden unterbrochen."
        ),
    },
    "ha_smoke": {
        "title": "Rauchmelder-Übersicht (Shelly Plus Smoke)",
        "intro": (
            "Bündelt alle Rauchmelder im Haus in einer gemeinsamen Sicherheits-Kachel — Status, Raum, "
            "Empfang und Batterie auf einen Blick."
        ),
        "keywords": ["rauchmelder", "smoke", "alarm", "feuer", "batterie", "shelly smoke"],
        "blocks": [
            {
                "heading": "🛡️ Ampelstatus & Datenquellen",
                "items": [
                    "<strong>Status-Ampel:</strong> Zeigt sofort <em>✓ OK</em>, <em>⚠ Offline</em>, <em>🪫 Batterie</em> oder einen pulsierenden <em>🔥 RAUCHALARM</em>.",
                    "<strong>Hybrid-Abgleich:</strong> Kombiniert Home Assistant, <strong>Shelly Cloud</strong> (Batterie %, RSSI, letzter Check-in) und FRITZ!Box.",
                    "<strong>„🔄 Aktualisieren“:</strong> Lädt die neuesten Cloud-Meldungen manuell nach.",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Schlafmodus beachten:</strong> Shelly Plus Smoke schalten ihr WLAN im Normalbetrieb "
            "stromsparend ab und melden sich ca. 1× täglich (oder sofort bei Alarm/Tastendruck). Zeigt ein "
            "Melder dauerhaft <em>Offline</em>, prüfe bitte die Batterie oder drücke kurz die Testtaste am Gerät."
        ),
    },
    "shelly_button": {
        "title": "Shelly Button1 (Funk-Taster)",
        "intro": (
            "Überwacht Akkustand, USB-Ladezustand und den zuletzt gemeldeten Tastendruck deines mobilen Shelly Buttons."
        ),
        "keywords": ["button", "button1", "taster", "funk taster", "akku"],
        "blocks": [
            {
                "heading": "🔋 Akku, Tastendruck & Aktualisierung",
                "items": [
                    "<strong>Akku &amp; USB-Laden:</strong> Zeigt den Ladestand aus Home Assistant (Live) bzw. Shelly Cloud; unter 20 % erscheint automatisch eine rote Ladewarnung.",
                    "<strong>Tastendruck-Signale:</strong> Unterscheidet <em>1× Kurz</em>, <em>2× Kurz</em>, <em>3× Kurz</em> und <em>Lang</em> inkl. Zähler.",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Warum der Button „schläft“:</strong> Im Akkubetrieb trennt der Shelly Button1 das WLAN "
            "direkt nach jedem Tastendruck wieder. Die <strong>lokale Weboberfläche</strong> lässt sich daher nur "
            "öffnen, wenn du den Button kurz drückst oder er am Micro-USB-Kabel hängt."
        ),
    },
    "ha_pc": {
        "title": "Keller PC (Wake-on-LAN)",
        "intro": (
            "Weckt deinen Rechner direkt über ein lokales Netzwerkpaket (Magic Packet) auf und erkennt An, "
            "Standby und Aus automatisch."
        ),
        "keywords": ["pc", "keller pc", "computer", "wake on lan", "wol", "standby", "herunterfahren"],
        "blocks": [
            {
                "heading": "⚡ Aufwecken, Standby & Herunterfahren",
                "items": [
                    "<strong>Aufwecken (WoL):</strong> Sendet ein Wake-on-LAN-Paket lokal an die Netzwerkkarte — funktioniert auch ohne Internet.",
                    "<strong>Status-Erkennung:</strong> Unterscheidet automatisch zwischen <em>An</em>, <em>🌙 Standby</em> und <em>Aus</em>.",
                    "<strong>Standby / Herunterfahren:</strong> Fährt den PC gezielt über die verknüpften Home-Assistant-Kommandos in den Ruhezustand oder komplett herunter.",
                ],
            },
        ],
        "warning": (
            "<strong>⚠ Versehentliches Ausschalten verhindern:</strong> Aktiviere im Bearbeiten-Dialog "
            "(Stift-Symbol) den <strong>Schaltschutz</strong> („Bestätigung fragen“ oder „Nur Messen“), damit "
            "der PC nicht aus Versehen per Fingertipp heruntergefahren wird."
        ),
    },
    "garage_door_shelly": {
        "title": "Garagentor-Steuerung & Magnetkontakt",
        "intro": (
            "Steuert dein Garagentor lokal per Shelly-Impuls und zeigt über den Shelly-Add-on-Magnetkontakt "
            "jederzeit den echten Torstand (OFFEN / Geschlossen)."
        ),
        "keywords": [
            "garagentor",
            "garage",
            "tor",
            "magnetkontakt",
            "impuls",
            "taster",
            "offen",
            "geschlossen",
        ],
        "blocks": [
            {
                "heading": "🚪 Impuls-Taster & Live-Torstand",
                "items": [
                    "<strong>Lokaler Einzelimpuls:</strong> Ein Tipp löst den kurzen Taster-Impuls direkt lokal am Shelly aus — auch ohne Internet.",
                    "<strong>Echter Torstand (Magnetkontakt):</strong> Zeigt direkt auf der Kachel und hier im Detail <em>🔓 Tor OFFEN</em> oder <em>🔒 Geschlossen</em>.",
                    "<strong>Sofort-Aufnahme &amp; Hausmeister:</strong> Beim Öffnen startet automatisch ein 25-Sek.-Öffnungsnachweis der Garagen-Kamera (verlängert sich bei <em>BLU Garage</em>-Bewegung automatisch auf bis zu 60 Sek. als <em>🚪🏃 Tor + Bewegung</em>). Der Hausmeister überwacht das offene Tor gemeinsam mit <em>BLU Garage</em> &amp; Kamera und bricht ein automatisches Schließen bei Bewegung während der Vorwarnung sofort ab.",
                ],
            },
        ],
        "warning": (
            "<strong>🛡️ Sicherheitshinweis:</strong> Schau bei Fernbedienung am besten kurz in die "
            "Garagen-Kamera, dass niemand im Torbereich steht. Mit Schaltschutz <em>Bestätigung fragen</em> "
            "verhinderst du versehentliches Auslösen."
        ),
    },
    "shelly_switch": {
        "title": "Shelly Schalt- & Mess-Aktor (Lokal)",
        "intro": (
            "Schaltet Verbraucher oder Lichter direkt lokal im WLAN — inklusive Live-Leistungsmessung (W), "
            "optionalem Ausschalt-Timer und direktem Sprung zur Shelly-Weboberfläche."
        ),
        "keywords": [
            "shelly",
            "steckdose",
            "relais",
            "schalter",
            "leistung",
            "watt",
            "timer",
            "verbrauch",
        ],
        "blocks": [
            {
                "heading": "⚡ Schalten, Leistung & Timer",
                "items": [
                    "<strong>100 % Lokal:</strong> Schaltbefehle gehen direkt an die lokale IP des Shelly — funktioniert auch bei Internetausfall.",
                    "<strong>Live-Messwerte:</strong> Unterstützte Shellys zeigen Leistung (W), Spannung, Temperatur und Gesamtverbrauch live an.",
                    "<strong>Ausschalt-Timer:</strong> Schaltet den Verbraucher nach einer wählbaren Zeitspanne automatisch wieder ab.",
                ],
            },
            {
                "heading": "🌐 Weboberfläche & Schaltschutz",
                "items": [
                    "<strong>Lokale Web-UI:</strong> Öffnet bei Bedarf die Original-Einstellungen des Shelly direkt im Browser.",
                    "<strong>Schaltschutz:</strong> Für kritische Verbraucher (z. B. Gefriertruhe, Server) im Bearbeiten-Dialog auf <em>Nur Messen</em> oder <em>Bestätigung fragen</em> stellen.",
                ],
            },
        ],
        "warning": None,
    },
    "ha_printer": {
        "title": "3D-Drucker / Netzwerk-Drucker",
        "intro": (
            "Überwacht den aktuellen Betriebs- bzw. Druckstatus und bietet direkten Zugriff auf die lokale Weboberfläche."
        ),
        "keywords": ["drucker", "3d drucker", "bambu", "printer", "druckstatus"],
        "blocks": [
            {
                "heading": "🖨️ Status & Weboberfläche",
                "items": [
                    "<strong>Live-Status:</strong> Zeigt den aktuellen Zustand aus Home Assistant direkt auf der Kachel und im Detail.",
                    "<strong>Weboberfläche öffnen:</strong> Springt direkt zur lokalen Oberfläche des Druckers im Heimnetz.",
                ],
            },
        ],
        "warning": None,
    },
    "ha_entity_generic": {
        "title": "Gerätesteuerung & Detailansicht",
        "intro": (
            "Zeigt den Live-Zustand, Messwerte und verfügbare Steuerfunktionen dieser Kachel an."
        ),
        "keywords": ["gerät", "kachel", "detail", "sensor", "web ui", "status"],
        "blocks": [
            {
                "heading": "🎛️ Bedienung & Einstellungen",
                "items": [
                    "<strong>Live-Status:</strong> Zustandsänderungen aus dem lokalen Netzwerk und Home Assistant werden automatisch per WebSocket aktualisiert.",
                    "<strong>Anpassen (Bearbeitungsmodus):</strong> Über das Stift-Symbol kannst du Name, Raum, Favoriten-Status und Schaltschutz festlegen.",
                    "<strong>Lokale Weboberfläche:</strong> Falls das Gerät eine eigene Weboberfläche besitzt, kannst du diese direkt aus der Detailansicht öffnen.",
                ],
            },
        ],
        "warning": None,
    },
}


def _strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", "", text or "")
    clean = (
        clean.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&nbsp;", " ")
    )
    return " ".join(clean.split())


def _norm_German(text: str) -> str:
    low = (text or "").lower().strip()
    low = (
        low.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )
    low = re.sub(r"[^a-z0-9\s]", " ", low)
    return " ".join(low.split())


def build_help_payload() -> dict[str, Any]:
    """Return the complete structured Help Registry payload for GET /api/help."""
    return {
        "version": HELP_VERSION,
        "modals": MODAL_HELP,
        "devices": DEVICE_HELP,
    }


def all_help_entries() -> list[tuple[str, str, dict[str, Any]]]:
    """Iterate over all (category, key, entry) help entries."""
    out: list[tuple[str, str, dict[str, Any]]] = []
    for k, v in MODAL_HELP.items():
        out.append(("modal", k, v))
    for k, v in DEVICE_HELP.items():
        out.append(("device", k, v))
    return out


def search_help_offline(query: str) -> dict[str, Any] | None:
    """Find the best matching help entry offline and return a concise plain-text explanation."""
    q_norm = _norm_German(query)
    if not q_norm:
        return None
    q_tokens = {
        t
        for t in q_norm.split()
        if len(t) >= 3
        and t
        not in {
            "wie",
            "was",
            "wer",
            "warum",
            "wozu",
            "kann",
            "kannst",
            "funktioniert",
            "funktionieren",
            "macht",
            "machen",
            "erklaer",
            "erklaere",
            "hilfe",
            "bitte",
            "ueber",
            "fuer",
            "mit",
            "der",
            "die",
            "das",
            "den",
            "dem",
            "des",
            "ein",
            "eine",
            "einen",
            "ist",
            "sind",
            "mir",
            "mich",
            "mein",
            "meine",
            "app",
            "offline",
            "home",
        }
    }

    best_score = 0
    best_entry: dict[str, Any] | None = None
    best_key = ""

    # If user just asks "Hilfe" / "Wie funktioniert die App?", return app_guide.
    if not q_tokens:
        entry = MODAL_HELP["app_guide"]
        return {
            "key": "app_guide",
            "title": entry["title"],
            "reply": _format_help_reply(entry, q_tokens),
        }

    for _cat, key, entry in all_help_entries():
        score = 0
        title_norm = _norm_German(entry.get("title", ""))
        intro_norm = _norm_German(entry.get("intro", ""))
        kw_norms = [_norm_German(kw) for kw in (entry.get("keywords") or [])]

        for kw in kw_norms:
            if kw and kw in q_norm:
                score += 12 if " " in kw else 8
        for tok in q_tokens:
            if tok in title_norm:
                score += 6
            if any(tok in kw for kw in kw_norms):
                score += 5
            if tok in intro_norm:
                score += 3
            for blk in entry.get("blocks") or []:
                b_txt = _norm_German(
                    f"{blk.get('heading', '')} {' '.join(blk.get('items') or [])}"
                )
                if tok in b_txt:
                    score += 2
        if score > best_score:
            best_score = score
            best_entry = entry
            best_key = key

    if best_entry is None or best_score < 5:
        return None

    return {
        "key": best_key,
        "title": best_entry["title"],
        "reply": _format_help_reply(best_entry, q_tokens),
    }


def _format_help_reply(entry: dict[str, Any], q_tokens: set[str]) -> str:
    """Build a crisp, readable 2-3 sentence German reply from a registry entry."""
    title = _strip_html(str(entry.get("title") or ""))
    intro = _strip_html(str(entry.get("intro") or ""))

    best_item = ""
    best_hits = -1
    for blk in entry.get("blocks") or []:
        for raw_item in blk.get("items") or []:
            plain = _strip_html(str(raw_item))
            norm = _norm_German(plain)
            hits = sum(1 for t in q_tokens if t in norm)
            if hits > best_hits:
                best_hits = hits
                best_item = plain

    parts = [f"📖 {title}: {intro}"]
    if best_item:
        parts.append(best_item)
    return " ".join(parts)[:480]


def build_ai_help_index() -> str:
    """Compact German knowledge digest injected dynamically into the Gemini prompt."""
    lines = [f"App-Handbuch Offline Home Control (Stand v{HELP_VERSION}):"]
    for _cat, key, entry in all_help_entries():
        title = _strip_html(str(entry.get("title") or key))
        intro = _strip_html(str(entry.get("intro") or ""))
        highlights: list[str] = []
        for blk in (entry.get("blocks") or [])[:3]:
            items = blk.get("items") or []
            if items:
                highlights.append(_strip_html(str(items[0]))[:130])
        detail = " | ".join(highlights)
        lines.append(f"- {title}: {intro} ({detail})" if detail else f"- {title}: {intro}")
    return "\n".join(lines)
