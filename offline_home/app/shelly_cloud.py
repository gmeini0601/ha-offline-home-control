"""Shelly Cloud API client for importing room assignments into local storage."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import aiohttp

from . import __version__
from .ha_client import compact_mac

logger = logging.getLogger(__name__)

SHELLY_USER_AGENT = (
    f"OfflineHomeControl/{__version__} "
    "(+https://github.com/gmeini0601/ha-offline-home-control)"
)


class _ShellyCloudHTTPError(RuntimeError):
    """Internal HTTP error carrying status code and short server response snippet."""

    def __init__(self, status: int, endpoint: str, snippet: str) -> None:
        self.status = status
        self.endpoint = endpoint
        self.snippet = snippet
        detail = f": {snippet}" if snippet else ""
        super().__init__(f"Shelly Cloud HTTP {status} bei {endpoint}{detail}")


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
    """Normalize Shelly Cloud server URI (adds https:// if omitted, strips trailing path/slash)."""
    server = raw_server.strip().rstrip("/")
    if not server:
        return ""
    if not server.startswith(("http://", "https://")):
        server = f"https://{server}"
    # Strip accidentally pasted /interface/... path
    if "/interface/" in server:
        server = server.split("/interface/", 1)[0].rstrip("/")
    return server


def _short_snippet(text: str, max_len: int = 220) -> str:
    """Compact raw server error response into a single safe log/UI line."""
    compact = " ".join(text.split()).strip()
    if len(compact) > max_len:
        return compact[: max_len - 1] + "…"
    return compact


def _parse_rooms_payload(payload: dict[str, Any]) -> dict[str, str]:
    """Extract room_id (as string) -> room name from /interface/room/list or get_all_lists response."""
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
    """Extract (device_key, device_dict) tuples from /interface/device/list or get_all_lists response."""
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


async def _post_form(
    session: aiohttp.ClientSession,
    base_url: str,
    endpoint: str,
    auth_key: str,
    *,
    use_bearer: bool = False,
) -> dict[str, Any]:
    """Send a strictly x-www-form-urlencoded POST with User-Agent (and optional Bearer header)."""
    url = f"{base_url}/{endpoint.lstrip('/')}"
    body = urlencode({"auth_key": auth_key})
    headers: dict[str, str] = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "User-Agent": SHELLY_USER_AGENT,
    }
    if use_bearer:
        headers["Authorization"] = f"Bearer {auth_key}"

    async with session.post(url, data=body, headers=headers) as resp:
        text = await resp.text()
        snippet = _short_snippet(text)

        # Handle Shelly Cloud's 1 req/sec rate limit once transparently
        if resp.status == 429:
            logger.info(
                "Shelly Cloud Rate-Limit (HTTP 429) bei %s — warte 1.2s und versuche erneut.",
                endpoint,
            )
            await asyncio.sleep(1.2)
            async with session.post(url, data=body, headers=headers) as retry_resp:
                text = await retry_resp.text()
                snippet = _short_snippet(text)
                if retry_resp.status >= 400:
                    logger.warning(
                        "Shelly Cloud Fehler HTTP %d bei %s (Bearer=%s): %s",
                        retry_resp.status,
                        endpoint,
                        use_bearer,
                        snippet or "(leere Antwort)",
                    )
                    raise _ShellyCloudHTTPError(retry_resp.status, endpoint, snippet)
                resp_status = retry_resp.status
        else:
            resp_status = resp.status

        if resp_status >= 400:
            logger.warning(
                "Shelly Cloud Fehler HTTP %d bei %s (Bearer=%s): %s",
                resp_status,
                endpoint,
                use_bearer,
                snippet or "(leere Antwort)",
            )
            raise _ShellyCloudHTTPError(resp_status, endpoint, snippet)

        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            logger.warning(
                "Ungültige JSON-Antwort von Shelly Cloud bei %s: %s",
                endpoint,
                snippet,
            )
            raise RuntimeError(
                f"Ungültige JSON-Antwort von Shelly Cloud ({endpoint}): {snippet}"
            ) from exc

        if not isinstance(parsed, dict):
            raise RuntimeError("Unerwartetes Antwortformat von Shelly Cloud.")

        if parsed.get("isok") is False:
            errors = parsed.get("errors")
            err_msg = str(errors) if errors else (snippet or "Authentifizierung fehlgeschlagen")
            logger.warning(
                "Shelly Cloud meldet isok=false bei %s (Bearer=%s): %s",
                endpoint,
                use_bearer,
                _short_snippet(err_msg),
            )
            raise _ShellyCloudHTTPError(401, endpoint, _short_snippet(err_msg))

        return parsed


async def fetch_shelly_cloud_rooms(
    server: str,
    auth_key: str,
    *,
    timeout: float = 12.0,
) -> ShellyCloudIndex:
    """Fetch Shelly Cloud devices & rooms via form-urlencoded POST with automatic 401 fallbacks.

    Strategy:
    1. POST <server>/interface/device/list + POST <server>/interface/room/list
       (application/x-www-form-urlencoded with auth_key + User-Agent).
    2. On HTTP 401: fallback to POST <server>/interface/device/get_all_lists
       (form-urlencoded), then with Authorization: Bearer <key>, and finally
       /interface/device/list + /interface/room/list with Authorization: Bearer <key>.
    """
    base_url = normalize_cloud_server(server)
    clean_key = auth_key.strip()
    if not base_url or not clean_key:
        raise ValueError(
            "Bitte zuerst 'shelly_cloud_server' und 'shelly_cloud_key' in den Add-on-Optionen konfigurieren."
        )

    devices_payload: dict[str, Any] | None = None
    rooms_payload: dict[str, Any] | None = None
    last_error: Exception | None = None

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout)
    ) as session:
        # 1) Primary: /interface/device/list + /interface/room/list (form-urlencoded, no Bearer)
        try:
            devices_payload = await _post_form(
                session, base_url, "interface/device/list", clean_key, use_bearer=False
            )
            try:
                rooms_payload = await _post_form(
                    session, base_url, "interface/room/list", clean_key, use_bearer=False
                )
            except _ShellyCloudHTTPError as room_exc:
                if room_exc.status == 401:
                    logger.info(
                        "room/list lieferte HTTP 401 — versuche room/list mit Bearer-Header."
                    )
                    rooms_payload = await _post_form(
                        session, base_url, "interface/room/list", clean_key, use_bearer=True
                    )
                else:
                    raise
        except _ShellyCloudHTTPError as exc:
            last_error = exc
            if exc.status != 401:
                raise
            logger.info(
                "Shelly Cloud device/list lieferte HTTP 401 — starte automatische Fallbacks (get_all_lists / Bearer)."
            )

        # 2) Fallback A: /interface/device/get_all_lists (form-urlencoded)
        if devices_payload is None or rooms_payload is None:
            try:
                all_lists = await _post_form(
                    session,
                    base_url,
                    "interface/device/get_all_lists",
                    clean_key,
                    use_bearer=False,
                )
                devices_payload = all_lists
                rooms_payload = all_lists
            except _ShellyCloudHTTPError as exc:
                last_error = exc
                if exc.status != 401:
                    raise

        # 3) Fallback B: /interface/device/get_all_lists (form-urlencoded + Authorization: Bearer)
        if devices_payload is None or rooms_payload is None:
            try:
                all_lists = await _post_form(
                    session,
                    base_url,
                    "interface/device/get_all_lists",
                    clean_key,
                    use_bearer=True,
                )
                devices_payload = all_lists
                rooms_payload = all_lists
            except _ShellyCloudHTTPError as exc:
                last_error = exc
                if exc.status != 401:
                    raise

        # 4) Fallback C: /interface/device/list + /interface/room/list with Authorization: Bearer
        if devices_payload is None or rooms_payload is None:
            try:
                devices_payload = await _post_form(
                    session, base_url, "interface/device/list", clean_key, use_bearer=True
                )
                rooms_payload = await _post_form(
                    session, base_url, "interface/room/list", clean_key, use_bearer=True
                )
            except _ShellyCloudHTTPError as exc:
                last_error = exc

    if devices_payload is None or rooms_payload is None:
        if last_error is not None:
            raise last_error
        raise RuntimeError("Shelly Cloud lieferte keine gültige Geräte-/Raumliste.")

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
