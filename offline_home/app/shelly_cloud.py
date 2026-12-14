"""Shelly Cloud API client for importing room assignments into local storage."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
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
DEFAULT_REQUEST_DELAY_S = 1.5
DEFAULT_RATE_LIMIT_WAIT_S = 2.0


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
    names_by_mac: dict[str, str] = field(default_factory=dict)
    types_by_mac: dict[str, str] = field(default_factory=dict)
    fw_by_mac: dict[str, str] = field(default_factory=dict)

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
    if "/interface/" in server:
        server = server.split("/interface/", 1)[0].rstrip("/")
    return server


def _short_snippet(text: str, max_len: int = 220) -> str:
    """Compact raw server error response into a single safe log/UI line."""
    compact = " ".join(text.split()).strip()
    if len(compact) > max_len:
        return compact[: max_len - 1] + "…"
    return compact


def _is_rate_limit_response(status: int, text: str) -> bool:
    """Detect Shelly Cloud 1 req/s rate limits (HTTP 429 or HTTP 401 with max_req/Request limit reached)."""
    if status == 429:
        return True
    lower = text.lower()
    return "request limit reached" in lower or '"max_req"' in lower or "'max_req'" in lower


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
    rate_limit_wait: float = DEFAULT_RATE_LIMIT_WAIT_S,
) -> dict[str, Any]:
    """Send a strictly x-www-form-urlencoded POST with User-Agent, retrying once on rate limit."""
    url = f"{base_url}/{endpoint.lstrip('/')}"
    body = urlencode({"auth_key": auth_key})
    headers: dict[str, str] = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "User-Agent": SHELLY_USER_AGENT,
    }
    if use_bearer:
        headers["Authorization"] = f"Bearer {auth_key}"

    for attempt in range(2):
        async with session.post(url, data=body, headers=headers) as resp:
            text = await resp.text()
            snippet = _short_snippet(text)
            status = resp.status

        if attempt == 0 and _is_rate_limit_response(status, text):
            logger.info(
                "Shelly Cloud Request-Limit erreicht (HTTP %d bei %s: %s) — warte %.1fs und wiederhole einmal.",
                status,
                endpoint,
                snippet or "Request limit reached!",
                rate_limit_wait,
            )
            await asyncio.sleep(rate_limit_wait)
            continue

        if status >= 400:
            logger.warning(
                "Shelly Cloud Fehler HTTP %d bei %s (Bearer=%s): %s",
                status,
                endpoint,
                use_bearer,
                snippet or "(leere Antwort)",
            )
            raise _ShellyCloudHTTPError(status, endpoint, snippet)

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
            if attempt == 0 and _is_rate_limit_response(status, err_msg):
                logger.info(
                    "Shelly Cloud Request-Limit (isok=false bei %s: %s) — warte %.1fs und wiederhole einmal.",
                    endpoint,
                    _short_snippet(err_msg),
                    rate_limit_wait,
                )
                await asyncio.sleep(rate_limit_wait)
                continue
            logger.warning(
                "Shelly Cloud meldet isok=false bei %s (Bearer=%s): %s",
                endpoint,
                use_bearer,
                _short_snippet(err_msg),
            )
            raise _ShellyCloudHTTPError(401, endpoint, _short_snippet(err_msg))

        return parsed

    raise RuntimeError(f"Shelly Cloud Anfrage fehlgeschlagen bei {endpoint}.")


async def fetch_shelly_cloud_rooms(
    server: str,
    auth_key: str,
    *,
    timeout: float = 30.0,
    request_delay: float = DEFAULT_REQUEST_DELAY_S,
    rate_limit_wait: float = DEFAULT_RATE_LIMIT_WAIT_S,
) -> ShellyCloudIndex:
    """Fetch Shelly Cloud devices & rooms respecting the 1 req/s rate limit (1.5s pacing + 2s retry)."""
    base_url = normalize_cloud_server(server)
    clean_key = auth_key.strip()
    if not base_url or not clean_key:
        raise ValueError(
            "Bitte zuerst 'shelly_cloud_server' und 'shelly_cloud_key' in den Add-on-Optionen konfigurieren."
        )

    devices_payload: dict[str, Any] | None = None
    rooms_payload: dict[str, Any] | None = None
    last_error: Exception | None = None
    has_sent_request = False

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout, sock_read=10.0)
    ) as session:
        async def _paced_post(endpoint: str, *, use_bearer: bool = False) -> dict[str, Any]:
            nonlocal has_sent_request
            if has_sent_request and request_delay > 0:
                await asyncio.sleep(request_delay)
            has_sent_request = True
            return await _post_form(
                session,
                base_url,
                endpoint,
                clean_key,
                use_bearer=use_bearer,
                rate_limit_wait=rate_limit_wait,
            )

        # 1) Primary: /interface/device/list -> sleep(1.5) -> /interface/room/list
        try:
            devices_payload = await _paced_post("interface/device/list", use_bearer=False)
            try:
                rooms_payload = await _paced_post("interface/room/list", use_bearer=False)
            except _ShellyCloudHTTPError as room_exc:
                if room_exc.status == 401:
                    logger.info(
                        "room/list lieferte HTTP 401 — versuche room/list mit Bearer-Header."
                    )
                    rooms_payload = await _paced_post("interface/room/list", use_bearer=True)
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
                all_lists = await _paced_post("interface/device/get_all_lists", use_bearer=False)
                devices_payload = all_lists
                rooms_payload = all_lists
            except _ShellyCloudHTTPError as exc:
                last_error = exc
                if exc.status != 401:
                    raise

        # 3) Fallback B: /interface/device/get_all_lists (form-urlencoded + Authorization: Bearer)
        if devices_payload is None or rooms_payload is None:
            try:
                all_lists = await _paced_post("interface/device/get_all_lists", use_bearer=True)
                devices_payload = all_lists
                rooms_payload = all_lists
            except _ShellyCloudHTTPError as exc:
                last_error = exc
                if exc.status != 401:
                    raise

        # 4) Fallback C: /interface/device/list + /interface/room/list with Authorization: Bearer
        if devices_payload is None or rooms_payload is None:
            try:
                devices_payload = await _paced_post("interface/device/list", use_bearer=True)
                rooms_payload = await _paced_post("interface/room/list", use_bearer=True)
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
    names_by_mac: dict[str, str] = {}
    types_by_mac: dict[str, str] = {}
    fw_by_mac: dict[str, str] = {}

    for dev_key, dev in devices_list:
        cloud_name = str(dev.get("name") or "").strip() or None
        cloud_type = str(dev.get("type") or dev.get("code") or dev.get("model") or "").strip() or None
        cloud_fw = str(dev.get("fw_ver") or dev.get("ver") or dev.get("version") or "").strip() or None
        for raw_id in (dev_key, dev.get("id"), dev.get("mac")):
            if not raw_id:
                continue
            hex_only = re.sub(r"[^0-9a-fA-F]", "", str(raw_id)).lower()
            if len(hex_only) == 12:
                if cloud_name:
                    names_by_mac[hex_only] = cloud_name
                if cloud_type:
                    types_by_mac[hex_only] = cloud_type
                if cloud_fw:
                    fw_by_mac[hex_only] = cloud_fw
            elif len(hex_only) == 6:
                if cloud_name and hex_only not in names_by_mac:
                    names_by_mac[hex_only] = cloud_name
                if cloud_type and hex_only not in types_by_mac:
                    types_by_mac[hex_only] = cloud_type
                if cloud_fw and hex_only not in fw_by_mac:
                    fw_by_mac[hex_only] = cloud_fw

        room_id_raw = dev.get("room_id")
        room_name = ""
        if room_id_raw is not None:
            room_name = rooms_by_id.get(str(room_id_raw).strip(), "")
        if not room_name and isinstance(dev.get("room"), str):
            room_name = dev["room"].strip()
        if not room_name:
            continue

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
        names_by_mac=names_by_mac,
        types_by_mac=types_by_mac,
        fw_by_mac=fw_by_mac,
    )


def _norm_mac12(*candidates: Any) -> str:
    """Return a lowercase 12-hex compact MAC from the first valid candidate."""
    for raw in candidates:
        if not raw:
            continue
        hex_only = re.sub(r"[^0-9a-fA-F]", "", str(raw)).lower()
        if len(hex_only) == 12:
            return hex_only
    return ""


def _fmt_colon_mac(mac12: str) -> str:
    if len(mac12) != 12:
        return ""
    return ":".join(mac12[i : i + 2] for i in range(0, 12, 2)).upper()


def _cloud_float(val: Any, digits: int = 2) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return round(float(val), digits)
    except (TypeError, ValueError):
        return None


def _cloud_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def parse_shelly_cloud_battery_status(
    payload: dict[str, Any],
    *,
    cloud_index: ShellyCloudIndex | None = None,
) -> dict[str, Any]:
    """Parse /device/all_status payload into smoke_detectors, buttons & all_firmware."""
    data = payload.get("data") if isinstance(payload, dict) else None
    raw_statuses = data.get("devices_status") if isinstance(data, dict) else None
    if raw_statuses is None and isinstance(payload, dict):
        raw_statuses = payload.get("devices_status")

    items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_statuses, dict):
        for dev_key, status in raw_statuses.items():
            if isinstance(status, dict):
                items.append((str(dev_key), status))
    elif isinstance(raw_statuses, list):
        for status in raw_statuses:
            if isinstance(status, dict):
                dev_info = status.get("_dev_info") if isinstance(status.get("_dev_info"), dict) else {}
                items.append((str(dev_info.get("id") or status.get("id") or ""), status))

    smoke_detectors: list[dict[str, Any]] = []
    buttons: list[dict[str, Any]] = []
    all_firmware: dict[str, dict[str, Any]] = {}

    for dev_key, status in items:
        dev_info = status.get("_dev_info") if isinstance(status.get("_dev_info"), dict) else {}
        sys_block = status.get("sys") if isinstance(status.get("sys"), dict) else {}
        getinfo = status.get("getinfo") if isinstance(status.get("getinfo"), dict) else {}
        fw_info = getinfo.get("fw_info") if isinstance(getinfo.get("fw_info"), dict) else {}
        wifi_g2 = status.get("wifi") if isinstance(status.get("wifi"), dict) else {}
        wifi_g1 = status.get("wifi_sta") if isinstance(status.get("wifi_sta"), dict) else {}

        mac12 = _norm_mac12(
            dev_key,
            dev_info.get("id"),
            sys_block.get("mac"),
            status.get("mac"),
            status.get("id"),
        )
        # Fallback for Gen1 6-hex keys when full 12-hex MAC isn't present in status
        short_hex = ""
        if not mac12:
            for cand in (dev_key, dev_info.get("id"), status.get("id")):
                h = re.sub(r"[^0-9a-fA-F]", "", str(cand or "")).lower()
                if len(h) == 6:
                    short_hex = h
                    break
            if short_hex and cloud_index:
                for known_mac in (
                    *cloud_index.by_mac.keys(),
                    *cloud_index.names_by_mac.keys(),
                    *cloud_index.fw_by_mac.keys(),
                ):
                    if len(known_mac) == 12 and known_mac.endswith(short_hex):
                        mac12 = known_mac
                        break
        dev_id = mac12 or short_hex
        if not dev_id:
            continue

        suffix6 = dev_id[-6:]
        code = str(
            dev_info.get("code")
            or status.get("code")
            or status.get("type")
            or status.get("model")
            or fw_info.get("device")
            or (cloud_index.types_by_mac.get(dev_id) if cloud_index else "")
            or (cloud_index.types_by_mac.get(suffix6) if cloud_index else "")
            or ""
        ).strip()
        code_low = code.lower()
        gen_str = str(dev_info.get("gen") or fw_info.get("gen") or "").strip()

        ip = str(wifi_g2.get("sta_ip") or wifi_g1.get("ip") or status.get("ip") or "").strip()
        rssi = _cloud_int(wifi_g2.get("rssi") if wifi_g2.get("rssi") is not None else wifi_g1.get("rssi"))

        cloud_entry = cloud_index.match(mac=mac12 or None, ip=ip) if cloud_index else None
        if cloud_entry is None and cloud_index and suffix6 in cloud_index.by_suffix:
            cloud_entry = cloud_index.by_suffix[suffix6]
        cloud_name = (
            (cloud_entry.name if cloud_entry and cloud_entry.name else None)
            or (cloud_index.names_by_mac.get(dev_id) if cloud_index else None)
            or (cloud_index.names_by_mac.get(suffix6) if cloud_index else None)
            or str(status.get("name") or "").strip()
            or None
        )
        cloud_room = (cloud_entry.room if cloud_entry and cloud_entry.room else "") or ""

        # Battery extraction (Gen2/Plus devicepower:0 vs Gen1 bat)
        dp = status.get("devicepower:0") if isinstance(status.get("devicepower:0"), dict) else {}
        dp_bat = dp.get("battery") if isinstance(dp.get("battery"), dict) else {}
        g1_bat = status.get("bat") if isinstance(status.get("bat"), dict) else {}

        battery_pct = _cloud_int(
            dp_bat.get("percent") if dp_bat.get("percent") is not None else g1_bat.get("value")
        )
        battery_v = _cloud_float(
            dp_bat.get("V") if dp_bat.get("V") is not None else g1_bat.get("voltage"),
            2,
        )

        # Firmware & stable update extraction (Gen2/3 sys/getinfo + Gen1 update + device/list fallback)
        update_g1 = status.get("update") if isinstance(status.get("update"), dict) else {}
        fw = str(
            fw_info.get("ver")
            or getinfo.get("ver")
            or sys_block.get("ver")
            or dev_info.get("ver")
            or update_g1.get("old_version")
            or status.get("fw_ver")
            or status.get("fw")
            or (cloud_index.fw_by_mac.get(dev_id) if cloud_index else "")
            or (cloud_index.fw_by_mac.get(suffix6) if cloud_index else "")
            or ""
        ).strip() or None

        latest_fw: str | None = None
        has_update = False
        avail_upd = sys_block.get("available_updates")
        if isinstance(avail_upd, dict):
            stable = avail_upd.get("stable")
            if isinstance(stable, dict) and stable.get("version"):
                latest_fw = str(stable["version"]).strip() or None
                if latest_fw:
                    has_update = bool(not fw or latest_fw != fw)
        if not latest_fw and update_g1.get("new_version"):
            latest_fw = str(update_g1["new_version"]).strip() or None
            if latest_fw:
                has_update = bool(update_g1.get("has_update") and (not fw or latest_fw != fw))

        online_raw = dev_info.get("online")
        if online_raw is None:
            online_raw = status.get("online")
        online = bool(online_raw) if isinstance(online_raw, bool) else False

        last_seen = str(
            status.get("_updated")
            or dev_info.get("updated")
            or ""
        ).strip() or None

        # Classify device kind
        smoke_block = status.get("smoke:0") if isinstance(status.get("smoke:0"), dict) else None
        is_smoke = (
            smoke_block is not None
            or "smoke" in code_low
            or "snsn-0031z" in code_low
            or "shsm" in code_low
            or (cloud_name is not None and "rauchmelder" in cloud_name.lower())
        )

        inputs_raw = status.get("inputs")
        first_input = (
            inputs_raw[0]
            if isinstance(inputs_raw, list) and inputs_raw and isinstance(inputs_raw[0], dict)
            else {}
        )
        has_g1_bat = bool(g1_bat)
        has_charger = "charger" in status
        has_act_reasons = isinstance(status.get("act_reasons"), list)
        is_button = not is_smoke and (
            "shbtn" in code_low
            or "button" in code_low
            or (cloud_name is not None and "button" in cloud_name.lower() and (has_g1_bat or has_charger))
            or (has_g1_bat and has_charger and (bool(inputs_raw) or has_act_reasons))
        )

        is_blu_trv_code = "trv" in code_low or "sbtr" in code_low
        is_blu_sensor = not is_smoke and not is_button and not is_blu_trv_code and (
            any(k in code_low for k in ("sbbt", "sbht", "sbdw", "sbmo", "sbbu"))
            or ("blu" in code_low and "gw" not in code_low)
            or gen_str.upper() == "GBLE"
        )

        all_firmware[dev_id] = {
            "id": dev_id,
            "mac": _fmt_colon_mac(mac12) if mac12 else "",
            "name": cloud_name or f"Shelly {dev_id[-4:].upper()}",
            "room": cloud_room or "",
            "model": code or "",
            "code": code or "",
            "gen": gen_str,
            "ip": ip,
            "online": online,
            "battery_pct": battery_pct,
            "fw": fw,
            "latest_fw": latest_fw,
            "has_update": has_update,
            "last_seen": last_seen,
            "is_smoke": is_smoke,
            "is_button": is_button,
            "is_blu_sensor": is_blu_sensor,
        }

        if is_smoke:
            alarm = bool(
                (smoke_block.get("alarm") if smoke_block is not None else status.get("smoke"))
            )
            mute = bool(
                (smoke_block.get("mute") if smoke_block is not None else status.get("mute"))
            )
            smoke_detectors.append(
                {
                    "id": dev_id,
                    "mac": _fmt_colon_mac(mac12) if mac12 else "",
                    "name": cloud_name or f"Rauchmelder {dev_id[-4:].upper()}",
                    "room": cloud_room or "",
                    "model": "Shelly Plus Smoke" if ("snsn" in code_low or smoke_block is not None) else (code or "Shelly Smoke"),
                    "ip": ip,
                    "alarm": alarm,
                    "mute": mute,
                    "battery_pct": battery_pct,
                    "battery_v": battery_v,
                    "rssi": rssi,
                    "fw": fw,
                    "latest_fw": latest_fw,
                    "has_update": has_update,
                    "online": online,
                    "last_seen": last_seen,
                    "source": "cloud",
                }
            )
            continue

        if is_button:
            last_event = str(first_input.get("event") or "").strip().upper() or None
            event_cnt = _cloud_int(first_input.get("event_cnt"))
            charger = bool(status.get("charger")) if has_charger else None
            buttons.append(
                {
                    "id": dev_id,
                    "mac": _fmt_colon_mac(mac12) if mac12 else "",
                    "name": cloud_name or f"Shelly Button {dev_id[-4:].upper()}",
                    "room": cloud_room or "",
                    "model": "Shelly Button1" if ("shbtn" in code_low or has_g1_bat) else (code or "Shelly Button"),
                    "ip": ip,
                    "battery_pct": battery_pct,
                    "battery_v": battery_v,
                    "charger": charger,
                    "last_event": last_event,
                    "event_cnt": event_cnt,
                    "rssi": rssi,
                    "fw": fw,
                    "latest_fw": latest_fw,
                    "has_update": has_update,
                    "online": online,
                    "last_seen": last_seen,
                    "source": "cloud",
                }
            )
            continue

    return {
        "smoke_detectors": smoke_detectors,
        "buttons": buttons,
        "all_firmware": all_firmware,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


async def fetch_shelly_cloud_battery_status(
    server: str,
    auth_key: str,
    *,
    cloud_index: ShellyCloudIndex | None = None,
    timeout: float = 25.0,
    rate_limit_wait: float = DEFAULT_RATE_LIMIT_WAIT_S,
) -> dict[str, Any]:
    """Fetch /device/all_status from Shelly Cloud and extract Plus Smoke & Button telemetry."""
    base_url = normalize_cloud_server(server)
    clean_key = auth_key.strip()
    if not base_url or not clean_key:
        raise ValueError("Shelly Cloud Server oder Auth-Key fehlt.")

    payload: dict[str, Any] | None = None
    last_error: Exception | None = None

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout, sock_read=12.0)
    ) as session:
        for use_bearer in (False, True):
            try:
                payload = await _post_form(
                    session,
                    base_url,
                    "device/all_status",
                    clean_key,
                    use_bearer=use_bearer,
                    rate_limit_wait=rate_limit_wait,
                )
                break
            except _ShellyCloudHTTPError as exc:
                last_error = exc
                if exc.status != 401:
                    raise
                await asyncio.sleep(DEFAULT_REQUEST_DELAY_S)

    if payload is None:
        if last_error is not None:
            raise last_error
        raise RuntimeError("Shelly Cloud /device/all_status lieferte keine Antwort.")

    result = parse_shelly_cloud_battery_status(payload, cloud_index=cloud_index)
    logger.info(
        "Shelly Cloud Batteriestatus geladen: %d Rauchmelder, %d Buttons.",
        len(result["smoke_detectors"]),
        len(result["buttons"]),
    )
    return result

