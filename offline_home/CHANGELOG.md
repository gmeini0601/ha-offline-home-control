# Changelog

## 1.0.0

- Erstveröffentlichung von **Offline Home Control**
- Paralleler Netzwerk-Scanner (`192.168.178.0/24`, Ports `80, 443, 8080, 8123, 8443`) mit automatischer Erkennung von Shelly Gen1, Shelly Gen2/3/4, Fronius Wechselrichtern und lokalen Web-UIs
- Automatische Hersteller-Zuordnung über `/proc/net/arp` (Espressif/Shelly, Fronius, AVM, Raspberry Pi, eufy, Bambu Lab, Viessmann)
- Automatische Vorbenennung und Raumzuordnung über die interne Home Assistant Supervisor API
- Persistente lokale WebSocket-Verbindungen zu Shelly Gen2/3/4 sowie 3-Sekunden-Status-Polling für Shelly Gen1
- Dunkles Google-Home-Kachel-Design komplett ohne externe CDNs oder Schriftarten, kompatibel mit Home Assistant Ingress und Direktzugriff auf Port 8099
