"""Persistent JSON storage and data models for /data/devices.json."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .vendors import normalize_mac

logger = logging.getLogger(__name__)

DeviceType = Literal[
    "shelly_gen1",
    "shelly_gen2",
    "govee_lan",
    "fronius",
    "http_web",
    "ha_entity",
    "ha_camera",
    "ha_climate",
    "ha_wallbox",
    "ha_powerstation",
    "ha_pc",
    "ha_smoke",
    "shelly_button",
    "ha_caretaker",
    "ha_system",
]
SafetyMode = Literal["normal", "confirm", "readonly"]

# Built-in virtual tiles & auto-discovered HA safety/button tiles must never pollute "Neu gefunden".
AUTO_SEEN_DEVICE_TYPES: frozenset[str] = frozenset(
    {"ha_caretaker", "ha_smoke", "ha_system", "shelly_button"}
)

_DEFAULT_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^shelly\b", re.IGNORECASE),
    re.compile(r"^govee\b", re.IGNORECASE),
    re.compile(r"^netzwerkger[aä]t\b", re.IGNORECASE),
    re.compile(r"^web[- ]?ui\b", re.IGNORECASE),
    re.compile(r"^fronius wechselrichter$", re.IGNORECASE),
    re.compile(r"^unbekannt", re.IGNORECASE),
    re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$"),
    re.compile(r"^[^()]+\(\d{1,3}(?:\.\d{1,3}){3}\)$"),
)


def is_default_device_name(name: str | None) -> bool:
    """Return True if a device still has an auto-generated placeholder/default name."""
    cleaned = (name or "").strip()
    if not cleaned:
        return True
    return any(pattern.match(cleaned) for pattern in _DEFAULT_NAME_PATTERNS)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Device(BaseModel):
    """Persisted device representation in /data/devices.json."""

    id: str
    ip: str = ""
    mac: str | None = None
    vendor: str | None = None
    type: DeviceType = "http_web"
    name: str
    room: str = ""
    category: str | None = None
    visible: bool = True
    favorite: bool = False
    safety_mode: SafetyMode = "normal"
    ac_safety_mode: SafetyMode | None = None
    dc_safety_mode: SafetyMode | None = None
    web_url: str | None = None
    ws_supported: bool = False
    is_new: bool = False
    is_on: bool | None = None
    power_w: float | None = None
    # Additional helpful metadata
    model: str | None = None
    firmware: str | None = None
    gen: int | None = None
    ports: list[int] = Field(default_factory=list)
    switch_id: int = 0
    ha_entity_id: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)
    sort_order: int | None = None
    online: bool = True
    last_seen: str | None = None
    user_customized: dict[str, bool] = Field(
        default_factory=lambda: {"name": False, "room": False, "visible": False}
    )


class DeviceUpdate(BaseModel):
    """Payload for PUT/PATCH /api/devices/{id}."""

    name: str | None = None
    room: str | None = None
    category: str | None = None
    visible: bool | None = None
    favorite: bool | None = None
    safety_mode: SafetyMode | None = None
    ac_safety_mode: SafetyMode | None = None
    dc_safety_mode: SafetyMode | None = None
    is_new: bool | None = None
    web_url: str | None = None


class DeviceReorderRequest(BaseModel):
    """Payload for PUT /api/devices/reorder."""

    ordered_ids: list[str] = Field(default_factory=list)


class ToggleRequest(BaseModel):
    """Optional payload for POST /api/devices/{id}/toggle."""

    on: bool | None = None


class DeviceControlRequest(BaseModel):
    """Unified payload for POST /api/devices/{id}/control across lights, timers, wallboxes, climate, etc."""

    action: str
    on: bool | None = None
    brightness: int | None = None
    rgb: list[int] | None = None
    white: int | None = None
    color_temp: int | None = None
    effect: int | None = None
    timer_seconds: int | None = None
    temperature: float | None = None
    ww_temperature: float | None = None
    hvac_mode: str | None = None
    mode: str | None = None
    current_a: int | None = None
    trigger_time: str | None = None
    energy_kwh: float | None = None
    entity_id: str | None = None
    soc_min: int | None = None
    soc_max: int | None = None
    notify_enabled: bool | None = None
    value: Any = None


class DeviceStore:
    """Async-safe persistent store backed by atomic JSON writes to /data/devices.json."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._devices: dict[str, Device] = {}

    def load_sync(self) -> None:
        """Load persisted devices from disk on startup."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.is_file():
            self._devices = {}
            self._write_atomic_sync()
            return

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Konnte %s nicht laden (%s) — starte leer.", self.path, exc)
            self._devices = {}
            return

        loaded: dict[str, Device] = {}
        items = raw.get("devices", raw) if isinstance(raw, dict) else raw
        if isinstance(items, list):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                try:
                    device = Device.model_validate(entry)
                    loaded[device.id] = device
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Überspringe ungültigen Geräteeintrag: %s", exc)
        self._devices = loaded
        cleaned_stale = 0
        for dev in self._devices.values():
            if dev.is_new and dev.type in AUTO_SEEN_DEVICE_TYPES:
                dev.is_new = False
                cleaned_stale += 1
        if cleaned_stale > 0:
            self._write_atomic_sync()
            logger.info(
                "%d veraltete NEU-Markierungen auf System-/Button-Kacheln bereinigt.",
                cleaned_stale,
            )
        logger.info("%d Geräte aus %s geladen.", len(self._devices), self.path)

    def _write_atomic_sync(self) -> None:
        """Atomically persist all devices to disk so power loss cannot corrupt JSON."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": utc_now_iso(),
            "devices": [
                dev.model_dump(mode="json") for dev in self._sorted_devices_unlocked()
            ],
        }
        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".devices_", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _sorted_devices_unlocked(self) -> list[Device]:
        return sorted(
            self._devices.values(),
            key=lambda d: (
                0 if d.sort_order is not None else 1,
                d.sort_order if d.sort_order is not None else 0,
                (d.room or "zzz").lower(),
                d.name.lower(),
                d.ip,
            ),
        )

    async def reorder_devices(self, ordered_ids: list[str]) -> list[Device]:
        """Persist custom drag-and-drop order for any visible subset without disturbing other rooms."""
        async with self._lock:
            # Deduplicate while preserving incoming order
            seen: set[str] = set()
            valid_ids: list[str] = []
            for dev_id in ordered_ids:
                if dev_id in self._devices and dev_id not in seen:
                    seen.add(dev_id)
                    valid_ids.append(dev_id)

            if len(valid_ids) >= 2:
                # Ensure every device has a deterministic numeric sort_order baseline
                ordered_all = self._sorted_devices_unlocked()
                for idx, dev in enumerate(ordered_all):
                    if dev.sort_order is None:
                        dev.sort_order = idx

                # Re-normalize slots to clean contiguous integers 0..N-1 first
                ordered_all = self._sorted_devices_unlocked()
                for idx, dev in enumerate(ordered_all):
                    dev.sort_order = idx

                # Swap only the slots currently held by valid_ids so other views/rooms remain intact
                slots = sorted(
                    int(self._devices[dev_id].sort_order or 0) for dev_id in valid_ids
                )
                for dev_id, slot in zip(valid_ids, slots):
                    self._devices[dev_id].sort_order = slot

                self._write_atomic_sync()

            return [dev.model_copy(deep=True) for dev in self._sorted_devices_unlocked()]

    async def list_devices(self) -> list[Device]:
        async with self._lock:
            return [dev.model_copy(deep=True) for dev in self._sorted_devices_unlocked()]

    async def get_device(self, device_id: str) -> Device | None:
        async with self._lock:
            dev = self._devices.get(device_id)
            return dev.model_copy(deep=True) if dev else None

    async def list_rooms(self) -> list[str]:
        async with self._lock:
            rooms = {
                dev.room.strip()
                for dev in self._devices.values()
                if dev.room and dev.room.strip()
            }
            return sorted(rooms, key=lambda r: r.lower())

    async def update_device(self, device_id: str, patch: DeviceUpdate) -> Device | None:
        """Apply user edits and mark fields as user-customized so scans never overwrite them."""
        async with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                return None

            customized = dict(dev.user_customized)

            if patch.name is not None:
                cleaned_name = patch.name.strip()
                if cleaned_name:
                    dev.name = cleaned_name
                    customized["name"] = True

            if patch.room is not None:
                dev.room = patch.room.strip()
                customized["room"] = True

            if patch.category is not None:
                cleaned_cat = patch.category.strip().lower()
                dev.category = cleaned_cat if cleaned_cat else None

            if patch.visible is not None:
                dev.visible = patch.visible
                customized["visible"] = True

            if patch.favorite is not None:
                dev.favorite = patch.favorite

            if patch.safety_mode is not None:
                dev.safety_mode = patch.safety_mode

            if patch.ac_safety_mode is not None:
                dev.ac_safety_mode = patch.ac_safety_mode

            if patch.dc_safety_mode is not None:
                dev.dc_safety_mode = patch.dc_safety_mode

            if patch.web_url is not None:
                dev.web_url = patch.web_url.strip() or None

            if patch.is_new is not None:
                dev.is_new = patch.is_new
            else:
                if dev.is_new and (
                    patch.name is not None
                    or patch.room is not None
                    or patch.visible is not None
                    or patch.favorite is not None
                    or patch.category is not None
                    or patch.safety_mode is not None
                    or patch.ac_safety_mode is not None
                    or patch.dc_safety_mode is not None
                    or patch.web_url is not None
                ):
                    dev.is_new = False

            dev.user_customized = customized
            self._devices[device_id] = dev
            self._write_atomic_sync()
            return dev.model_copy(deep=True)

    async def delete_device(self, device_id: str) -> bool:
        async with self._lock:
            if device_id not in self._devices:
                return False
            del self._devices[device_id]
            self._write_atomic_sync()
            return True

    async def mark_all_seen(self) -> list[Device]:
        async with self._lock:
            changed = False
            for dev in self._devices.values():
                if dev.is_new:
                    dev.is_new = False
                    changed = True
            if changed:
                self._write_atomic_sync()
            return [dev.model_copy(deep=True) for dev in self._sorted_devices_unlocked()]

    async def mark_device_seen(self, device_id: str) -> Device | None:
        """Clear `is_new` for a single device (e.g. when the user opens its detail modal)."""
        async with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                return None
            if dev.is_new:
                dev.is_new = False
                self._write_atomic_sync()
            return dev.model_copy(deep=True)

    async def update_runtime_state(
        self,
        device_id: str,
        *,
        is_on: bool | None = None,
        power_w: float | None = None,
        online: bool | None = None,
        capabilities: list[str] | None = None,
        extra: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> tuple[Device | None, bool]:
        """Update live telemetry (is_on, power_w, online, capabilities, extra). Returns (device, changed)."""
        async with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                return None, False

            changed = False
            if is_on is not None and dev.is_on != is_on:
                dev.is_on = is_on
                changed = True

            if power_w is not None:
                rounded = round(float(power_w), 1)
                if dev.power_w != rounded:
                    dev.power_w = rounded
                    changed = True

            if online is not None and dev.online != online:
                dev.online = online
                changed = True

            if capabilities is not None:
                merged_caps = sorted(set(dev.capabilities) | set(capabilities))
                if merged_caps != dev.capabilities:
                    dev.capabilities = merged_caps
                    changed = True

            if extra:
                merged_extra = dict(dev.extra)
                for key, val in extra.items():
                    if val is None and key not in merged_extra:
                        continue
                    if merged_extra.get(key) != val:
                        merged_extra[key] = val
                        changed = True
                dev.extra = merged_extra

            if online is True:
                dev.last_seen = utc_now_iso()

            if changed and persist:
                self._write_atomic_sync()

            return dev.model_copy(deep=True), changed

    async def apply_name_resync(
        self,
        enrichments: dict[str, dict[str, str | None]],
    ) -> tuple[list[Device], int]:
        """Update default-named devices and unassigned/non-customized rooms without overwriting user edits."""
        async with self._lock:
            updated_count = 0

            for dev_id, info in enrichments.items():
                dev = self._devices.get(dev_id)
                if dev is None:
                    continue

                dev_changed = False
                new_name = (info.get("name") or "").strip()
                new_room = (info.get("room") or "").strip()
                new_mac = normalize_mac(info.get("mac"))
                new_vendor = (info.get("vendor") or "").strip()
                new_entity_id = (info.get("ha_entity_id") or "").strip()

                if new_mac and not dev.mac:
                    dev.mac = new_mac
                    dev_changed = True
                if new_vendor and not dev.vendor:
                    dev.vendor = new_vendor
                    dev_changed = True
                if new_entity_id and not dev.ha_entity_id:
                    dev.ha_entity_id = new_entity_id
                    dev_changed = True

                # Only update name when user has NOT manually customized it AND current name is a default name
                if (
                    new_name
                    and not dev.user_customized.get("name", False)
                    and is_default_device_name(dev.name)
                    and dev.name != new_name
                ):
                    dev.name = new_name
                    dev_changed = True

                # Update room from HA when user has NOT manually customized room in Offline Home Control
                if (
                    new_room
                    and not dev.user_customized.get("room", False)
                    and dev.room != new_room
                ):
                    dev.room = new_room
                    dev_changed = True

                if dev_changed:
                    self._devices[dev_id] = dev
                    updated_count += 1

            if updated_count > 0:
                self._write_atomic_sync()

            all_devices = [
                dev.model_copy(deep=True) for dev in self._sorted_devices_unlocked()
            ]
            return all_devices, updated_count

    async def merge_scan_results(
        self, discovered: list[Device], *, mark_new: bool = True
    ) -> tuple[list[Device], int, int]:
        """Merge scanned devices into store without overwriting user edits.

        Returns (all_devices, discovered_count, new_count).
        Built-in virtual/auto-managed types (`AUTO_SEEN_DEVICE_TYPES`) are never marked `is_new`.
        """
        async with self._lock:
            now = utc_now_iso()
            new_count = 0

            by_mac: dict[str, str] = {}
            by_ip: dict[str, str] = {}
            for existing_id, existing in self._devices.items():
                norm_mac = normalize_mac(existing.mac)
                if norm_mac:
                    by_mac[norm_mac] = existing_id
                if existing.ip:
                    by_ip[existing.ip] = existing_id

            for candidate in discovered:
                cand_mac = normalize_mac(candidate.mac)
                candidate.mac = cand_mac
                candidate.last_seen = now
                candidate.online = True

                matched_id: str | None = None
                if candidate.id in self._devices:
                    matched_id = candidate.id
                elif cand_mac and cand_mac in by_mac:
                    matched_id = by_mac[cand_mac]
                elif candidate.ip and candidate.ip in by_ip:
                    existing_by_ip = self._devices[by_ip[candidate.ip]]
                    existing_mac = normalize_mac(existing_by_ip.mac)
                    if not cand_mac or not existing_mac or cand_mac == existing_mac:
                        matched_id = by_ip[candidate.ip]

                if matched_id is None:
                    should_mark_new = bool(mark_new) and (
                        candidate.type not in AUTO_SEEN_DEVICE_TYPES
                    )
                    candidate.is_new = should_mark_new
                    candidate.visible = True
                    self._devices[candidate.id] = candidate
                    if cand_mac:
                        by_mac[cand_mac] = candidate.id
                    if candidate.ip:
                        by_ip[candidate.ip] = candidate.id
                    if should_mark_new:
                        new_count += 1
                    continue

                existing = self._devices[matched_id]
                existing.ip = candidate.ip or existing.ip
                if cand_mac:
                    existing.mac = cand_mac
                if candidate.vendor:
                    existing.vendor = candidate.vendor

                if existing.type == "http_web" and candidate.type != "http_web":
                    existing.type = candidate.type
                elif existing.type == "shelly_button" and candidate.type == "shelly_gen1":
                    # Protect sleeping Shelly Button1 from being downgraded during brief wakeups
                    pass
                elif candidate.type in (
                    "shelly_gen1",
                    "shelly_gen2",
                    "govee_lan",
                    "fronius",
                    "ha_camera",
                    "ha_climate",
                    "ha_wallbox",
                    "ha_powerstation",
                    "ha_pc",
                    "ha_smoke",
                    "shelly_button",
                ):
                    existing.type = candidate.type

                existing.ws_supported = (
                    existing.type == "shelly_gen2" or candidate.ws_supported
                )
                if candidate.web_url:
                    existing.web_url = candidate.web_url
                if candidate.model:
                    existing.model = candidate.model
                if candidate.firmware:
                    existing.firmware = candidate.firmware
                if candidate.gen is not None:
                    existing.gen = candidate.gen
                if candidate.ports:
                    existing.ports = sorted(set(candidate.ports))
                if candidate.ha_entity_id and not existing.ha_entity_id:
                    existing.ha_entity_id = candidate.ha_entity_id
                if candidate.capabilities:
                    existing.capabilities = sorted(
                        set(existing.capabilities) | set(candidate.capabilities)
                    )
                if candidate.extra:
                    merged_extra = dict(existing.extra)
                    merged_extra.update(candidate.extra)
                    existing.extra = merged_extra
                if candidate.is_on is not None:
                    existing.is_on = candidate.is_on
                if candidate.power_w is not None:
                    existing.power_w = round(float(candidate.power_w), 1)

                existing.online = True
                existing.last_seen = now

                # Strictly preserve manual edits; auto-upgrade only empty rooms or default placeholder names
                if (
                    not existing.user_customized.get("name", False)
                    and is_default_device_name(existing.name)
                    and candidate.name
                    and not is_default_device_name(candidate.name)
                ):
                    existing.name = candidate.name

                if (
                    not existing.room
                    and candidate.room
                    and not existing.user_customized.get("room", False)
                ):
                    existing.room = candidate.room

                self._devices[matched_id] = existing
                if cand_mac:
                    by_mac[cand_mac] = matched_id
                if existing.ip:
                    by_ip[existing.ip] = matched_id

            self._write_atomic_sync()
            all_devices = [
                dev.model_copy(deep=True) for dev in self._sorted_devices_unlocked()
            ]
            return all_devices, len(discovered), new_count
