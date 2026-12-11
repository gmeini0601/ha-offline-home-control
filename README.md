# Offline Home Control — Home Assistant Add-on Repository

Lokale, vollständig offline-fähige Smart-Home-Steuerung im Google-Home-Kachel-Design als Home Assistant Add-on.

## Installation in Home Assistant

1. Öffne in Home Assistant **Einstellungen → Add-ons → Add-on-Store**.
2. Klicke oben rechts auf das **Dreipunkt-Menü (⋮)** → **Repositories**.
3. Füge die GitHub-URL dieses Repositories hinzu und klicke auf **Hinzufügen**.
4. Lade die Seite neu, suche nach **Offline Home Control** und klicke auf **Installieren**.
5. Aktiviere optional **In Seitenleiste anzeigen** und starte das Add-on.

## Zugriff

- **Über Home Assistant Ingress:** Direkt über den Seitenleisten-Eintrag **Offline Home**.
- **Direkt im lokalen Netzwerk:** `http://<HA-IP>:8099` (z. B. `http://192.168.178.195:8099`), funktioniert auch ohne Home-Assistant-Login oder Internetverbindung.

## Funktionen

- **Netzwerk-Scanner auf Knopfdruck:** Scannt das lokale Subnetz parallel (Standard `192.168.178.1`–`192.168.178.254`) auf Web-Ports (`80, 443, 8080, 8123, 8443`), erkennt automatisch Shelly Gen1 / Gen2 / Gen3 / Gen4 sowie Fronius Wechselrichter und liest MAC-Adressen & Hersteller über `/proc/net/arp` aus.
- **Home-Assistant-Abgleich:** Liest bestehende Räume (`area_name`) und Gerätenamen automatisch über die interne Supervisor-API aus, ohne manuelle Passwörter.
- **Echtzeit-Steuerung:** Persistente lokale WebSockets (`ws://<IP>/rpc`) zu Shelly Gen2/3/4 sowie lokales HTTP-Polling & Schalten für Shelly Gen1.
- **100 % Offline-UI:** Keine externen CDNs, keine Google Fonts, keine Cloud-Abhängigkeit.
