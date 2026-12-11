# Offline Home Control

Lokale, internetunabhängige Smart-Home-Oberfläche im modernen dunklen Kachel-Design — optimiert für Smartphones und direkt über Home Assistant Ingress oder Port `8099` erreichbar.

## Konfiguration

| Option | Standard | Beschreibung |
| --- | --- | --- |
| `subnet` | `192.168.178.0/24` | Lokales Subnetz (CIDR), das beim Klick auf **Netzwerk scannen** durchsucht wird. |
| `scan_timeout` | `1.2` | Timeout pro Verbindungsversuch in Sekunden (`0.3` bis `5.0`). |
| `gen1_poll_interval` | `3` | Abfrageintervall in Sekunden für Shelly Gen1 Geräte (`1` bis `60`). |

## Bedienung

1. Öffne **Offline Home** in der Home-Assistant-Seitenleiste oder direkt unter `http://<DEINE-HA-IP>:8099`.
2. Tippe oben rechts auf **Netzwerk scannen**, um dein lokales Netzwerk nach Shelly-Geräten, Fronius-Wechselrichtern und lokalen Weboberflächen zu durchsuchen.
3. Tippe auf eine **Schalt-Kachel**, um das Gerät direkt lokal ein- oder auszuschalten (mit Live-Wattwerten).
4. Tippe auf eine **Weboberflächen-Kachel** (z. B. Fronius, FRITZ!Box, 3D-Drucker), um deren lokale Oberfläche in einem neuen Tab zu öffnen.
5. Tippe auf das **Stift-Symbol** einer Kachel, um Name, Raum und Sichtbarkeit dauerhaft anzupassen.

## Datenspeicherung

Alle erkannten Geräte sowie deine manuellen Namen, Räume und Sichtbarkeits-Einstellungen werden dauerhaft in `/data/devices.json` gespeichert und bleiben bei Neustarts und Updates erhalten.
