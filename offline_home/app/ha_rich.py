"""Discovery and live telemetry extraction for rich Home Assistant devices (Wallbox, Climate, Powerstation, Printer, Router)."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Any

from .room_inference import infer_room_from_name
from .storage import Device


def _parse_iso_ts(val: Any) -> float | None:
    if not val or val in ("unknown", "unavailable", ""):
        return None
    try:
        s = str(val).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s).timestamp()
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or val in ("unknown", "unavailable", ""):
        return None
    try:
        return round(float(val), 1)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    f = _safe_float(val)
    return int(round(f)) if f is not None else None


def _to_kwh(val: Any, unit: str | None) -> float | None:
    f = _safe_float(val)
    if f is None:
        return None
    u = (unit or "").strip().lower()
    if u == "wh":
        return round(f / 1000.0, 2)
    return round(f, 2)


def _find_state(
    state_map: dict[str, dict[str, Any]], *candidates: str
) -> dict[str, Any] | None:
    for eid in candidates:
        st = state_map.get(eid)
        if st is not None:
            return st
    return None


def _find_matching_state(
    states: list[dict[str, Any]],
    domain: str,
    required_substrings: tuple[str, ...],
    exclude_substrings: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    prefix = f"{domain}."
    for st in states:
        eid = str(st.get("entity_id") or "")
        if not eid.startswith(prefix):
            continue
        low = eid.lower()
        if all(sub in low for sub in required_substrings) and not any(
            ex in low for ex in exclude_substrings
        ):
            return st
    return None


def build_rich_ha_devices_from_states(
    states: list[dict[str, Any]],
    area_by_entity: dict[str, str] | None = None,
    services_by_domain: dict[str, set[str]] | None = None,
) -> list[Device]:
    """Build rich HA devices (Wallboxes, Climate/TRVs, Powerstations, WoL PCs) from HA /api/states."""
    areas = area_by_entity or {}
    services = services_by_domain or {}
    state_map: dict[str, dict[str, Any]] = {
        str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)
    }
    discovered: list[Device] = []

    # 1. Fronius Wattpilot Wallboxes (ha_wallbox)
    seen_wallboxes: set[str] = set()
    for st in states:
        eid = str(st.get("entity_id") or "")
        match = re.match(r"^select\.([a-z0-9_]+)_charging_mode$", eid)
        if not match:
            continue
        prefix = match.group(1)
        if prefix in seen_wallboxes:
            continue
        seen_wallboxes.add(prefix)

        mode_attrs = st.get("attributes") or {}
        mode_val = str(st.get("state") or "Default")
        modes = [str(m) for m in (mode_attrs.get("options") or ["Default", "Eco", "Next Trip"])]

        start_btn = f"button.{prefix}_start_charging"
        stop_btn = f"button.{prefix}_stop_charging"
        force_btn = f"button.{prefix}_start_charging_force"
        phase_sel = f"select.{prefix}_phase_switch"
        current_num = f"number.{prefix}_max_charging_current"
        next_trip_num = f"number.{prefix}_next_trip_charging"
        pv_sw = f"switch.{prefix}_pv_surplus"
        boost_sw = f"switch.{prefix}_boost"

        power_st = _find_state(
            state_map,
            f"sensor.{prefix}_charging_power",
            f"sensor.{prefix}_live_leistung",
        )
        power_w = _safe_float(power_st.get("state")) if power_st else 0.0

        car_state_st = _find_state(state_map, f"sensor.{prefix}_carstate")
        car_conn_st = _find_state(state_map, f"sensor.{prefix}_carconnected")
        temp_st = _find_state(state_map, f"sensor.{prefix}_charger_temp")

        # Prefer the Wattpilot's real hardware counters (connection_charged / totally_charged)
        # over Home Assistant Riemann-sum/utility_meter helpers which can drift across router reboots.
        session_st = _find_state(state_map, f"sensor.{prefix}_connection_charged") or _find_matching_state(
            states, "sensor", (prefix, "connection_charged")
        )
        day_fallback_st = _find_matching_state(states, "sensor", (prefix, "energie_heute"))
        total_st = _find_state(state_map, f"sensor.{prefix}_totally_charged") or _find_matching_state(
            states, "sensor", (prefix, "energie_gesamt")
        )

        session_kwh = (
            _to_kwh(
                session_st.get("state"),
                (session_st.get("attributes") or {}).get("unit_of_measurement"),
            )
            if session_st
            else (
                _to_kwh(
                    day_fallback_st.get("state"),
                    (day_fallback_st.get("attributes") or {}).get("unit_of_measurement"),
                )
                if day_fallback_st
                else None
            )
        )
        total_kwh = (
            _to_kwh(
                total_st.get("state"),
                (total_st.get("attributes") or {}).get("unit_of_measurement"),
            )
            if total_st
            else None
        )

        phase_st = state_map.get(phase_sel) or {}
        current_st = state_map.get(current_num) or {}
        next_trip_st = state_map.get(next_trip_num) or {}
        pv_st = state_map.get(pv_sw) or {}
        boost_st = state_map.get(boost_sw) or {}

        next_trip_kwh = (
            _to_kwh(
                next_trip_st.get("state"),
                (next_trip_st.get("attributes") or {}).get("unit_of_measurement") or "Wh",
            )
            if next_trip_st
            else None
        )

        car_state = str((car_state_st or {}).get("state") or "Idle")
        car_connected = str((car_conn_st or {}).get("state") or "")
        is_car_connected = (
            car_connected.strip().lower() not in ("", "no car", "unknown", "unavailable")
            or car_state.strip().lower() not in ("", "idle", "no car", "unknown", "unavailable")
        )
        is_charging = bool((power_w or 0.0) > 50.0 or car_state.lower() == "charging")
        day_kwh = session_kwh if is_car_connected else 0.0

        # Clean German display name ("Wattpilot 1", "Wattpilot 2", ...)
        pretty_name = prefix.replace("_", " ").strip().title()
        room = (
            areas.get(eid)
            or areas.get(start_btn)
            or infer_room_from_name(pretty_name, vendor="Fronius", device_type="ha_wallbox")
            or "Garage"
        )

        entities_map: dict[str, str] = {"charging_mode": eid}
        for key, candidate_eid in (
            ("start", start_btn),
            ("stop", stop_btn),
            ("force", force_btn),
            ("phase_switch", phase_sel),
            ("max_current", current_num),
            ("next_trip_charging", next_trip_num),
            ("pv_surplus", pv_sw),
            ("boost", boost_sw),
        ):
            if candidate_eid in state_map:
                entities_map[key] = candidate_eid

        wb_extra: dict[str, Any] = {
            "car_state": car_state,
            "car_connected": car_connected,
            "car_connected_bool": is_car_connected,
            "mode": mode_val,
            "modes": modes,
            "phase_mode": str(phase_st.get("state") or "Auto"),
            "phase_modes": [
                str(o)
                for o in ((phase_st.get("attributes") or {}).get("options") or ["Auto", "1 Phase", "3 Phases"])
            ],
            "max_current_a": _safe_int(current_st.get("state")) or 16,
            "min_current_a": _safe_int((current_st.get("attributes") or {}).get("min")) or 6,
            "max_current_limit_a": _safe_int((current_st.get("attributes") or {}).get("max")) or 16,
            "pv_surplus": pv_st.get("state") == "on",
            "boost": boost_st.get("state") == "on",
            "session_kwh": session_kwh,
            "day_kwh": day_kwh,
            "total_kwh": total_kwh,
            "charger_temp_c": _safe_float((temp_st or {}).get("state")),
            "entities": entities_map,
        }
        if next_trip_kwh is not None:
            wb_extra["next_trip_kwh"] = round(next_trip_kwh, 1)

        discovered.append(
            Device(
                id=f"ha_wallbox:{prefix}",
                ip="",
                vendor="Fronius",
                type="ha_wallbox",
                name=pretty_name,
                room=room,
                visible=True,
                is_on=is_charging,
                power_w=power_w if power_w is not None else 0.0,
                model="Wattpilot",
                ha_entity_id=eid,
                capabilities=["wallbox"],
                extra=wb_extra,
                online=st.get("state") not in ("unavailable",),
            )
        )

    # 2. Climate / Heat Pumps / TRVs (ha_climate)
    for st in states:
        eid = str(st.get("entity_id") or "")
        if not eid.startswith("climate."):
            continue
        attrs = st.get("attributes") or {}
        obj_id = eid.split(".", 1)[1]
        friendly = str(attrs.get("friendly_name") or obj_id.replace("_", " ").title()).strip()
        hvac_mode = str(st.get("state") or "off")
        hvac_modes = [str(m) for m in (attrs.get("hvac_modes") or ["heat"])]
        cur_temp = _safe_float(attrs.get("current_temperature"))
        target_temp = _safe_float(attrs.get("temperature"))
        min_temp = _safe_float(attrs.get("min_temp")) or 5.0
        max_temp = _safe_float(attrs.get("max_temp")) or 30.0
        raw_step = _safe_float(attrs.get("target_temp_step"))
        temp_step = max(0.5, raw_step) if raw_step is not None else 0.5
        preset_mode = str(attrs.get("preset_mode") or "")
        active_program = str(attrs.get("active_vicare_program") or "")

        caps = ["climate"]
        extra: dict[str, Any] = {
            "hvac_mode": hvac_mode,
            "hvac_modes": hvac_modes,
            "current_temp": cur_temp,
            "target_temp": target_temp,
            "min_temp": min_temp,
            "max_temp": max_temp,
            "temp_step": temp_step,
            "entities": {"climate": eid},
        }
        if preset_mode:
            extra["preset_mode"] = preset_mode
        if active_program:
            extra["active_program"] = active_program
        vendor = "Heizung"
        model = "Thermostat"

        # Shelly BLU TRV enrichment
        if "shellyblutrv" in obj_id.lower() or "trv" in obj_id.lower():
            vendor = "Shelly"
            model = "Shelly BLU TRV"
            valve_st = state_map.get(f"sensor.{obj_id}_valve_position")
            batt_st = state_map.get(f"sensor.{obj_id}_battery")
            if valve_st:
                extra["valve_pct"] = _safe_int(valve_st.get("state"))
            if batt_st:
                extra["battery_pct"] = _safe_int(batt_st.get("state"))

        # Viessmann Vitocal / Heat pump enrichment (Water Heater + Outdoor/Flow/Return Temp + Boost)
        if "vitocal" in obj_id.lower() or "viessmann" in friendly.lower():
            vendor = "Viessmann"
            model = "E3 Vitocal 16"
            ww_st = _find_matching_state(states, "water_heater", ("vitocal",)) or _find_matching_state(
                states, "water_heater", ("warmwasser",)
            )
            ww_num = _find_matching_state(states, "number", ("vitocal", "ww_temperatur"))
            ww_boost = _find_matching_state(
                states, "button", ("vitocal", "aufladung")
            ) or _find_matching_state(states, "button", ("vitocal", "einmalige", "aktivieren"))
            ww_mode = _find_matching_state(states, "select", ("vitocal", "warmwasser_betriebsart"))
            outdoor_st = _find_matching_state(states, "sensor", ("vitocal", "aussentemperatur"))
            # Match main heating circuit Vorlauftemperatur (avoid Kessel / Primärkreis / Sekundärkreis)
            flow_st = _find_matching_state(
                states,
                "sensor",
                ("vitocal", "vorlauftemperatur"),
                exclude_substrings=("kessel", "primarkreis", "sekundarkreis"),
            ) or _find_matching_state(states, "sensor", ("vitocal", "vorlauftemperatur"))
            return_st = _find_matching_state(
                states, "sensor", ("vitocal", "rucklauftemperatur")
            ) or _find_matching_state(states, "sensor", ("vitocal", "ruecklauftemperatur"))
            room_temp_st = _find_matching_state(
                states, "sensor", ("vitocal", "raumtemperatur")
            ) or _find_matching_state(states, "sensor", ("vitocal", "room_temperature"))
            if ww_st or ww_num or ww_boost:
                caps.append("water_heater")
            if ww_st:
                ww_attrs = ww_st.get("attributes") or {}
                extra["ww_current_temp"] = _safe_float(ww_attrs.get("current_temperature"))
                extra["ww_target_temp"] = _safe_float(ww_attrs.get("temperature"))
                extra["entities"]["water_heater"] = ww_st["entity_id"]
            if ww_num:
                if extra.get("ww_target_temp") is None:
                    extra["ww_target_temp"] = _safe_float(ww_num.get("state"))
                extra["entities"]["ww_temperature"] = ww_num["entity_id"]
            if ww_boost:
                extra["entities"]["ww_boost"] = ww_boost["entity_id"]
            if ww_mode:
                extra["ww_mode"] = str(ww_mode.get("state") or "")
                extra["ww_modes"] = [
                    str(o) for o in ((ww_mode.get("attributes") or {}).get("options") or [])
                ]
                extra["entities"]["ww_mode"] = ww_mode["entity_id"]
            if outdoor_st:
                extra["outdoor_temp"] = _safe_float(outdoor_st.get("state"))
            if flow_st:
                extra["flow_temp"] = _safe_float(flow_st.get("state"))
            if return_st:
                extra["return_temp"] = _safe_float(return_st.get("state"))
            # ViCare exposes heating-circuit Vorlauftemperatur (e.g. 32.3 °C) as climate.current_temperature
            # when no dedicated room thermostat (Vitotrol) is installed. Do not report flow temp as room temp!
            room_temp_val = _safe_float(room_temp_st.get("state")) if room_temp_st else None
            if room_temp_val is not None:
                extra["current_temp"] = room_temp_val
            else:
                if extra.get("flow_temp") is None and cur_temp is not None:
                    extra["flow_temp"] = cur_temp
                extra["current_temp"] = None
                extra["current_temp_is_flow"] = True

        room = (
            areas.get(eid)
            or infer_room_from_name(friendly, vendor=vendor, device_type="ha_climate")
            or ("Heizungskeller" if vendor == "Viessmann" else "")
        )

        discovered.append(
            Device(
                id=f"ha_climate:{eid}",
                ip="",
                vendor=vendor,
                type="ha_climate",
                name=friendly,
                room=room,
                visible=True,
                is_on=hvac_mode not in ("off", "unavailable", "unknown"),
                model=model,
                ha_entity_id=eid,
                capabilities=sorted(set(caps)),
                extra=extra,
                online=st.get("state") not in ("unavailable",),
            )
        )

    # 3. Powerstations (Bluetti Elite 200 V2, etc.) -> ha_powerstation
    seen_ps: set[str] = set()
    for st in states:
        eid = str(st.get("entity_id") or "")
        match = re.match(r"^switch\.([a-z0-9_]+)_ac$", eid)
        if not match:
            continue
        prefix = match.group(1)
        batt_st = state_map.get(f"sensor.{prefix}_battery_level")
        if batt_st is None or prefix in seen_ps:
            continue
        seen_ps.add(prefix)

        dc_eid = f"switch.{prefix}_dc"
        mode_eid = f"select.{prefix}_working_mode"
        ac_pwr_st = state_map.get(f"sensor.{prefix}_alternating_current_out_power")
        dc_pwr_st = state_map.get(f"sensor.{prefix}_direct_current_out_power")
        pv_pwr_st = state_map.get(f"sensor.{prefix}_photovoltaics_input_power")
        grid_pwr_st = state_map.get(f"sensor.{prefix}_grid_input_power")
        rem_st = state_map.get(f"sensor.{prefix}_battery_time_in_minutes")
        day_st = _find_matching_state(states, "sensor", (prefix, "energie_tag"))

        ac_on = st.get("state") == "on"
        dc_on = (state_map.get(dc_eid) or {}).get("state") == "on"
        ac_w = _safe_float((ac_pwr_st or {}).get("state")) or 0.0
        dc_w = _safe_float((dc_pwr_st or {}).get("state")) or 0.0
        pv_w = _safe_float((pv_pwr_st or {}).get("state")) or 0.0
        grid_w = _safe_float((grid_pwr_st or {}).get("state")) or 0.0
        soc_pct = _safe_int(batt_st.get("state"))
        rem_min = _safe_int((rem_st or {}).get("state"))
        day_wh = _safe_float((day_st or {}).get("state"))

        mode_st = state_map.get(mode_eid) or {}
        working_mode = str(mode_st.get("state") or "")
        working_modes = [
            str(o) for o in ((mode_st.get("attributes") or {}).get("options") or [])
        ]

        friendly_base = (
            "Bluetti Elite 200 V2"
            if "elite_200" in prefix
            else prefix.replace("_", " ").strip().title()
        )
        room = areas.get(eid) or areas.get(batt_st["entity_id"]) or "Heizungskeller"

        entities_map = {"ac": eid}
        if dc_eid in state_map:
            entities_map["dc"] = dc_eid
        if mode_eid in state_map:
            entities_map["working_mode"] = mode_eid

        discovered.append(
            Device(
                id=f"ha_powerstation:{prefix}",
                ip="",
                vendor="Bluetti",
                type="ha_powerstation",
                name=friendly_base,
                room=room,
                visible=True,
                is_on=ac_on or dc_on,
                power_w=round(ac_w + dc_w, 1),
                model="Elite 200 V2" if "elite_200" in prefix else "Powerstation",
                ha_entity_id=eid,
                capabilities=["powerstation"],
                extra={
                    "soc_pct": soc_pct,
                    "ac_on": ac_on,
                    "dc_on": dc_on,
                    "ac_power_w": ac_w,
                    "dc_power_w": dc_w,
                    "pv_in_w": pv_w,
                    "grid_in_w": grid_w,
                    "remaining_min": rem_min,
                    "day_wh": day_wh,
                    "working_mode": working_mode,
                    "working_modes": working_modes,
                    "entities": entities_map,
                },
                online=batt_st.get("state") not in ("unavailable",),
            )
        )

    # 4. Wake-on-LAN Computers / PCs (e.g. switch.keller_pc + button.keller_pc_standby / shutdown) -> ha_pc
    seen_pcs: set[str] = set()
    rest_svcs = services.get("rest_command") or set()
    shell_svcs = services.get("shell_command") or set()
    script_svcs = services.get("script") or set()

    for st in states:
        eid = str(st.get("entity_id") or "")
        if not eid.startswith("switch."):
            continue
        obj_id = eid.split(".", 1)[1]
        if obj_id in seen_pcs or obj_id.endswith("_internetzugang"):
            continue

        standby_btn = _find_state(
            state_map,
            f"button.{obj_id}_standby",
            f"button.{obj_id}_sleep",
            f"button.{obj_id}_ruhezustand",
            f"button.{obj_id}_suspend",
        )
        shutdown_btn = _find_state(
            state_map,
            f"button.{obj_id}_shutdown",
            f"button.{obj_id}_herunterfahren",
            f"button.{obj_id}_power_off",
            f"button.{obj_id}_ausschalten",
        )

        standby_svc: str | None = None
        for dom_name, dom_set in (("rest_command", rest_svcs), ("shell_command", shell_svcs), ("script", script_svcs)):
            for suffix in ("standby", "sleep", "ruhezustand", "suspend"):
                cand_svc = f"{obj_id}_{suffix}"
                if cand_svc in dom_set:
                    standby_svc = f"{dom_name}.{cand_svc}"
                    break
            if standby_svc:
                break

        shutdown_svc: str | None = None
        for dom_name, dom_set in (("rest_command", rest_svcs), ("shell_command", shell_svcs), ("script", script_svcs)):
            for suffix in ("shutdown", "herunterfahren", "power_off", "poweroff", "ausschalten"):
                cand_svc = f"{obj_id}_{suffix}"
                if cand_svc in dom_set:
                    shutdown_svc = f"{dom_name}.{cand_svc}"
                    break
            if shutdown_svc:
                break

        if not (standby_btn or shutdown_btn or standby_svc or shutdown_svc):
            continue

        seen_pcs.add(obj_id)
        attrs = st.get("attributes") or {}
        raw_name = str(attrs.get("friendly_name") or obj_id.replace("_", " ").title()).strip()
        # Clean hyphenated "Keller-PC" -> "Keller PC"
        clean_name = re.sub(r"\bKeller-PC\b", "Keller PC", raw_name, flags=re.IGNORECASE)

        default_room = "Partykeller" if "keller_pc" in obj_id.lower() or "keller pc" in clean_name.lower() else ""
        room = (
            areas.get(eid)
            or (areas.get(standby_btn["entity_id"]) if standby_btn else "")
            or default_room
            or infer_room_from_name(clean_name, device_type="ha_pc")
            or "Partykeller"
        )

        entities_map: dict[str, str] = {"switch": eid}
        caps = ["pc"]
        if standby_btn:
            entities_map["standby_button"] = standby_btn["entity_id"]
            caps.append("pc_standby")
        elif standby_svc:
            entities_map["standby_service"] = standby_svc
            caps.append("pc_standby")

        if shutdown_btn:
            entities_map["shutdown_button"] = shutdown_btn["entity_id"]
            caps.append("pc_shutdown")
        elif shutdown_svc:
            entities_map["shutdown_service"] = shutdown_svc
            caps.append("pc_shutdown")

        is_pc_on = st.get("state") == "on"
        status_st = _find_state(
            state_map,
            f"sensor.{obj_id}_status",
            f"sensor.{obj_id}_state",
            f"input_select.{obj_id}_status",
        )
        pc_state = "on" if is_pc_on else "off"
        if not is_pc_on:
            explicit_val = str((status_st or {}).get("state") or "").strip().lower()
            if explicit_val in ("standby", "sleep", "suspended", "ruhezustand"):
                pc_state = "standby"
            elif explicit_val in ("off", "aus", "shutdown", "heruntergefahren"):
                pc_state = "off"
            else:
                sb_ts = _parse_iso_ts((standby_btn or {}).get("state"))
                sd_ts = _parse_iso_ts((shutdown_btn or {}).get("state"))
                sw_ts = _parse_iso_ts(st.get("last_changed"))
                if sb_ts is not None:
                    newer_than_shutdown = sd_ts is None or sb_ts > sd_ts
                    near_switch_off = sw_ts is None or (-15.0 <= (sw_ts - sb_ts) <= 180.0)
                    if newer_than_shutdown and near_switch_off:
                        pc_state = "standby"

        discovered.append(
            Device(
                id=f"ha_pc:{obj_id}",
                ip="",
                vendor="Wake-on-LAN",
                type="ha_pc",
                name=clean_name,
                room=room,
                visible=True,
                is_on=is_pc_on,
                model="PC (Wake-on-LAN)",
                ha_entity_id=eid,
                capabilities=caps,
                extra={
                    "pc_state": pc_state,
                    "has_standby": "pc_standby" in caps,
                    "has_shutdown": "pc_shutdown" in caps,
                    "entities": entities_map,
                },
                online=st.get("state") not in ("unavailable",),
            )
        )

    return discovered


def build_web_enrichments_from_states(
    states: list[dict[str, Any]],
    existing_devices: list[Device],
) -> dict[str, tuple[list[str], dict[str, Any]]]:
    """Attach HA ink levels (Epson) & Guest Wi-Fi controls (FRITZ!Box) onto existing web tiles."""
    enrichments: dict[str, tuple[list[str], dict[str, Any]]] = {}

    # 1. Epson Printer Ink Levels
    ink_black = _find_matching_state(states, "sensor", ("epson", "black"))
    ink_cyan = _find_matching_state(states, "sensor", ("epson", "cyan"))
    ink_magenta = _find_matching_state(states, "sensor", ("epson", "magenta"))
    ink_yellow = _find_matching_state(states, "sensor", ("epson", "yellow"))
    printer_status = _find_matching_state(
        states, "sensor", ("epson", "printer_status")
    ) or _find_matching_state(states, "sensor", ("epson_et_",), ("ink",))
    total_pages = _find_matching_state(states, "sensor", ("epson", "total_pages"))

    if any(x is not None for x in (ink_black, ink_cyan, ink_magenta, ink_yellow)):
        ink_extra: dict[str, Any] = {
            "ink_black": _safe_int(ink_black.get("state")) if ink_black else None,
            "ink_cyan": _safe_int(ink_cyan.get("state")) if ink_cyan else None,
            "ink_magenta": _safe_int(ink_magenta.get("state")) if ink_magenta else None,
            "ink_yellow": _safe_int(ink_yellow.get("state")) if ink_yellow else None,
            "printer_status": str(printer_status.get("state") or "Bereit")
            if printer_status
            else "Bereit",
            "total_pages": _safe_int(total_pages.get("state")) if total_pages else None,
        }
        for dev in existing_devices:
            if "epson" in (dev.name or "").lower() or "epson" in (dev.vendor or "").lower():
                enrichments[dev.id] = (["printer_ink"], ink_extra)
                break

    # 2. FRITZ!Box Guest Wi-Fi & Main Wi-Fi
    guest_sw = _find_matching_state(states, "switch", ("fritz_box", "gast")) or _find_matching_state(
        states, "switch", ("fritz", "guest")
    )
    wifi24_sw = _find_matching_state(states, "switch", ("fritz_box", "2_4ghz"))
    wifi5_sw = _find_matching_state(states, "switch", ("fritz_box", "5ghz"))

    if guest_sw is not None:
        router_extra: dict[str, Any] = {
            "guest_wifi_on": guest_sw.get("state") == "on",
            "guest_wifi_entity": guest_sw["entity_id"],
            "wifi_24_on": (wifi24_sw.get("state") == "on") if wifi24_sw else None,
            "wifi_5_on": (wifi5_sw.get("state") == "on") if wifi5_sw else None,
            "entities": {"guest_wifi": guest_sw["entity_id"]},
        }
        # Prefer the main router IP (ends with .1) or name "FRITZ!Box"
        router_dev = next(
            (
                d
                for d in existing_devices
                if d.type == "http_web"
                and (d.ip.endswith(".1") or "fritz!box" in (d.name or "").lower())
            ),
            None,
        )
        if router_dev is not None:
            enrichments[router_dev.id] = (["router_guest_wifi"], router_extra)

    # 3. Fronius GEN24 BYD HVS Tower Diagnosis, Calibration & Quick Controls
    byd_data = extract_byd_fronius_enrichment(states)
    if byd_data is not None:
        for dev in existing_devices:
            if dev.type == "fronius":
                enrichments[dev.id] = (["solar_detail", "byd_diag"], {"byd": byd_data})

    return enrichments


_BYD_DEFAULT_ENTITIES: dict[str, str] = {
    "calibration_active": "input_boolean.byd_kalibrierung_aktiv",
    "calibration_auto": "input_boolean.byd_kalibrierung_auto_monatlich",
    "calibration_status": "input_select.byd_kalibrierung_status",
    "calibration_last": "input_datetime.byd_kalibrierung_letzte",
    "calibration_interval": "input_number.byd_kalibrierung_intervall_tage",
    "discharge_limit_switch": "switch.heizungskeller_gemeinholzer_begrenzung_der_entladeleistung_der_batterie",
    "discharge_limit_number": "number.heizungskeller_gemeinholzer_grenzwert_fur_die_entladeleistung_der_batterie",
    "min_reserve_number": "number.heizungskeller_gemeinholzer_mindestreserve_der_batterie",
}


def _clean_state_str(st: dict[str, Any] | None) -> str | None:
    if not isinstance(st, dict):
        return None
    val = str(st.get("state") or "").strip()
    if not val or val.lower() in ("unknown", "unavailable", "none"):
        return None
    return val


def extract_byd_fronius_enrichment(
    states: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Extract BYD HVS tower telemetry, calibration status & Fronius quick-control states from HA /api/states."""
    state_map: dict[str, dict[str, Any]] = {
        str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)
    }

    # Towers 1 & 2 read-only live status
    towers: list[dict[str, Any]] = []
    for t_num in (1, 2):
        soh = _safe_int((state_map.get(f"sensor.byd_tower_{t_num}_state_of_health") or {}).get("state"))
        soc_diag = _safe_float((state_map.get(f"sensor.byd_tower_{t_num}_soc_diagnosis") or {}).get("state"))
        max_mv = _safe_int((state_map.get(f"sensor.byd_tower_{t_num}_max_cell_voltage_mv") or {}).get("state"))
        min_mv = _safe_int((state_map.get(f"sensor.byd_tower_{t_num}_min_cell_voltage_mv") or {}).get("state"))
        bal_cnt = _safe_int((state_map.get(f"sensor.byd_tower_{t_num}_balancing_count") or {}).get("state"))

        module_deltas: dict[str, int] = {}
        for m_idx in (1, 2, 3, 4):
            m_val = _safe_int(
                (state_map.get(f"sensor.byd_t{t_num}_modul_{m_idx}_spannungs_delta") or {}).get("state")
            )
            if m_val is not None:
                module_deltas[f"m{m_idx}"] = m_val

        if any(v is not None for v in (soh, soc_diag, max_mv, min_mv, bal_cnt)) or module_deltas:
            tower_entry: dict[str, Any] = {"tower": t_num}
            if soh is not None:
                tower_entry["soh_pct"] = soh
            if soc_diag is not None:
                tower_entry["soc_diag_pct"] = soc_diag
            if max_mv is not None:
                tower_entry["max_cell_mv"] = max_mv
            if min_mv is not None:
                tower_entry["min_cell_mv"] = min_mv
            if max_mv is not None and min_mv is not None:
                tower_entry["cell_delta_mv"] = max_mv - min_mv
            if bal_cnt is not None:
                tower_entry["balancing_count"] = bal_cnt
            if module_deltas:
                tower_entry["module_deltas_mv"] = module_deltas
            towers.append(tower_entry)

    err_num = _safe_int((state_map.get("sensor.byd_error_number") or {}).get("state"))
    err_str = _clean_state_str(state_map.get("sensor.byd_error_string"))

    # Calibration status & toggles
    cal_active_st = state_map.get(_BYD_DEFAULT_ENTITIES["calibration_active"])
    cal_auto_st = state_map.get(_BYD_DEFAULT_ENTITIES["calibration_auto"])
    cal_status_st = state_map.get(_BYD_DEFAULT_ENTITIES["calibration_status"])
    cal_last_st = state_map.get(_BYD_DEFAULT_ENTITIES["calibration_last"])
    cal_interval_st = state_map.get(_BYD_DEFAULT_ENTITIES["calibration_interval"])

    calibration: dict[str, Any] = {}
    if cal_active_st is not None:
        calibration["active"] = cal_active_st.get("state") == "on"
    if cal_auto_st is not None:
        calibration["auto_monthly"] = cal_auto_st.get("state") == "on"
    cal_status_str = _clean_state_str(cal_status_st)
    if cal_status_str is not None:
        calibration["status"] = cal_status_str
    cal_last_str = _clean_state_str(cal_last_st)
    if cal_last_str is not None:
        calibration["last_full_charge"] = cal_last_str
    cal_interval = _safe_int((cal_interval_st or {}).get("state"))
    if cal_interval is not None:
        calibration["interval_days"] = cal_interval

    # Fronius battery quick controls (discharge block + minimum reserve)
    dis_sw_st = state_map.get(_BYD_DEFAULT_ENTITIES["discharge_limit_switch"])
    dis_num_st = state_map.get(_BYD_DEFAULT_ENTITIES["discharge_limit_number"])
    res_num_st = state_map.get(_BYD_DEFAULT_ENTITIES["min_reserve_number"])

    controls: dict[str, Any] = {}
    if dis_sw_st is not None or dis_num_st is not None:
        dis_on = (dis_sw_st or {}).get("state") == "on"
        dis_pct = _safe_float((dis_num_st or {}).get("state"))
        controls["discharge_limit_on"] = dis_on
        if dis_pct is not None:
            controls["discharge_limit_pct"] = dis_pct
        # Entladesperre (Akku halten) is active when discharge limit switch is ON and limit is 0 %
        # (negative values like -15 % indicate forced grid charging during calibration)
        controls["discharge_block_active"] = bool(
            dis_on and dis_pct is not None and abs(dis_pct) <= 0.1
        )
    if res_num_st is not None:
        res_pct = _safe_int(res_num_st.get("state"))
        if res_pct is not None:
            controls["min_reserve_pct"] = res_pct

    if not towers and err_num is None and err_str is None and not calibration and not controls:
        return None

    entities_map = {
        key: eid for key, eid in _BYD_DEFAULT_ENTITIES.items() if eid in state_map
    }

    byd_payload: dict[str, Any] = {
        "towers": towers,
        "entities": entities_map,
    }
    if err_num is not None:
        byd_payload["error_number"] = err_num
    if err_str is not None:
        byd_payload["error_string"] = err_str
    if calibration:
        byd_payload["calibration"] = calibration
    if controls:
        byd_payload["controls"] = controls

    return byd_payload

