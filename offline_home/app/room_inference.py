"""Rule-based German fallback room inference from device names and types."""

from __future__ import annotations

import re

# Ordered from most specific to most general so e.g. "kellerbar" beats "keller"
# and "flureg" beats "flur".
_ROOM_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Specific user-requested rooms & devices
    (re.compile(r"keller\s*bar", re.IGNORECASE), "Kellerbar"),
    (re.compile(r"party\s*keller", re.IGNORECASE), "Partykeller"),
    (re.compile(r"flur[\s_-]*eg\b|flureg", re.IGNORECASE), "Flur EG"),
    (re.compile(r"flur[\s_-]*og\b|flurog", re.IGNORECASE), "Flur OG"),
    (re.compile(r"flur[\s_-]*dg\b|flurdg", re.IGNORECASE), "Flur DG"),
    (re.compile(r"flur[\s_-]*kg\b|flurkg", re.IGNORECASE), "Flur KG"),
    (
        re.compile(
            r"schuhtrockner|waschmaschine|w[aä]schetrockner|trockner|waschk[uü]che|\bhwr\b|hauswirtschaft",
            re.IGNORECASE,
        ),
        "Keller / HWR",
    ),
    (re.compile(r"g[aä]ste\s*zimmer|g[aä]ste\s*wc|g[aä]ste\s*bad", re.IGNORECASE), "Gästezimmer"),
    (
        re.compile(
            r"haust[uü]r(?:e)?|eingang(?:st[uü]r)?|windfang|vordach|klingel",
            re.IGNORECASE,
        ),
        "Eingang / Flur",
    ),
    (
        re.compile(r"wattpilot|wallbox|garage|carport|einfahrt|hoftor", re.IGNORECASE),
        "Garage / Carport",
    ),
    (
        re.compile(
            r"fronius|viessmann|wechselrichter|w[aä]rmepumpe|heizung|heizraum|technikraum|fritz!?box|fritz!?repeater|router|switch|server|proxmox|synology|\bnas\b",
            re.IGNORECASE,
        ),
        "Technikraum",
    ),
    # General German living rooms
    (re.compile(r"wohn\s*zimmer|couch|sofa|fernseher|\btv\b", re.IGNORECASE), "Wohnzimmer"),
    (re.compile(r"ess\s*zimmer|esstisch", re.IGNORECASE), "Esszimmer"),
    (re.compile(r"k[uü]che|kaffee|espresso|sp[uü]lmaschine|k[uü]hlschrank", re.IGNORECASE), "Küche"),
    (re.compile(r"schlaf\s*zimmer|bett", re.IGNORECASE), "Schlafzimmer"),
    (re.compile(r"kinder\s*zimmer", re.IGNORECASE), "Kinderzimmer"),
    (re.compile(r"b[uü]ro|arbeits\s*zimmer|homeoffice|schreibtisch|bambu|drucker", re.IGNORECASE), "Büro"),
    (re.compile(r"bade\s*zimmer|\bbad\b", re.IGNORECASE), "Bad"),
    (re.compile(r"terrasse|markise|pergola", re.IGNORECASE), "Terrasse"),
    (re.compile(r"balkon|loggia", re.IGNORECASE), "Balkon"),
    (re.compile(r"garten|rasen|pool|brunnen|bew[aä]sserung|au[sß]en", re.IGNORECASE), "Garten"),
    (re.compile(r"dachboden|spitzboden|speicher", re.IGNORECASE), "Dachboden"),
    (re.compile(r"werkstatt", re.IGNORECASE), "Werkstatt"),
    (re.compile(r"keller", re.IGNORECASE), "Keller"),
    (re.compile(r"flur|diele|treppenhaus", re.IGNORECASE), "Flur"),
)


def infer_room_from_name(
    name: str | None,
    *,
    vendor: str | None = None,
    device_type: str | None = None,
) -> str:
    """Infer a German room name from a device's name/vendor/type as a fallback."""
    if device_type == "fronius":
        return "Technikraum"

    text = (name or "").strip()
    if text:
        for pattern, room in _ROOM_RULES:
            if pattern.search(text):
                return room

    vendor_text = (vendor or "").strip()
    if vendor_text:
        for pattern, room in _ROOM_RULES:
            if pattern.search(vendor_text):
                return room

    return ""
