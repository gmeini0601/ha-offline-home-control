"""MAC address normalization, /proc/net/arp parsing, and vendor OUI lookup."""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_MAC_HEX_RE = re.compile(r"^[0-9a-f]{12}$")

# Curated local OUI table (first 3 bytes, lowercase colon-separated) for common smart-home vendors
OUI_VENDORS: dict[str, str] = {
    # Shelly / Allterco Robotics (dedicated ranges)
    "c8:2e:18": "Shelly",
    "b0:81:84": "Shelly",
    "e4:b0:63": "Shelly",
    "ec:e3:34": "Shelly",
    "54:32:04": "Shelly",
    "8c:bf:ea": "Shelly",
    "e4:b3:23": "Shelly",
    # Espressif / Shelly (ESP8266 / ESP32 / ESP32-C3 / ESP32-S3)
    "08:3a:f2": "Espressif / Shelly",
    "0c:b8:15": "Espressif / Shelly",
    "24:0a:c4": "Espressif / Shelly",
    "24:62:ab": "Espressif / Shelly",
    "24:6f:28": "Espressif / Shelly",
    "24:ec:4a": "Espressif / Shelly",
    "30:ae:a4": "Espressif / Shelly",
    "30:c6:f7": "Espressif / Shelly",
    "34:85:18": "Espressif / Shelly",
    "34:94:54": "Espressif / Shelly",
    "3c:61:05": "Espressif / Shelly",
    "3c:71:bf": "Espressif / Shelly",
    "3c:8a:1f": "Espressif / Shelly",
    "40:22:d8": "Espressif / Shelly",
    "40:91:51": "Espressif / Shelly",
    "40:f5:20": "Espressif / Shelly",
    "44:17:93": "Espressif / Shelly",
    "48:27:e2": "Espressif / Shelly",
    "48:3f:da": "Espressif / Shelly",
    "48:55:19": "Espressif / Shelly",
    "4c:11:ae": "Espressif / Shelly",
    "4c:75:25": "Espressif / Shelly",
    "54:43:b2": "Espressif / Shelly",
    "58:bf:25": "Espressif / Shelly",
    "5c:cf:7f": "Espressif / Shelly",
    "60:01:94": "Espressif / Shelly",
    "60:55:f9": "Espressif / Shelly",
    "64:b7:08": "Espressif / Shelly",
    "64:e8:33": "Espressif / Shelly",
    "68:c6:3a": "Espressif / Shelly",
    "70:b8:f6": "Espressif / Shelly",
    "78:21:84": "Espressif / Shelly",
    "7c:87:ce": "Espressif / Shelly",
    "7c:9e:bd": "Espressif / Shelly",
    "7c:df:a1": "Espressif / Shelly",
    "80:64:6f": "Espressif / Shelly",
    "80:7d:3a": "Espressif / Shelly",
    "84:0d:8e": "Espressif / Shelly",
    "84:cc:a8": "Espressif / Shelly",
    "84:f3:eb": "Espressif / Shelly",
    "84:fc:e6": "Espressif / Shelly",
    "8c:aa:b5": "Espressif / Shelly",
    "8c:ce:4e": "Espressif / Shelly",
    "94:3c:c6": "Espressif / Shelly",
    "94:b5:55": "Espressif / Shelly",
    "94:b9:7e": "Espressif / Shelly",
    "98:3d:ae": "Espressif / Shelly",
    "98:cd:ac": "Espressif / Shelly",
    "98:f4:ab": "Espressif / Shelly",
    "a0:20:a6": "Espressif / Shelly",
    "a0:b7:65": "Espressif / Shelly",
    "a4:cf:12": "Espressif / Shelly",
    "a4:e5:7c": "Espressif / Shelly",
    "a8:42:e3": "Espressif / Shelly",
    "ac:0b:fb": "Espressif / Shelly",
    "ac:67:b2": "Espressif / Shelly",
    "b0:a7:32": "Espressif / Shelly",
    "b0:b2:1c": "Espressif / Shelly",
    "b4:e6:2d": "Espressif / Shelly",
    "b8:d6:1a": "Espressif / Shelly",
    "bc:dd:c2": "Espressif / Shelly",
    "bc:ff:4d": "Espressif / Shelly",
    "c0:49:ef": "Espressif / Shelly",
    "c4:4f:33": "Espressif / Shelly",
    "c4:5b:be": "Espressif / Shelly",
    "c4:dd:57": "Espressif / Shelly",
    "c8:2b:96": "Espressif / Shelly",
    "c8:c9:a3": "Espressif / Shelly",
    "c8:f0:9e": "Espressif / Shelly",
    "cc:50:e3": "Espressif / Shelly",
    "cc:db:a7": "Espressif / Shelly",
    "d4:8a:fc": "Espressif / Shelly",
    "d4:d4:da": "Espressif / Shelly",
    "d8:a0:1d": "Espressif / Shelly",
    "d8:bc:38": "Espressif / Shelly",
    "d8:bf:c0": "Espressif / Shelly",
    "d8:f1:5b": "Espressif / Shelly",
    "dc:4f:22": "Espressif / Shelly",
    "dc:54:75": "Espressif / Shelly",
    "e0:5a:1b": "Espressif / Shelly",
    "e0:98:06": "Espressif / Shelly",
    "e4:65:b8": "Espressif / Shelly",
    "e8:31:cd": "Espressif / Shelly",
    "e8:68:e7": "Espressif / Shelly",
    "e8:9f:6d": "Espressif / Shelly",
    "e8:db:84": "Espressif / Shelly",
    "ec:62:60": "Espressif / Shelly",
    "ec:94:cb": "Espressif / Shelly",
    "ec:da:3b": "Espressif / Shelly",
    "ec:fa:bc": "Espressif / Shelly",
    "f0:08:d1": "Espressif / Shelly",
    "f4:12:fa": "Espressif / Shelly",
    "f4:cf:a2": "Espressif / Shelly",
    "fc:e8:c0": "Espressif / Shelly",
    "fc:f5:c4": "Espressif / Shelly",
    # Fronius International
    "00:03:ac": "Fronius",
    # AVM (FRITZ!Box / FRITZ!Repeater)
    "00:04:0e": "AVM",
    "00:15:0c": "AVM",
    "00:1a:4f": "AVM",
    "00:1c:4a": "AVM",
    "00:1f:3f": "AVM",
    "00:24:fe": "AVM",
    "08:96:d7": "AVM",
    "1c:ed:6f": "AVM",
    "24:65:11": "AVM",
    "2c:3a:fd": "AVM",
    "2c:91:ab": "AVM",
    "34:31:c4": "AVM",
    "34:81:c4": "AVM",
    "38:10:d5": "AVM",
    "3c:37:12": "AVM",
    "3c:a6:2f": "AVM",
    "44:4e:6d": "AVM",
    "5c:49:79": "AVM",
    "74:42:7f": "AVM",
    "7c:ff:4d": "AVM",
    "88:71:b1": "AVM",
    "98:9b:cb": "AVM",
    "9c:c7:a6": "AVM",
    "b0:f2:08": "AVM",
    "bc:05:43": "AVM",
    "c0:25:06": "AVM",
    "c8:0e:14": "AVM",
    "cc:ce:1e": "AVM",
    "d4:24:dd": "AVM",
    "dc:15:c8": "AVM",
    "dc:39:6f": "AVM",
    "e0:28:6d": "AVM",
    "e8:df:70": "AVM",
    "f0:b0:14": "AVM",
    # Raspberry Pi Trading / Foundation
    "28:cd:c1": "Raspberry Pi",
    "2c:cf:67": "Raspberry Pi",
    "88:a2:9e": "Raspberry Pi",
    "b8:27:eb": "Raspberry Pi",
    "d8:3a:dd": "Raspberry Pi",
    "dc:a6:32": "Raspberry Pi",
    "e4:5f:01": "Raspberry Pi",
    # eufy / Anker Innovations
    "10:98:c3": "eufy",
    "28:6d:cd": "eufy",
    "50:ec:50": "eufy",
    "8c:85:80": "eufy",
    "98:8e:79": "eufy",
    "a4:da:22": "eufy",
    "c4:07:2f": "eufy",
    # Bambu Lab
    "0c:dc:7e": "Bambu Lab",
    "48:ca:43": "Bambu Lab",
    "a8:48:fa": "Bambu Lab",
    "f4:e1:1e": "Bambu Lab",
    # Viessmann
    "00:0e:8e": "Viessmann",
    "30:45:11": "Viessmann",
    "70:b3:d5": "Viessmann",
    "b8:74:24": "Viessmann",
    "d4:9a:a0": "Viessmann",
}


def normalize_mac(raw: str | None) -> str | None:
    """Normalize a MAC string to lowercase colon-separated format (aa:bb:cc:dd:ee:ff)."""
    if not raw:
        return None
    cleaned = re.sub(r"[^0-9a-fA-F]", "", raw).lower()
    if not _MAC_HEX_RE.match(cleaned):
        return None
    if cleaned == "000000000000" or cleaned == "ffffffffffff":
        return None
    return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))


def lookup_vendor(
    mac: str | None = None,
    *,
    device_type: str | None = None,
    page_title: str | None = None,
    server_header: str | None = None,
) -> str | None:
    """Resolve vendor name from device type, HTTP hints, and MAC OUI prefix."""
    if device_type in ("shelly_gen1", "shelly_gen2"):
        return "Shelly"
    if device_type == "fronius":
        return "Fronius"

    hint_blob = f"{page_title or ''} {server_header or ''}".lower()
    if "fritz!box" in hint_blob or "fritz!repeater" in hint_blob or "avm" in hint_blob:
        return "AVM"
    if "fronius" in hint_blob:
        return "Fronius"
    if "bambu" in hint_blob:
        return "Bambu Lab"
    if "viessmann" in hint_blob:
        return "Viessmann"
    if "eufy" in hint_blob:
        return "eufy"
    if "shelly" in hint_blob:
        return "Shelly"

    norm = normalize_mac(mac)
    if norm:
        prefix = norm[:8]
        if prefix in OUI_VENDORS:
            return OUI_VENDORS[prefix]

    return None


def read_arp_table(arp_path: Path = Path("/proc/net/arp")) -> dict[str, str]:
    """Read /proc/net/arp and return a mapping of IPv4 address -> normalized MAC."""
    mapping: dict[str, str] = {}
    if not arp_path.is_file():
        return mapping

    try:
        lines = arp_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError as exc:
        logger.debug("Konnte ARP-Tabelle %s nicht lesen: %s", arp_path, exc)
        return mapping

    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        ip_addr = parts[0].strip()
        flags = parts[2].strip()
        mac_raw = parts[3].strip()
        # Ignore incomplete ARP entries (0x0) or zero MACs
        if flags == "0x0":
            continue
        mac = normalize_mac(mac_raw)
        if mac:
            mapping[ip_addr] = mac

    return mapping
