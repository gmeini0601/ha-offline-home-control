"""Live device controllers (Shelly Gen2/3/4 WS, Shelly Gen1 HTTP, Fronius) and UI WS bridge."""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime
import json
import logging
import socket
import time
from typing import Any, Callable

import aiohttp
import websockets
from fastapi import WebSocket

from .fronius_web import FroniusGen24WebClient, FroniusWebAuthError
from .govee_lan import (
    poll_govee_details,
    send_govee_brightness,
    send_govee_color,
    send_govee_color_temp,
    send_govee_turn,
)
from .ha_client import HomeAssistantClient
from .ha_rich import (
    build_rich_ha_devices_from_states,
    build_smoke_and_button_devices,
    build_web_enrichments_from_states,
)
from .soc_automation import (
    SocAutomationStore,
    active_schedule_slot,
    build_soc_auto_notification,
    build_soc_auto_payload,
    compute_target_min_soc,
    extract_ha_pv_forecast_and_load,
    utc_now_iso_short,
)
from .shelly_blu import (
    calibrate_blu_trv_local,
    clear_blu_trv_boost_local,
    extract_blutrv_mac,
    extract_ha_blu_sensors,
    fetch_blu_gateway_snapshot,
    is_blu_gateway_device,
    is_blu_trv_device,
    reboot_shelly_gen2_local,
    set_blu_trv_boost_local,
    set_blu_trv_flag_local,
    set_blu_trv_target_local,
    set_blu_trv_ui_local,
)
from .shelly_cloud import (
    ShellyCloudIndex,
    fetch_shelly_cloud_battery_status,
    fetch_shelly_cloud_rooms,
)
from .shelly_ota import (
    check_all_shelly_firmware,
    check_shelly_firmware,
    is_updatable_shelly,
    trigger_shelly_update,
)
from .caretaker import (
    CaretakerEngine,
    _local_now,
    compute_door_open,
    is_before_today_sunrise,
    is_timestamp_before_today,
    state_map_from,
)
from .storage import Device, DeviceControlRequest, DeviceStore, utc_now_iso
from .vitocal_history import (
    VitocalHistoryStore,
    build_vitocal_history_payload,
    parse_vicare_diagnostics,
)

logger = logging.getLogger(__name__)


async def _enrich_door_sensor_extra(
    store: DeviceStore,
    device_id: str,
    extra: dict[str, Any],
    door_invert_fn: Callable[[str], bool] | None = None,
) -> None:
    """Compute normalized door_open state and transition timestamp when door_sensor_raw is present."""
    if not extra.get("door_sensor_present") or "door_sensor_raw" not in extra:
        return
    inv = bool(door_invert_fn(device_id)) if door_invert_fn else False
    door_open = compute_door_open(bool(extra["door_sensor_raw"]), invert=inv)
    extra["door_open"] = door_open
    existing = await store.get_device(device_id)
    prev_ex = (existing.extra or {}) if existing else {}
    if prev_ex.get("door_open") != door_open or not prev_ex.get("door_state_changed_at"):
        extra["door_state_changed_at"] = utc_now_iso()



def send_wol_magic_packet(mac: str, broadcast_ip: str = "255.255.255.255", port: int = 9) -> bool:
    """Send a local Wake-on-LAN UDP magic packet directly on the LAN."""
    clean = "".join(ch for ch in (mac or "") if ch in "0123456789abcdefABCDEF")
    if len(clean) != 12:
        return False
    try:
        mac_bytes = bytes.fromhex(clean)
        packet = b"\xff" * 6 + mac_bytes * 16
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.sendto(packet, (broadcast_ip, port))
        return True
    except OSError as exc:
        logger.debug("Lokales WoL-Paket an %s fehlgeschlagen: %s", mac, exc)
        return False


def extract_fronius_energy(
    payload: dict[str, Any], *, source_ip: str = "", source_name: str = ""
) -> dict[str, Any] | None:
    """Extract local Fronius energy telemetry (PV, load, grid, battery, SOC, day/total kWh) from GetPowerFlowRealtimeData."""
    data_block = payload.get("Body", {}).get("Data")
    if not isinstance(data_block, dict):
        return None
    site = data_block.get("Site")
    if not isinstance(site, dict):
        return None

    def _opt_float(val: Any) -> float | None:
        if val is None:
            return None
        try:
            return round(float(val), 1)
        except (TypeError, ValueError):
            return None

    pv_w = _opt_float(site.get("P_PV"))
    raw_load = _opt_float(site.get("P_Load"))
    load_w = round(abs(raw_load), 1) if raw_load is not None else None
    grid_w = _opt_float(site.get("P_Grid"))
    battery_w = _opt_float(site.get("P_Akku"))
    autonomy_pct = _opt_float(site.get("rel_Autonomy"))
    e_day = _opt_float(site.get("E_Day"))
    e_total = _opt_float(site.get("E_Total"))
    backup_mode_raw = site.get("BackupMode")
    backup_mode: bool | None = (
        bool(backup_mode_raw) if isinstance(backup_mode_raw, (bool, int)) else None
    )

    battery_soc: float | None = None
    inverters = data_block.get("Inverters")
    if isinstance(inverters, dict):
        for inv in inverters.values():
            if isinstance(inv, dict) and inv.get("SOC") is not None:
                soc_val = _opt_float(inv.get("SOC"))
                if soc_val is not None:
                    battery_soc = round(soc_val, 0)
                    break

    if pv_w is None and load_w is None and grid_w is None and battery_soc is None:
        return None

    return {
        "pv_w": max(0.0, pv_w) if pv_w is not None else 0.0,
        "load_w": load_w,
        "grid_w": grid_w,  # > 0 Netzbezug (Import), < 0 Einspeisung (Export)
        "battery_w": battery_w,  # < 0 Laden, > 0 Entladen
        "battery_soc": battery_soc,
        "autonomy_pct": round(autonomy_pct, 0) if autonomy_pct is not None else None,
        "day_kwh": round(e_day / 1000.0, 2) if e_day is not None else None,
        "total_kwh": round(e_total / 1000.0, 1) if e_total is not None else None,
        "backup_mode": backup_mode,
        "source_ip": source_ip,
        "source_name": source_name,
        "updated_at": utc_now_iso(),
    }


def sanitize_fronius_day_kwh(
    device_id: str,
    *,
    raw_day_kwh: float | None,
    pv_w: float,
    now_local: datetime,
    tracker: dict[str, dict[str, Any]],
    ha_states: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
) -> float | None:
    """Suppress classic Fronius Symo yesterday E_Day carried over past midnight until sunrise reset."""
    if raw_day_kwh is None:
        return None
    smap = state_map_from(ha_states)
    has_ha_sun = "sun.sun" in smap
    before_sunrise = (
        is_before_today_sunrise(now_local, smap)
        if has_ha_sun
        else now_local.hour < 5
    )
    today = now_local.strftime("%Y-%m-%d")
    entry = tracker.get(device_id)

    # Case A: date rolled over while running
    if entry is not None and entry.get("date") != today:
        if pv_w <= 15.0 and raw_day_kwh > 0.0:
            tracker[device_id] = {
                "date": today,
                "stale_raw": raw_day_kwh,
                "reset_seen": False,
                "reset_observed": False,
                "last_raw": raw_day_kwh,
            }
            return 0.0
        tracker[device_id] = {
            "date": today,
            "stale_raw": None,
            "reset_seen": True,
            "reset_observed": raw_day_kwh <= 0.01,
            "last_raw": raw_day_kwh,
        }
        return raw_day_kwh

    # Case B: fresh startup
    if entry is None:
        if before_sunrise and pv_w <= 15.0 and raw_day_kwh > 0.0:
            tracker[device_id] = {
                "date": today,
                "stale_raw": raw_day_kwh,
                "reset_seen": False,
                "reset_observed": False,
                "last_raw": raw_day_kwh,
            }
            return 0.0
        tracker[device_id] = {
            "date": today,
            "stale_raw": None,
            "reset_seen": True,
            "reset_observed": raw_day_kwh <= 0.01,
            "last_raw": raw_day_kwh,
        }
        return raw_day_kwh

    # Case C: same day
    if (
        entry.get("reset_seen")
        and before_sunrise
        and has_ha_sun
        and pv_w <= 15.0
        and raw_day_kwh > 0.0
        and not entry.get("reset_observed")
    ):
        entry["stale_raw"] = raw_day_kwh
        entry["reset_seen"] = False
        entry["last_raw"] = raw_day_kwh
        return 0.0

    if not entry.get("reset_seen"):
        stale_raw = entry.get("stale_raw")
        if (
            raw_day_kwh <= 0.01
            or (stale_raw is not None and raw_day_kwh < stale_raw - 0.05)
            or (pv_w > 15.0 and stale_raw is not None and abs(raw_day_kwh - stale_raw) >= 0.05)
        ):
            entry["reset_seen"] = True
            entry["reset_observed"] = True
            entry["stale_raw"] = None
            entry["last_raw"] = raw_day_kwh
            return raw_day_kwh
        entry["last_raw"] = raw_day_kwh
        return 0.0

    entry["last_raw"] = raw_day_kwh
    return raw_day_kwh


_FRONIUS_STATUS_LABELS: dict[int, str] = {
    0: "Startet",
    1: "Startet",
    2: "Startet",
    3: "Startet",
    4: "Startet",
    5: "Startet",
    6: "Startet",
    7: "Betrieb",
    8: "Standby",
    9: "Bootvorgang",
    10: "Fehler",
    11: "Nacht / Standby",
    12: "Notstrom",
    13: "Kalibrierung",
}

_FRONIUS_CELL_STATUS_LABELS: dict[int, str] = {
    0: "Offline",
    1: "Bereit",
    2: "Warnung",
    3: "Normal",
    4: "Laden",
    5: "Entladen",
}


def _fronius_num(block: dict[str, Any], key: str, digits: int = 1) -> float | None:
    """Safely extract a numeric value from a Fronius Solar API field (either {'Value': x} or raw number)."""
    raw = block.get(key)
    if isinstance(raw, dict):
        raw = raw.get("Value")
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return round(float(raw), digits)
    except (TypeError, ValueError):
        return None


def _fronius_int(block: dict[str, Any], key: str) -> int | None:
    raw = block.get(key)
    if isinstance(raw, dict):
        raw = raw.get("Value")
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(round(float(raw)))
    except (TypeError, ValueError):
        return None


def extract_fronius_inverter_data(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract MPPT String 1 & 2 (UDC/IDC/W), AC frequency, status & error code from CommonInverterData."""
    data_block = payload.get("Body", {}).get("Data")
    if not isinstance(data_block, dict):
        return {}

    result: dict[str, Any] = {}

    s1_v = _fronius_num(data_block, "UDC", 1)
    s1_a = _fronius_num(data_block, "IDC", 2)
    s2_v = _fronius_num(data_block, "UDC_2", 1)
    s2_a = _fronius_num(data_block, "IDC_2", 2)

    mppt: dict[str, Any] = {}
    if s1_v is not None:
        mppt["s1_v"] = s1_v
    if s1_a is not None:
        mppt["s1_a"] = s1_a
    if s1_v is not None and s1_a is not None:
        mppt["s1_w"] = round(max(0.0, s1_v * s1_a), 1)
    if s2_v is not None:
        mppt["s2_v"] = s2_v
    if s2_a is not None:
        mppt["s2_a"] = s2_a
    if s2_v is not None and s2_a is not None:
        mppt["s2_w"] = round(max(0.0, s2_v * s2_a), 1)
    if mppt:
        result["mppt"] = mppt

    ac_freq = _fronius_num(data_block, "FAC", 2)
    if ac_freq is not None:
        result["ac_freq_hz"] = ac_freq

    dev_status = data_block.get("DeviceStatus")
    if isinstance(dev_status, dict):
        status_code = _fronius_int(dev_status, "StatusCode")
        error_code = _fronius_int(dev_status, "ErrorCode")
        if status_code is not None:
            result["inverter_status_code"] = status_code
            result["inverter_status_label"] = _FRONIUS_STATUS_LABELS.get(
                status_code, f"Status {status_code}"
            )
        if error_code is not None:
            result["inverter_error_code"] = error_code

    return result


def extract_fronius_storage_data(
    payload: dict[str, Any], *, battery_w: float | None = None
) -> dict[str, Any]:
    """Extract battery DC voltage, temperature, cell state, enable flag & charge state from GetStorageRealtimeData."""
    data_block = payload.get("Body", {}).get("Data")
    if not isinstance(data_block, dict):
        return {}

    controller: dict[str, Any] | None = None
    if isinstance(data_block.get("Controller"), dict):
        controller = data_block["Controller"]
    else:
        for entry in data_block.values():
            if isinstance(entry, dict) and isinstance(entry.get("Controller"), dict):
                controller = entry["Controller"]
                break

    if not controller:
        return {}

    result: dict[str, Any] = {}
    dc_v = _fronius_num(controller, "Voltage_DC", 1)
    dc_a = _fronius_num(controller, "Current_DC", 2)
    temp_c = _fronius_num(controller, "Temperature_Cell", 1)
    cell_status = _fronius_int(controller, "Status_BatteryCell")

    if dc_v is not None:
        result["storage_dc_v"] = dc_v
    if dc_a is not None:
        result["storage_dc_a"] = dc_a
    if temp_c is not None:
        result["storage_temp_c"] = temp_c
    if cell_status is not None:
        result["storage_cell_status"] = cell_status
        result["storage_cell_status_label"] = _FRONIUS_CELL_STATUS_LABELS.get(
            cell_status, f"Status {cell_status}"
        )

    raw_enable = controller.get("Enable")
    if raw_enable is not None:
        if isinstance(raw_enable, bool):
            result["storage_enabled"] = raw_enable
        else:
            try:
                result["storage_enabled"] = int(round(float(raw_enable))) != 0
            except (TypeError, ValueError):
                pass

    details = controller.get("Details")
    if isinstance(details, dict):
        model_parts = [
            str(details.get(k) or "").strip()
            for k in ("Manufacturer", "Model")
            if str(details.get(k) or "").strip()
        ]
        if model_parts:
            result["storage_model"] = " ".join(model_parts)

    # Derive charge/discharge state cleanly (prefer PowerFlow battery_w sign if provided)
    if battery_w is not None:
        if battery_w < -15.0:
            result["storage_charge_state"] = "Lädt"
        elif battery_w > 15.0:
            result["storage_charge_state"] = "Entlädt"
        else:
            result["storage_charge_state"] = "Standby"
    elif dc_a is not None:
        if dc_a > 0.1:
            result["storage_charge_state"] = "Lädt"
        elif dc_a < -0.1:
            result["storage_charge_state"] = "Entlädt"
        else:
            result["storage_charge_state"] = "Standby"
    elif cell_status in (4, 5):
        result["storage_charge_state"] = _FRONIUS_CELL_STATUS_LABELS[cell_status]

    return result


GEN2_COMPONENT_PREFIXES: tuple[tuple[str, str], ...] = (
    ("switch", "Switch"),
    ("light", "Light"),
    ("rgbw", "RGBW"),
    ("rgb", "RGB"),
    ("cct", "CCT"),
)


def detect_shelly_gen2_component(
    payload: dict[str, Any], switch_id: int = 0
) -> str | None:
    """Detect the controllable RPC component prefix (Switch/Light/RGBW/RGB/CCT) from Gen2 status."""
    for key_prefix, rpc_name in GEN2_COMPONENT_PREFIXES:
        if isinstance(payload.get(f"{key_prefix}:{switch_id}"), dict):
            return rpc_name
    return None


def detect_shelly_gen1_endpoints(
    *,
    status_payload: dict[str, Any] | None = None,
    model: str | None = None,
    cached: str | None = None,
) -> list[str]:
    """Build ordered Shelly Gen1 HTTP control endpoints (relay, light, color, white)."""
    ordered: list[str] = []

    def _add(ep: str) -> None:
        if ep not in ordered:
            ordered.append(ep)

    if cached:
        _add(cached)

    model_l = (model or "").lower()
    if isinstance(status_payload, dict):
        relays = status_payload.get("relays")
        lights = status_payload.get("lights")
        mode = str(status_payload.get("mode") or "").lower()

        if isinstance(relays, list) and relays:
            _add("relay")
        elif isinstance(lights, list) and lights:
            if mode == "white":
                _add("white")
                _add("light")
                _add("color")
            elif mode == "color" and ("rgbw2" in model_l or "shrgbw2" in model_l):
                _add("color")
                _add("light")
                _add("white")
            else:
                # Shelly Color Bulb (SHCB-1), Dimmer, Duo, Vintage use /light/0;
                # RGBW2 in color mode without model string falls back cleanly to /color/0.
                _add("light")
                _add("color")
                _add("white")

    if "rgbw2" in model_l or "shrgbw2" in model_l:
        _add("color")
        _add("white")
        _add("light")
    elif any(k in model_l for k in ("bulb", "shcb", "shblb", "dimmer", "shdm", "duo", "vintage")):
        _add("light")
        _add("color")
        _add("white")

    for fallback in ("relay", "light", "color", "white"):
        _add(fallback)
    return ordered


def extract_shelly_gen2_telemetry(
    payload: dict[str, Any], switch_id: int = 0
) -> tuple[bool | None, float | None]:
    """Extract (is_on, power_w) from a Shelly Gen2/3/4 status or NotifyStatus dict."""
    is_on: bool | None = None
    power_w: float | None = None

    for key_prefix, _ in GEN2_COMPONENT_PREFIXES:
        block = payload.get(f"{key_prefix}:{switch_id}")
        if isinstance(block, dict):
            if "output" in block and isinstance(block["output"], bool):
                is_on = block["output"]
            if "apower" in block and block["apower"] is not None:
                try:
                    power_w = round(float(block["apower"]), 1)
                except (TypeError, ValueError):
                    pass
            if is_on is not None or power_w is not None:
                break

    # Energy meter devices (Shelly Plus PM Mini, Pro EM, Pro 3EM)
    if power_w is None:
        for meter_key, field_name in (
            (f"pm1:{switch_id}", "apower"),
            ("pm1:0", "apower"),
            (f"em1:{switch_id}", "act_power"),
            ("em1:0", "act_power"),
            ("em:0", "total_act_power"),
        ):
            block = payload.get(meter_key)
            if isinstance(block, dict) and block.get(field_name) is not None:
                try:
                    power_w = round(float(block[field_name]), 1)
                    break
                except (TypeError, ValueError):
                    pass

    return is_on, power_w


def extract_shelly_gen1_telemetry(
    payload: dict[str, Any], switch_id: int = 0
) -> tuple[bool | None, float | None]:
    """Extract (is_on, power_w) from a Shelly Gen1 /status response."""
    is_on: bool | None = None
    power_w: float | None = None

    relays = payload.get("relays")
    if isinstance(relays, list) and len(relays) > switch_id:
        relay = relays[switch_id]
        if isinstance(relay, dict) and isinstance(relay.get("ison"), bool):
            is_on = relay["ison"]

    lights = payload.get("lights")
    if is_on is None and isinstance(lights, list) and len(lights) > switch_id:
        light = lights[switch_id]
        if isinstance(light, dict) and isinstance(light.get("ison"), bool):
            is_on = light["ison"]

    for key in ("meters", "emeters"):
        meters = payload.get(key)
        if isinstance(meters, list) and len(meters) > switch_id:
            meter = meters[switch_id]
            if isinstance(meter, dict) and meter.get("power") is not None:
                try:
                    power_w = round(float(meter["power"]), 1)
                    break
                except (TypeError, ValueError):
                    pass

    if power_w is None and isinstance(lights, list) and len(lights) > switch_id:
        light = lights[switch_id]
        if isinstance(light, dict) and light.get("power") is not None:
            try:
                power_w = round(float(light["power"]), 1)
            except (TypeError, ValueError):
                pass

    return is_on, power_w


def extract_shelly_gen1_rich(
    payload: dict[str, Any],
    *,
    model: str | None = None,
    switch_id: int = 0,
) -> tuple[list[str], dict[str, Any]]:
    """Extract capabilities and rich live state from a Shelly Gen1 /status payload."""
    caps: set[str] = {"timer"}
    extra: dict[str, Any] = {}
    model_l = (model or "").lower()

    lights = payload.get("lights")
    relays = payload.get("relays")
    mode = str(payload.get("mode") or "").lower()

    if isinstance(lights, list) and len(lights) > switch_id and isinstance(lights[switch_id], dict):
        light = lights[switch_id]
        caps.add("brightness")
        if mode:
            extra["mode"] = mode
        elif light.get("mode"):
            extra["mode"] = str(light["mode"]).lower()

        # RGBW2 uses 'gain' in color mode and 'brightness' in white mode; Bulb uses both
        if light.get("gain") is not None:
            try:
                extra["gain"] = max(0, min(100, int(light["gain"])))
            except (TypeError, ValueError):
                pass
        if light.get("brightness") is not None:
            try:
                extra["white_brightness"] = max(0, min(100, int(light["brightness"])))
            except (TypeError, ValueError):
                pass

        if extra.get("mode") == "color" and "gain" in extra:
            extra["brightness"] = extra["gain"]
        elif "white_brightness" in extra:
            extra["brightness"] = extra["white_brightness"]
        elif "gain" in extra:
            extra["brightness"] = extra["gain"]

        if all(k in light for k in ("red", "green", "blue")):
            caps.add("rgb")
            try:
                extra["rgb"] = [
                    max(0, min(255, int(light["red"]))),
                    max(0, min(255, int(light["green"]))),
                    max(0, min(255, int(light["blue"]))),
                ]
            except (TypeError, ValueError):
                pass

        if "white" in light:
            caps.add("white_channel")
            try:
                extra["white"] = max(0, min(255, int(light["white"])))
            except (TypeError, ValueError):
                pass

        if "temp" in light or any(k in model_l for k in ("shcb", "bulb", "duo")):
            caps.add("color_temp")
            if light.get("temp") is not None:
                try:
                    extra["color_temp"] = int(light["temp"])
                except (TypeError, ValueError):
                    pass

        if "effect" in light or any(k in model_l for k in ("rgbw2", "shcb", "bulb")):
            caps.add("effects")
            if light.get("effect") is not None:
                try:
                    extra["effect"] = int(light["effect"])
                except (TypeError, ValueError):
                    pass

        if light.get("timer_remaining") is not None:
            try:
                extra["timer_remaining"] = max(0, int(light["timer_remaining"]))
            except (TypeError, ValueError):
                pass

    if isinstance(relays, list) and len(relays) > switch_id and isinstance(relays[switch_id], dict):
        relay = relays[switch_id]
        if relay.get("timer_remaining") is not None:
            try:
                extra["timer_remaining"] = max(0, int(relay["timer_remaining"]))
            except (TypeError, ValueError):
                pass

    meters = payload.get("meters")
    if isinstance(meters, list) and len(meters) > switch_id and isinstance(meters[switch_id], dict):
        total_wmin = meters[switch_id].get("total")
        if total_wmin is not None:
            try:
                # Shelly Gen1 meters[0].total is in Watt-minutes -> convert to kWh
                extra["energy_kwh"] = round(float(total_wmin) / 60000.0, 2)
                caps.add("energy")
            except (TypeError, ValueError):
                pass

    tmp = payload.get("tmp")
    if isinstance(tmp, dict) and tmp.get("tC") is not None:
        try:
            extra["temperature_c"] = round(float(tmp["tC"]), 1)
            caps.add("temperature")
        except (TypeError, ValueError):
            pass
    elif payload.get("temperature") is not None:
        try:
            extra["temperature_c"] = round(float(payload["temperature"]), 1)
            caps.add("temperature")
        except (TypeError, ValueError):
            pass

    # Shelly Gen1 Temperature/Humidity Add-On (ext_temperature / ext_humidity)
    ext_temps = payload.get("ext_temperature")
    if isinstance(ext_temps, dict):
        parsed_ext_temps: list[dict[str, Any]] = []
        for key in sorted(ext_temps.keys(), key=lambda x: (len(str(x)), str(x))):
            entry = ext_temps.get(key)
            if isinstance(entry, dict) and entry.get("tC") is not None:
                try:
                    val = round(float(entry["tC"]), 1)
                    if -60.0 <= val <= 150.0:
                        parsed_ext_temps.append({"id": str(key), "tC": val})
                except (TypeError, ValueError):
                    pass
        if parsed_ext_temps:
            extra["sensor_temp_c"] = parsed_ext_temps[0]["tC"]
            if len(parsed_ext_temps) > 1:
                extra["ext_temperatures"] = parsed_ext_temps
            caps.add("ext_temperature")
            caps.add("temperature")

    ext_hums = payload.get("ext_humidity")
    if isinstance(ext_hums, dict):
        for key in sorted(ext_hums.keys(), key=lambda x: (len(str(x)), str(x))):
            entry = ext_hums.get(key)
            if isinstance(entry, dict) and entry.get("hum") is not None:
                try:
                    val = round(float(entry["hum"]), 1)
                    if 0.0 <= val <= 100.0:
                        extra["sensor_humidity_pct"] = val
                        caps.add("humidity")
                        break
                except (TypeError, ValueError):
                    pass

    wifi = payload.get("wifi_sta")
    if isinstance(wifi, dict) and wifi.get("rssi") is not None:
        try:
            extra["rssi"] = int(wifi["rssi"])
        except (TypeError, ValueError):
            pass

    # Shelly Gen1 Add-On external switch / reed contact (ext_switch: {"0": {"input": 0|1}})
    ext_switches = payload.get("ext_switch")
    if isinstance(ext_switches, dict):
        for key in sorted(ext_switches.keys(), key=lambda x: (len(str(x)), str(x))):
            entry = ext_switches.get(key)
            if not isinstance(entry, dict):
                continue
            val = entry.get("input") if entry.get("input") is not None else entry.get("state")
            if val is not None:
                try:
                    raw_val = val if isinstance(val, bool) else bool(int(val))
                    extra["door_sensor_raw"] = raw_val
                    extra["door_sensor_present"] = True
                    caps.add("door_sensor")
                    break
                except (TypeError, ValueError):
                    pass

    return sorted(caps), extra


def extract_shelly_gen2_rich(
    payload: dict[str, Any], switch_id: int = 0
) -> tuple[list[str], dict[str, Any]]:
    """Extract capabilities and rich telemetry from a Shelly Gen2/3/4 status or NotifyStatus dict."""
    caps: set[str] = {"timer"}
    extra: dict[str, Any] = {}

    for key_prefix, _ in GEN2_COMPONENT_PREFIXES:
        block = payload.get(f"{key_prefix}:{switch_id}")
        if not isinstance(block, dict):
            continue
        if key_prefix in ("light", "rgbw", "rgb", "cct"):
            caps.add("brightness")
            if block.get("brightness") is not None:
                try:
                    extra["brightness"] = max(0, min(100, int(block["brightness"])))
                except (TypeError, ValueError):
                    pass
        if key_prefix in ("rgbw", "rgb"):
            caps.add("rgb")
            rgb = block.get("rgb")
            if isinstance(rgb, list) and len(rgb) == 3:
                try:
                    extra["rgb"] = [int(rgb[0]), int(rgb[1]), int(rgb[2])]
                except (TypeError, ValueError):
                    pass
        if key_prefix == "rgbw":
            caps.add("white_channel")
            if block.get("white") is not None:
                try:
                    extra["white"] = max(0, min(255, int(block["white"])))
                except (TypeError, ValueError):
                    pass
        if key_prefix == "cct":
            caps.add("color_temp")
            if block.get("ct") is not None:
                try:
                    extra["color_temp"] = int(block["ct"])
                except (TypeError, ValueError):
                    pass

        aenergy = block.get("aenergy")
        if isinstance(aenergy, dict) and aenergy.get("total") is not None:
            try:
                extra["energy_kwh"] = round(float(aenergy["total"]) / 1000.0, 2)
                caps.add("energy")
            except (TypeError, ValueError):
                pass

        temp = block.get("temperature")
        if isinstance(temp, dict) and temp.get("tC") is not None:
            try:
                extra["temperature_c"] = round(float(temp["tC"]), 1)
                caps.add("temperature")
            except (TypeError, ValueError):
                pass

        if block.get("timer_started_at") and block.get("timer_duration"):
            try:
                rem = int(
                    (float(block["timer_started_at"]) + float(block["timer_duration"]))
                    - time.time()
                )
                extra["timer_remaining"] = max(0, rem)
            except (TypeError, ValueError):
                pass
        elif "timer_duration" in block and not block.get("timer_duration"):
            extra["timer_remaining"] = 0
        break

    # Shelly Gen2/3/4 Plus Add-On external temperature sensors (temperature:100, temperature:101, ...)
    temp_keys = sorted(
        (k for k in payload.keys() if isinstance(k, str) and k.startswith("temperature:")),
        key=lambda k: int(k.split(":", 1)[1]) if k.split(":", 1)[1].isdigit() else 9999,
    )
    parsed_addon_temps: list[dict[str, Any]] = []
    for tkey in temp_keys:
        tblock = payload.get(tkey)
        if not isinstance(tblock, dict):
            continue
        if tblock.get("errors"):
            continue
        if tblock.get("tC") is not None:
            try:
                val = round(float(tblock["tC"]), 1)
                if -60.0 <= val <= 150.0:
                    parsed_addon_temps.append({"id": tkey.split(":", 1)[1], "tC": val})
            except (TypeError, ValueError):
                pass
    if parsed_addon_temps:
        extra["sensor_temp_c"] = parsed_addon_temps[0]["tC"]
        if len(parsed_addon_temps) > 1:
            extra["ext_temperatures"] = parsed_addon_temps
        caps.add("ext_temperature")
        caps.add("temperature")

    # Shelly Gen2/3/4 Plus Add-On external humidity sensors (humidity:100, ...)
    hum_keys = sorted(
        (k for k in payload.keys() if isinstance(k, str) and k.startswith("humidity:")),
        key=lambda k: int(k.split(":", 1)[1]) if k.split(":", 1)[1].isdigit() else 9999,
    )
    for hkey in hum_keys:
        hblock = payload.get(hkey)
        if not isinstance(hblock, dict) or hblock.get("errors"):
            continue
        if hblock.get("rh") is not None:
            try:
                val = round(float(hblock["rh"]), 1)
                if 0.0 <= val <= 100.0:
                    extra["sensor_humidity_pct"] = val
                    caps.add("humidity")
                    break
            except (TypeError, ValueError):
                pass

    # Shelly Gen2/3/4 Plus Add-On digital inputs (input:100, input:101, ... -> magnetic reed contact)
    addon_input_keys = sorted(
        (
            k
            for k in payload.keys()
            if isinstance(k, str)
            and k.startswith("input:")
            and k.split(":", 1)[1].isdigit()
            and int(k.split(":", 1)[1]) >= 100
        ),
        key=lambda k: int(k.split(":", 1)[1]),
    )
    for ikey in addon_input_keys:
        iblock = payload.get(ikey)
        if not isinstance(iblock, dict) or iblock.get("errors"):
            continue
        if isinstance(iblock.get("state"), bool):
            extra["door_sensor_raw"] = bool(iblock["state"])
            extra["door_sensor_present"] = True
            caps.add("door_sensor")
            break

    wifi = payload.get("wifi")
    if isinstance(wifi, dict) and wifi.get("rssi") is not None:
        try:
            extra["rssi"] = int(wifi["rssi"])
        except (TypeError, ValueError):
            pass

    return sorted(caps), extra


class ClientWSManager:
    """Broadcast manager for frontend WebSocket connections at /ws."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._connections)
        if not targets:
            return

        payload = json.dumps(message, ensure_ascii=False)
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:  # noqa: BLE001
                dead.append(ws)

        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)


class _ShellyGen2Connection:
    """Persistent ws://<IP>/rpc client for a single Shelly Gen2/3/4 device."""

    def __init__(
        self,
        device_id: str,
        ip: str,
        switch_id: int,
        store: DeviceStore,
        ws_bridge: ClientWSManager,
        *,
        door_invert_fn: Callable[[str], bool] | None = None,
        on_switch_change_fn: Callable[[Device, bool], Any] | None = None,
    ) -> None:
        self.device_id = device_id
        self.ip = ip
        self.switch_id = switch_id
        self.store = store
        self.ws_bridge = ws_bridge
        self.door_invert_fn = door_invert_fn
        self.on_switch_change_fn = on_switch_change_fn
        self.component = "Switch"
        self._ws: Any = None
        self._req_id = 1
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(
                self._run_loop(), name=f"shelly-ws-{self.device_id}"
            )

    async def stop(self) -> None:
        self._stop_event.set()
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._fail_pending()

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("Shelly WebSocket getrennt"))
        self._pending.clear()

    async def _send_rpc(
        self, method: str, params: dict[str, Any] | None = None, timeout: float = 3.0
    ) -> dict[str, Any]:
        ws = self._ws
        if ws is None:
            raise ConnectionError("Shelly WebSocket nicht verbunden")

        req_id = self._req_id
        self._req_id += 1
        frame: dict[str, Any] = {
            "id": req_id,
            "src": "offline_home",
            "method": method,
        }
        if params is not None:
            frame["params"] = params

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await ws.send(json.dumps(frame))
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(req_id, None)

    async def toggle_or_set(self, on: bool | None = None) -> dict[str, Any]:
        candidates = [self.component]
        for _, rpc_name in GEN2_COMPONENT_PREFIXES:
            if rpc_name not in candidates:
                candidates.append(rpc_name)

        last_resp: dict[str, Any] = {}
        for comp in candidates:
            method = f"{comp}.Toggle" if on is None else f"{comp}.Set"
            params: dict[str, Any] = {"id": self.switch_id}
            if on is not None:
                params["on"] = on
            resp = await self._send_rpc(method, params)
            last_resp = resp
            err = resp.get("error")
            if not isinstance(err, dict):
                self.component = comp
                return resp
            if err.get("code") not in (404, -114):
                return resp
        return last_resp

    async def _run_loop(self) -> None:
        backoff = 1.5
        url = f"ws://{self.ip}/rpc"

        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    url,
                    open_timeout=4.0,
                    ping_interval=20.0,
                    ping_timeout=15.0,
                    close_timeout=2.0,
                ) as ws:
                    self._ws = ws
                    backoff = 1.5
                    logger.debug("Shelly Gen2 WS verbunden: %s (%s)", self.device_id, url)

                    # Mark online & request initial full status
                    dev, changed = await self.store.update_runtime_state(
                        self.device_id, online=True, persist=False
                    )
                    if dev and changed:
                        await self.ws_bridge.broadcast(
                            {"type": "device_update", "device": dev.model_dump(mode="json")}
                        )

                    init_id = self._req_id
                    self._req_id += 1
                    await ws.send(
                        json.dumps(
                            {
                                "id": init_id,
                                "src": "offline_home",
                                "method": "Shelly.GetStatus",
                            }
                        )
                    )

                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        await self._handle_message(raw)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Shelly Gen2 WS getrennt (%s / %s): %s", self.device_id, url, exc
                )
            finally:
                self._ws = None
                self._fail_pending()

            if self._stop_event.is_set():
                break

            dev, changed = await self.store.update_runtime_state(
                self.device_id, online=False, persist=False
            )
            if dev and changed:
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": dev.model_dump(mode="json")}
                )

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 1.6, 30.0)

    async def _handle_message(self, raw: str | bytes) -> None:
        try:
            msg = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return
        if not isinstance(msg, dict):
            return

        # Resolve awaiting RPC caller if present
        msg_id = msg.get("id")
        if isinstance(msg_id, int) and msg_id in self._pending:
            fut = self._pending.pop(msg_id)
            if not fut.done():
                fut.set_result(msg)

        # Parse telemetry from either Shelly.GetStatus result or NotifyStatus/NotifyFullStatus
        telemetry_block: dict[str, Any] | None = None
        if isinstance(msg.get("result"), dict):
            telemetry_block = msg["result"]
        elif msg.get("method") in ("NotifyStatus", "NotifyFullStatus") and isinstance(
            msg.get("params"), dict
        ):
            telemetry_block = msg["params"]

        if telemetry_block:
            detected_comp = detect_shelly_gen2_component(telemetry_block, self.switch_id)
            if detected_comp:
                self.component = detected_comp
            is_on, power_w = extract_shelly_gen2_telemetry(
                telemetry_block, self.switch_id
            )
            caps, extra = extract_shelly_gen2_rich(telemetry_block, self.switch_id)
            await _enrich_door_sensor_extra(
                self.store,
                self.device_id,
                extra,
                self.door_invert_fn,
            )
            if is_on is not None or power_w is not None or extra:
                prev_dev = await self.store.get_device(self.device_id)
                prev_online = prev_dev.online if prev_dev else None
                prev_on = prev_dev.is_on if prev_dev else None
                dev, changed = await self.store.update_runtime_state(
                    self.device_id,
                    is_on=is_on,
                    power_w=power_w,
                    online=True,
                    capabilities=caps,
                    extra=extra or None,
                    persist=True,
                )
                if dev and changed:
                    if (
                        self.on_switch_change_fn is not None
                        and prev_online is True
                        and prev_on is not None
                        and is_on is not None
                        and prev_on != is_on
                    ):
                        try:
                            self.on_switch_change_fn(dev, is_on)
                        except Exception:  # noqa: BLE001
                            pass
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": dev.model_dump(mode="json")}
                    )


class DeviceControllerManager:
    """Coordinates Shelly Gen2 WS connections, Shelly Gen1/Fronius/Govee/HA polling, and rich controls."""

    def __init__(
        self,
        store: DeviceStore,
        ws_bridge: ClientWSManager,
        ha_client: HomeAssistantClient,
        *,
        gen1_poll_interval: int = 3,
        fronius_poll_interval: int = 5,
        ha_rich_poll_interval: int = 15,
        fronius_web_user: str = "technician",
        fronius_web_password: str = "",
        shelly_cloud_server: str = "",
        shelly_cloud_key: str = "",
        gemini_api_key: str = "",
        gemini_model: str = "gemini-3.5-flash-lite",
    ) -> None:
        self.store = store
        self.ws_bridge = ws_bridge
        self.ha_client = ha_client
        self.gen1_poll_interval = gen1_poll_interval
        self.fronius_poll_interval = fronius_poll_interval
        self.ha_rich_poll_interval = ha_rich_poll_interval
        self.fronius_web_user = (fronius_web_user or "technician").strip().lower()
        self.fronius_web_password = (fronius_web_password or "").strip()
        self.shelly_cloud_server = (shelly_cloud_server or "").strip()
        self.shelly_cloud_key = (shelly_cloud_key or "").strip()

        self._cloud_room_index: ShellyCloudIndex | None = None
        self._cloud_room_index_ts: float = 0.0
        self._cloud_battery_cache: dict[str, Any] | None = None
        self._cloud_battery_ts: float = 0.0
        self._cloud_battery_lock = asyncio.Lock()

        self._fronius_web = FroniusGen24WebClient()
        self._fronius_soc_cache: dict[str, dict[str, Any]] = {}
        self._fronius_soc_last_poll: dict[str, float] = {}
        self._fronius_day_tracker: dict[str, dict[str, Any]] = {}
        self.soc_auto = SocAutomationStore(self.store.path.parent / "soc_automation.json")
        self._last_ha_pv_data: dict[str, Any] | None = None
        self.vitocal_history = VitocalHistoryStore(
            self.store.path.parent / "vitocal_history.json"
        )
        self._vitocal_history_last_sync: float = 0.0
        self._vitocal_ha_published: bool = False
        self._fronius_ha_last_sig: str = ""
        self._fronius_ha_feedback: dict[str, Any] = {}
        self._last_ha_states: dict[str, dict[str, Any]] = {}
        self._last_ha_blu_sensors: list[dict[str, Any]] = []
        self._shelly_fw_last_check: float = 0.0
        self.latest_shelly_firmware: dict[str, Any] = {
            "checked_at": None,
            "items": [],
            "updates_available": 0,
        }
        self._gen2_conns: dict[str, _ShellyGen2Connection] = {}
        self._gen1_endpoints: dict[str, str] = {}
        self._gen1_last_status: dict[str, dict[str, Any]] = {}
        self._gen2_components: dict[str, str] = {}
        self._http_session: aiohttp.ClientSession | None = None
        self._pending_ha_tasks: dict[str, asyncio.Task[Any]] = {}
        self._gen1_task: asyncio.Task[None] | None = None
        self._fronius_task: asyncio.Task[None] | None = None
        self._govee_task: asyncio.Task[None] | None = None
        self._blu_task: asyncio.Task[None] | None = None
        self._ha_rich_task: asyncio.Task[None] | None = None
        self._caretaker_task: asyncio.Task[None] | None = None
        self._running = False
        self.latest_energy: dict[str, Any] | None = None
        self._fronius_hybrid_energy: dict[str, Any] | None = None
        self._fronius_symo_pv_by_id: dict[str, float] = {}
        self.caretaker = CaretakerEngine(
            store_path=self.store.path.parent / "caretaker.json",
            device_store=self.store,
            ha_client=self.ha_client,
            control_device_fn=self.control_device,
            control_blu_trv_fn=self._control_blu_trv_target_temp,
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            broadcast_fn=self.ws_bridge.broadcast,
        )

    @property
    def shelly_updates_available_count(self) -> int:
        return int(self.latest_shelly_firmware.get("updates_available") or 0)

    async def start(self) -> None:
        self._running = True
        self._http_session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=64, ssl=False)
        )
        await self.reconcile_devices()
        await self.recompute_door_polarities()
        if self.vitocal_history.has_data:
            await self._attach_vitocal_history_to_devices(
                build_vitocal_history_payload(self.vitocal_history.data)
            )
        self._gen1_task = asyncio.create_task(
            self._gen1_poll_loop(), name="shelly-gen1-poller"
        )
        self._fronius_task = asyncio.create_task(
            self._fronius_poll_loop(), name="fronius-poller"
        )
        self._govee_task = asyncio.create_task(
            self._govee_poll_loop(), name="govee-lan-poller"
        )
        self._blu_task = asyncio.create_task(
            self._blu_poll_loop(), name="shelly-blu-gw-poller"
        )
        if self.ha_client.enabled:
            self._ha_rich_task = asyncio.create_task(
                self._ha_rich_poll_loop(), name="ha-rich-poller"
            )
        self._caretaker_task = asyncio.create_task(
            self._caretaker_loop(), name="caretaker-loop"
        )

    async def stop(self) -> None:
        self._running = False
        for task in (
            self._gen1_task,
            self._fronius_task,
            self._govee_task,
            self._blu_task,
            self._ha_rich_task,
            self._caretaker_task,
            *list(self._pending_ha_tasks.values()),
        ):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:  # noqa: BLE001
                    pass
        self._pending_ha_tasks.clear()
        self._gen1_task = None
        self._fronius_task = None
        self._govee_task = None
        self._blu_task = None
        self._ha_rich_task = None
        self._caretaker_task = None
        await self.caretaker.stop_background_tasks()

        await asyncio.gather(
            *(conn.stop() for conn in self._gen2_conns.values()),
            return_exceptions=True,
        )
        self._gen2_conns.clear()

        if self._http_session is not None:
            await self._http_session.close()
            self._http_session = None

    async def reconcile_devices(self) -> None:
        """Ensure persistent WS connections match all known shelly_gen2 devices."""
        if not self._running:
            return
        devices = await self.store.list_devices()
        desired: dict[str, Device] = {
            dev.id: dev
            for dev in devices
            if dev.type == "shelly_gen2" and dev.ip
        }

        # Stop removed or IP-changed connections
        for dev_id in list(self._gen2_conns.keys()):
            conn = self._gen2_conns[dev_id]
            target = desired.get(dev_id)
            if target is None or target.ip != conn.ip or target.switch_id != conn.switch_id:
                await conn.stop()
                del self._gen2_conns[dev_id]

        # Start missing connections
        for dev_id, dev in desired.items():
            if dev_id not in self._gen2_conns:
                conn = _ShellyGen2Connection(
                    device_id=dev.id,
                    ip=dev.ip,
                    switch_id=dev.switch_id,
                    store=self.store,
                    ws_bridge=self.ws_bridge,
                    door_invert_fn=self.caretaker.is_door_inverted,
                    on_switch_change_fn=lambda d, new_on: self.caretaker.on_local_switch_toggle(
                        d, new_is_on=new_on, source="Shelly"
                    ),
                )
                self._gen2_conns[dev_id] = conn
                conn.start()

    async def _gen1_poll_loop(self) -> None:
        """Poll all Shelly Gen1 devices locally via http://<IP>/status every 3s."""
        while self._running:
            try:
                devices = await self.store.list_devices()
                gen1_devices = [
                    dev for dev in devices if dev.type == "shelly_gen1" and dev.ip
                ]
                if gen1_devices and self._http_session:
                    await asyncio.gather(
                        *(self._poll_single_gen1(dev) for dev in gen1_devices),
                        return_exceptions=True,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Fehler im Shelly-Gen1-Polling: %s", exc)

            await asyncio.sleep(self.gen1_poll_interval)

    async def _poll_single_gen1(self, device: Device) -> None:
        if not self._http_session:
            return
        url = f"http://{device.ip}/status"
        try:
            async with self._http_session.get(
                url, timeout=aiohttp.ClientTimeout(total=2.0)
            ) as resp:
                if resp.status != 200:
                    raise aiohttp.ClientError(f"HTTP {resp.status}")
                data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    return
                self._gen1_last_status[device.id] = data
                is_on, power_w = extract_shelly_gen1_telemetry(data, device.switch_id)
                caps, extra = extract_shelly_gen1_rich(
                    data, model=device.model, switch_id=device.switch_id
                )
                await _enrich_door_sensor_extra(
                    self.store,
                    device.id,
                    extra,
                    self.caretaker.is_door_inverted,
                )
                prev_dev = await self.store.get_device(device.id)
                prev_online = prev_dev.online if prev_dev else None
                prev_on = prev_dev.is_on if prev_dev else None
                updated, changed = await self.store.update_runtime_state(
                    device.id,
                    is_on=is_on,
                    power_w=power_w,
                    online=True,
                    capabilities=caps,
                    extra=extra or None,
                    persist=True,
                )
                if updated and changed:
                    if (
                        prev_online is True
                        and prev_on is not None
                        and is_on is not None
                        and prev_on != is_on
                    ):
                        try:
                            self.caretaker.on_local_switch_toggle(
                                updated, new_is_on=is_on, source="Shelly"
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": updated.model_dump(mode="json")}
                    )
        except Exception:  # noqa: BLE001
            updated, changed = await self.store.update_runtime_state(
                device.id, online=False, persist=False
            )
            if updated and changed:
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": updated.model_dump(mode="json")}
                )

    async def _fronius_poll_loop(self) -> None:
        """Poll Fronius inverters for live PV Watt & detailed solar telemetry."""
        while self._running:
            try:
                devices = await self.store.list_devices()
                fronius_devices = [
                    dev for dev in devices if dev.type == "fronius" and dev.ip
                ]
                if fronius_devices and self._http_session:
                    await asyncio.gather(
                        *(self._poll_single_fronius(dev) for dev in fronius_devices),
                        return_exceptions=True,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Fehler im Fronius-Polling: %s", exc)

            await asyncio.sleep(self.fronius_poll_interval)

    async def _fetch_fronius_optional_json(
        self, url: str, *, timeout: float = 1.8
    ) -> dict[str, Any] | None:
        if not self._http_session:
            return None
        try:
            async with self._http_session.get(
                url, timeout=aiohttp.ClientTimeout(total=timeout)
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
                return data if isinstance(data, dict) else None
        except Exception:  # noqa: BLE001
            return None

    async def _clear_stale_sleeping_fronius_day_kwh(
        self, device: Device, *, now_local: datetime | None = None
    ) -> None:
        now_l = now_local or _local_now()
        old_day = (device.extra or {}).get("day_kwh")
        if (
            isinstance(old_day, (int, float))
            and not isinstance(old_day, bool)
            and old_day > 0.0
            and is_timestamp_before_today(device.last_seen, now_l)
        ):
            today = now_l.strftime("%Y-%m-%d")
            self._fronius_day_tracker[device.id] = {
                "date": today,
                "stale_raw": float(old_day),
                "reset_seen": False,
                "reset_observed": False,
                "last_raw": float(old_day),
            }
            updated, changed = await self.store.update_runtime_state(
                device.id,
                power_w=0.0,
                extra={"day_kwh": 0.0, "pv_w": 0.0},
                persist=True,
            )
            if updated and changed:
                await self.ws_bridge.broadcast(
                    {
                        "type": "device_update",
                        "device": updated.model_dump(mode="json"),
                    }
                )

    def _merge_fronius_site_energy(
        self, device: Device, energy: dict[str, Any]
    ) -> dict[str, Any]:
        """Aggregate hybrid (GEN24 + Smart Meter + BYD) and secondary Symo inverter into a consistent site snapshot.

        Prevents alternating 200 W / 600 W oscillations when GEN24 and Symo (or its WLAN duplicate) are polled independently.
        """
        is_hybrid = (
            energy.get("grid_w") is not None
            or energy.get("battery_soc") is not None
            or energy.get("battery_w") is not None
            or "gen24" in str(device.name or "").lower()
        )
        if is_hybrid:
            self._fronius_hybrid_energy = dict(energy)
        else:
            self._fronius_symo_pv_by_id[device.id] = max(0.0, float(energy.get("pv_w") or 0.0))

        base = dict(self._fronius_hybrid_energy) if self._fronius_hybrid_energy else dict(energy)
        gen24_w = (
            max(0.0, float(self._fronius_hybrid_energy.get("pv_w") or 0.0))
            if self._fronius_hybrid_energy
            else 0.0
        )
        # Use max() across Symo entries so a LAN+WLAN duplicate of the same Symo is never double-counted
        symo_w = max(self._fronius_symo_pv_by_id.values(), default=0.0)
        if self._fronius_hybrid_energy:
            total_pv_w = round(gen24_w + symo_w, 1)
            base["gen24_w"] = round(gen24_w, 1)
            base["symo_w"] = round(symo_w, 1)
            base["pv_w"] = total_pv_w
            grid_w = base.get("grid_w")
            batt_w = base.get("battery_w")
            if isinstance(grid_w, (int, float)):
                base["load_w"] = max(
                    0.0,
                    round(total_pv_w + float(grid_w) + float(batt_w or 0.0), 1),
                )
        else:
            base["gen24_w"] = 0.0
            base["symo_w"] = round(symo_w, 1)
            base["pv_w"] = round(symo_w, 1)
        base["updated_at"] = utc_now_iso()
        return base

    async def _poll_single_fronius(self, device: Device) -> None:
        if not self._http_session:
            return
        base = f"http://{device.ip}/solar_api/v1"
        url = f"{base}/GetPowerFlowRealtimeData.fcgi"
        try:
            async with self._http_session.get(
                url, timeout=aiohttp.ClientTimeout(total=2.5)
            ) as resp:
                if resp.status != 200:
                    if device.id in self._fronius_symo_pv_by_id:
                        self._fronius_symo_pv_by_id[device.id] = 0.0
                    await self._clear_stale_sleeping_fronius_day_kwh(device)
                    return
                data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    return

                energy = extract_fronius_energy(
                    data, source_ip=device.ip, source_name=device.name
                )
                if energy is not None:
                    if energy.get("day_kwh") is not None:
                        energy["day_kwh"] = sanitize_fronius_day_kwh(
                            device.id,
                            raw_day_kwh=energy["day_kwh"],
                            pv_w=float(energy.get("pv_w") or 0.0),
                            now_local=_local_now(),
                            tracker=self._fronius_day_tracker,
                            ha_states=self._last_ha_states,
                        )
                    site_energy = self._merge_fronius_site_energy(device, energy)
                    prev = self.latest_energy
                    energy_changed = (
                        prev is None
                        or prev.get("pv_w") != site_energy.get("pv_w")
                        or prev.get("gen24_w") != site_energy.get("gen24_w")
                        or prev.get("symo_w") != site_energy.get("symo_w")
                        or prev.get("load_w") != site_energy.get("load_w")
                        or prev.get("grid_w") != site_energy.get("grid_w")
                        or prev.get("battery_w") != site_energy.get("battery_w")
                        or prev.get("battery_soc") != site_energy.get("battery_soc")
                        or prev.get("backup_mode") != site_energy.get("backup_mode")
                    )
                    self.latest_energy = site_energy
                    if energy_changed:
                        await self.ws_bridge.broadcast(
                            {"type": "energy_update", "energy": site_energy}
                        )

                    fronius_extra: dict[str, Any] = {
                        "pv_w": energy.get("pv_w"),
                        "load_w": energy.get("load_w"),
                        "grid_w": energy.get("grid_w"),
                        "battery_w": energy.get("battery_w"),
                        "battery_soc": energy.get("battery_soc"),
                        "autonomy_pct": energy.get("autonomy_pct"),
                        "day_kwh": energy.get("day_kwh"),
                        "total_kwh": energy.get("total_kwh"),
                        "backup_mode": energy.get("backup_mode"),
                    }

                    # Optional local inverter & storage diagnostics (short timeout, fault-tolerant)
                    inv_url = f"{base}/GetInverterRealtimeData.fcgi?Scope=Device&DeviceId=1&DataCollection=CommonInverterData"
                    sto_url = f"{base}/GetStorageRealtimeData.cgi?Scope=System"
                    inv_payload, sto_payload = await asyncio.gather(
                        self._fetch_fronius_optional_json(inv_url, timeout=1.8),
                        self._fetch_fronius_optional_json(sto_url, timeout=1.8),
                    )
                    if inv_payload is not None:
                        inv_extra = extract_fronius_inverter_data(inv_payload)
                        if inv_extra:
                            fronius_extra.update(inv_extra)
                    if sto_payload is not None:
                        sto_extra = extract_fronius_storage_data(
                            sto_payload, battery_w=energy.get("battery_w")
                        )
                        if sto_extra:
                            fronius_extra.update(sto_extra)

                    # Local GEN24 Min/Max SoC limits (/api/config/batteries, only on battery inverters)
                    has_battery = (
                        energy.get("battery_soc") is not None
                        or sto_payload is not None
                        and bool(fronius_extra.get("battery_dc_v") is not None or fronius_extra.get("battery_state"))
                    )
                    if has_battery:
                        if not self.fronius_web_password:
                            fronius_extra["soc_limits"] = {"configured": False}
                        else:
                            now_mono = time.monotonic()
                            last_ts = self._fronius_soc_last_poll.get(device.id, 0.0)
                            if (now_mono - last_ts) >= 30.0 or device.id not in self._fronius_soc_cache:
                                self._fronius_soc_last_poll[device.id] = now_mono
                                try:
                                    soc_cfg = await self._fronius_web.get_battery_soc_config(
                                        self._http_session,
                                        device.ip,
                                        username=self.fronius_web_user,
                                        password=self.fronius_web_password,
                                        timeout=3.5,
                                    )
                                    if soc_cfg is not None:
                                        self._fronius_soc_cache[device.id] = soc_cfg
                                except FroniusWebAuthError as auth_exc:
                                    logger.warning(
                                        "Fronius GEN24 Auth-Fehler (%s): %s",
                                        device.ip,
                                        auth_exc,
                                    )
                                    self._fronius_soc_cache[device.id] = {
                                        "configured": True,
                                        "auth_error": True,
                                    }
                                except Exception as soc_exc:  # noqa: BLE001
                                    logger.debug(
                                        "GEN24 /api/config/batteries nicht abrufbar (%s): %s",
                                        device.ip,
                                        soc_exc,
                                    )
                            if device.id in self._fronius_soc_cache:
                                fronius_extra["soc_limits"] = copy.deepcopy(
                                    self._fronius_soc_cache[device.id]
                                )

                    updated, changed = await self.store.update_runtime_state(
                        device.id,
                        power_w=energy["pv_w"],
                        online=True,
                        capabilities=["solar_detail"],
                        extra=fronius_extra,
                        persist=True,
                    )
                    if updated and changed:
                        await self.ws_bridge.broadcast(
                            {
                                "type": "device_update",
                                "device": updated.model_dump(mode="json"),
                            }
                        )
        except Exception:  # noqa: BLE001
            await self._clear_stale_sleeping_fronius_day_kwh(device)

    async def _govee_poll_loop(self) -> None:
        """Poll local Govee LAN devices every 6s via UDP 4003/4002 for live status, brightness & color."""
        while self._running:
            try:
                devices = await self.store.list_devices()
                govee_devices = [
                    dev for dev in devices if dev.type == "govee_lan" and dev.ip
                ]
                if govee_devices:
                    details = await poll_govee_details(
                        [d.ip for d in govee_devices], timeout=1.0
                    )
                    for dev in govee_devices:
                        st = details.get(dev.ip)
                        if st is not None:
                            extra: dict[str, Any] = {}
                            if st.brightness is not None:
                                extra["brightness"] = st.brightness
                            if st.rgb is not None:
                                extra["rgb"] = st.rgb
                            if st.color_temp is not None:
                                extra["color_temp"] = st.color_temp
                            prev_online = dev.online
                            prev_on = dev.is_on
                            updated, changed = await self.store.update_runtime_state(
                                dev.id,
                                is_on=st.is_on,
                                online=True,
                                capabilities=["brightness", "rgb", "color_temp"],
                                extra=extra or None,
                                persist=True,
                            )
                            if updated and changed:
                                if (
                                    prev_online is True
                                    and prev_on is not None
                                    and st.is_on is not None
                                    and prev_on != st.is_on
                                ):
                                    try:
                                        self.caretaker.on_local_switch_toggle(
                                            updated, new_is_on=st.is_on, source="Govee"
                                        )
                                    except Exception:  # noqa: BLE001
                                        pass
                                await self.ws_bridge.broadcast(
                                    {
                                        "type": "device_update",
                                        "device": updated.model_dump(mode="json"),
                                    }
                                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Fehler im Govee-LAN-Polling: %s", exc)

            await asyncio.sleep(6)

    async def refresh_shelly_cloud_battery(
        self, *, force: bool = False
    ) -> dict[str, Any] | None:
        """Fetch cached Shelly Cloud battery status (Plus Smoke & Button1), respecting rate limits."""
        if not self.shelly_cloud_server or not self.shelly_cloud_key:
            return self._cloud_battery_cache
        now = time.monotonic()
        if not force and self._cloud_battery_cache is not None and (now - self._cloud_battery_ts) < 600.0:
            return self._cloud_battery_cache
        # Avoid hammering Cloud on transient errors (min 120s backoff unless forced)
        if not force and self._cloud_battery_ts > 0.0 and (now - self._cloud_battery_ts) < 120.0:
            return self._cloud_battery_cache

        async with self._cloud_battery_lock:
            now = time.monotonic()
            if not force and self._cloud_battery_cache is not None and (now - self._cloud_battery_ts) < 600.0:
                return self._cloud_battery_cache
            self._cloud_battery_ts = now
            try:
                fetched_rooms = False
                if (
                    self._cloud_room_index is None
                    or (now - self._cloud_room_index_ts) > 21600.0
                    or force
                ):
                    try:
                        self._cloud_room_index = await fetch_shelly_cloud_rooms(
                            self.shelly_cloud_server,
                            self.shelly_cloud_key,
                            timeout=20.0,
                        )
                        self._cloud_room_index_ts = time.monotonic()
                        fetched_rooms = True
                    except Exception as room_exc:  # noqa: BLE001
                        logger.debug(
                            "Shelly Cloud Raumindex für Batterie-Sync nicht geladen: %s",
                            room_exc,
                        )

                if fetched_rooms:
                    await asyncio.sleep(1.5)

                battery_data = await fetch_shelly_cloud_battery_status(
                    self.shelly_cloud_server,
                    self.shelly_cloud_key,
                    cloud_index=self._cloud_room_index,
                    timeout=20.0,
                )
                self._cloud_battery_cache = battery_data
                self._cloud_battery_ts = time.monotonic()
                return battery_data
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("Shelly Cloud Batteriestatus-Sync fehlgeschlagen: %s", exc)
                return self._cloud_battery_cache

    async def refresh_ha_rich_devices(self, *, merge_new: bool = False) -> None:
        """Fetch live HA states to update Wallboxes, Climate/TRVs, Powerstations, Smoke/Buttons, Epson ink & FRITZ!Box."""
        if not self.ha_client.enabled:
            return
        session = self._http_session
        owns = False
        if session is None:
            session = aiohttp.ClientSession()
            owns = True
        try:
            states = await self.ha_client.fetch_all_states(session, timeout=5.0)
            if not states:
                return

            areas: dict[str, str] = {}
            services_by_domain: dict[str, set[str]] = {}
            if merge_new:
                areas = await self.ha_client.fetch_entity_areas(session, timeout=5.0)
            services_by_domain = await self.ha_client.fetch_services(session, timeout=4.0)

            cloud_battery = await self.refresh_shelly_cloud_battery(force=False)

            rich_devices = build_rich_ha_devices_from_states(
                states, area_by_entity=areas, services_by_domain=services_by_domain
            )
            smoke_and_buttons = build_smoke_and_button_devices(
                states, cloud_battery=cloud_battery, area_by_entity=areas
            )
            rich_devices.extend(smoke_and_buttons)

            if merge_new and rich_devices:
                all_devs, _, new_cnt = await self.store.merge_scan_results(rich_devices)
                if new_cnt > 0:
                    rooms = await self.store.list_rooms()
                    await self.ws_bridge.broadcast(
                        {
                            "type": "devices_sync",
                            "devices": [d.model_dump(mode="json") for d in all_devs],
                            "rooms": rooms,
                            "new_count": new_cnt,
                        }
                    )
            else:
                missing_safety: list[Device] = []
                for cand in rich_devices:
                    existing = await self.store.get_device(cand.id)
                    if existing is None:
                        if cand.type in ("ha_smoke", "shelly_button"):
                            missing_safety.append(cand)
                        continue
                    updated, changed = await self.store.update_runtime_state(
                        cand.id,
                        is_on=cand.is_on,
                        power_w=cand.power_w,
                        online=cand.online,
                        capabilities=cand.capabilities,
                        extra=cand.extra,
                        persist=True,
                    )
                    if updated and changed:
                        await self.ws_bridge.broadcast(
                            {"type": "device_update", "device": updated.model_dump(mode="json")}
                        )
                if missing_safety:
                    all_devs, _, new_cnt = await self.store.merge_scan_results(
                        missing_safety, mark_new=False
                    )
                    rooms = await self.store.list_rooms()
                    await self.ws_bridge.broadcast(
                        {
                            "type": "devices_sync",
                            "devices": [d.model_dump(mode="json") for d in all_devs],
                            "rooms": rooms,
                            "new_count": new_cnt,
                        }
                    )

            # Enrich existing web devices (Epson ink levels, FRITZ!Box Guest Wi-Fi & Mesh)
            current_devices = await self.store.list_devices()
            ext_host = await self.ha_client.fetch_external_host(session, timeout=3.0)
            enrichments = build_web_enrichments_from_states(
                states, current_devices, external_host=ext_host
            )
            for dev_id, (caps, extra) in enrichments.items():
                updated, changed = await self.store.update_runtime_state(
                    dev_id,
                    capabilities=caps,
                    extra=extra,
                    persist=True,
                )
                if updated and changed:
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": updated.model_dump(mode="json")}
                    )

            # Dynamic PV-Reserve Automation for GEN24 battery inverters (live preview + 06:00/17:00 schedule)
            vitocal_avg = await self.ha_client.fetch_vitocal_3d_avg_kwh(timeout=4.0)
            pv_data = extract_ha_pv_forecast_and_load(
                states,
                vitocal_3d_avg_kwh=vitocal_avg,
                household_base_kwh=self.soc_auto.config.household_base_kwh,
            )
            self._last_ha_pv_data = pv_data
            soc_auto_payload = build_soc_auto_payload(self.soc_auto.config, pv_data)

            latest_devices = await self.store.list_devices()
            battery_fronius = [
                d
                for d in latest_devices
                if d.type == "fronius"
                and (
                    (d.extra or {}).get("battery_soc") is not None
                    or (d.extra or {}).get("soc_limits") is not None
                    or (d.extra or {}).get("byd") is not None
                )
            ]
            for fdev in battery_fronius:
                updated, changed = await self.store.update_runtime_state(
                    fdev.id,
                    extra={"soc_auto": soc_auto_payload},
                    persist=True,
                )
                if updated and changed:
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": updated.model_dump(mode="json")}
                    )
                    fdev = updated

                # Scheduled flash-safe auto-apply (06:00 morning / 17:00 evening, max 2x/day)
                slot_info = active_schedule_slot(self.soc_auto.config)
                if (
                    self.soc_auto.config.enabled
                    and self.fronius_web_password
                    and slot_info is not None
                    and slot_info[0] != self.soc_auto.config.last_slot
                    and soc_auto_payload.get("available")
                ):
                    byd_cal_active = bool(
                        (((fdev.extra or {}).get("byd") or {}).get("calibration") or {}).get("active")
                    )
                    if not byd_cal_active:
                        try:
                            await self._apply_soc_automation_to_device(
                                fdev,
                                pv_data,
                                session=session,
                                slot_key=slot_info[0],
                                slot_kind=slot_info[1],
                            )
                        except Exception as auto_exc:  # noqa: BLE001
                            logger.warning(
                                "PV-Reserve-Automatik Lauf fehlgeschlagen (%s): %s",
                                fdev.ip,
                                auto_exc,
                            )

            # Publish live GEN24 SoC limits & PV-Reserve automation state (only primary battery GEN24!)
            state_eids = {
                str(s.get("entity_id") or "")
                for s in states
                if isinstance(s, dict)
            }
            refreshed_devices = await self.store.list_devices()
            primary_gen24 = self._select_primary_battery_fronius(refreshed_devices)
            if primary_gen24 is not None:
                gen24_sensor_missing = "sensor.fronius_gen24_byd_steuerung" not in state_eids
                await self.publish_fronius_ha_sensor(
                    primary_gen24,
                    session=session,
                    force=gen24_sensor_missing,
                )

            # ViCare monthly & yearly archive sync (every 6h, plus automatic HA sensor restore after HA restart)
            ha_sensor_present = "sensor.vitocal_vicare_archiv" in state_eids
            if not ha_sensor_present:
                self._vitocal_ha_published = False
            await self.sync_vitocal_history(session=session, force=False)

            # Extract HA BTHome / Shelly BLU sensors for the BLU Gateway overview tile
            self._last_ha_states = states
            self._last_ha_blu_sensors = extract_ha_blu_sensors(states)
            await self.poll_blu_gateway_once(session=session)

            # Periodic Shelly firmware check (every 6h automatically)
            await self.refresh_shelly_firmware(
                session=session, ha_states=states, force=False
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.debug("Fehler im HA-Rich-Polling: %s", exc)
        finally:
            if owns:
                await session.close()

    async def _ha_rich_poll_loop(self) -> None:
        """Periodically sync live telemetry for HA Wallboxes, Climate/TRVs, Powerstations, Printer & Router."""
        await asyncio.sleep(2.5)
        first = True
        while self._running:
            try:
                await self.refresh_ha_rich_devices(merge_new=first)
                first = False
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("HA-Rich-Loop Fehler: %s", exc)
            await asyncio.sleep(self.ha_rich_poll_interval)

    async def toggle_device(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        """Switch a Shelly Gen2/3/4, Shelly Gen1, Govee LAN, or ha_entity device locally."""
        if device.safety_mode == "readonly":
            raise PermissionError(
                f"Gerät '{device.name}' ist im Nur-Messen-Modus (Schaltschutz)."
            )
        if device.type == "shelly_gen2":
            return await self._toggle_shelly_gen2(device, on=on)
        if device.type == "shelly_gen1":
            return await self._toggle_shelly_gen1(device, on=on)
        if device.type == "govee_lan":
            return await self._toggle_govee_lan(device, on=on)
        if device.type == "ha_entity" and device.ha_entity_id:
            return await self._toggle_ha_entity(device, on=on)
        raise ValueError(f"Gerätetyp '{device.type}' unterstützt kein direktes Schalten.")

    async def _toggle_govee_lan(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        if not device.ip:
            raise RuntimeError(f"Govee-Gerät '{device.name}' hat keine IP-Adresse.")
        target_on = (not bool(device.is_on)) if on is None else on
        await send_govee_turn(device.ip, target_on)

        updated, _ = await self.store.update_runtime_state(
            device.id, is_on=target_on, online=True, persist=True
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _toggle_shelly_gen2(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        new_state: bool | None = None

        # Prefer persistent local WebSocket RPC
        conn = self._gen2_conns.get(device.id)
        if conn is not None:
            try:
                resp = await conn.toggle_or_set(on=on)
                res = resp.get("result")
                if isinstance(res, dict) and isinstance(res.get("was_on"), bool):
                    new_state = (not res["was_on"]) if on is None else on
                    self._gen2_components[device.id] = conn.component
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Shelly Gen2 WS-Toggle fehlgeschlagen (%s), nutze HTTP-RPC-Fallback: %s",
                    device.ip,
                    exc,
                )

        # Seamless local HTTP RPC fallback if WS was reconnecting (supports Switch/Light/RGBW/RGB/CCT)
        if new_state is None:
            session = self._http_session
            owns_session = False
            if session is None:
                session = aiohttp.ClientSession()
                owns_session = True
            try:
                preferred = (conn.component if conn else None) or self._gen2_components.get(
                    device.id
                )
                components: list[str] = []
                if preferred:
                    components.append(preferred)
                for _, rpc_name in GEN2_COMPONENT_PREFIXES:
                    if rpc_name not in components:
                        components.append(rpc_name)

                last_status = 0
                for comp in components:
                    if on is None:
                        url = f"http://{device.ip}/rpc/{comp}.Toggle?id={device.switch_id}"
                    else:
                        flag = "true" if on else "false"
                        url = f"http://{device.ip}/rpc/{comp}.Set?id={device.switch_id}&on={flag}"
                    async with session.get(
                        url, timeout=aiohttp.ClientTimeout(total=3.0)
                    ) as resp:
                        last_status = resp.status
                        if resp.status == 404:
                            continue
                        if resp.status != 200:
                            raise RuntimeError(
                                f"Shelly Gen2 antwortete mit HTTP {resp.status}"
                            )
                        data = await resp.json(content_type=None)
                        self._gen2_components[device.id] = comp
                        if conn is not None:
                            conn.component = comp
                        if isinstance(data, dict) and isinstance(data.get("was_on"), bool):
                            new_state = (not data["was_on"]) if on is None else on
                        elif on is not None:
                            new_state = on
                        else:
                            new_state = not bool(device.is_on)
                        break

                if new_state is None:
                    raise RuntimeError(
                        f"Shelly Gen2 antwortete mit HTTP {last_status or 404} (kein schaltbarer Ausgang)"
                    )
            finally:
                if owns_session:
                    await session.close()

        updated, _ = await self.store.update_runtime_state(
            device.id, is_on=new_state, online=True, persist=True
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _toggle_shelly_gen1(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        turn = "toggle" if on is None else ("on" if on else "off")
        endpoints = detect_shelly_gen1_endpoints(
            status_payload=self._gen1_last_status.get(device.id),
            model=device.model,
            cached=self._gen1_endpoints.get(device.id),
        )

        session = self._http_session
        owns_session = False
        if session is None:
            session = aiohttp.ClientSession()
            owns_session = True
        try:
            is_on: bool | None = None
            last_status = 0
            for endpoint in endpoints:
                url = f"http://{device.ip}/{endpoint}/{device.switch_id}?turn={turn}"
                async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=3.0)
                ) as resp:
                    last_status = resp.status
                    if resp.status == 404:
                        logger.debug(
                            "Shelly Gen1 %s (%s) lieferte 404 auf /%s/%d — teste Fallback.",
                            device.name,
                            device.ip,
                            endpoint,
                            device.switch_id,
                        )
                        continue
                    if resp.status != 200:
                        raise RuntimeError(
                            f"Shelly Gen1 antwortete mit HTTP {resp.status}"
                        )
                    self._gen1_endpoints[device.id] = endpoint
                    data = await resp.json(content_type=None)
                    is_on = (
                        bool(data["ison"])
                        if isinstance(data, dict) and "ison" in data
                        else (on if on is not None else not bool(device.is_on))
                    )
                    break

            if is_on is None:
                raise RuntimeError(
                    f"Shelly Gen1 antwortete mit HTTP {last_status or 404} (Endpunkte {', '.join(endpoints)} nicht unterstützt)"
                )
        finally:
            if owns_session:
                await session.close()

        updated, _ = await self.store.update_runtime_state(
            device.id, is_on=is_on, online=True, persist=True
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _toggle_ha_entity(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        if not self.ha_client.enabled or not device.ha_entity_id:
            raise RuntimeError("Home-Assistant-API nicht verfügbar.")

        session = self._http_session
        owns_session = False
        if session is None:
            session = aiohttp.ClientSession()
            owns_session = True
        try:
            new_state = await self.ha_client.toggle_entity(
                session, device.ha_entity_id, on=on
            )
        finally:
            if owns_session:
                await session.close()

        if new_state is None:
            raise RuntimeError("Home-Assistant-Dienstaufruf fehlgeschlagen.")

        updated, _ = await self.store.update_runtime_state(
            device.id, is_on=new_state, online=True, persist=True
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def control_device(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        """Execute a rich control action (brightness, color, timer, wallbox, climate, powerstation, router)."""
        action = (req.action or "").strip().lower()

        if action == "shelly_cloud_refresh" and device.type in ("ha_smoke", "shelly_button"):
            cloud_battery = await self.refresh_shelly_cloud_battery(force=True)
            if self.ha_client.enabled:
                await self.refresh_ha_rich_devices(merge_new=True)
            elif cloud_battery:
                cands = build_smoke_and_button_devices([], cloud_battery=cloud_battery)
                for cand in cands:
                    if cand.id == device.id:
                        await self.store.update_runtime_state(
                            cand.id,
                            is_on=cand.is_on,
                            online=cand.online,
                            capabilities=cand.capabilities,
                            extra=cand.extra,
                            persist=True,
                        )
            refreshed = await self.store.get_device(device.id)
            if refreshed is not None:
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": refreshed.model_dump(mode="json")}
                )
                return refreshed
            return device

        # Powerstation supports independent Schaltschutz per AC (230 V) and DC (12 V / USB) output
        if action == "powerstation_ac":
            ac_safety = device.ac_safety_mode or device.safety_mode
            if ac_safety == "readonly":
                raise PermissionError(
                    f"AC-Ausgang von '{device.name}' ist im Nur-Messen-Modus (Schaltschutz)."
                )
        elif action == "powerstation_dc":
            dc_safety = device.dc_safety_mode or device.safety_mode
            if dc_safety == "readonly":
                raise PermissionError(
                    f"DC-Ausgang von '{device.name}' ist im Nur-Messen-Modus (Schaltschutz)."
                )
        elif device.safety_mode == "readonly":
            raise PermissionError(
                f"Gerät '{device.name}' ist im Nur-Messen-Modus (Schaltschutz)."
            )

        if action in ("turn", "toggle"):
            return await self.toggle_device(device, on=req.on)

        if action == "shelly_update" and is_updatable_shelly(device):
            return await self._control_shelly_single_update(device)
        if action == "shelly_reboot" and device.type == "shelly_gen2":
            return await self._control_shelly_reboot(device)

        if device.type == "ha_climate" and is_blu_trv_device(device):
            if action == "climate_temperature" and req.temperature is not None:
                local_res = await self._try_control_blu_trv_local(
                    device, temperature=float(req.temperature)
                )
                if local_res is not None:
                    return local_res
            elif action == "climate_boost":
                dur = int(req.timer_seconds) if req.timer_seconds else 1800
                local_res = await self._try_control_blu_trv_local(
                    device, boost_duration_s=dur
                )
                if local_res is None:
                    raise RuntimeError(f"Boost für '{device.name}' konnte lokal über das BLU Gateway nicht gestartet werden.")
                return local_res
            elif action == "climate_boost_stop":
                local_res = await self._try_control_blu_trv_local(
                    device, boost_stop=True
                )
                if local_res is None:
                    raise RuntimeError(f"Boost für '{device.name}' konnte lokal nicht gestoppt werden.")
                return local_res
            elif action == "climate_trv_flag" and req.mode and req.on is not None:
                local_res = await self._try_control_blu_trv_local(
                    device, trv_flag=str(req.mode), flag_enabled=bool(req.on)
                )
                if local_res is None:
                    raise RuntimeError(f"TRV-Einstellung '{req.mode}' konnte nicht gesetzt werden.")
                return local_res
            elif action == "climate_trv_ui" and req.mode:
                ui_key = str(req.mode).strip().lower()
                ui_val: Any = req.on if req.on is not None else req.value
                local_res = await self._try_control_blu_trv_local(
                    device, ui_key=ui_key, ui_value=ui_val
                )
                if local_res is None:
                    raise RuntimeError(f"TRV-Geräteeinstellung '{ui_key}' konnte nicht gesetzt werden.")
                return local_res
            elif action == "climate_calibrate":
                local_res = await self._try_control_blu_trv_local(
                    device, calibrate=True
                )
                if local_res is not None:
                    return local_res

        if device.type == "govee_lan":
            return await self._control_govee_lan(device, req)
        if device.type == "shelly_gen1":
            return await self._control_shelly_gen1(device, req)
        if device.type == "shelly_gen2":
            return await self._control_shelly_gen2(device, req)
        if device.type == "fronius":
            if action == "fronius_soc_limits":
                return await self._control_fronius_soc_limits(device, req)
            if action == "fronius_soc_auto_config":
                return await self._control_fronius_soc_auto_config(device, req)
            if action == "fronius_soc_auto_run":
                return await self._control_fronius_soc_auto_run(device)
            return await self._control_fronius_byd(device, req)
        if device.type == "ha_climate" and action == "vitocal_history_sync":
            await self.sync_vitocal_history(force=True)
            updated = await self.store.get_device(device.id)
            return updated or device
        if device.type in ("ha_wallbox", "ha_climate", "ha_powerstation", "ha_pc") or action.startswith("router_"):
            return await self._control_ha_rich(device, req)

        raise ValueError(
            f"Aktion '{req.action}' wird von Gerätetyp '{device.type}' nicht unterstützt."
        )

    async def _control_govee_lan(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        if not device.ip:
            raise RuntimeError(f"Govee-Gerät '{device.name}' hat keine IP-Adresse.")

        action = req.action.strip().lower()
        extra_patch: dict[str, Any] = {}
        new_is_on: bool | None = device.is_on

        if action == "set_brightness" and req.brightness is not None:
            val = max(1, min(100, int(req.brightness)))
            if not device.is_on:
                await send_govee_turn(device.ip, True)
            await send_govee_brightness(device.ip, val)
            extra_patch["brightness"] = val
            new_is_on = True
        elif action == "set_rgb" and req.rgb and len(req.rgb) == 3:
            r, g, b = (max(0, min(255, int(c))) for c in req.rgb)
            if not device.is_on:
                await send_govee_turn(device.ip, True)
            await send_govee_color(device.ip, r, g, b)
            extra_patch["rgb"] = [r, g, b]
            extra_patch["color_temp"] = None
            extra_patch["mode"] = "color"
            new_is_on = True
            if req.brightness is not None:
                val = max(1, min(100, int(req.brightness)))
                await send_govee_brightness(device.ip, val)
                extra_patch["brightness"] = val
        elif action == "set_color_temp" and req.color_temp is not None:
            kelvin = max(2000, min(9000, int(req.color_temp)))
            if not device.is_on:
                await send_govee_turn(device.ip, True)
            await send_govee_color_temp(device.ip, kelvin)
            extra_patch["color_temp"] = kelvin
            extra_patch["rgb"] = None
            extra_patch["mode"] = "white"
            new_is_on = True
            if req.brightness is not None:
                val = max(1, min(100, int(req.brightness)))
                await send_govee_brightness(device.ip, val)
                extra_patch["brightness"] = val
        elif action == "set_mode" and req.mode in ("color", "white"):
            target_mode = str(req.mode)
            extra_patch["mode"] = target_mode
            if device.is_on or req.on is True:
                if not device.is_on:
                    await send_govee_turn(device.ip, True)
                    new_is_on = True
                if target_mode == "white":
                    kelvin = int(device.extra.get("color_temp") or 4000)
                    await send_govee_color_temp(device.ip, kelvin)
                    extra_patch["color_temp"] = kelvin
                else:
                    rgb_cur = device.extra.get("rgb")
                    r, g, b = (
                        (int(rgb_cur[0]), int(rgb_cur[1]), int(rgb_cur[2]))
                        if isinstance(rgb_cur, list) and len(rgb_cur) == 3
                        else (255, 120, 40)
                    )
                    await send_govee_color(device.ip, r, g, b)
                    extra_patch["rgb"] = [r, g, b]
        else:
            raise ValueError(f"Unbekannte Govee-Aktion: '{req.action}'")

        updated, _ = await self.store.update_runtime_state(
            device.id,
            is_on=new_is_on,
            online=True,
            capabilities=["brightness", "rgb", "color_temp"],
            extra=extra_patch,
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _control_shelly_gen1(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        action = req.action.strip().lower()
        params: dict[str, str] = {}
        extra_patch: dict[str, Any] = {}
        model_l = (device.model or "").lower()
        is_rgbw2 = (
            "rgbw2" in model_l
            or "shrgbw2" in model_l
            or (
                "white_channel" in (device.capabilities or [])
                and "color_temp" not in (device.capabilities or [])
            )
        )

        if action == "set_brightness" and req.brightness is not None:
            min_b = 0 if is_rgbw2 else 1
            val = max(min_b, min(100, int(req.brightness)))
            params["turn"] = "on"
            eff_mode = str(req.mode or device.extra.get("mode") or "").lower()
            if is_rgbw2:
                params["gain"] = str(val)
                extra_patch["gain"] = val
            elif eff_mode == "color":
                params["mode"] = "color"
                params["gain"] = str(val)
                extra_patch["gain"] = val
                extra_patch["mode"] = "color"
            elif eff_mode == "white":
                params["mode"] = "white"
                params["brightness"] = str(val)
                extra_patch["white_brightness"] = val
                extra_patch["mode"] = "white"
            else:
                params["brightness"] = str(val)
                params["gain"] = str(val)
            extra_patch["brightness"] = val
        elif action == "set_mode" and req.mode in ("color", "white"):
            target_mode = str(req.mode)
            if not is_rgbw2:
                params["mode"] = target_mode
            if req.on is True or (req.on is None and device.is_on is True):
                params["turn"] = "on"
            extra_patch["mode"] = target_mode
            if target_mode == "color" and isinstance(device.extra.get("gain"), (int, float)):
                extra_patch["brightness"] = int(device.extra["gain"])
            elif target_mode == "white" and isinstance(
                device.extra.get("white_brightness"), (int, float)
            ):
                extra_patch["brightness"] = int(device.extra["white_brightness"])
        elif action == "set_rgb" and req.rgb and len(req.rgb) == 3:
            r, g, b = (max(0, min(255, int(c))) for c in req.rgb)
            params["turn"] = "on"
            if not is_rgbw2:
                params["mode"] = "color"
            params["red"] = str(r)
            params["green"] = str(g)
            params["blue"] = str(b)
            if req.brightness is not None:
                min_b = 0 if is_rgbw2 else 1
                val = max(min_b, min(100, int(req.brightness)))
                params["gain"] = str(val)
                extra_patch["brightness"] = val
                extra_patch["gain"] = val
            if req.white is not None and is_rgbw2:
                w = max(0, min(255, int(req.white)))
                params["white"] = str(w)
                extra_patch["white"] = w
            extra_patch["rgb"] = [r, g, b]
            extra_patch["mode"] = "color"
        elif action == "set_white" and req.white is not None:
            w = max(0, min(255, int(req.white)))
            params["turn"] = "on"
            params["white"] = str(w)
            extra_patch["white"] = w
            if req.brightness is not None and is_rgbw2:
                g_val = max(0, min(100, int(req.brightness)))
                params["gain"] = str(g_val)
                extra_patch["gain"] = g_val
                extra_patch["brightness"] = g_val
        elif action == "set_color_temp" and req.color_temp is not None:
            kelvin = max(2700, min(6500, int(req.color_temp)))
            params["turn"] = "on"
            params["mode"] = "white"
            params["temp"] = str(kelvin)
            if req.brightness is not None:
                val = max(1, min(100, int(req.brightness)))
                params["brightness"] = str(val)
                extra_patch["brightness"] = val
                extra_patch["white_brightness"] = val
            extra_patch["color_temp"] = kelvin
            extra_patch["mode"] = "white"
        elif action == "set_effect" and req.effect is not None:
            # Only legacy Shelly Bulb (SHBLB-1) supports effects 0..6.
            # Shelly Color Bulb RGBW (SHCB-1) and Shelly RGBW2 (SHRGBW2) only support 0..3.
            max_eff = 6 if "shblb" in model_l else 3
            eff = int(req.effect)
            if eff < 0 or eff > max_eff:
                raise ValueError(
                    f"Effekt {eff} wird von diesem Shelly-Modell ({device.model or 'Gen1'}) nicht unterstützt."
                )
            params["turn"] = "on"
            if eff > 0 and not is_rgbw2:
                params["mode"] = "color"
                extra_patch["mode"] = "color"
            params["effect"] = str(eff)
            extra_patch["effect"] = eff
        elif action == "set_timer" and req.timer_seconds is not None:
            secs = max(0, min(86400, int(req.timer_seconds)))
            params["turn"] = "on"
            params["timer"] = str(secs)
            extra_patch["timer_remaining"] = secs
        else:
            raise ValueError(f"Unbekannte Shelly-Gen1-Aktion: '{req.action}'")

        endpoints = detect_shelly_gen1_endpoints(
            status_payload=self._gen1_last_status.get(device.id),
            model=device.model,
            cached=self._gen1_endpoints.get(device.id),
        )
        session = self._http_session
        owns = False
        if session is None:
            session = aiohttp.ClientSession()
            owns = True

        try:
            is_on: bool | None = None
            last_status = 0
            for ep in endpoints:
                url = f"http://{device.ip}/{ep}/{device.switch_id}"
                async with session.get(
                    url, params=params, timeout=aiohttp.ClientTimeout(total=3.0)
                ) as resp:
                    last_status = resp.status
                    if resp.status == 404:
                        continue
                    if resp.status != 200:
                        raise RuntimeError(f"Shelly Gen1 antwortete mit HTTP {resp.status}")
                    self._gen1_endpoints[device.id] = ep
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict):
                        if "ison" in data:
                            is_on = bool(data["ison"])
                        if "timer_remaining" in data:
                            try:
                                extra_patch["timer_remaining"] = max(0, int(data["timer_remaining"]))
                            except (TypeError, ValueError):
                                pass
                    if is_on is None:
                        is_on = True
                    break

            if is_on is None:
                raise RuntimeError(
                    f"Shelly Gen1 antwortete mit HTTP {last_status or 404}"
                )
        finally:
            if owns:
                await session.close()

        updated, _ = await self.store.update_runtime_state(
            device.id,
            is_on=is_on,
            online=True,
            extra=extra_patch,
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _control_shelly_gen2(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        action = req.action.strip().lower()
        conn = self._gen2_conns.get(device.id)
        comp = (conn.component if conn else None) or self._gen2_components.get(device.id) or "Switch"
        rpc_params: dict[str, Any] = {"id": device.switch_id}
        extra_patch: dict[str, Any] = {}

        if action == "set_timer" and req.timer_seconds is not None:
            secs = max(0, min(86400, int(req.timer_seconds)))
            rpc_params["on"] = True
            if secs > 0:
                rpc_params["toggle_after"] = secs
            extra_patch["timer_remaining"] = secs
        elif action == "set_brightness" and req.brightness is not None:
            val = max(1, min(100, int(req.brightness)))
            rpc_params["on"] = True
            rpc_params["brightness"] = val
            extra_patch["brightness"] = val
        elif action == "set_rgb" and req.rgb and len(req.rgb) == 3:
            rgb = [max(0, min(255, int(c))) for c in req.rgb]
            rpc_params["on"] = True
            rpc_params["rgb"] = rgb
            extra_patch["rgb"] = rgb
        elif action == "set_color_temp" and req.color_temp is not None:
            kelvin = max(2700, min(6500, int(req.color_temp)))
            rpc_params["on"] = True
            rpc_params["ct"] = kelvin
            extra_patch["color_temp"] = kelvin
        else:
            raise ValueError(f"Unbekannte Shelly-Gen2-Aktion: '{req.action}'")

        session = self._http_session
        owns = False
        if session is None:
            session = aiohttp.ClientSession()
            owns = True
        try:
            url = f"http://{device.ip}/rpc/{comp}.Set"
            async with session.post(
                url, json=rpc_params, timeout=aiohttp.ClientTimeout(total=3.0)
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Shelly Gen2 RPC antwortete mit HTTP {resp.status}")
        finally:
            if owns:
                await session.close()

        updated, _ = await self.store.update_runtime_state(
            device.id,
            is_on=True,
            online=True,
            extra=extra_patch,
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _control_ha_rich(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        if not self.ha_client.enabled:
            raise RuntimeError("Home-Assistant-API nicht verfügbar.")

        action = req.action.strip().lower()
        entities = device.extra.get("entities") or {}
        extra_patch: dict[str, Any] = {}
        new_is_on: bool | None = None

        domain = ""
        service = ""
        payload: dict[str, Any] = {}

        if action == "wallbox_start":
            eid = entities.get("start")
            if not eid:
                raise ValueError("Start-Entity für Wallbox fehlt.")
            domain, service, payload = "button", "press", {"entity_id": eid}
            new_is_on = True
        elif action == "wallbox_stop":
            eid = entities.get("stop")
            if not eid:
                raise ValueError("Stopp-Entity für Wallbox fehlt.")
            domain, service, payload = "button", "press", {"entity_id": eid}
            new_is_on = False
        elif action == "wallbox_force":
            eid = entities.get("force")
            if not eid:
                raise ValueError("Sofortladen-Entity für Wallbox fehlt.")
            domain, service, payload = "button", "press", {"entity_id": eid}
            new_is_on = True
        elif action == "wallbox_mode" and req.mode:
            eid = entities.get("charging_mode") or device.ha_entity_id
            domain, service, payload = (
                "select",
                "select_option",
                {"entity_id": eid, "option": req.mode},
            )
            extra_patch["mode"] = req.mode
        elif action == "wallbox_phase" and req.mode:
            eid = entities.get("phase_switch")
            if not eid:
                raise ValueError("Phasenwahl-Entity fehlt.")
            domain, service, payload = (
                "select",
                "select_option",
                {"entity_id": eid, "option": req.mode},
            )
            extra_patch["phase_mode"] = req.mode
        elif action == "wallbox_current" and req.current_a is not None:
            eid = entities.get("max_current")
            if not eid:
                raise ValueError("Ladestrom-Entity fehlt.")
            amps = max(6, min(32, int(req.current_a)))
            domain, service, payload = (
                "number",
                "set_value",
                {"entity_id": eid, "value": amps},
            )
            extra_patch["max_current_a"] = amps
        elif action == "wallbox_pv_surplus" and req.on is not None:
            eid = entities.get("pv_surplus")
            if not eid:
                raise ValueError("PV-Überschuss-Entity fehlt.")
            domain = "switch"
            service = "turn_on" if req.on else "turn_off"
            payload = {"entity_id": eid}
            extra_patch["pv_surplus"] = req.on
        elif action == "wallbox_boost" and req.on is not None:
            eid = entities.get("boost")
            if not eid:
                raise ValueError("Boost-Entity fehlt.")
            domain = "switch"
            service = "turn_on" if req.on else "turn_off"
            payload = {"entity_id": eid}
            extra_patch["boost"] = req.on
        elif action == "wallbox_next_trip_time" and req.trigger_time:
            raw_time = str(req.trigger_time).strip()
            parts = raw_time.split(":")
            if len(parts) < 2:
                raise ValueError("Ungültige Uhrzeit (Format HH:MM erwartet).")
            try:
                hh = int(parts[0])
                mm = int(parts[1])
                ss = int(parts[2]) if len(parts) >= 3 else 0
            except ValueError as exc:
                raise ValueError("Ungültige Uhrzeit (Format HH:MM erwartet).") from exc
            if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
                raise ValueError("Uhrzeit außerhalb des gültigen Bereichs (00:00–23:59).")
            hh_mm = f"{hh:02d}:{mm:02d}"
            trigger_hms = f"{hh:02d}:{mm:02d}:{ss:02d}"

            ha_dev_id = str(device.extra.get("ha_device_id") or "").strip()
            if not ha_dev_id:
                lookup_eid = entities.get("charging_mode") or device.ha_entity_id
                if lookup_eid:
                    session_tmp = self._http_session
                    owns_tmp = False
                    if session_tmp is None:
                        session_tmp = aiohttp.ClientSession()
                        owns_tmp = True
                    try:
                        ha_dev_id = (
                            await self.ha_client.get_device_id_for_entity(
                                session_tmp, lookup_eid, timeout=5.0
                            )
                            or ""
                        )
                    finally:
                        if owns_tmp:
                            await session_tmp.close()
            if not ha_dev_id:
                raise ValueError("Home-Assistant-Geräte-ID für den Wattpilot konnte nicht ermittelt werden.")
            domain = "wattpilot"
            service = "set_next_trip"
            payload = {"device_id": ha_dev_id, "trigger_time": trigger_hms}
            extra_patch["ha_device_id"] = ha_dev_id
            extra_patch["next_trip_time"] = hh_mm
        elif action == "wallbox_next_trip_kwh" and req.energy_kwh is not None:
            eid = entities.get("next_trip_charging")
            if not eid:
                raise ValueError("Next-Trip-Energie-Entity fehlt.")
            kwh = max(1.0, min(150.0, round(float(req.energy_kwh), 1)))
            wh = int(round(kwh * 1000))
            domain, service, payload = (
                "number",
                "set_value",
                {"entity_id": eid, "value": wh},
            )
            extra_patch["next_trip_kwh"] = kwh
        elif action == "climate_temperature" and req.temperature is not None:
            eid = entities.get("climate") or device.ha_entity_id
            temp = round(float(req.temperature), 1)
            domain, service, payload = (
                "climate",
                "set_temperature",
                {"entity_id": eid, "temperature": temp},
            )
            extra_patch["target_temp"] = temp
        elif action == "climate_calibrate":
            eid = entities.get("calibrate")
            if not eid:
                raise ValueError("Kalibrierungs-Button-Entity fehlt.")
            domain, service, payload = ("button", "press", {"entity_id": eid})
        elif action == "climate_linked_automation" and req.entity_id and req.on is not None:
            auto_eid = str(req.entity_id).strip()
            linked_autos = list((device.extra or {}).get("linked_automations") or [])
            allowed_eids = {str(a.get("entity_id") or "") for a in linked_autos if isinstance(a, dict)}
            if not auto_eid.startswith("automation.") or (allowed_eids and auto_eid not in allowed_eids):
                raise ValueError(f"Unbekannte verknüpfte Automation: '{auto_eid}'")
            domain = "automation"
            service = "turn_on" if req.on else "turn_off"
            payload = {"entity_id": auto_eid}
            if linked_autos:
                extra_patch["linked_automations"] = [
                    {**a, "enabled": bool(req.on)} if a.get("entity_id") == auto_eid else a
                    for a in linked_autos
                    if isinstance(a, dict)
                ]
        elif action == "climate_mode" and req.hvac_mode:
            eid = entities.get("climate") or device.ha_entity_id
            domain, service, payload = (
                "climate",
                "set_hvac_mode",
                {"entity_id": eid, "hvac_mode": req.hvac_mode},
            )
            extra_patch["hvac_mode"] = req.hvac_mode
            new_is_on = req.hvac_mode != "off"
        elif action == "climate_preset" and req.mode:
            eid = entities.get("climate") or device.ha_entity_id
            domain, service, payload = (
                "climate",
                "set_preset_mode",
                {"entity_id": eid, "preset_mode": req.mode},
            )
            extra_patch["preset_mode"] = req.mode
            prog_map = {
                "comfort": "comfortHeating",
                "home": "normalHeating",
                "sleep": "reducedHeating",
            }
            if req.mode in prog_map:
                extra_patch["active_program"] = prog_map[req.mode]
        elif action == "climate_operating_mode" and req.mode:
            eid = entities.get("operating_mode")
            if not eid:
                raise ValueError("Betriebsart-Entity fehlt.")
            domain, service, payload = (
                "select",
                "select_option",
                {"entity_id": eid, "option": req.mode},
            )
            extra_patch["operating_mode"] = req.mode
        elif action == "climate_level_temp" and req.mode and req.temperature is not None:
            level = req.mode.strip().lower()
            if level not in ("comfort", "normal", "reduced"):
                raise ValueError(f"Unbekannte Heizstufe: '{req.mode}'")
            eid = entities.get(f"temp_{level}")
            if not eid:
                raise ValueError(f"Heiztemperatur-Entity für '{level}' fehlt.")
            val = max(3, min(37, int(round(float(req.temperature)))))
            domain, service, payload = (
                "number",
                "set_value",
                {"entity_id": eid, "value": val},
            )
            extra_patch[f"temp_{level}"] = val
        elif action == "climate_curve_slope" and req.value is not None:
            eid = entities.get("curve_slope")
            if not eid:
                raise ValueError("Heizkurven-Steigung-Entity fehlt.")
            val = max(0.2, min(3.5, round(float(req.value), 1)))
            domain, service, payload = (
                "number",
                "set_value",
                {"entity_id": eid, "value": val},
            )
            extra_patch["curve_slope"] = val
        elif action == "climate_curve_shift" and req.value is not None:
            eid = entities.get("curve_shift")
            if not eid:
                raise ValueError("Heizkurven-Verschiebung-Entity fehlt.")
            val = max(-13, min(40, int(round(float(req.value)))))
            domain, service, payload = (
                "number",
                "set_value",
                {"entity_id": eid, "value": val},
            )
            extra_patch["curve_shift"] = val
        elif action == "water_heater_temperature" and req.ww_temperature is not None:
            temp = round(float(req.ww_temperature), 1)
            if entities.get("water_heater"):
                domain, service, payload = (
                    "water_heater",
                    "set_temperature",
                    {"entity_id": entities["water_heater"], "temperature": temp},
                )
            elif entities.get("ww_temperature"):
                domain, service, payload = (
                    "number",
                    "set_value",
                    {"entity_id": entities["ww_temperature"], "value": temp},
                )
            else:
                raise ValueError("Warmwasser-Entity fehlt.")
            extra_patch["ww_target_temp"] = temp
        elif action == "water_heater_boost":
            eid = entities.get("ww_boost")
            if not eid:
                raise ValueError("Warmwasser-Boost-Entity fehlt.")
            domain, service, payload = "button", "press", {"entity_id": eid}
            extra_patch["ww_boost_active"] = True
        elif action == "water_heater_boost_stop":
            eid = entities.get("ww_boost_stop")
            if not eid:
                raise ValueError("Warmwasser-Boost-Abbruch-Entity fehlt.")
            domain, service, payload = "button", "press", {"entity_id": eid}
            extra_patch["ww_boost_active"] = False
        elif action == "water_heater_mode" and req.mode:
            eid = entities.get("ww_mode")
            if not eid:
                raise ValueError("Warmwasser-Modus-Entity fehlt.")
            domain, service, payload = (
                "select",
                "select_option",
                {"entity_id": eid, "option": req.mode},
            )
            extra_patch["ww_mode"] = req.mode
        elif action == "powerstation_ac":
            eid = entities.get("ac") or device.ha_entity_id
            want_on = (not bool(device.extra.get("ac_on"))) if req.on is None else bool(req.on)
            domain = "switch"
            service = "turn_on" if want_on else "turn_off"
            payload = {"entity_id": eid}
            extra_patch["ac_on"] = want_on
            new_is_on = want_on or bool(device.extra.get("dc_on"))
        elif action == "powerstation_dc":
            eid = entities.get("dc")
            if not eid:
                raise ValueError("DC-Ausgang-Entity fehlt.")
            want_on = (not bool(device.extra.get("dc_on"))) if req.on is None else bool(req.on)
            domain = "switch"
            service = "turn_on" if want_on else "turn_off"
            payload = {"entity_id": eid}
            extra_patch["dc_on"] = want_on
            new_is_on = want_on or bool(device.extra.get("ac_on"))
        elif action == "powerstation_mode" and req.mode:
            eid = entities.get("working_mode")
            if not eid:
                raise ValueError("Betriebsmodus-Entity fehlt.")
            domain, service, payload = (
                "select",
                "select_option",
                {"entity_id": eid, "option": req.mode},
            )
            extra_patch["working_mode"] = req.mode
        elif action == "router_guest_wifi":
            eid = entities.get("guest_wifi") or device.extra.get("guest_wifi_entity")
            if not eid:
                raise ValueError("Gast-WLAN-Entity fehlt.")
            want_on = (
                (not bool(device.extra.get("guest_wifi_on"))) if req.on is None else bool(req.on)
            )
            domain = "switch"
            service = "turn_on" if want_on else "turn_off"
            payload = {"entity_id": eid}
            extra_patch["guest_wifi_on"] = want_on
        elif action in (
            "router_wifi_24",
            "router_wifi_5",
            "router_call_deflection_0",
            "router_call_deflection_1",
            "router_port_forward_https",
        ):
            ent_key = action.replace("router_", "", 1)
            extra_key = f"{ent_key}_on"
            eid = entities.get(ent_key)
            if not eid:
                raise ValueError(f"FRITZ!Box-Schalter '{ent_key}' fehlt in Home Assistant.")
            want_on = (
                (not bool(device.extra.get(extra_key))) if req.on is None else bool(req.on)
            )
            domain = "switch"
            service = "turn_on" if want_on else "turn_off"
            payload = {"entity_id": eid}
            extra_patch[extra_key] = want_on
        elif action == "router_reconnect":
            eid = entities.get("reconnect")
            if not eid:
                raise ValueError("FRITZ!Box Neu-verbinden-Entity fehlt.")
            domain, service, payload = "button", "press", {"entity_id": eid}
        elif action == "router_reboot":
            eid = entities.get("reboot")
            if not eid:
                raise ValueError("FRITZ!Box Neustart-Entity fehlt.")
            domain, service, payload = "button", "press", {"entity_id": eid}
        elif action == "pc_wake":
            if device.mac:
                send_wol_magic_packet(device.mac)
            eid = entities.get("switch") or device.ha_entity_id
            if not eid:
                raise ValueError("Wake-on-LAN-Entity für PC fehlt.")
            domain, service, payload = "switch", "turn_on", {"entity_id": eid}
            extra_patch["pc_state"] = "on"
            new_is_on = True
        elif action == "pc_standby":
            btn_eid = entities.get("standby_button")
            svc_ref = entities.get("standby_service")
            if btn_eid:
                domain, service, payload = "button", "press", {"entity_id": btn_eid}
            elif svc_ref and "." in svc_ref:
                domain, service = svc_ref.split(".", 1)
                payload = {}
            else:
                sw_eid = entities.get("switch") or device.ha_entity_id
                if not sw_eid:
                    raise ValueError("Standby-Befehl für PC fehlt.")
                domain, service, payload = "switch", "turn_off", {"entity_id": sw_eid}
            extra_patch["pc_state"] = "standby"
            new_is_on = False
        elif action == "pc_shutdown":
            btn_eid = entities.get("shutdown_button")
            svc_ref = entities.get("shutdown_service")
            if btn_eid:
                domain, service, payload = "button", "press", {"entity_id": btn_eid}
            elif svc_ref and "." in svc_ref:
                domain, service = svc_ref.split(".", 1)
                payload = {}
            else:
                raise ValueError(
                    "Herunterfahren ist in Home Assistant noch nicht eingerichtet "
                    "(z. B. button.keller_pc_shutdown oder rest_command.keller_pc_shutdown)."
                )
            extra_patch["pc_state"] = "off"
            new_is_on = False
        else:
            raise ValueError(f"Unbekannte HA-Steuerungsaktion: '{req.action}'")

        is_slow_ha_device = device.type in ("ha_climate", "ha_powerstation")
        svc_timeout = 30.0 if is_slow_ha_device else 12.0

        async def _invoke_ha_service() -> bool:
            sess = self._http_session
            owns = False
            if sess is None or sess.closed:
                sess = aiohttp.ClientSession()
                owns = True
            try:
                return await self.ha_client.call_service(
                    sess, domain, service, payload, timeout=svc_timeout
                )
            finally:
                if owns:
                    await sess.close()

        if is_slow_ha_device:
            task_key = f"{device.id}:{action}"
            prev_task = self._pending_ha_tasks.get(task_key)
            if prev_task is not None and not prev_task.done():
                prev_task.cancel()

            task = asyncio.create_task(_invoke_ha_service(), name=f"ha-slow-{device.id}")
            self._pending_ha_tasks[task_key] = task

            def _on_bg_done(done_task: asyncio.Task[bool]) -> None:
                if self._pending_ha_tasks.get(task_key) is done_task:
                    self._pending_ha_tasks.pop(task_key, None)
                if done_task.cancelled():
                    return
                exc = done_task.exception()
                if exc is not None:
                    logger.warning(
                        "Hintergrund-Steuerung %s.%s für %s fehlgeschlagen: %s",
                        domain,
                        service,
                        device.name,
                        exc,
                    )
                elif done_task.result():
                    logger.info(
                        "Hintergrund-Steuerung %s.%s für %s erfolgreich abgeschlossen.",
                        domain,
                        service,
                        device.name,
                    )
                else:
                    logger.warning(
                        "Hintergrund-Steuerung %s.%s für %s nach %.0fs nicht bestätigt.",
                        domain,
                        service,
                        device.name,
                        svc_timeout,
                    )

            task.add_done_callback(_on_bg_done)

            try:
                ok = await asyncio.wait_for(asyncio.shield(task), timeout=2.5)
            except asyncio.TimeoutError:
                # Slow BLE / Cloud device (e.g. Shelly BLU TRV or Bluetti) still responding — keep task running in background!
                logger.info(
                    "HA-Dienst %s.%s für %s läuft im Hintergrund weiter (BLE-/Cloud-Verzögerung).",
                    domain,
                    service,
                    device.name,
                )
                ok = True
        else:
            ok = await _invoke_ha_service()

        if not ok:
            raise RuntimeError(
                f"Home-Assistant-Dienst {domain}.{service} konnte nicht ausgeführt werden."
            )

        updated, _ = await self.store.update_runtime_state(
            device.id,
            is_on=new_is_on,
            online=True,
            extra=extra_patch or None,
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _control_fronius_byd(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        """Execute BYD HVS calibration and Fronius battery quick-control actions via HA bridge."""
        if not self.ha_client.enabled:
            raise RuntimeError(
                "Home-Assistant-Bridge nicht verfügbar (Offline-Modus)."
            )

        action = (req.action or "").strip().lower()
        byd = copy.deepcopy(device.extra.get("byd") or {})
        entities = byd.get("entities") or {}
        calibration = byd.setdefault("calibration", {})
        controls = byd.setdefault("controls", {})

        cal_active_eid = entities.get(
            "calibration_active", "input_boolean.byd_kalibrierung_aktiv"
        )
        cal_auto_eid = entities.get(
            "calibration_auto", "input_boolean.byd_kalibrierung_auto_monatlich"
        )
        dis_sw_eid = entities.get(
            "discharge_limit_switch",
            "switch.heizungskeller_gemeinholzer_begrenzung_der_entladeleistung_der_batterie",
        )
        dis_num_eid = entities.get(
            "discharge_limit_number",
            "number.heizungskeller_gemeinholzer_grenzwert_fur_die_entladeleistung_der_batterie",
        )
        res_num_eid = entities.get(
            "min_reserve_number",
            "number.heizungskeller_gemeinholzer_mindestreserve_der_batterie",
        )

        # Ordered list of HA service calls: (domain, service, payload)
        service_calls: list[tuple[str, str, dict[str, Any]]] = []

        if action == "fronius_calibration_active":
            want_on = (
                (not bool(calibration.get("active")))
                if req.on is None
                else bool(req.on)
            )
            service_calls.append(
                (
                    "input_boolean",
                    "turn_on" if want_on else "turn_off",
                    {"entity_id": cal_active_eid},
                )
            )
            calibration["active"] = want_on
            if not want_on:
                calibration["status"] = "Bereit (Automatik)"
        elif action == "fronius_calibration_auto":
            want_on = (
                (not bool(calibration.get("auto_monthly")))
                if req.on is None
                else bool(req.on)
            )
            service_calls.append(
                (
                    "input_boolean",
                    "turn_on" if want_on else "turn_off",
                    {"entity_id": cal_auto_eid},
                )
            )
            calibration["auto_monthly"] = want_on
        elif action == "fronius_discharge_block":
            if bool(calibration.get("active")):
                raise PermissionError(
                    "Entladesperre ist während aktiver BYD-Kalibrierung gesperrt."
                )
            want_on = (
                (not bool(controls.get("discharge_block_active")))
                if req.on is None
                else bool(req.on)
            )
            if want_on:
                service_calls.append(
                    (
                        "number",
                        "set_value",
                        {"entity_id": dis_num_eid, "value": 0},
                    )
                )
                service_calls.append(
                    ("switch", "turn_on", {"entity_id": dis_sw_eid})
                )
                controls["discharge_limit_pct"] = 0.0
                controls["discharge_limit_on"] = True
                controls["discharge_block_active"] = True
            else:
                service_calls.append(
                    ("switch", "turn_off", {"entity_id": dis_sw_eid})
                )
                controls["discharge_limit_on"] = False
                controls["discharge_block_active"] = False
        elif action == "fronius_min_reserve":
            raw_val = req.value
            if raw_val is None:
                raise ValueError("Mindestreserve-Wert (%) fehlt.")
            try:
                pct = int(round(float(raw_val)))
            except (TypeError, ValueError) as exc:
                raise ValueError("Ungültiger Mindestreserve-Wert.") from exc
            if not (0 <= pct <= 100):
                raise ValueError("Mindestreserve muss zwischen 0 % und 100 % liegen.")
            service_calls.append(
                (
                    "number",
                    "set_value",
                    {"entity_id": res_num_eid, "value": pct},
                )
            )
            controls["min_reserve_pct"] = pct
        else:
            raise ValueError(f"Unbekannte Fronius-Steuerungsaktion: '{req.action}'")

        sess = self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            for domain, service, payload in service_calls:
                ok = await self.ha_client.call_service(
                    sess, domain, service, payload, timeout=12.0
                )
                if not ok:
                    raise RuntimeError(
                        f"Home-Assistant-Dienst {domain}.{service} konnte nicht ausgeführt werden."
                    )
        finally:
            if owns:
                await sess.close()

        updated, _ = await self.store.update_runtime_state(
            device.id,
            online=True,
            extra={"byd": byd},
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _control_fronius_soc_limits(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        """Set BYD battery Min/Max SoC limits directly on local Fronius GEN24 (100% offline)."""
        if not device.ip:
            raise RuntimeError(f"Fronius-Gerät '{device.name}' hat keine IP-Adresse.")
        if not self.fronius_web_password:
            raise ValueError(
                "GEN24 Passwort ist nicht konfiguriert – bitte in den Add-on-Einstellungen unter 'fronius_web_password' eintragen."
            )

        mode_l = (req.mode or "manual").strip().lower()
        if mode_l not in ("manual", "auto"):
            raise ValueError("Modus muss 'manual' oder 'auto' sein.")

        cur_limits = (device.extra.get("soc_limits") or {}) if isinstance(device.extra, dict) else {}
        soc_min = req.soc_min if req.soc_min is not None else cur_limits.get("soc_min")
        soc_max = req.soc_max if req.soc_max is not None else cur_limits.get("soc_max")

        byd_cal_active = bool(
            ((device.extra.get("byd") or {}).get("calibration") or {}).get("active")
        )
        if byd_cal_active and mode_l == "manual" and soc_max is not None and int(soc_max) < 100:
            raise PermissionError(
                "Maximaler Ladezustand kann während aktiver BYD-Kalibrierung nicht unter 100 % gesenkt werden."
            )

        sess = self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            new_limits = await self._fronius_web.set_battery_soc_config(
                sess,
                device.ip,
                username=self.fronius_web_user,
                password=self.fronius_web_password,
                mode=mode_l,
                soc_min=soc_min,
                soc_max=soc_max,
                timeout=6.0,
            )
        except FroniusWebAuthError as exc:
            self._fronius_soc_cache[device.id] = {"configured": True, "auth_error": True}
            await self.store.update_runtime_state(
                device.id,
                extra={"soc_limits": {"configured": True, "auth_error": True}},
                persist=True,
            )
            raise RuntimeError(str(exc)) from exc
        finally:
            if owns:
                await sess.close()

        self._fronius_soc_cache[device.id] = copy.deepcopy(new_limits)
        self._fronius_soc_last_poll[device.id] = time.monotonic()

        updated, _ = await self.store.update_runtime_state(
            device.id,
            online=True,
            extra={"soc_limits": new_limits},
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        mode_lbl = (
            f"Manuell ({new_limits.get('soc_min')}–{new_limits.get('soc_max')} %)"
            if new_limits.get("mode") == "manual"
            else "Automatisch"
        )
        await self.publish_fronius_ha_sensor(
            updated,
            feedback=f"GEN24 gespeichert: {mode_lbl}",
            feedback_ok=True,
            force=True,
        )
        return updated

    async def _apply_soc_automation_to_device(
        self,
        device: Device,
        pv_data: dict[str, Any],
        *,
        session: aiohttp.ClientSession | None = None,
        slot_key: str | None = None,
        slot_kind: str | None = None,
    ) -> Device:
        """Evaluate PV forecast + base load and apply target Min SoC to GEN24 only if changed."""
        cfg = self.soc_auto.config
        eval_res = compute_target_min_soc(
            forecast_today_kwh=pv_data.get("forecast_today_kwh"),
            forecast_tomorrow_kwh=pv_data.get("forecast_tomorrow_kwh"),
            base_load_kwh=pv_data.get("base_load_kwh") or 22.0,
            winter_reserve_pct=cfg.winter_reserve_pct,
            battery_capacity_kwh=cfg.battery_capacity_kwh,
            daytime_factor=cfg.daytime_consumption_factor,
            buffer_kwh=cfg.buffer_kwh,
            slot_override=slot_kind,
        )
        if not eval_res.get("available"):
            raise RuntimeError(
                "Keine PV-Prognosedaten aus Home Assistant verfügbar – Automatik übersprungen."
            )

        target_min = int(eval_res["target_min_soc"])
        target_max = int(eval_res["target_max_soc"])

        cur_limits = (device.extra.get("soc_limits") or {}) if isinstance(device.extra, dict) else {}
        cur_mode = cur_limits.get("mode")
        cur_min = cur_limits.get("soc_min")
        cur_max = cur_limits.get("soc_max")

        extra_patch: dict[str, Any] = {}
        already_matches = (
            cur_mode == "manual"
            and cur_min == target_min
            and cur_max == target_max
            and not cur_limits.get("auth_error")
        )

        if already_matches:
            cfg.last_action = f"Unverändert ({target_min} % – Flash geschont)"
        else:
            sess = session or self._http_session
            owns = False
            if sess is None or sess.closed:
                sess = aiohttp.ClientSession()
                owns = True
            try:
                new_limits = await self._fronius_web.set_battery_soc_config(
                    sess,
                    device.ip,
                    username=self.fronius_web_user,
                    password=self.fronius_web_password,
                    mode="manual",
                    soc_min=target_min,
                    soc_max=target_max,
                    timeout=6.0,
                )
            finally:
                if owns:
                    await sess.close()
            self._fronius_soc_cache[device.id] = copy.deepcopy(new_limits)
            self._fronius_soc_last_poll[device.id] = time.monotonic()
            extra_patch["soc_limits"] = new_limits
            cfg.last_action = f"Gesetzt auf {target_min}–{target_max} %"

        if slot_key:
            cfg.last_slot = slot_key
        cfg.last_run_at = utc_now_iso_short()
        cfg.last_applied_min_soc = target_min
        self.soc_auto.save_sync()

        extra_patch["soc_auto"] = build_soc_auto_payload(cfg, pv_data)
        updated, _ = await self.store.update_runtime_state(
            device.id,
            online=True,
            extra=extra_patch,
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        await self.publish_fronius_ha_sensor(
            updated,
            session=session,
            feedback=f"PV-Reserve-Automatik: {cfg.last_action}",
            feedback_ok=True,
            force=True,
        )

        # Send mobile push notification when enabled (on every actual GEN24 change,
        # or on manual "Jetzt prüfen & anwenden" runs so the user can test immediately)
        should_notify = (
            cfg.notify_enabled
            and self.ha_client.enabled
            and ((not already_matches) or (slot_key is None))
        )
        if should_notify:
            svc_raw = str(cfg.notify_service or "mobile_app_z_fold_8_ralf").strip()
            svc_name = svc_raw.split(".", 1)[1] if svc_raw.startswith("notify.") else svc_raw
            if svc_name:
                title, msg = build_soc_auto_notification(
                    eval_res,
                    base_load_kwh=pv_data.get("base_load_kwh"),
                    changed=not already_matches,
                    prev_min_soc=int(cur_min) if isinstance(cur_min, (int, float)) else None,
                    slot_kind=slot_kind,
                )
                n_sess = session or self._http_session
                n_owns = False
                if n_sess is None or n_sess.closed:
                    n_sess = aiohttp.ClientSession()
                    n_owns = True
                try:
                    sent = await self.ha_client.call_service(
                        n_sess,
                        "notify",
                        svc_name,
                        {
                            "title": title,
                            "message": msg,
                            "data": {
                                "tag": "byd_pv_reserve_auto",
                                "group": "byd-speicher",
                                "channel": "Energie & Speicher",
                            },
                        },
                        timeout=6.0,
                    )
                    if sent:
                        logger.info("PV-Reserve-Automatik Push gesendet an notify.%s: %s", svc_name, title)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("PV-Reserve-Automatik Push fehlgeschlagen: %s", exc)
                finally:
                    if n_owns:
                        await n_sess.close()

        return updated

    async def _control_fronius_soc_auto_config(
        self, device: Device, req: DeviceControlRequest
    ) -> Device:
        """Toggle PV-Reserve automation, toggle push notifications, or update max winter reserve %."""
        cfg = self.soc_auto.config
        if req.on is not None:
            cfg.enabled = bool(req.on)
        if req.notify_enabled is not None:
            cfg.notify_enabled = bool(req.notify_enabled)
        if req.value is not None:
            try:
                pct = int(round(float(req.value)))
            except (TypeError, ValueError) as exc:
                raise ValueError("Ungültige Winter-Reserve (%).") from exc
            if not (20 <= pct <= 85):
                raise ValueError("Winter-Reserve muss zwischen 20 % und 85 % liegen.")
            cfg.winter_reserve_pct = int(round(pct / 5.0) * 5)
        self.soc_auto.save_sync()

        soc_auto_payload = build_soc_auto_payload(cfg, self._last_ha_pv_data)
        updated, _ = await self.store.update_runtime_state(
            device.id,
            extra={"soc_auto": soc_auto_payload},
            persist=True,
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        if req.notify_enabled is not None and req.on is None and req.value is None:
            fb = (
                "Push-Benachrichtigung aktiviert"
                if cfg.notify_enabled
                else "Push-Benachrichtigung deaktiviert"
            )
        elif req.on is not None:
            fb = (
                "PV-Reserve-Automatik aktiviert (06:00 & 17:00 Uhr)"
                if cfg.enabled
                else "PV-Reserve-Automatik deaktiviert"
            )
        else:
            fb = f"Max. Winter-Notstromreserve: {cfg.winter_reserve_pct} %"
        await self.publish_fronius_ha_sensor(
            updated,
            feedback=fb,
            feedback_ok=True,
            force=True,
        )
        return updated

    async def _control_fronius_soc_auto_run(self, device: Device) -> Device:
        """Immediately evaluate HA PV forecast + Vitocal base load and apply to GEN24."""
        if not device.ip:
            raise RuntimeError(f"Fronius-Gerät '{device.name}' hat keine IP-Adresse.")
        if not self.fronius_web_password:
            raise ValueError(
                "GEN24 Passwort ist nicht konfiguriert – bitte in den Add-on-Einstellungen eintragen."
            )
        byd_cal_active = bool(
            (((device.extra or {}).get("byd") or {}).get("calibration") or {}).get("active")
        )
        if byd_cal_active:
            raise PermissionError(
                "PV-Reserve-Automatik pausiert während aktiver BYD-Kalibrierung."
            )

        pv_data = self._last_ha_pv_data
        sess = self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            if self.ha_client.enabled:
                states = await self.ha_client.fetch_all_states(sess, timeout=6.0)
                if states:
                    vitocal_avg = await self.ha_client.fetch_vitocal_3d_avg_kwh(timeout=4.0)
                    pv_data = extract_ha_pv_forecast_and_load(
                        states,
                        vitocal_3d_avg_kwh=vitocal_avg,
                        household_base_kwh=self.soc_auto.config.household_base_kwh,
                    )
                    self._last_ha_pv_data = pv_data
            if pv_data is None:
                raise RuntimeError(
                    "Keine PV-Prognosedaten aus Home Assistant verfügbar (HA offline?)."
                )
            return await self._apply_soc_automation_to_device(
                device, pv_data, session=sess
            )
        finally:
            if owns:
                await sess.close()

    @staticmethod
    def _is_vitocal_device(device: Device) -> bool:
        if device.type != "ha_climate":
            return False
        if "water_heater" in (device.capabilities or []):
            return True
        if "vitocal" in (device.name or "").lower():
            return True
        return "vitocal" in (device.ha_entity_id or "").lower()

    async def _attach_vitocal_history_to_devices(
        self, payload: dict[str, Any]
    ) -> None:
        if not payload or not (payload.get("months") or payload.get("years")):
            return
        devices = await self.store.list_devices()
        for dev in devices:
            if not self._is_vitocal_device(dev):
                continue
            updated, changed = await self.store.update_runtime_state(
                dev.id,
                extra={"vitocal_history": payload},
                persist=True,
            )
            if updated and changed:
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": updated.model_dump(mode="json")}
                )

    async def sync_vitocal_history(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Sync ViCare diagnostics into persistent archive, attach to Vitocal device, and publish HA sensor."""
        now_m = time.monotonic()
        sync_due = (
            force
            or self._vitocal_history_last_sync <= 0.0
            or (now_m - self._vitocal_history_last_sync) >= 21600.0
        )
        need_publish = force or not self._vitocal_ha_published

        if not self.ha_client.enabled:
            payload = build_vitocal_history_payload(self.vitocal_history.data)
            if self.vitocal_history.has_data:
                await self._attach_vitocal_history_to_devices(payload)
            return payload

        if not sync_due and not need_publish:
            payload = build_vitocal_history_payload(self.vitocal_history.data)
            if self.vitocal_history.has_data:
                await self._attach_vitocal_history_to_devices(payload)
            return payload

        sess = session or self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True

        try:
            if sync_due:
                raw_diag = await self.ha_client.fetch_vicare_diagnostics(sess, timeout=8.0)
                if raw_diag:
                    parsed = parse_vicare_diagnostics(raw_diag)
                    if parsed:
                        changed = self.vitocal_history.merge_snapshot(parsed)
                        if changed:
                            logger.info(
                                "ViCare-Archiv aktualisiert: %d Monate, %d Jahre gespeichert.",
                                len(self.vitocal_history.data.get("months") or {}),
                                len(self.vitocal_history.data.get("years") or {}),
                            )
                        self._vitocal_history_last_sync = now_m
                        need_publish = True
                elif force:
                    raise RuntimeError(
                        "ViCare-Diagnosedaten konnten nicht aus Home Assistant gelesen werden."
                    )

            payload = build_vitocal_history_payload(self.vitocal_history.data)
            if self.vitocal_history.has_data:
                await self._attach_vitocal_history_to_devices(payload)
                if need_publish:
                    years_list = payload.get("years") or []
                    state_val = (
                        years_list[0].get("elec_total")
                        if years_list and years_list[0].get("elec_total") is not None
                        else len(payload.get("months") or [])
                    )
                    attrs = {
                        "friendly_name": "Vitocal ViCare Archiv",
                        "unit_of_measurement": "kWh",
                        "icon": "mdi:archive-clock-outline",
                        **payload,
                    }
                    ok = await self.ha_client.publish_sensor_state(
                        sess,
                        "sensor.vitocal_vicare_archiv",
                        state_val,
                        attrs,
                        timeout=5.0,
                    )
                    if ok:
                        self._vitocal_ha_published = True
                        logger.info(
                            "Home Assistant Sensor sensor.vitocal_vicare_archiv veröffentlicht (%d Monate).",
                            payload.get("month_count", 0),
                        )
            return payload
        finally:
            if owns:
                await sess.close()

    async def publish_fronius_ha_sensor(
        self,
        device: Device,
        *,
        session: aiohttp.ClientSession | None = None,
        feedback: str | None = None,
        feedback_ok: bool | None = None,
        force: bool = False,
    ) -> bool:
        """Publish GEN24 BYD SoC limits & PV-Reserve automation state as sensor.fronius_gen24_byd_steuerung."""
        if not self.ha_client.enabled:
            return False

        extra = device.extra if isinstance(device.extra, dict) else {}
        soc_limits = extra.get("soc_limits")
        soc_auto = extra.get("soc_auto")
        if not isinstance(soc_limits, dict):
            soc_limits = {"configured": bool(self.fronius_web_password)}
        if not isinstance(soc_auto, dict):
            soc_auto = build_soc_auto_payload(self.soc_auto.config, self._last_ha_pv_data)

        if feedback is not None:
            self._fronius_ha_feedback = {
                "message": str(feedback),
                "ok": True if feedback_ok is None else bool(feedback_ok),
                "ts": utc_now_iso(),
            }

        mode = str(soc_limits.get("mode") or "").lower()
        soc_min = soc_limits.get("soc_min")
        soc_max = soc_limits.get("soc_max")
        if mode == "manual" and soc_min is not None and soc_max is not None:
            state_str = f"{soc_min}–{soc_max} %"
        elif mode == "auto":
            state_str = "Auto"
        else:
            state_str = "Unbekannt"

        attrs: dict[str, Any] = {
            "friendly_name": "Fronius GEN24 BYD Steuerung",
            "icon": "mdi:battery-charging-high",
            "device_id": device.id,
            "device_name": device.name,
            "battery_soc": extra.get("battery_soc"),
            "soc_limits": soc_limits,
            "soc_auto": soc_auto,
            "last_feedback": self._fronius_ha_feedback.get("message"),
            "last_feedback_ok": self._fronius_ha_feedback.get("ok"),
            "last_feedback_ts": self._fronius_ha_feedback.get("ts"),
        }
        sig = json.dumps({"s": state_str, "a": attrs}, sort_keys=True, ensure_ascii=False)
        if not force and sig == self._fronius_ha_last_sig:
            return True

        sess = session or self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            ok = await self.ha_client.publish_sensor_state(
                sess,
                "sensor.fronius_gen24_byd_steuerung",
                state_str,
                attrs,
                timeout=5.0,
            )
            if ok:
                self._fronius_ha_last_sig = sig
            return ok
        finally:
            if owns:
                await sess.close()

    @staticmethod
    def _select_primary_battery_fronius(devices: list[Device]) -> Device | None:
        """Pick the single hybrid GEN24 inverter with the BYD battery (avoiding non-battery Symo inverters)."""
        candidates = [d for d in devices if d.type == "fronius"]
        if not candidates:
            return None

        def _score(d: Device) -> tuple[int, int, int, int]:
            ex = d.extra if isinstance(d.extra, dict) else {}
            sl = ex.get("soc_limits") if isinstance(ex.get("soc_limits"), dict) else {}
            has_live_limits = 1 if sl.get("mode") in ("manual", "auto") else 0
            has_batt_soc = 1 if ex.get("battery_soc") is not None else 0
            hay = f"{d.name or ''} {d.model or ''}".lower()
            is_gen24 = 1 if "gen24" in hay else 0
            has_byd = 1 if ex.get("byd") is not None else 0
            return (has_live_limits, has_batt_soc, is_gen24, has_byd)

        best = max(candidates, key=_score)
        return best if any(_score(best)) else None

    async def handle_ha_control_event(self, event_data: dict[str, Any]) -> bool:
        """Process Home Assistant `offline_home_control` events fired by Lovelace custom cards."""
        if not isinstance(event_data, dict):
            return False
        action = str(event_data.get("action") or "").strip().lower()
        if action not in (
            "fronius_soc_limits",
            "fronius_soc_auto_config",
            "fronius_soc_auto_run",
        ):
            return False

        target_id = str(event_data.get("device_id") or "").strip()
        devices = await self.store.list_devices()
        gen24: Device | None = None
        if target_id:
            gen24 = next((d for d in devices if d.id == target_id and d.type == "fronius"), None)
        if gen24 is None:
            gen24 = self._select_primary_battery_fronius(devices)
        if gen24 is None:
            logger.warning("HA Event offline_home_control (%s): Kein GEN24-Speicher gefunden.", action)
            return False

        try:
            req = DeviceControlRequest(
                action=action,
                mode=event_data.get("mode"),
                soc_min=event_data.get("soc_min"),
                soc_max=event_data.get("soc_max"),
                on=event_data.get("on"),
                notify_enabled=event_data.get("notify_enabled"),
                value=event_data.get("value"),
            )
            await self.control_device(gen24, req)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("HA Event offline_home_control (%s) fehlgeschlagen: %s", action, exc)
            await self.publish_fronius_ha_sensor(
                gen24,
                feedback=f"Fehler: {exc}",
                feedback_ok=False,
                force=True,
            )
            return False

    # ------------------------------------------------------------------
    # Shelly BLU Gateway Gen3 (Offline TRV RPC) & Universal Shelly OTA
    # ------------------------------------------------------------------

    async def _blu_poll_loop(self) -> None:
        """Periodically poll Shelly BLU Gateway Gen3 locally over LAN (works 100% offline!)."""
        await asyncio.sleep(4.0)
        while self._running:
            try:
                await self.poll_blu_gateway_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Shelly BLU Gateway Polling Fehler: %s", exc)
            await asyncio.sleep(20.0)

    async def poll_blu_gateway_once(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
    ) -> dict[str, Any] | None:
        """Poll local Shelly BLU Gateway Gen3 for TRV states & update Gateway + BLU TRV tiles."""
        devices = await self.store.list_devices()
        gw = next((d for d in devices if is_blu_gateway_device(d) and d.ip), None)
        if gw is None or not gw.ip:
            return None

        sess = session or self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True

        try:
            snap = await fetch_blu_gateway_snapshot(sess, gw.ip, timeout=5.0)
            if snap is None:
                return None

            trvs = snap.get("trvs") or []
            # Map TRV compact MAC -> existing ha_climate device for nice German names & local sync
            trv_by_mac: dict[str, Device] = {}
            for dev in devices:
                if is_blu_trv_device(dev):
                    mac = extract_blutrv_mac(dev)
                    if mac:
                        trv_by_mac[mac] = dev

            enriched_trvs: list[dict[str, Any]] = []
            for trv in trvs:
                trv_copy = dict(trv)
                t_mac = (trv.get("mac") or "").lower()
                matched_dev = trv_by_mac.get(t_mac) if t_mac else None
                if matched_dev is not None:
                    trv_copy["device_id"] = matched_dev.id
                    trv_copy["name"] = matched_dev.name
                    trv_copy["room"] = matched_dev.room or ""
                    # Sync live local RPC values onto the BLU TRV climate device (100% offline-capable!)
                    trv_extra: dict[str, Any] = {
                        "is_blu_trv": True,
                        "blu_gw_ip": gw.ip,
                        "blu_trv_id": trv["trv_id"],
                        "local_rpc": True,
                    }
                    if trv.get("target_temp") is not None:
                        trv_extra["target_temp"] = trv["target_temp"]
                    if trv.get("current_temp") is not None:
                        trv_extra["current_temp"] = trv["current_temp"]
                    if trv.get("valve_pct") is not None:
                        trv_extra["valve_pct"] = trv["valve_pct"]
                    if trv.get("battery_pct") is not None:
                        trv_extra["battery_pct"] = trv["battery_pct"]
                    if trv.get("rssi") is not None:
                        trv_extra["rssi"] = trv["rssi"]
                    if trv.get("fw_ver"):
                        trv_extra["fw_ver"] = trv["fw_ver"]
                    if "boost_active" in trv:
                        trv_extra["boost_active"] = bool(trv["boost_active"])
                        trv_extra["boost_started_at"] = trv.get("boost_started_at")
                        trv_extra["boost_duration_s"] = trv.get("boost_duration_s")
                        trv_extra["boost_ends_at"] = trv.get("boost_ends_at")
                    if "override_active" in trv:
                        trv_extra["override_active"] = bool(trv["override_active"])
                    if "errors" in trv:
                        trv_extra["trv_errors"] = list(trv.get("errors") or [])
                    if "child_lock" in trv:
                        trv_extra["child_lock"] = bool(trv["child_lock"])
                    if "display_flip" in trv:
                        trv_extra["display_flip"] = bool(trv["display_flip"])
                    if trv.get("display_brightness") is not None:
                        trv_extra["display_brightness"] = int(trv["display_brightness"])
                    if isinstance(trv.get("trv_flags"), dict):
                        trv_extra["trv_flags"] = dict(trv["trv_flags"])
                    if trv.get("default_boost_duration_s") is not None:
                        trv_extra["default_boost_duration_s"] = int(trv["default_boost_duration_s"])
                    updated_trv, trv_changed = await self.store.update_runtime_state(
                        matched_dev.id,
                        online=True,
                        extra=trv_extra,
                        persist=True,
                    )
                    if updated_trv and trv_changed:
                        await self.ws_bridge.broadcast(
                            {
                                "type": "device_update",
                                "device": updated_trv.model_dump(mode="json"),
                            }
                        )
                enriched_trvs.append(trv_copy)

            low_batt_cnt = sum(
                1 for t in enriched_trvs if isinstance(t.get("battery_pct"), (int, float)) and t["battery_pct"] <= 20
            ) + sum(1 for s in self._last_ha_blu_sensors if s.get("low_battery"))

            gw_payload = {
                "fw_ver": snap.get("fw_ver"),
                "available_version": snap.get("available_version"),
                "rssi": snap.get("rssi") if snap.get("rssi") is not None else (gw.extra or {}).get("rssi"),
                "ssid": snap.get("ssid"),
                "uptime_s": snap.get("uptime_s"),
                "trvs": enriched_trvs,
                "sensors": list(self._last_ha_blu_sensors),
                "low_battery_count": low_batt_cnt,
            }
            gw_caps = list(dict.fromkeys([*(gw.capabilities or []), "blu_gateway"]))
            updated_gw, gw_changed = await self.store.update_runtime_state(
                gw.id,
                online=True,
                capabilities=gw_caps,
                extra={"blu_gateway": gw_payload, "fw_ver": snap.get("fw_ver")},
                persist=True,
            )
            if updated_gw and gw_changed:
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": updated_gw.model_dump(mode="json")}
                )
            return gw_payload
        finally:
            if owns:
                await sess.close()

    async def _try_control_blu_trv_local(
        self,
        device: Device,
        *,
        temperature: float | None = None,
        boost_duration_s: int | None = None,
        boost_stop: bool = False,
        trv_flag: str | None = None,
        flag_enabled: bool | None = None,
        ui_key: str | None = None,
        ui_value: Any = None,
        calibrate: bool = False,
    ) -> Device | None:
        """Control a Shelly BLU TRV directly via local BLU Gateway RPC (works even if HA is offline)."""
        extra = device.extra if isinstance(device.extra, dict) else {}
        gw_ip = extra.get("blu_gw_ip")
        trv_id = extra.get("blu_trv_id")
        if not gw_ip or trv_id is None:
            # Attempt quick discovery if not yet cached
            await self.poll_blu_gateway_once()
            refreshed = await self.store.get_device(device.id)
            if refreshed and isinstance(refreshed.extra, dict):
                gw_ip = refreshed.extra.get("blu_gw_ip")
                trv_id = refreshed.extra.get("blu_trv_id")
        if not gw_ip or trv_id is None:
            return None

        sess = self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True

        try:
            extra_patch: dict[str, Any] | None = None

            if temperature is not None:
                ok = await set_blu_trv_target_local(
                    sess, str(gw_ip), int(trv_id), float(temperature), timeout=10.0
                )
                if not ok:
                    return None
                extra_patch = {
                    "target_temp": round(float(temperature), 1),
                    "last_control_path": "local_rpc",
                }
                logger.info(
                    "Shelly BLU TRV '%s' lokal über Gateway %s auf %.1f °C gestellt.",
                    device.name,
                    gw_ip,
                    temperature,
                )

            elif boost_duration_s is not None:
                dur = max(60, min(86400, int(boost_duration_s)))
                ok = await set_blu_trv_boost_local(sess, str(gw_ip), int(trv_id), dur, timeout=10.0)
                if not ok:
                    return None
                now_ts = int(time.time())
                extra_patch = {
                    "boost_active": True,
                    "boost_started_at": now_ts,
                    "boost_duration_s": dur,
                    "boost_ends_at": now_ts + dur,
                    "valve_pct": 100,
                    "last_control_path": "local_rpc",
                }
                logger.info("Shelly BLU TRV '%s' Boost lokal gestartet (%ds).", device.name, dur)

            elif boost_stop:
                ok = await clear_blu_trv_boost_local(sess, str(gw_ip), int(trv_id), timeout=10.0)
                if not ok:
                    return None
                extra_patch = {
                    "boost_active": False,
                    "boost_started_at": None,
                    "boost_duration_s": None,
                    "boost_ends_at": None,
                    "last_control_path": "local_rpc",
                }
                logger.info("Shelly BLU TRV '%s' Boost lokal gestoppt.", device.name)

            elif trv_flag and flag_enabled is not None:
                ok = await set_blu_trv_flag_local(
                    sess, str(gw_ip), int(trv_id), trv_flag, bool(flag_enabled), timeout=10.0
                )
                if not ok:
                    return None
                cur_flags = dict(extra.get("trv_flags") or {})
                cur_flags[trv_flag] = bool(flag_enabled)
                extra_patch = {
                    "trv_flags": cur_flags,
                    "last_control_path": "local_rpc",
                }
                logger.info("Shelly BLU TRV '%s' Flag %s=%s gesetzt.", device.name, trv_flag, flag_enabled)

            elif ui_key:
                if ui_key == "child_lock":
                    val_b = bool(ui_value)
                    ok = await set_blu_trv_ui_local(sess, str(gw_ip), int(trv_id), child_lock=val_b, timeout=10.0)
                    if not ok:
                        return None
                    extra_patch = {"child_lock": val_b, "last_control_path": "local_rpc"}
                elif ui_key == "display_flip":
                    val_b = bool(ui_value)
                    ok = await set_blu_trv_ui_local(sess, str(gw_ip), int(trv_id), display_flip=val_b, timeout=10.0)
                    if not ok:
                        return None
                    extra_patch = {"display_flip": val_b, "last_control_path": "local_rpc"}
                elif ui_key == "display_brightness":
                    val_i = max(1, min(7, int(ui_value)))
                    ok = await set_blu_trv_ui_local(sess, str(gw_ip), int(trv_id), brightness=val_i, timeout=10.0)
                    if not ok:
                        return None
                    extra_patch = {"display_brightness": val_i, "last_control_path": "local_rpc"}
                else:
                    raise ValueError(f"Unbekannte TRV-UI-Einstellung: '{ui_key}'")

            elif calibrate:
                ok = await calibrate_blu_trv_local(sess, str(gw_ip), int(trv_id), timeout=10.0)
                if not ok:
                    return None
                return device

            if extra_patch is not None:
                updated, _ = await self.store.update_runtime_state(
                    device.id,
                    online=True,
                    extra=extra_patch,
                    persist=True,
                )
                assert updated is not None
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": updated.model_dump(mode="json")}
                )
                return updated
            return None
        finally:
            if owns:
                await sess.close()

    async def _control_shelly_reboot(self, device: Device) -> Device:
        if not device.ip:
            raise RuntimeError(f"Gerät '{device.name}' hat keine IP-Adresse.")
        sess = self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            ok = await reboot_shelly_gen2_local(sess, device.ip, timeout=5.0)
            if not ok:
                raise RuntimeError(f"Neustart für '{device.name}' fehlgeschlagen.")
            return device
        finally:
            if owns:
                await sess.close()

    async def _control_shelly_single_update(self, device: Device) -> Device:
        sess = self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            fw_info = (device.extra or {}).get("fw") or {}
            res = await trigger_shelly_update(
                sess,
                device,
                ha_client=self.ha_client,
                ha_update_entity=fw_info.get("ha_update_entity"),
                gw_ip=(device.extra or {}).get("blu_gw_ip"),
                trv_id=(device.extra or {}).get("blu_trv_id"),
            )
            if not res.get("ok"):
                raise RuntimeError(res.get("error") or "Update konnte nicht gestartet werden.")
            new_fw = dict(fw_info)
            new_fw["updating"] = True
            updated, _ = await self.store.update_runtime_state(
                device.id,
                extra={"fw": new_fw},
                persist=True,
            )
            assert updated is not None
            await self.ws_bridge.broadcast(
                {"type": "device_update", "device": updated.model_dump(mode="json")}
            )
            return updated
        finally:
            if owns:
                await sess.close()

    async def refresh_shelly_firmware(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        ha_states: dict[str, dict[str, Any]] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Check firmware status for all Shellys (Gen1, Gen2/3, Plus Smoke, Buttons, BLU GW/TRVs/Sensors)."""
        now_m = time.monotonic()
        if not force and self._shelly_fw_last_check > 0.0 and (now_m - self._shelly_fw_last_check) < 21600.0:
            return self.latest_shelly_firmware

        devices = await self.store.list_devices()
        states_map = ha_states if ha_states is not None else self._last_ha_states
        sess = session or self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True

        try:
            if not states_map and self.ha_client.enabled:
                try:
                    states_map = await self.ha_client.fetch_all_states(sess, timeout=5.0)
                    if states_map:
                        self._last_ha_states = states_map
                except Exception:  # noqa: BLE001
                    states_map = {}

            if force or self._cloud_battery_cache is None:
                try:
                    await self.refresh_shelly_cloud_battery(force=force)
                except Exception:  # noqa: BLE001
                    pass
            cloud_fw = (
                dict((self._cloud_battery_cache or {}).get("all_firmware") or {})
                if isinstance(self._cloud_battery_cache, dict)
                else None
            )

            items = await check_all_shelly_firmware(
                sess,
                devices,
                ha_states=states_map,
                cloud_firmware=cloud_fw,
                timeout=4.5,
            )
            self._shelly_fw_last_check = now_m
            avail_cnt = sum(
                1
                for item in items
                if item.get("has_update") and item.get("online") and item.get("ota_supported", True)
            )
            sleep_avail_cnt = sum(
                1
                for item in items
                if item.get("has_update") and item.get("sleeping")
            )
            report = {
                "checked_at": utc_now_iso(),
                "items": items,
                "updates_available": avail_cnt,
                "sleeping_updates_available": sleep_avail_cnt,
            }
            self.latest_shelly_firmware = report

            store_by_id = {d.id: d for d in devices}
            # Attach compact `fw` metadata onto persisted Shelly store devices
            for item in items:
                did = item.get("device_id")
                if not did or did not in store_by_id:
                    continue
                fw_obj = {
                    "installed": item.get("installed_version"),
                    "latest": item.get("latest_version"),
                    "has_update": bool(item.get("has_update")),
                    "updating": bool(item.get("updating")),
                    "ha_update_entity": item.get("ha_update_entity"),
                    "generation": item.get("generation"),
                }
                updated, changed = await self.store.update_runtime_state(
                    did,
                    extra={"fw": fw_obj},
                    persist=True,
                )
                if updated and changed:
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": updated.model_dump(mode="json")}
                    )

            logger.info(
                "Shelly-Firmware geprüft: %d Geräte, %d Update(s) verfügbar (%d schlafend).",
                len(items),
                avail_cnt,
                sleep_avail_cnt,
            )
            return report
        finally:
            if owns:
                await sess.close()

    async def run_batch_shelly_updates(
        self,
        device_ids: list[str],
    ) -> dict[str, Any]:
        """Run staggered OTA updates (waves of 2, BLU TRVs always before BLU Gateway)."""
        if not device_ids:
            return {"ok": True, "started": 0, "failed": 0, "results": []}

        devices = await self.store.list_devices()
        by_id = {d.id: d for d in devices}
        fw_by_id = {
            item["device_id"]: item
            for item in (self.latest_shelly_firmware.get("items") or [])
            if isinstance(item, dict) and item.get("device_id")
        }

        selected: list[Device] = []
        for did in device_ids:
            if did in by_id and is_updatable_shelly(by_id[did]):
                selected.append(by_id[did])
            elif did.startswith("shelly_smoke:"):
                info = fw_by_id.get(did) or {}
                ip = str(info.get("ip") or "").strip()
                if ip:
                    selected.append(
                        Device(
                            id=did,
                            ip=ip,
                            type="ha_smoke",
                            name=str(info.get("name") or did),
                        )
                    )
        # Order: BLU TRVs first (0), regular Shellys (1), BLU Gateway last (2)
        selected.sort(
            key=lambda d: 0 if is_blu_trv_device(d) else (2 if is_blu_gateway_device(d) else 1)
        )

        sess = self._http_session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True

        results: list[dict[str, Any]] = []
        try:
            # Execute in gentle waves of 2 so Wi-Fi & BLU Gateway stay responsive
            for i in range(0, len(selected), 2):
                wave = selected[i : i + 2]
                wave_tasks = []
                for dev in wave:
                    info = fw_by_id.get(dev.id) or {}
                    wave_tasks.append(
                        trigger_shelly_update(
                            sess,
                            dev,
                            ha_client=self.ha_client,
                            ha_update_entity=info.get("ha_update_entity")
                            or ((dev.extra or {}).get("fw") or {}).get("ha_update_entity"),
                            gw_ip=info.get("gw_ip") or (dev.extra or {}).get("blu_gw_ip"),
                            trv_id=info.get("trv_id")
                            if info.get("trv_id") is not None
                            else (dev.extra or {}).get("blu_trv_id"),
                        )
                    )
                wave_res = await asyncio.gather(*wave_tasks)
                for dev, res in zip(wave, wave_res):
                    results.append(res)
                    if res.get("ok") and dev.id in by_id:
                        cur_fw = dict((dev.extra or {}).get("fw") or {})
                        cur_fw["updating"] = True
                        updated, _ = await self.store.update_runtime_state(
                            dev.id, extra={"fw": cur_fw}, persist=True
                        )
                        if updated:
                            await self.ws_bridge.broadcast(
                                {"type": "device_update", "device": updated.model_dump(mode="json")}
                            )
                if i + 2 < len(selected):
                    await asyncio.sleep(1.5)

            started = sum(1 for r in results if r.get("ok"))
            failed = len(results) - started
            return {
                "ok": failed == 0,
                "started": started,
                "failed": failed,
                "results": results,
            }
        finally:
            if owns:
                await sess.close()

    async def _control_blu_trv_target_temp(
        self, device: Device, *, target_temp: float
    ) -> Device | None:
        return await self.control_device(
            device,
            DeviceControlRequest(action="climate_temperature", temperature=float(target_temp)),
        )

    def set_recorder(self, recorder: Any) -> None:
        """Attach CameraRecorderManager so Caretaker can inspect garage recording timestamps."""
        self.caretaker.recorder = recorder

    async def recompute_door_polarities(self) -> None:
        """Re-apply configured magnet contact inversion to cached garage door sensors immediately."""
        devices = await self.store.list_devices()
        for dev in devices:
            ex = dev.extra or {}
            if ex.get("door_sensor_present") and "door_sensor_raw" in ex:
                raw_val = bool(ex["door_sensor_raw"])
                door_open = compute_door_open(
                    raw_val, invert=self.caretaker.is_door_inverted(dev.id)
                )
                patch: dict[str, Any] = {"door_open": door_open}
                if ex.get("door_open") != door_open or not ex.get("door_state_changed_at"):
                    patch["door_state_changed_at"] = utc_now_iso()
                updated, changed = await self.store.update_runtime_state(
                    dev.id, extra=patch, persist=True
                )
                if updated and changed:
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": updated.model_dump(mode="json")}
                    )

    async def _caretaker_loop(self) -> None:
        """Periodic deterministic house watchdog and daily report scheduler."""
        await asyncio.sleep(8.0)
        while self._running:
            try:
                await self.caretaker.run_check(
                    session=self._http_session,
                    allow_actions=True,
                    ha_states=self._last_ha_states or None,
                    shelly_firmware=self.latest_shelly_firmware,
                    energy=self.latest_energy,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Hausmeister-Loop Fehler: %s", exc)
            if self.caretaker.is_notstrom_fast_poll():
                await asyncio.sleep(20)
            else:
                interval_s = int(
                    (self.caretaker.persistence.config or {}).get("check_interval_s", 60)
                )
                await asyncio.sleep(max(30, min(600, interval_s)))

