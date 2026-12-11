"""Shelly Cloud API client for importing room assignments into local storage."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any

import aiohttp

from .ha_client import compact_mac

logger = logging.getLogger(__name__)


@dataclass
class ShellyCloudEntry:
    """Room and optional name retrieved from Shelly Cloud for one device."""

    room: str
    name: str | None = None


@dataclass
class ShellyCloudIndex:
    """Lookup table mapping compact MAC, 6-hex Gen1 suffix, or IP to Shelly Cloud room/name."""

    by_mac: dict[str, ShellyCloudEntry]
    by_suffix: dict[str, ShellyCloudEntry]
    by_ip: dict[str, ShellyCloudEntry]
    cloud_device_count: int
    cloud_room_count: int

    def match(self, *, mac: str | None = None, ip: str | None = None) -> ShellyCloudEntry | None:
        c_mac = compact_mac(mac)
        if c_mac:
            if c_mac in self.by_mac:
                return self.by_mac[c_mac]
            suffix = c_mac[-6:]
            if suffix in self.by_suffix:
                return self.by_suffix[suffix]
        if ip and ip in self.by_ip:
            return self.by_ip[ip]
        return None


def normalize_cloud_server(raw_server: str) -> str:
    """Normalize Shelly Cloud server URI (adds https:// if omitted, strips trailing slash)."""
    server = raw_server.strip().rstrip("/")
    if not server:
        return ""
    if not server.startswith(("http://", "https://")):
        server = f"https://{server}"
    return server


def _parse_rooms_payload(payload: dict[str, Any]) -> dict[str, str]:
    """Extract room_id (as string) -> room name from /interface/room/list response."""
    data = payload.get("data") if isinstance(payload, dict) else None
    raw_rooms = data.get("rooms") if isinstance(data, dict) else None
    if raw_rooms is None and isinstance(payload, dict):
        raw_rooms = payload.get("rooms")

    rooms: dict[str, str] = {}
    if isinstance(raw_rooms, dict):
        for key, item in raw_rooms.items():
            if isinstance(item, dict):
                rid = str(item.get("id", key)).strip()
                rname = str(item.get("name") or "").strip()
                if rid and rname:
                    rooms[rid] = rname
                    rooms[str(key).strip()] = rname
            elif isinstance(item, str) and item.strip():
                rooms[str(key).strip()] = item.strip()
    elif isinstance(raw_rooms, list):
        for item in raw_rooms:
            if isinstance(item, dict):
                rid = str(item.get("id", "")).strip()
                rname = str(item.get("name") or "").strip()
                if rid and rname:
                    rooms[rid] = rname
    return rooms


def _parse_devices_payload(payload: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Extract (device_key, device_dict) tuples from /interface/device/list response."""
    data = payload.get("data") if isinstance(payload, dict) else None
    raw_devices = data.get("devices") if isinstance(data, dict) else None
    if raw_devices is None and isinstance(payload, dict):
        raw_devices = payload.get("devices")

    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_devices, dict):
        for key, item in raw_devices.items():
            if isinstance(item, dict):
                entries.append((str(key), item))
    elif isinstance(raw_devices, list):
        for item in raw_devices:
            if isinstance(item, dict):
                entries.append((str(item.get("id") or ""), item))
    return entries


async def fetch_shelly_cloud_rooms(
    server: str,
    auth_key: str,
    *,
    timeout: float = 12.0,
) -> ShellyCloudIndex:
    """Call POST <server>/interface/device/list and /interface/room/list with auth_key."""
    base_url = normalize_cloud_server(server)
    clean_key = auth_key.strip()
    if not base_url or not clean_key:
        raise ValueError(
            "Bitte zuerst 'shelly_cloud_server' und 'shelly_cloud_key' in den Add-on-Optionen konfigurieren."
        )

    device_url = f"{base_url}/interface/device/list"
    room_url = f"{base_url}/interface/room/list"
    form_data = {"auth_key": clean_key}

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout)
    ) as session:
        async def _post(url: str) -> dict[str, Any]:
            async with session.post(url, data=form_data) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    raise RuntimeError(
                        f"Shelly Cloud HTTP {resp.status} bei {url.rsplit('/', 2)[-1]}"
                    )
                try:
                    parsed = await resp.json(content_type=None)
                except Exception as exc:  # noqa: BLE001
                    raise RuntimeError(
                        f"Ungültige JSON-Antwort von Shelly Cloud: {text[:120]}"
                    ) from exc
                if not isinstance(parsed, dict):
                    raise RuntimeError("Unerwartetes Antwortformat von Shelly Cloud.")
                if parsed.get("isok") is False:
                    errors = parsed.get("errors")
                    raise RuntimeError(f"Shelly Cloud Fehler: {errors or 'Authentifizierung fehlgeschlagen'}")
                return parsed

        devices_payload, rooms_payload = await asyncio.gather(
            _post(device_url),
            _post(room_url),
        )

    rooms_by_id = _parse_rooms_payload(rooms_payload)
    devices_list = _parse_devices_payload(devices_payload)

    by_mac: dict[str, ShellyCloudEntry] = {}
    by_suffix: dict[str, ShellyCloudEntry] = {}
    by_ip: dict[str, ShellyCloudEntry] = {}

    for dev_key, dev in devices_list:
        room_id_raw = dev.get("room_id")
        room_name = ""
        if room_id_raw is not None:
            room_name = rooms_by_id.get(str(room_id_raw).strip(), "")
        if not room_name and isinstance(dev.get("room"), str):
            room_name = dev["room"].strip()
        if not room_name:
            continue

        cloud_name = str(dev.get("name") or "").strip() or None
        entry = ShellyCloudEntry(room=room_name, name=cloud_name)

        # Index all MAC / Device-ID variants
        for raw_id in (dev_key, dev.get("id"), dev.get("mac")):
            if not raw_id:
                continue
            raw_str = str(raw_id).strip()
            c_mac = compact_mac(raw_str)
            if c_mac:
                by_mac[c_mac] = entry
                by_suffix[c_mac[-6:]] = entry
            else:
                hex_only = re.sub(r"[^0-9a-fA-F]", "", raw_str).lower()
                if len(hex_only) == 12:
                    by_mac[hex_only] = entry
                    by_suffix[hex_only[-6:]] = entry
                elif len(hex_only) >= 6:
                    by_suffix[hex_only[-6:]] = entry

        ip_val = str(dev.get("ip") or "").strip()
        if ip_val:
            by_ip[ip_val] = entry

    logger.info(
        "Shelly Cloud geladen: %d Räume, %d Geräte (%d mit Raumzuordnung).",
        len(rooms_by_id),
        len(devices_list),
        len(by_mac) or len(by_suffix),
    )
    return ShellyCloudIndex(
        by_mac=by_mac,
        by_suffix=by_suffix,
        by_ip=by_ip,
        cloud_device_count=len(devices_list),
        cloud_room_count=len(rooms_by_id),
    )
