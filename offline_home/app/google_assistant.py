"""Google Assistant expose & PIN management for Offline Home Control.

The add-on never edits ``configuration.yaml`` or the user's package file. It only owns two
dedicated files in the Home Assistant config root which the package includes via::

    secure_devices_pin: !include ../google_assistant_pin.yaml
    entity_config: !include ../google_assistant_entities.yaml
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

logger = logging.getLogger("offline_home.google_assistant")

PIN_FILENAME = "google_assistant_pin.yaml"
ENTITIES_FILENAME = "google_assistant_entities.yaml"
PLACEHOLDER_PIN = "0000"
PIN_RE = re.compile(r"^\d{4,6}$")
ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
MAC_PREFIX_RE = re.compile(r"^((?:[0-9a-f]{2}[:\-]?){5}[0-9a-f]{2})")
HEX12_RE = re.compile(r"(?<![0-9a-f])([0-9a-f]{12})(?![0-9a-f])")

# Raw door / garage relays: exposing them would bypass the Google PIN requirement.
# Replacement = PIN-protected template cover (device_class door/garage, v1.22.1+).
BLOCKED_DOOR_SWITCH_ENTITIES: dict[str, str] = {
    "switch.hausture": "cover.haustuer",
    "switch.garagentor_1": "cover.garagentor_1",
    "switch.shellyplus1_cc7b5c0bde44": "cover.garagentor_2",
}

# PIN-protected template entities -> Offline Home device id (Shelly MAC) for name/room adoption.
# The lock.* ids are kept for installations still running the v1.22.0 template locks.
LOCK_TO_DEVICE_ID: dict[str, str] = {
    "cover.haustuer": "44:17:93:aa:c5:cc",
    "cover.garagentor_1": "34:94:54:70:b3:3d",
    "cover.garagentor_2": "cc:7b:5c:0b:de:44",
    "lock.haustuer": "44:17:93:aa:c5:cc",
    "lock.garagentor_1": "34:94:54:70:b3:3d",
    "lock.garagentor_2": "cc:7b:5c:0b:de:44",
}

PIN_PROTECTED_DOMAINS = {"lock"}
# Google Assistant asks for the secure_devices_pin only when OPENING covers of these classes.
PIN_ON_OPEN_COVER_CLASSES = {"door", "garage", "gate"}

RELEVANT_DOMAINS = {
    "lock",
    "light",
    "switch",
    "climate",
    "water_heater",
    "cover",
    "fan",
    "script",
    "scene",
    "button",
    "media_player",
    "input_boolean",
}

SYSTEM_SWITCH_MARKERS = (
    "_internetzugang",
    "_eingangssperre",
    "call_deflection",
    "port_forward",
    "gaste_wlan",
    "_leds_aktivieren",
)

CAUTION_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("gefrier", "truhe"),
        "Dauerverbraucher – versehentliches Ausschalten per Sprache lässt Lebensmittel auftauen.",
    ),
    (
        ("lichtschalter",),
        "Dauerverbraucher – versorgt eine smarte Lampe, Ausschalten macht sie offline.",
    ),
    (
        ("räucher", "raucher"),
        "Dauerverbraucher – Heizlast, nur bewusst per Sprache schalten.",
    ),
)

CATEGORY_ORDER = ("lock", "light", "switch", "climate", "scene_script", "sensor_other")
CATEGORY_LABELS = {
    "lock": "Schlösser & Tore",
    "light": "Lichter",
    "switch": "Schalter",
    "climate": "Klima & Wasser",
    "scene_script": "Szenen & Scripts",
    "sensor_other": "Sensoren / Sonstige",
}


class GoogleAssistantConfigError(ValueError):
    """Raised for invalid user input (e.g. malformed PIN)."""


# --------------------------------------------------------------------------------------
# Generic helpers
# --------------------------------------------------------------------------------------


def normalize_mac(value: Any) -> str | None:
    """Return a 12-char lowercase hex MAC from ``aa:bb:..`` / ``aabb..`` style strings."""
    if not value:
        return None
    raw = str(value).strip().lower()
    match = MAC_PREFIX_RE.match(raw)
    if match:
        return re.sub(r"[^0-9a-f]", "", match.group(1))
    compact = re.sub(r"[^0-9a-f]", "", raw)
    return compact if len(compact) == 12 else None


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


@dataclass
class FileBackup:
    path: Path
    existed: bool
    content: bytes | None


def snapshot_files(paths: Iterable[Path]) -> list[FileBackup]:
    backups: list[FileBackup] = []
    for path in paths:
        if path.is_file():
            backups.append(FileBackup(path=path, existed=True, content=path.read_bytes()))
        else:
            backups.append(FileBackup(path=path, existed=False, content=None))
    return backups


def restore_files(backups: Iterable[FileBackup]) -> None:
    for backup in backups:
        try:
            if backup.existed and backup.content is not None:
                _atomic_write_text(backup.path, backup.content.decode("utf-8"))
            elif backup.path.exists():
                backup.path.unlink()
        except Exception as exc:  # noqa: BLE001
            logger.error("Rollback von %s fehlgeschlagen: %s", backup.path, exc)


# --------------------------------------------------------------------------------------
# PIN file
# --------------------------------------------------------------------------------------


def pin_path(ha_config_dir: Path) -> Path:
    return Path(ha_config_dir) / PIN_FILENAME


def entities_path(ha_config_dir: Path) -> Path:
    return Path(ha_config_dir) / ENTITIES_FILENAME


def validate_pin(pin: Any) -> str:
    value = str(pin if pin is not None else "").strip()
    if not PIN_RE.match(value):
        raise GoogleAssistantConfigError("Die Google-PIN muss aus 4 bis 6 Ziffern bestehen.")
    return value


def read_google_pin(ha_config_dir: Path) -> str | None:
    """Read the PIN as a raw string (never via YAML int parsing so leading zeros survive)."""
    path = pin_path(ha_config_dir)
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in ("'", '"'):
            stripped = stripped[1:-1].strip()
        return stripped or None
    return None


def write_google_pin(ha_config_dir: Path, pin: str) -> str:
    value = validate_pin(pin)
    _atomic_write_text(
        pin_path(ha_config_dir),
        "# Verwaltet von Offline Home Control – Google Assistant Sicherheits-PIN\n"
        f'"{value}"\n',
    )
    return value


# --------------------------------------------------------------------------------------
# entity_config file
# --------------------------------------------------------------------------------------


def read_entity_config(ha_config_dir: Path) -> dict[str, dict[str, Any]]:
    path = entities_path(ha_config_dir)
    if not path.is_file():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Konnte %s nicht lesen: %s", path, exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        out[str(key)] = dict(value) if isinstance(value, dict) else {}
    return out


def dump_entity_config(entries: dict[str, dict[str, Any]]) -> str:
    header = (
        "# Verwaltet von Offline Home Control (🎙️ Google Home Freigaben).\n"
        "# Eingebunden über: entity_config: !include ../google_assistant_entities.yaml\n"
        "# Namen & Räume werden automatisch aus der App übernommen.\n"
    )
    if not entries:
        return header + "{}\n"
    body = yaml.safe_dump(
        entries,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=1000,
    )
    return header + body


def write_entity_config(ha_config_dir: Path, entries: dict[str, dict[str, Any]]) -> None:
    _atomic_write_text(entities_path(ha_config_dir), dump_entity_config(entries))


def read_google_agent_user_ids(ha_config_dir: Path | None) -> list[str]:
    """Linked Google agent user ids from HA's own google_assistant store (read-only)."""
    if not ha_config_dir:
        return []
    path = Path(ha_config_dir) / ".storage" / "google_assistant"
    try:
        data = json.loads(path.read_text(encoding="utf-8")).get("data") or {}
    except (OSError, ValueError, AttributeError):
        return []
    agents = data.get("agent_user_ids")
    if isinstance(agents, dict):
        return [str(k) for k in agents.keys() if k]
    if isinstance(agents, list):
        return [str(k) for k in agents if k]
    return []


# --------------------------------------------------------------------------------------
# HA registries (read-only)
# --------------------------------------------------------------------------------------


@dataclass
class HARegistries:
    entities: dict[str, dict[str, Any]] = field(default_factory=dict)
    devices: dict[str, dict[str, Any]] = field(default_factory=dict)
    areas: dict[str, str] = field(default_factory=dict)


def _read_storage(ha_config_dir: Path, name: str) -> dict[str, Any]:
    path = Path(ha_config_dir) / ".storage" / name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    inner = data.get("data") if isinstance(data, dict) else None
    return inner if isinstance(inner, dict) else {}


def load_ha_registries(ha_config_dir: Path | None) -> HARegistries:
    regs = HARegistries()
    if not ha_config_dir:
        return regs
    for ent in _read_storage(ha_config_dir, "core.entity_registry").get("entities") or []:
        if isinstance(ent, dict) and ent.get("entity_id"):
            regs.entities[str(ent["entity_id"])] = ent
    for dev in _read_storage(ha_config_dir, "core.device_registry").get("devices") or []:
        if isinstance(dev, dict) and dev.get("id"):
            regs.devices[str(dev["id"])] = dev
    for area in _read_storage(ha_config_dir, "core.area_registry").get("areas") or []:
        if isinstance(area, dict) and area.get("id"):
            regs.areas[str(area["id"])] = str(area.get("name") or area["id"])
    return regs


def _device_macs(reg_device: dict[str, Any] | None) -> set[str]:
    macs: set[str] = set()
    if not reg_device:
        return macs
    for conn in reg_device.get("connections") or []:
        if isinstance(conn, (list, tuple)) and len(conn) == 2 and str(conn[0]).lower() == "mac":
            mac = normalize_mac(conn[1])
            if mac:
                macs.add(mac)
    for ident in reg_device.get("identifiers") or []:
        if isinstance(ident, (list, tuple)) and len(ident) == 2 and str(ident[0]).lower() == "shelly":
            for hit in HEX12_RE.findall(str(ident[1]).lower().replace(":", "")):
                macs.add(hit)
    return macs


# --------------------------------------------------------------------------------------
# Offline Home device index
# --------------------------------------------------------------------------------------


def _dev_attr(dev: Any, name: str, default: Any = None) -> Any:
    if isinstance(dev, dict):
        return dev.get(name, default)
    return getattr(dev, name, default)


class AppDeviceIndex:
    """Lookup of Offline Home devices by id, ha_entity_id and MAC."""

    def __init__(self, devices: Iterable[Any]) -> None:
        self.by_id: dict[str, Any] = {}
        self.by_entity: dict[str, Any] = {}
        self.by_mac: dict[str, list[Any]] = {}
        for dev in devices:
            dev_id = str(_dev_attr(dev, "id", "") or "")
            if not dev_id:
                continue
            self.by_id[dev_id] = dev
            ha_eid = _dev_attr(dev, "ha_entity_id")
            if ha_eid:
                self.by_entity.setdefault(str(ha_eid), dev)
            mac = normalize_mac(_dev_attr(dev, "mac")) or normalize_mac(dev_id)
            if mac:
                self.by_mac.setdefault(mac, []).append(dev)

    def by_mac_for_entity(self, macs: set[str], unique_id: str) -> Any | None:
        for mac in macs:
            cands = self.by_mac.get(mac) or []
            if not cands:
                continue
            if len(cands) == 1:
                return cands[0]
            channel = None
            m = re.search(r"(?:switch|relay|light|cover)[:_\-](\d+)", unique_id or "")
            if m:
                channel = int(m.group(1))
            for cand in cands:
                if channel is not None and int(_dev_attr(cand, "switch_id", 0) or 0) == channel:
                    return cand
            return cands[0]
        return None


# --------------------------------------------------------------------------------------
# Payload
# --------------------------------------------------------------------------------------


def category_for_domain(domain: str) -> str:
    if domain == "lock":
        return "lock"
    if domain == "light":
        return "light"
    if domain in ("switch", "input_boolean", "fan", "cover", "button", "media_player"):
        return "switch"
    if domain in ("climate", "water_heater"):
        return "climate"
    if domain in ("scene", "script"):
        return "scene_script"
    return "sensor_other"


def is_system_entity(entity_id: str, reg_entity: dict[str, Any] | None) -> bool:
    lowered = entity_id.lower()
    if any(marker in lowered for marker in SYSTEM_SWITCH_MARKERS):
        return True
    if reg_entity:
        if reg_entity.get("entity_category") in ("config", "diagnostic"):
            return True
        if reg_entity.get("hidden_by"):
            return True
    return False


def caution_reason_for(*names: str) -> str | None:
    hay = " ".join(n for n in names if n).lower()
    for keywords, reason in CAUTION_RULES:
        if any(k in hay for k in keywords):
            return reason
    return None


def _clean_aliases(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def build_google_assistant_payload(
    *,
    ha_config_dir: Path | None,
    ha_states: list[dict[str, Any]] | None,
    devices: Iterable[Any],
    registries: HARegistries | None = None,
    entity_config: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    regs = registries if registries is not None else load_ha_registries(ha_config_dir)
    existing = entity_config if entity_config is not None else (
        read_entity_config(ha_config_dir) if ha_config_dir else {}
    )
    index = AppDeviceIndex(devices)

    state_map: dict[str, dict[str, Any]] = {}
    for st in ha_states or []:
        if isinstance(st, dict) and st.get("entity_id"):
            state_map[str(st["entity_id"])] = st

    universe: list[str] = []
    seen: set[str] = set()

    def _add(eid: str) -> None:
        if eid not in seen and ENTITY_ID_RE.match(eid):
            seen.add(eid)
            universe.append(eid)

    for eid in state_map:
        if eid.split(".", 1)[0] in RELEVANT_DOMAINS:
            _add(eid)
    if not state_map:
        for eid, ent in regs.entities.items():
            if eid.split(".", 1)[0] in RELEVANT_DOMAINS and not ent.get("disabled_by"):
                _add(eid)
    for eid in existing:
        _add(eid)

    entities: list[dict[str, Any]] = []
    for eid in universe:
        reg_ent = regs.entities.get(eid)
        if reg_ent and reg_ent.get("disabled_by") and eid not in existing:
            continue
        domain = eid.split(".", 1)[0]
        st = state_map.get(eid) or {}
        attrs = st.get("attributes") if isinstance(st.get("attributes"), dict) else {}
        reg_dev = regs.devices.get(str(reg_ent.get("device_id"))) if reg_ent and reg_ent.get("device_id") else None

        ha_name = str(
            attrs.get("friendly_name")
            or (reg_ent or {}).get("name")
            or (reg_ent or {}).get("original_name")
            or eid
        ).strip()
        area_id = (reg_ent or {}).get("area_id") or (reg_dev or {}).get("area_id")
        ha_area = regs.areas.get(str(area_id), "") if area_id else ""

        system = is_system_entity(eid, reg_ent)
        blocked = eid in BLOCKED_DOOR_SWITCH_ENTITIES

        app_dev = None
        if eid in LOCK_TO_DEVICE_ID:
            app_dev = index.by_id.get(LOCK_TO_DEVICE_ID[eid])
        if app_dev is None:
            app_dev = index.by_entity.get(eid)
        if app_dev is None and not system:
            macs = _device_macs(reg_dev)
            platform = str((reg_ent or {}).get("platform") or "")
            unique_id = str((reg_ent or {}).get("unique_id") or "")
            if platform == "shelly" or (not reg_ent and "shelly" in eid):
                for hit in HEX12_RE.findall(f"{eid} {unique_id}".lower()):
                    macs.add(hit)
            app_dev = index.by_mac_for_entity(macs, unique_id)

        yaml_entry = existing.get(eid) or {}
        yaml_name = str(yaml_entry.get("name") or "").strip()
        yaml_room = str(yaml_entry.get("room") or "").strip()
        app_name = str(_dev_attr(app_dev, "name", "") or "").strip() if app_dev is not None else ""
        app_room = str(_dev_attr(app_dev, "room", "") or "").strip() if app_dev is not None else ""

        if app_name:
            effective_name, name_source = app_name, "offline_home"
        elif yaml_name:
            effective_name, name_source = yaml_name, "yaml"
        else:
            effective_name, name_source = ha_name, "ha"
        room = app_room or yaml_room or ha_area

        device_class = str(attrs.get("device_class") or (reg_ent or {}).get("device_class")
                           or (reg_ent or {}).get("original_device_class") or "").lower()
        if domain in PIN_PROTECTED_DOMAINS:
            pin_mode = "always"
        elif domain == "cover" and device_class in PIN_ON_OPEN_COVER_CLASSES:
            pin_mode = "open"
        else:
            pin_mode = None
        category = "lock" if pin_mode else category_for_domain(domain)

        entities.append(
            {
                "entity_id": eid,
                "domain": domain,
                "category": category,
                "device_class": device_class or None,
                "app_name": app_name or None,
                "app_device_id": str(_dev_attr(app_dev, "id")) if app_dev is not None else None,
                "ha_name": ha_name,
                "effective_name": effective_name,
                "name_source": name_source,
                "room": room,
                "exposed": bool(yaml_entry.get("expose", False)) and not blocked,
                "pin_protected": pin_mode is not None,
                "pin_mode": pin_mode,
                "blocked": blocked,
                "blocked_reason": (
                    "Gesperrt – PIN-Pflicht läuft über "
                    f"{BLOCKED_DOOR_SWITCH_ENTITIES[eid]}."
                    if blocked
                    else None
                ),
                "replacement_entity_id": BLOCKED_DOOR_SWITCH_ENTITIES.get(eid),
                "caution_reason": None if system else caution_reason_for(app_name, ha_name, eid),
                "is_system": system and not blocked,
                "aliases": _clean_aliases(yaml_entry.get("aliases")),
                "state": st.get("state"),
                "in_ha": eid in state_map or eid in regs.entities,
            }
        )

    cat_rank = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    entities.sort(
        key=lambda e: (
            0 if e["category"] == "lock" else 1,
            0 if e["exposed"] else 1,
            cat_rank.get(e["category"], 99),
            e["effective_name"].lower(),
        )
    )

    pin = read_google_pin(ha_config_dir) if ha_config_dir else None
    rooms = sorted({e["room"] for e in entities if e["room"]}, key=str.lower)
    categories = [
        {
            "id": cat,
            "label": CATEGORY_LABELS[cat],
            "count": sum(1 for e in entities if e["category"] == cat),
        }
        for cat in CATEGORY_ORDER
    ]
    return {
        "ha_config_available": bool(ha_config_dir and Path(ha_config_dir).is_dir()),
        "pin": pin,
        "pin_is_placeholder": pin in (None, PLACEHOLDER_PIN),
        "pin_file_exists": bool(ha_config_dir and pin_path(ha_config_dir).is_file()),
        "entities_file_exists": bool(ha_config_dir and entities_path(ha_config_dir).is_file()),
        "entities": entities,
        "exposed_count": sum(1 for e in entities if e["exposed"]),
        "rooms": rooms,
        "categories": categories,
        "blocked_entity_ids": sorted(BLOCKED_DOOR_SWITCH_ENTITIES),
    }


def build_entity_config_entries(
    exposed_entity_ids: Iterable[str],
    entities: list[dict[str, Any]],
    existing: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Generate the entity_config mapping. Raw door relays are never written as exposed."""
    by_id = {e["entity_id"]: e for e in entities}
    warnings: list[str] = []
    wanted: list[str] = []
    for raw in exposed_entity_ids:
        eid = str(raw or "").strip()
        if not eid or eid in wanted:
            continue
        if eid in BLOCKED_DOOR_SWITCH_ENTITIES:
            warnings.append(
                f"{eid} ist gesperrt (PIN-Pflicht über {BLOCKED_DOOR_SWITCH_ENTITIES[eid]}) "
                "und wurde nicht freigegeben."
            )
            continue
        if not ENTITY_ID_RE.match(eid) or (eid not in by_id and eid not in existing):
            warnings.append(f"{eid} ist in Home Assistant unbekannt und wurde übersprungen.")
            continue
        wanted.append(eid)

    wanted.sort(key=lambda eid: (0 if (by_id.get(eid) or {}).get("pin_protected") or eid.startswith("lock.") else 1, eid))
    entries: dict[str, dict[str, Any]] = {}
    for eid in wanted:
        info = by_id.get(eid) or {}
        old = existing.get(eid) or {}
        name = str(info.get("effective_name") or old.get("name") or eid).strip()
        entry: dict[str, Any] = {"name": name}
        room = str(info.get("room") or old.get("room") or "").strip()
        if room:
            entry["room"] = room
        entry["expose"] = True
        aliases = _clean_aliases(old.get("aliases"))
        if aliases:
            entry["aliases"] = aliases
        entries[eid] = entry

    for eid in sorted(BLOCKED_DOOR_SWITCH_ENTITIES):
        entries[eid] = {"expose": False}
    return entries, warnings
