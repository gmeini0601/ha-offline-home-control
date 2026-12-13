"""Local RPC client for Shelly BLU Gateway Gen3 (S3GW) and offline Shelly BLU TRV control.

Enables 100% local LAN polling and target-temperature control of coupled Shelly BLU TRVs
directly through the Shelly BLU Gateway Gen3 RPC interface (even when Home Assistant is
offline), plus structured extraction of Home Assistant BTHome / BLU sensor readings for
the Gateway overview tile.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import aiohttp

from .storage import Device
from .vendors import normalize_mac

logger = logging.getLogger(__name__)

_MAC_12_RE = re.compile(r"([0-9a-fA-F]{12})")


def is_blu_gateway_device(device: Device) -> bool:
    """Return True if the device is a Shelly BLU Gateway (Gen3 S3GW / USB dongle)."""
    model = (device.model or "").upper()
    if "S3GW" in model or "SNNG" in model or "BLU GATEWAY" in model:
        return True
    hay = f"{device.id} {device.name} {device.ha_entity_id or ''}".lower()
    return "blugw" in hay or "blu gateway" in hay


def extract_blutrv_mac(device: Device) -> str | None:
    """Extract compact 12-hex lowercase MAC for a Shelly BLU TRV climate device."""
    for candidate in (device.mac, device.ha_entity_id, device.id):
        if not candidate:
            continue
        norm = normalize_mac(candidate)
        if norm:
            return norm.replace(":", "")
        m = _MAC_12_RE.search(str(candidate))
        if m:
            return m.group(1).lower()
    return None


def is_blu_trv_device(device: Device) -> bool:
    """Return True if the device is a Shelly BLU TRV thermostat."""
    if device.type != "ha_climate":
        return False
    hay = f"{device.id} {device.name} {device.model or ''} {device.ha_entity_id or ''}".lower()
    return "blutrv" in hay or "blu trv" in hay


async def _rpc_call(
    session: aiohttp.ClientSession,
    ip: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: float = 6.0,
) -> dict[str, Any] | None:
    """Execute a Shelly Gen2/Gen3 local HTTP JSON-RPC call."""
    url = f"http://{ip}/rpc/{method}"
    try:
        if params is None:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=timeout)
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
                return data if isinstance(data, dict) else None
        async with session.post(
            url,
            json=params,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            return data if isinstance(data, dict) else {"ok": True}
    except Exception as exc:  # noqa: BLE001
        logger.debug("Shelly BLU Gateway RPC %s auf %s fehlgeschlagen: %s", method, ip, exc)
        return None


def _parse_trv_components(
    components: list[dict[str, Any]],
    gw_ip: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse Shelly.GetComponents output into TRV list and gateway sys metadata."""
    trvs: list[dict[str, Any]] = []
    gw_meta: dict[str, Any] = {}

    for comp in components:
        if not isinstance(comp, dict):
            continue
        key = str(comp.get("key") or "")
        cfg = comp.get("config") if isinstance(comp.get("config"), dict) else {}
        st = comp.get("status") if isinstance(comp.get("status"), dict) else {}

        if key == "sys":
            avail = st.get("available_updates") if isinstance(st.get("available_updates"), dict) else {}
            stable = avail.get("stable") if isinstance(avail.get("stable"), dict) else {}
            gw_meta["uptime_s"] = st.get("uptime")
            if stable.get("version"):
                gw_meta["available_version"] = str(stable["version"])
        elif key == "wifi":
            if isinstance(st.get("rssi"), (int, float)):
                gw_meta["rssi"] = int(st["rssi"])
            if st.get("ssid"):
                gw_meta["ssid"] = str(st["ssid"])
        elif key.startswith("blutrv:"):
            try:
                trv_id = int(key.split(":", 1)[1])
            except ValueError:
                continue
            addr = str(cfg.get("addr") or st.get("addr") or "").strip().lower()
            mac = addr.replace(":", "") if addr else None
            trvs.append(
                {
                    "trv_id": trv_id,
                    "key": key,
                    "addr": addr or None,
                    "mac": mac,
                    "name": str(cfg.get("name") or "").strip() or f"Shelly BLU TRV #{trv_id}",
                    "target_temp": float(st["target_C"]) if isinstance(st.get("target_C"), (int, float)) else None,
                    "current_temp": float(st["current_C"]) if isinstance(st.get("current_C"), (int, float)) else None,
                    "valve_pct": int(round(float(st["pos"]))) if isinstance(st.get("pos"), (int, float)) else None,
                    "battery_pct": int(round(float(st["battery"]))) if isinstance(st.get("battery"), (int, float)) else None,
                    "rssi": int(st["rssi"]) if isinstance(st.get("rssi"), (int, float)) else None,
                    "rpc_ready": bool(st.get("rpc", True)),
                    "errors": list(st.get("errors") or []) if isinstance(st.get("errors"), list) else [],
                    "fw_ver": str(st.get("fw_ver") or "").strip() or None,
                    "gw_ip": gw_ip,
                }
            )

    return trvs, gw_meta


async def fetch_blu_gateway_snapshot(
    session: aiohttp.ClientSession,
    gw_ip: str,
    *,
    timeout: float = 5.0,
) -> dict[str, Any] | None:
    """Poll a Shelly BLU Gateway Gen3 locally for system info and all coupled BLU TRVs."""
    info = await _rpc_call(session, gw_ip, "Shelly.GetDeviceInfo", timeout=timeout)
    comps_resp = await _rpc_call(
        session,
        gw_ip,
        "Shelly.GetComponents",
        {"include": ["config", "status"]},
        timeout=timeout,
    )

    trvs: list[dict[str, Any]] = []
    gw_meta: dict[str, Any] = {}

    if comps_resp and isinstance(comps_resp.get("components"), list):
        trvs, gw_meta = _parse_trv_components(comps_resp["components"], gw_ip)
    else:
        # Fallback for firmware versions where GetComponents is paginated or absent
        cfg_all = await _rpc_call(session, gw_ip, "Shelly.GetConfig", timeout=timeout) or {}
        st_all = await _rpc_call(session, gw_ip, "Shelly.GetStatus", timeout=timeout) or {}
        if not info and not cfg_all and not st_all:
            return None
        synth: list[dict[str, Any]] = []
        for k in set(cfg_all.keys()) | set(st_all.keys()):
            synth.append(
                {
                    "key": k,
                    "config": cfg_all.get(k) if isinstance(cfg_all.get(k), dict) else {},
                    "status": st_all.get(k) if isinstance(st_all.get(k), dict) else {},
                }
            )
        trvs, gw_meta = _parse_trv_components(synth, gw_ip)

    if isinstance(info, dict):
        if info.get("ver"):
            gw_meta["fw_ver"] = str(info["ver"])
        if info.get("model"):
            gw_meta["model"] = str(info["model"])
        if info.get("app"):
            gw_meta["app"] = str(info["app"])

    # Enrich TRVs with remote firmware version, live boost/errors status, and UI/flag config
    for trv in trvs:
        tid = trv["trv_id"]
        if not trv.get("fw_ver"):
            rinfo = await _rpc_call(
                session,
                gw_ip,
                "BluTrv.GetRemoteDeviceInfo",
                {"id": tid},
                timeout=3.5,
            )
            if isinstance(rinfo, dict):
                dev_info = rinfo.get("device_info") if isinstance(rinfo.get("device_info"), dict) else rinfo
                ver = dev_info.get("fw_ver") or dev_info.get("ver")
                if ver:
                    trv["fw_ver"] = str(ver)

        rstatus = await _rpc_call(
            session,
            gw_ip,
            "BluTrv.GetRemoteStatus",
            {"id": tid},
            timeout=3.5,
        )
        if isinstance(rstatus, dict):
            _apply_remote_status(trv, rstatus)

        rconfig = await _rpc_call(
            session,
            gw_ip,
            "BluTrv.GetRemoteConfig",
            {"id": tid},
            timeout=3.5,
        )
        if isinstance(rconfig, dict):
            _apply_remote_config(trv, rconfig)

    return {
        "gw_ip": gw_ip,
        "fw_ver": gw_meta.get("fw_ver"),
        "available_version": gw_meta.get("available_version"),
        "rssi": gw_meta.get("rssi"),
        "ssid": gw_meta.get("ssid"),
        "uptime_s": gw_meta.get("uptime_s"),
        "trvs": trvs,
    }


def _apply_remote_status(trv: dict[str, Any], payload: dict[str, Any]) -> None:
    """Merge BluTrv.GetRemoteStatus (status.trv:0 / trv) fields into a TRV snapshot dict."""
    root = payload.get("status") if isinstance(payload.get("status"), dict) else payload
    trv_st = (
        root.get("trv:0")
        if isinstance(root.get("trv:0"), dict)
        else root.get("trv")
        if isinstance(root.get("trv"), dict)
        else root
    )
    if not isinstance(trv_st, dict):
        return
    if isinstance(trv_st.get("pos"), (int, float)):
        trv["valve_pct"] = int(round(float(trv_st["pos"])))
    if isinstance(trv_st.get("current_C"), (int, float)):
        trv["current_temp"] = round(float(trv_st["current_C"]), 1)
    if isinstance(trv_st.get("target_C"), (int, float)):
        trv["target_temp"] = round(float(trv_st["target_C"]), 1)
    if isinstance(trv_st.get("errors"), list):
        trv["errors"] = [str(e) for e in trv_st["errors"] if e]

    boost = trv_st.get("boost")
    if isinstance(boost, dict) and isinstance(boost.get("started_at"), (int, float)) and isinstance(boost.get("duration"), (int, float)):
        started_at = int(boost["started_at"])
        duration = int(boost["duration"])
        trv["boost_active"] = duration > 0
        trv["boost_started_at"] = started_at
        trv["boost_duration_s"] = duration
        trv["boost_ends_at"] = started_at + duration
    else:
        trv["boost_active"] = False
        trv["boost_started_at"] = None
        trv["boost_duration_s"] = None
        trv["boost_ends_at"] = None

    override = trv_st.get("override")
    if isinstance(override, dict) and isinstance(override.get("duration"), (int, float)) and override["duration"] > 0:
        trv["override_active"] = True
    else:
        trv["override_active"] = False


def _apply_remote_config(trv: dict[str, Any], payload: dict[str, Any]) -> None:
    """Merge BluTrv.GetRemoteConfig (config.sys / config.trv:0) fields into a TRV snapshot dict."""
    root = payload.get("config") if isinstance(payload.get("config"), dict) else payload
    if not isinstance(root, dict):
        return
    sys_cfg = (
        root.get("sys")
        if isinstance(root.get("sys"), dict)
        else root.get("sys:0")
        if isinstance(root.get("sys:0"), dict)
        else {}
    )
    ui_cfg = sys_cfg.get("ui") if isinstance(sys_cfg.get("ui"), dict) else {}
    if "lock" in ui_cfg:
        trv["child_lock"] = bool(ui_cfg["lock"])
    if "flip" in ui_cfg:
        trv["display_flip"] = bool(ui_cfg["flip"])
    if isinstance(ui_cfg.get("brightness"), (int, float)):
        trv["display_brightness"] = int(ui_cfg["brightness"])

    trv_cfg = (
        root.get("trv:0")
        if isinstance(root.get("trv:0"), dict)
        else root.get("trv")
        if isinstance(root.get("trv"), dict)
        else {}
    )
    if isinstance(trv_cfg, dict):
        raw_flags = trv_cfg.get("flags")
        flags_map: dict[str, bool] = {}
        known_flags = ("power_save", "silent_mode", "anticlog", "auto_calibrate", "accel", "floor_heating")
        if isinstance(raw_flags, list):
            active_set = {str(f) for f in raw_flags}
            for fk in known_flags:
                flags_map[fk] = fk in active_set
        elif isinstance(raw_flags, dict):
            for fk in known_flags:
                if fk in raw_flags:
                    flags_map[fk] = bool(raw_flags[fk])
        if flags_map:
            trv["trv_flags"] = flags_map
        if isinstance(trv_cfg.get("default_boost_duration"), (int, float)):
            trv["default_boost_duration_s"] = int(trv_cfg["default_boost_duration"])
        if isinstance(trv_cfg.get("min_target_C"), (int, float)):
            trv["min_temp"] = float(trv_cfg["min_target_C"])
        if isinstance(trv_cfg.get("max_target_C"), (int, float)):
            trv["max_temp"] = float(trv_cfg["max_target_C"])


ALLOWED_TRV_FLAGS = frozenset(
    {"power_save", "silent_mode", "anticlog", "auto_calibrate", "accel", "floor_heating"}
)


async def set_blu_trv_target_local(
    session: aiohttp.ClientSession,
    gw_ip: str,
    trv_id: int,
    target_temp: float,
    *,
    timeout: float = 10.0,
) -> bool:
    """Set target temperature on a Shelly BLU TRV directly via local BLU Gateway RPC (100% offline)."""
    temp_clamped = round(max(4.0, min(30.0, float(target_temp))), 1)
    res = await _rpc_call(
        session,
        gw_ip,
        "BluTrv.Call",
        {
            "id": int(trv_id),
            "method": "TRV.SetTarget",
            "params": {"id": 0, "target_C": temp_clamped},
        },
        timeout=timeout,
    )
    if res is None:
        return False
    if "code" in res and res.get("code") not in (0, None):
        logger.warning("BluTrv.Call TRV.SetTarget Fehler: %s", res)
        return False
    return True


async def set_blu_trv_boost_local(
    session: aiohttp.ClientSession,
    gw_ip: str,
    trv_id: int,
    duration_s: int = 1800,
    *,
    timeout: float = 10.0,
) -> bool:
    """Start Shelly BLU TRV boost mode (100% valve opening for duration_s seconds) via local RPC."""
    dur = max(60, min(86400, int(duration_s)))
    res = await _rpc_call(
        session,
        gw_ip,
        "BluTrv.Call",
        {
            "id": int(trv_id),
            "method": "TRV.SetBoost",
            "params": {"id": 0, "duration": dur},
        },
        timeout=timeout,
    )
    return res is not None and res.get("code") in (0, None)


async def clear_blu_trv_boost_local(
    session: aiohttp.ClientSession,
    gw_ip: str,
    trv_id: int,
    *,
    timeout: float = 10.0,
) -> bool:
    """Stop active Shelly BLU TRV boost mode via local RPC."""
    res = await _rpc_call(
        session,
        gw_ip,
        "BluTrv.Call",
        {
            "id": int(trv_id),
            "method": "TRV.ClearBoost",
            "params": {"id": 0},
        },
        timeout=timeout,
    )
    return res is not None and res.get("code") in (0, None)


async def set_blu_trv_flag_local(
    session: aiohttp.ClientSession,
    gw_ip: str,
    trv_id: int,
    flag: str,
    enabled: bool,
    *,
    timeout: float = 10.0,
) -> bool:
    """Enable or disable a Shelly BLU TRV operating flag (power_save, silent_mode, anticlog, etc.) locally."""
    if flag not in ALLOWED_TRV_FLAGS:
        raise ValueError(f"Unbekanntes TRV-Flag: '{flag}'")
    method = "TRV.SetFlag" if enabled else "TRV.ClearFlag"
    res = await _rpc_call(
        session,
        gw_ip,
        "BluTrv.Call",
        {
            "id": int(trv_id),
            "method": method,
            "params": {"id": 0, "flag": flag},
        },
        timeout=timeout,
    )
    return res is not None and res.get("code") in (0, None)


async def set_blu_trv_ui_local(
    session: aiohttp.ClientSession,
    gw_ip: str,
    trv_id: int,
    *,
    child_lock: bool | None = None,
    display_flip: bool | None = None,
    brightness: int | None = None,
    timeout: float = 10.0,
) -> bool:
    """Update Shelly BLU TRV UI settings (child lock, display flip, brightness 1-7) via Sys.SetConfig."""
    ui_cfg: dict[str, Any] = {}
    if child_lock is not None:
        ui_cfg["lock"] = bool(child_lock)
    if display_flip is not None:
        ui_cfg["flip"] = bool(display_flip)
    if brightness is not None:
        ui_cfg["brightness"] = max(1, min(7, int(brightness)))
    if not ui_cfg:
        return False
    res = await _rpc_call(
        session,
        gw_ip,
        "BluTrv.Call",
        {
            "id": int(trv_id),
            "method": "Sys.SetConfig",
            "params": {"id": 0, "config": {"ui": ui_cfg}},
        },
        timeout=timeout,
    )
    return res is not None and res.get("code") in (0, None)


async def calibrate_blu_trv_local(
    session: aiohttp.ClientSession,
    gw_ip: str,
    trv_id: int,
    *,
    timeout: float = 10.0,
) -> bool:
    """Trigger valve calibration on a Shelly BLU TRV via local BLU Gateway RPC."""
    res = await _rpc_call(
        session,
        gw_ip,
        "BluTrv.Call",
        {
            "id": int(trv_id),
            "method": "TRV.Calibrate",
            "params": {"id": 0},
        },
        timeout=timeout,
    )
    return res is not None and res.get("code") in (0, None)


async def reboot_shelly_gen2_local(
    session: aiohttp.ClientSession,
    ip: str,
    *,
    timeout: float = 5.0,
) -> bool:
    """Reboot a Shelly Gen2/Gen3 device (e.g. BLU Gateway) locally via RPC."""
    res = await _rpc_call(session, ip, "Shelly.Reboot", {}, timeout=timeout)
    return res is not None


def extract_ha_blu_sensors(
    states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Group Home Assistant BTHome / Shelly BLU battery sensors for the BLU Gateway overview tile."""
    if not states:
        return []

    if isinstance(states, list):
        state_items = [
            (str(st.get("entity_id") or ""), st)
            for st in states
            if isinstance(st, dict) and st.get("entity_id")
        ]
    elif isinstance(states, dict):
        state_items = list(states.items())
    else:
        return []

    groups: dict[str, dict[str, Any]] = {}
    _PREFIX_RE = re.compile(
        r"^(?:binary_)?sensor\.((?:bthome_sensor|shelly_blu_[a-z0-9]+)_[0-9a-f]{4})_(.+)$"
    )
    _SUFFIX_LABELS = (
        " temperatur",
        " luftfeuchtigkeit",
        " batterie",
        " fenster",
        " bewegung",
        " beleuchtungsstärke",
        " beleuchtungsstarke",
        " lichtstärke",
        " lichtstarke",
        " helligkeit",
        " illuminance",
        " drehung",
        " signalstärke",
    )

    def _clean_friendly(raw: str) -> str:
        low = raw.strip().lower()
        for suf in _SUFFIX_LABELS:
            if low.endswith(suf):
                return raw.strip()[: len(raw.strip()) - len(suf)].strip()
        return raw.strip()

    for eid, st in state_items:
        if not isinstance(st, dict):
            continue
        m = _PREFIX_RE.match(eid)
        if not m:
            continue
        key, metric = m.group(1), m.group(2)
        val_str = str(st.get("state") or "").strip().lower()
        attrs = st.get("attributes") or {}
        fname = _clean_friendly(str(attrs.get("friendly_name") or key))

        rec = groups.setdefault(
            key,
            {
                "id": key,
                "name": fname,
                "temp_c": None,
                "humidity_pct": None,
                "window_open": None,
                "motion": None,
                "lux": None,
                "battery_pct": None,
                "low_battery": False,
            },
        )
        if len(fname) > len(rec["name"]) and "bthome sensor" not in fname.lower():
            rec["name"] = fname

        if val_str in ("unknown", "unavailable", "none", ""):
            continue

        if "temperatur" in metric or attrs.get("device_class") == "temperature":
            try:
                rec["temp_c"] = round(float(val_str), 1)
            except ValueError:
                pass
        elif "luftfeucht" in metric or "humidity" in metric or attrs.get("device_class") == "humidity":
            try:
                rec["humidity_pct"] = int(round(float(val_str)))
            except ValueError:
                pass
        elif "batterie" in metric or "battery" in metric or attrs.get("device_class") == "battery":
            try:
                batt = int(round(float(val_str)))
                rec["battery_pct"] = batt
                rec["low_battery"] = batt <= 20
            except ValueError:
                pass
        elif "fenster" in metric or "window" in metric or "door" in metric or attrs.get("device_class") in ("window", "door"):
            rec["window_open"] = val_str == "on"
        elif "bewegung" in metric or "motion" in metric or attrs.get("device_class") == "motion":
            rec["motion"] = val_str == "on"
        elif (
            "beleucht" in metric
            or "lichtst" in metric
            or "helligkeit" in metric
            or "illuminance" in metric
            or attrs.get("device_class") == "illuminance"
        ):
            try:
                rec["lux"] = int(round(float(val_str)))
            except ValueError:
                pass

    # Sort low-battery sensors first, then alphabetically
    out = list(groups.values())
    out.sort(key=lambda r: (0 if r["low_battery"] else 1, r["name"].lower()))
    return out
