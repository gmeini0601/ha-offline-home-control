"""Discovery and live telemetry extraction for rich Home Assistant devices (Wallbox, Climate, Powerstation, Printer, Router)."""

from __future__ import annotations

from datetime import datetime, timezone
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
            extra["is_blu_trv"] = True
            valve_st = state_map.get(f"sensor.{obj_id}_valve_position")
            batt_st = state_map.get(f"sensor.{obj_id}_battery")
            rssi_st = state_map.get(f"sensor.{obj_id}_signal_strength")
            ext_temp_st = state_map.get(f"number.{obj_id}_external_temperature")
            cal_prob_st = state_map.get(f"binary_sensor.{obj_id}_calibration")
            if valve_st:
                extra["valve_pct"] = _safe_int(valve_st.get("state"))
            if batt_st:
                extra["battery_pct"] = _safe_int(batt_st.get("state"))
            if rssi_st:
                extra["rssi"] = _safe_int(rssi_st.get("state"))
            if ext_temp_st:
                ext_t = _safe_float(ext_temp_st.get("state"))
                if ext_t is not None:
                    extra["external_temp_c"] = round(ext_t, 1)
            if cal_prob_st:
                extra["calibration_problem"] = str(cal_prob_st.get("state") or "").lower() == "on"
            if f"button.{obj_id}_calibrate" in state_map:
                extra["entities"]["calibrate"] = f"button.{obj_id}_calibrate"

            # Link room-matching BTHome / BLU sensors & HA automations
            from .shelly_blu import extract_ha_blu_sensors

            hay_trv = f"{friendly} {obj_id}".lower()
            room_tokens: list[str] = []
            if any(k in hay_trv for k in ("partykeller", "kellerbar", "2763")):
                room_tokens = ["partykeller", "kellerbar", "bar"]
            elif any(k in hay_trv for k in ("toilette", "wc", "7d37")):
                room_tokens = ["toilette", "wc"]
            else:
                # Generic fallback: match significant words from friendly name
                room_tokens = [
                    w
                    for w in re.findall(r"[a-zäöüß]{4,}", friendly.lower())
                    if w not in ("heizkörper", "heizkorper", "thermostat", "shelly", "blutrv")
                ]

            if room_tokens:
                linked_sensors: list[dict[str, Any]] = []
                for bs in extract_ha_blu_sensors(states):
                    bs_name_l = str(bs.get("name") or "").lower()
                    if any(tok in bs_name_l for tok in room_tokens):
                        # Only link climate (H&T) or window/door sensors (skip motion sensors unless relevant)
                        if bs.get("temp_c") is not None or bs.get("window_open") is not None:
                            linked_sensors.append(bs)
                if linked_sensors:
                    extra["linked_sensors"] = linked_sensors
                    for ls in linked_sensors:
                        if ls.get("window_open") is not None:
                            extra["window_open"] = bool(ls["window_open"])
                            extra["window_sensor_name"] = ls.get("name")
                        if ls.get("temp_c") is not None:
                            extra["linked_temp_c"] = ls.get("temp_c")
                            extra["linked_humidity_pct"] = ls.get("humidity_pct")
                            extra["linked_temp_sensor_name"] = ls.get("name")

                linked_autos: list[dict[str, Any]] = []
                for ast in states:
                    aeid = str(ast.get("entity_id") or "")
                    if not aeid.startswith("automation."):
                        continue
                    aattrs = ast.get("attributes") or {}
                    afn = str(aattrs.get("friendly_name") or aeid)
                    ahay = f"{aeid} {afn}".lower()
                    if any(tok in ahay for tok in room_tokens) and any(
                        hk in ahay for hk in ("trv", "heizk", "thermostat", "fenster", "temperatur")
                    ):
                        linked_autos.append(
                            {
                                "entity_id": aeid,
                                "name": afn,
                                "enabled": str(ast.get("state") or "").lower() == "on",
                            }
                        )
                if linked_autos:
                    extra["linked_automations"] = linked_autos

        # Viessmann Vitocal / Heat pump enrichment (Water Heater + Live Telemetry + Setpoints + Curve)
        climate_power_w: float | None = None
        if "vitocal" in obj_id.lower() or "viessmann" in friendly.lower():
            vendor = "Viessmann"
            model = "E3 Vitocal 16"
            preset_modes = [str(m) for m in (attrs.get("preset_modes") or [])]
            if preset_modes:
                extra["preset_modes"] = preset_modes

            ww_st = _find_matching_state(states, "water_heater", ("vitocal",)) or _find_matching_state(
                states, "water_heater", ("warmwasser",)
            )
            ww_num = _find_matching_state(states, "number", ("vitocal", "ww_temperatur"))
            ww_boost = _find_matching_state(
                states, "button", ("vitocal", "aufladung")
            ) or _find_matching_state(states, "button", ("vitocal", "einmalige", "aktivieren"))
            ww_boost_stop = _find_matching_state(
                states, "button", ("vitocal", "einmalige", "deaktivieren")
            )
            ww_boost_bin = _find_matching_state(
                states, "binary_sensor", ("vitocal", "einmalige_ladung")
            )
            ww_mode = _find_matching_state(states, "select", ("vitocal", "warmwasser_betriebsart"))
            op_mode = _find_matching_state(
                states, "select", ("vitocal", "betriebsart"), exclude_substrings=("warmwasser",)
            )
            ww_temp_st = _find_matching_state(states, "sensor", ("vitocal", "ww_speichertemperatur"))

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
            buffer_st = _find_matching_state(states, "sensor", ("vitocal", "puffertemperatur"))
            room_temp_st = _find_matching_state(
                states, "sensor", ("vitocal", "raumtemperatur")
            ) or _find_matching_state(states, "sensor", ("vitocal", "room_temperature"))

            # Live operation, compressor, pumps & hydraulics
            comp_bin = _find_matching_state(states, "binary_sensor", ("vitocal", "kompressor"))
            comp_phase_st = _find_matching_state(states, "sensor", ("vitocal", "kompressorphase"))
            circ_pump_bin = _find_matching_state(states, "binary_sensor", ("vitocal", "heizkreisumwalzpumpe"))
            int_pump_pct_st = _find_matching_state(
                states, "sensor", ("vitocal", "modulation_der_internen_pumpe"), exclude_substrings=("soll_",)
            )
            frost_bin = _find_matching_state(states, "binary_sensor", ("vitocal", "frostschutz"))
            pressure_st = _find_matching_state(states, "sensor", ("vitocal", "vorlaufdruck"))
            flow_rate_st = _find_matching_state(states, "sensor", ("vitocal", "volumenstrom"))

            # Power, efficiency (COP / JAZ) & daily energy
            el_power_st = _find_matching_state(
                states, "sensor", ("vitocal", "leistung_positiv")
            ) or _find_matching_state(states, "sensor", ("vitocal", "wechselrichter_leistung"))
            th_power_st = _find_matching_state(states, "sensor", ("vitocal", "thermische_leistung"))
            cop_live_st = _find_matching_state(states, "sensor", ("vitocal", "echter_cop"))
            cop_day_st = _find_matching_state(states, "sensor", ("vitocal", "tages_cop"))
            jaz_total_st = _find_matching_state(
                states,
                "sensor",
                ("vitocal", "saisonale_arbeitszahl"),
                exclude_substrings=("heizung", "warmwasser"),
            )
            jaz_heat_st = _find_matching_state(states, "sensor", ("vitocal", "saisonale_arbeitszahl_heizung"))
            jaz_ww_st = _find_matching_state(states, "sensor", ("vitocal", "saisonale_arbeitszahl_warmwasser"))

            elec_day_st = (
                _find_matching_state(
                    states,
                    "sensor",
                    ("vitocal", "energie_heute"),
                    exclude_substrings=("warme", "waerme", "wärme", "thermisch"),
                )
                or _find_matching_state(states, "sensor", ("vitocal", "strom_tag_lokal"))
                or _find_matching_state(
                    states,
                    "sensor",
                    ("vitocal", "stromverbrauch_heute"),
                    exclude_substrings=("heizung", "ww"),
                )
            )
            elec_heat_day_st = _find_matching_state(states, "sensor", ("vitocal", "heizung_stromverbrauch_heute"))
            elec_ww_day_st = _find_matching_state(states, "sensor", ("vitocal", "ww_stromverbrauch_heute"))
            heat_heat_day_st = _find_matching_state(
                states, "sensor", ("vitocal", "warmeerzeugung_fur_heizung_heute")
            )
            heat_ww_day_st = _find_matching_state(
                states, "sensor", ("vitocal", "warmeerzeugung_fur_warmwasser_heute")
            )
            heat_total_day_st = _find_matching_state(states, "sensor", ("vitocal", "warmeenergie_heute"))

            # Runtime & heating rod
            comp_hours_st = _find_matching_state(states, "sensor", ("vitocal", "kompressorbetriebsstunden"))
            comp_starts_st = _find_matching_state(states, "sensor", ("vitocal", "kompressorstarts"))
            rod_hours_st = _find_matching_state(states, "sensor", ("vitocal", "heizstab_stunden"))
            rod_starts_st = _find_matching_state(states, "sensor", ("vitocal", "heizstab_starts"))

            # 3 temperature levels & heating curve numbers
            num_comfort = _find_matching_state(states, "number", ("vitocal", "komfort_heiztemperatur"))
            num_normal = _find_matching_state(states, "number", ("vitocal", "normale_heiztemperatur"))
            num_reduced = _find_matching_state(states, "number", ("vitocal", "reduzierte_heiztemperatur"))
            num_slope = _find_matching_state(states, "number", ("vitocal", "steigung_der_heizkurve"))
            num_shift = _find_matching_state(states, "number", ("vitocal", "verschiebung_der_heizkurve"))

            if ww_st or ww_num or ww_boost:
                caps.append("water_heater")
            if ww_st:
                ww_attrs = ww_st.get("attributes") or {}
                extra["ww_current_temp"] = _safe_float(ww_attrs.get("current_temperature"))
                extra["ww_target_temp"] = _safe_float(ww_attrs.get("temperature"))
                extra["entities"]["water_heater"] = ww_st["entity_id"]
            if ww_temp_st and extra.get("ww_current_temp") is None:
                extra["ww_current_temp"] = _safe_float(ww_temp_st.get("state"))
            if ww_num:
                if extra.get("ww_target_temp") is None:
                    extra["ww_target_temp"] = _safe_float(ww_num.get("state"))
                extra["entities"]["ww_temperature"] = ww_num["entity_id"]
            if ww_boost:
                extra["entities"]["ww_boost"] = ww_boost["entity_id"]
            if ww_boost_stop:
                extra["entities"]["ww_boost_stop"] = ww_boost_stop["entity_id"]
            if ww_boost_bin:
                extra["ww_boost_active"] = ww_boost_bin.get("state") == "on"
            if ww_mode:
                extra["ww_mode"] = str(ww_mode.get("state") or "")
                extra["ww_modes"] = [
                    str(o) for o in ((ww_mode.get("attributes") or {}).get("options") or [])
                ]
                extra["entities"]["ww_mode"] = ww_mode["entity_id"]
            if op_mode:
                extra["operating_mode"] = str(op_mode.get("state") or "")
                extra["operating_modes"] = [
                    str(o) for o in ((op_mode.get("attributes") or {}).get("options") or [])
                ]
                extra["entities"]["operating_mode"] = op_mode["entity_id"]

            if outdoor_st:
                extra["outdoor_temp"] = _safe_float(outdoor_st.get("state"))
            if flow_st:
                extra["flow_temp"] = _safe_float(flow_st.get("state"))
            if return_st:
                extra["return_temp"] = _safe_float(return_st.get("state"))
            if buffer_st:
                extra["buffer_temp"] = _safe_float(buffer_st.get("state"))

            if comp_bin:
                extra["compressor_on"] = comp_bin.get("state") == "on"
            if comp_phase_st:
                phase_s = _clean_state_str(comp_phase_st)
                if phase_s:
                    extra["compressor_phase"] = phase_s
            if circ_pump_bin:
                extra["circ_pump_on"] = circ_pump_bin.get("state") == "on"
            if int_pump_pct_st:
                extra["internal_pump_pct"] = _safe_int(int_pump_pct_st.get("state"))
            if frost_bin:
                extra["frost_protection"] = frost_bin.get("state") == "on"
            if pressure_st:
                extra["system_pressure_bar"] = _safe_float(pressure_st.get("state"))
            if flow_rate_st:
                try:
                    raw_fr = flow_rate_st.get("state")
                    if raw_fr not in (None, "", "unknown", "unavailable"):
                        extra["flow_rate_m3h"] = round(float(raw_fr), 2)
                except (TypeError, ValueError):
                    pass

            if el_power_st:
                climate_power_w = _safe_float(el_power_st.get("state"))
                if climate_power_w is not None:
                    extra["elec_power_w"] = climate_power_w
            if th_power_st:
                th_w = _safe_float(th_power_st.get("state"))
                if th_w is not None:
                    extra["thermal_power_w"] = th_w
            if cop_live_st:
                try:
                    raw_cl = cop_live_st.get("state")
                    if raw_cl not in (None, "", "unknown", "unavailable"):
                        extra["cop_live"] = round(float(raw_cl), 2)
                except (TypeError, ValueError):
                    pass
            if cop_day_st:
                extra["cop_day"] = _safe_float(cop_day_st.get("state"))
            if jaz_total_st:
                extra["jaz_total"] = _safe_float(jaz_total_st.get("state"))
            if jaz_heat_st:
                extra["jaz_heating"] = _safe_float(jaz_heat_st.get("state"))
            if jaz_ww_st:
                extra["jaz_ww"] = _safe_float(jaz_ww_st.get("state"))

            if elec_day_st:
                extra["elec_day_kwh"] = _safe_float(elec_day_st.get("state"))
            if elec_heat_day_st:
                extra["elec_heat_day_kwh"] = _safe_float(elec_heat_day_st.get("state"))
            if elec_ww_day_st:
                extra["elec_ww_day_kwh"] = _safe_float(elec_ww_day_st.get("state"))
            h_heat = _safe_float(heat_heat_day_st.get("state")) if heat_heat_day_st else None
            h_ww = _safe_float(heat_ww_day_st.get("state")) if heat_ww_day_st else None
            if h_heat is not None:
                extra["heat_heating_day_kwh"] = h_heat
            if h_ww is not None:
                extra["heat_ww_day_kwh"] = h_ww
            if h_heat is not None or h_ww is not None:
                extra["heat_day_kwh"] = round((h_heat or 0.0) + (h_ww or 0.0), 1)
            elif heat_total_day_st:
                extra["heat_day_kwh"] = _safe_float(heat_total_day_st.get("state"))

            if comp_hours_st:
                extra["compressor_hours"] = _safe_int(comp_hours_st.get("state"))
            if comp_starts_st:
                extra["compressor_starts"] = _safe_int(comp_starts_st.get("state"))
            if rod_hours_st:
                extra["rod_hours"] = _safe_int(rod_hours_st.get("state"))
            if rod_starts_st:
                extra["rod_starts"] = _safe_int(rod_starts_st.get("state"))

            if num_comfort:
                extra["temp_comfort"] = _safe_int(num_comfort.get("state"))
                extra["entities"]["temp_comfort"] = num_comfort["entity_id"]
            if num_normal:
                extra["temp_normal"] = _safe_int(num_normal.get("state"))
                extra["entities"]["temp_normal"] = num_normal["entity_id"]
            if num_reduced:
                extra["temp_reduced"] = _safe_int(num_reduced.get("state"))
                extra["entities"]["temp_reduced"] = num_reduced["entity_id"]
            if num_slope:
                extra["curve_slope"] = _safe_float(num_slope.get("state"))
                extra["entities"]["curve_slope"] = num_slope["entity_id"]
            if num_shift:
                extra["curve_shift"] = _safe_int(num_shift.get("state"))
                extra["entities"]["curve_shift"] = num_shift["entity_id"]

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
                power_w=climate_power_w,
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
    *,
    external_host: str | None = None,
) -> dict[str, tuple[list[str], dict[str, Any]]]:
    """Attach HA ink levels (Epson), FRITZ!Box diagnostics/Mesh & BYD HVS data onto existing tiles."""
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

    # 2. FRITZ!Box Router Diagnosis, Wi-Fi, Guest QR, Maintenance & Call/Port Controls
    guest_sw = _find_matching_state(states, "switch", ("fritz_box", "gast")) or _find_matching_state(
        states, "switch", ("fritz", "guest")
    )
    wifi24_sw = _find_matching_state(states, "switch", ("fritz_box", "2_4ghz"))
    wifi5_sw = _find_matching_state(states, "switch", ("fritz_box", "5ghz"))
    wan_bin = (
        _find_matching_state(states, "binary_sensor", ("fritz_box", "wan_status"), exclude_substrings=("_2",))
        or _find_matching_state(states, "binary_sensor", ("fritz_box", "verbindung"), exclude_substrings=("_2",))
    )
    down_st = _find_matching_state(
        states, "sensor", ("fritz_box", "download_durchsatz"), exclude_substrings=("link_", "maximaler_", "_2")
    )
    up_st = _find_matching_state(
        states, "sensor", ("fritz_box", "upload_durchsatz"), exclude_substrings=("link_", "maximaler_", "_2")
    )
    link_down_st = _find_matching_state(states, "sensor", ("fritz_box", "link_download_durchsatz"))
    link_up_st = _find_matching_state(states, "sensor", ("fritz_box", "link_upload_durchsatz"))
    cpu_temp_st = _find_matching_state(states, "sensor", ("fritz_box", "cpu_temperatur"))
    gb_rx_st = _find_matching_state(states, "sensor", ("fritz_box", "gb_empfangen"))
    gb_tx_st = _find_matching_state(states, "sensor", ("fritz_box", "gb_gesendet"))
    ext_ip_st = _find_matching_state(
        states, "sensor", ("fritz_box", "externe_ip"), exclude_substrings=("ipv6", "_2", "_3")
    )
    reboot_ts_st = _find_matching_state(states, "sensor", ("fritz_box", "letzter_neustart"))
    update_st = _find_matching_state(states, "update", ("fritz_box", "fritz_os"))
    qr_img_st = _find_matching_state(
        states, "image", ("fritz_box", "gastzugang"), exclude_substrings=("repeater", "powerline")
    )
    reconnect_btn = _find_matching_state(states, "button", ("fritz_box", "neu_verbinden"))
    reboot_btn = _find_matching_state(states, "button", ("fritz_box", "neu_starten"))
    call_def_0_sw = _find_matching_state(states, "switch", ("fritz_box", "call_deflection_0"))
    call_def_1_sw = _find_matching_state(states, "switch", ("fritz_box", "call_deflection_1"))
    port_https_sw = _find_matching_state(states, "switch", ("fritz_box", "port_forward_https"))

    has_router_diag = any(
        x is not None
        for x in (wan_bin, down_st, up_st, cpu_temp_st, qr_img_st, reconnect_btn, reboot_btn)
    )

    if guest_sw is not None or has_router_diag:
        router_entities: dict[str, str] = {}
        router_extra: dict[str, Any] = {}
        if guest_sw is not None:
            router_extra["guest_wifi_on"] = guest_sw.get("state") == "on"
            router_extra["guest_wifi_entity"] = guest_sw["entity_id"]
            router_entities["guest_wifi"] = guest_sw["entity_id"]
        if wifi24_sw is not None:
            router_extra["wifi_24_on"] = wifi24_sw.get("state") == "on"
            router_entities["wifi_24"] = wifi24_sw["entity_id"]
        else:
            router_extra["wifi_24_on"] = None
        if wifi5_sw is not None:
            router_extra["wifi_5_on"] = wifi5_sw.get("state") == "on"
            router_entities["wifi_5"] = wifi5_sw["entity_id"]
        else:
            router_extra["wifi_5_on"] = None

        if wan_bin is not None:
            router_extra["wan_connected"] = wan_bin.get("state") == "on"
        if down_st is not None:
            router_extra["down_kbs"] = _safe_float(down_st.get("state"))
        if up_st is not None:
            router_extra["up_kbs"] = _safe_float(up_st.get("state"))
        if link_down_st is not None:
            ld_kbit = _safe_float(link_down_st.get("state"))
            if ld_kbit is not None:
                router_extra["link_down_mbit"] = round(ld_kbit / 1000.0, 1)
        if link_up_st is not None:
            lu_kbit = _safe_float(link_up_st.get("state"))
            if lu_kbit is not None:
                router_extra["link_up_mbit"] = round(lu_kbit / 1000.0, 1)
        if cpu_temp_st is not None:
            router_extra["cpu_temp_c"] = _safe_int(cpu_temp_st.get("state"))
        if gb_rx_st is not None:
            router_extra["gb_received"] = _safe_float(gb_rx_st.get("state"))
        if gb_tx_st is not None:
            router_extra["gb_sent"] = _safe_float(gb_tx_st.get("state"))
        if ext_ip_st is not None:
            ip_s = _clean_state_str(ext_ip_st)
            if ip_s:
                router_extra["external_ip"] = ip_s
        if reboot_ts_st is not None:
            rb_s = _clean_state_str(reboot_ts_st)
            if rb_s:
                router_extra["last_reboot"] = rb_s
        if update_st is not None:
            router_extra["update_available"] = update_st.get("state") == "on"
        if qr_img_st is not None:
            router_extra["guest_wifi_qr_available"] = True
            router_entities["guest_wifi_qr"] = qr_img_st["entity_id"]
        if reconnect_btn is not None:
            router_entities["reconnect"] = reconnect_btn["entity_id"]
        if reboot_btn is not None:
            router_entities["reboot"] = reboot_btn["entity_id"]
        if call_def_0_sw is not None:
            router_extra["call_deflection_0_on"] = call_def_0_sw.get("state") == "on"
            router_entities["call_deflection_0"] = call_def_0_sw["entity_id"]
        if call_def_1_sw is not None:
            c1_attrs = call_def_1_sw.get("attributes") or {}
            router_extra["call_deflection_1_on"] = call_def_1_sw.get("state") == "on"
            router_extra["call_deflection_1_is_anonymous"] = (
                str(c1_attrs.get("type") or "").lower() == "fromanonymous"
            )
            router_entities["call_deflection_1"] = call_def_1_sw["entity_id"]
        if port_https_sw is not None:
            pf_attrs = port_https_sw.get("attributes") or {}
            router_extra["port_forward_https_on"] = port_https_sw.get("state") == "on"
            router_entities["port_forward_https"] = port_https_sw["entity_id"]
            int_ip = str(pf_attrs.get("internal_ip") or "").strip()
            int_port = pf_attrs.get("internal_port")
            ext_port = pf_attrs.get("external_port")
            if int_ip and int_port:
                router_extra["port_forward_https_target"] = f"{int_ip}:{int_port}"
            if ext_port:
                router_extra["port_forward_https_ext_port"] = _safe_int(ext_port)
            if external_host:
                router_extra["port_forward_https_host"] = external_host

        router_extra["entities"] = router_entities
        router_caps = ["router_guest_wifi"]
        if has_router_diag:
            router_caps.append("router_diag")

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
            mesh_data = extract_fritz_mesh_topology(
                states,
                existing_devices,
                router_name=router_dev.name or "FRITZ!Box",
                router_cpu_temp=router_extra.get("cpu_temp_c"),
            )
            if mesh_data is not None:
                router_extra["mesh"] = mesh_data
            enrichments[router_dev.id] = (router_caps, router_extra)

    # 3. Fronius GEN24 BYD HVS Tower Diagnosis, Calibration & Quick Controls (hybrid battery inverter only!)
    byd_data = extract_byd_fronius_enrichment(states)
    if byd_data is not None:
        fronius_devs = [d for d in existing_devices if d.type == "fronius"]
        if fronius_devs:
            def _byd_score(d: Device) -> tuple[int, int, int]:
                ex = d.extra if isinstance(d.extra, dict) else {}
                hay = f"{d.name or ''} {d.model or ''}".lower()
                is_gen24 = 1 if "gen24" in hay else 0
                has_batt = 1 if ex.get("battery_soc") is not None else 0
                is_symo_string = 1 if ("symo" in hay and not is_gen24 and not has_batt) else 0
                return (has_batt, is_gen24, -is_symo_string)

            target_gen24 = max(fronius_devs, key=_byd_score)
            enrichments[target_gen24.id] = (["solar_detail", "byd_diag"], {"byd": byd_data})

    return enrichments


_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_URL_IP_RE = re.compile(r"https?://(\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?")


def _compact_mac_upper(mac: Any) -> str:
    if not mac:
        return ""
    cleaned = re.sub(r"[^0-9a-fA-F]", "", str(mac)).upper()
    return cleaned if len(cleaned) == 12 else ""


def _format_mac_colon(compact: str) -> str:
    if len(compact) != 12:
        return compact
    return ":".join(compact[i : i + 2] for i in range(0, 12, 2))


def _format_mesh_node_label(
    raw_node: str,
    existing_devices: list[Device],
    router_name: str,
) -> tuple[str, str]:
    """Return (display_name, role) for a FRITZ!Box Mesh node identifier."""
    low = raw_node.strip().lower()
    if low == "fritz.box":
        return router_name or "FRITZ!Box", "master"

    role = "powerline" if "powerline" in low else "repeater"

    # Check if user has a custom-named device in Offline Home matching this repeater/powerline
    compact_raw = re.sub(r"[^a-z0-9]", "", low)
    for dev in existing_devices:
        if dev.type != "http_web":
            continue
        dname = (dev.name or "").strip()
        if not dname:
            continue
        d_compact = re.sub(r"[^a-z0-9]", "", dname.lower())
        if d_compact and (d_compact == compact_raw or (len(compact_raw) >= 10 and compact_raw in d_compact)):
            return dname, role

    # Human-friendly formatting for standard AVM hostnames
    if low == "fritz.repeater":
        return "FRITZ!Repeater", role

    # e.g. "fritz-repeater2400garage" -> "FRITZ!Repeater 2400 Garage"
    m_rep = re.match(r"^fritz[-_.]?repeater\s*(\d+)?[-_.]?(.*)$", low)
    if m_rep:
        model_num = m_rep.group(1) or ""
        suffix = (m_rep.group(2) or "").strip("-_. ")
        parts = ["FRITZ!Repeater"]
        if model_num:
            parts.append(model_num)
        if suffix:
            pretty_suf = suffix.upper() if len(suffix) <= 2 else suffix.replace("-", " ").title()
            parts.append(pretty_suf)
        return " ".join(parts), "repeater"

    # e.g. "geraeteschuppenwlanfritz-powerline" -> "FRITZ!Powerline Geräteschuppen"
    if "powerline" in low:
        loc = re.sub(r"(?:wlan)?fritz[-_.]?powerline.*$", "", low).strip("-_. ")
        loc = loc.replace("geraeteschuppen", "Geräteschuppen").replace("ue", "ü").replace("ae", "ä").replace("oe", "ö")
        if loc:
            return f"FRITZ!Powerline {loc.title() if loc.islower() else loc}", "powerline"
        return "FRITZ!Powerline", "powerline"

    return raw_node, role


def _find_repeater_cpu_temp(
    raw_node: str,
    states: list[dict[str, Any]],
) -> int | None:
    """Match optional FRITZ!Repeater / Powerline CPU temperature sensor in HA states."""
    low = raw_node.strip().lower()
    if low == "fritz.box":
        return None
    norm = re.sub(r"[^a-z0-9]", "", low)
    best_temp: int | None = None
    best_score = 0
    for st in states:
        eid = str(st.get("entity_id") or "").lower()
        if not eid.startswith("sensor.") or "cpu_temperatur" not in eid:
            continue
        if "fritz_box" in eid:
            continue
        val = _safe_int(st.get("state"))
        if val is None:
            continue
        eid_norm = re.sub(r"[^a-z0-9]", "", eid.replace("sensor.", "").replace("cpu_temperatur", ""))
        score = 0
        if "powerline" in norm and "powerline" in eid_norm:
            score = 3
        elif "2400eg" in norm and "2400eg" in eid_norm:
            score = 4
        elif "2400garage" in norm and "2400" in eid_norm and "eg" not in eid_norm:
            score = 3
        elif norm == "fritzrepeater" and "repeater" in eid_norm and "eg" not in eid_norm and "garage" not in eid_norm:
            score = 2
        if score > best_score:
            best_score = score
            best_temp = val
    return best_temp


def extract_fritz_mesh_topology(
    states: list[dict[str, Any]],
    existing_devices: list[Device],
    *,
    router_name: str = "FRITZ!Box",
    router_cpu_temp: int | None = None,
) -> dict[str, Any] | None:
    """Build FRITZ!Box Mesh tree from HA router device_trackers, enriched with Offline Home device names."""

    def _dev_rank(dev: Device) -> tuple[int, int, int]:
        return (
            1 if dev.visible else 0,
            1 if dev.switch_id == 0 else 0,
            0 if dev.type == "ha_entity" else 1,
        )

    by_ip: dict[str, Device] = {}
    by_mac: dict[str, Device] = {}
    vitocal_dev: Device | None = None
    camera_devs: list[Device] = []

    for dev in existing_devices:
        raw_ip = (dev.ip or "").strip().split(":")[0]
        if _IPV4_RE.match(raw_ip):
            prev = by_ip.get(raw_ip)
            if prev is None or _dev_rank(dev) > _dev_rank(prev):
                by_ip[raw_ip] = dev
        elif dev.web_url:
            m_ip = _URL_IP_RE.search(dev.web_url)
            if m_ip:
                url_ip = m_ip.group(1)
                prev = by_ip.get(url_ip)
                if prev is None or _dev_rank(dev) > _dev_rank(prev):
                    by_ip[url_ip] = dev

        c_mac = _compact_mac_upper(dev.mac)
        if c_mac:
            prev_m = by_mac.get(c_mac)
            if prev_m is None or _dev_rank(dev) > _dev_rank(prev_m):
                by_mac[c_mac] = dev

        if dev.type == "ha_climate" and (
            "water_heater" in (dev.capabilities or []) or "vitocal" in (dev.name or "").lower()
        ):
            vitocal_dev = dev
        elif dev.type == "ha_camera":
            camera_devs.append(dev)

    # Collect & deduplicate active router clients (state == "home" with valid IP)
    clients_by_key: dict[str, dict[str, Any]] = {}
    for st in states:
        eid = str(st.get("entity_id") or "")
        if not eid.startswith("device_tracker."):
            continue
        if st.get("state") != "home":
            continue
        attrs = st.get("attributes") or {}
        if attrs.get("source_type") != "router":
            continue
        ip_str = str(attrs.get("ip") or "").strip()
        if not _IPV4_RE.match(ip_str):
            continue

        c_mac = _compact_mac_upper(attrs.get("mac"))
        dedup_key = c_mac or ip_str
        connected_to = str(attrs.get("connected_to") or "").strip() or None
        conn_type = str(attrs.get("connection_type") or "").strip() or None
        ssid = str(attrs.get("ssid") or "").strip() or None
        host_name = str(attrs.get("host_name") or attrs.get("friendly_name") or ip_str).strip()
        cand_score = (
            1 if connected_to else 0,
            1 if conn_type else 0,
            0 if _compact_mac_upper(host_name) else 1,
        )

        prev_entry = clients_by_key.get(dedup_key)
        if prev_entry is not None and prev_entry["_score"] >= cand_score:
            continue

        # Resolve against Offline Home Control devices (exact IP -> exact MAC -> safe semantic match)
        matched_dev = by_ip.get(ip_str) or (by_mac.get(c_mac) if c_mac else None)
        if matched_dev is None:
            host_l = host_name.lower()
            if "viessmann" in host_l and vitocal_dev is not None:
                matched_dev = vitocal_dev
            elif "nest-doorbell" in host_l or "doorbell" in host_l:
                matched_dev = next(
                    (c for c in camera_devs if any(k in (c.name or "").lower() for k in ("haustür", "haustuer", "klingel", "doorbell"))),
                    None,
                )
            elif "nest-cam" in host_l and "garage" in host_l:
                matched_dev = next(
                    (c for c in camera_devs if "garage" in (c.name or "").lower() or "garage" in (c.room or "").lower()),
                    None,
                )

        display_name = (matched_dev.name if matched_dev and matched_dev.name else host_name)
        is_guest = bool(ssid and any(k in ssid.lower() for k in ("gast", "guest")))

        clients_by_key[dedup_key] = {
            "_score": cand_score,
            "_connected_to": connected_to,
            "name": display_name,
            "host_name": host_name,
            "ip": ip_str,
            "mac": _format_mac_colon(c_mac) if c_mac else None,
            "connection_type": conn_type,
            "ssid": ssid,
            "is_guest": is_guest,
            "device_id": matched_dev.id if matched_dev else None,
            "room": (matched_dev.room or None) if matched_dev else None,
            "matched": matched_dev is not None,
        }

    if not clients_by_key:
        return None

    # Group clients by Mesh node
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in clients_by_key.values():
        node_key = entry.pop("_connected_to") or "__other__"
        entry.pop("_score", None)
        grouped.setdefault(node_key, []).append(entry)

    nodes: list[dict[str, Any]] = []
    for node_key, node_clients in grouped.items():
        node_clients.sort(key=lambda c: (c["name"].lower(), c["ip"]))
        if node_key == "__other__":
            nodes.append(
                {
                    "id": "__other__",
                    "name": "Weitere Heimnetz-Geräte",
                    "raw_name": "",
                    "role": "other",
                    "cpu_temp_c": None,
                    "client_count": len(node_clients),
                    "clients": node_clients,
                }
            )
        else:
            label, role = _format_mesh_node_label(node_key, existing_devices, router_name)
            temp_c = (
                router_cpu_temp
                if role == "master"
                else _find_repeater_cpu_temp(node_key, states)
            )
            nodes.append(
                {
                    "id": node_key,
                    "name": label,
                    "raw_name": node_key,
                    "role": role,
                    "cpu_temp_c": temp_c,
                    "client_count": len(node_clients),
                    "clients": node_clients,
                }
            )

    role_order = {"master": 0, "repeater": 1, "powerline": 2, "other": 3}
    nodes.sort(key=lambda n: (role_order.get(n["role"], 9), n["name"].lower()))

    total_clients = sum(n["client_count"] for n in nodes)
    matched_clients = sum(1 for n in nodes for c in n["clients"] if c["matched"])
    mesh_node_count = sum(1 for n in nodes if n["role"] != "other")

    return {
        "total_clients": total_clients,
        "matched_clients": matched_clients,
        "node_count": mesh_node_count,
        "nodes": nodes,
    }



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

_BYD_BALANCING_NACHLAUF_SECONDS = 1800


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
    status_changed_raw = str((cal_status_st or {}).get("last_changed") or "").strip() or None
    cal_status_low = (cal_status_str or "").lower()
    is_balancing_nachlauf = bool(
        calibration.get("active")
        and (
            "nachlauf" in cal_status_low
            or ("balancing" in cal_status_low and "entladesperre" in cal_status_low)
        )
    )
    if cal_active_st is not None or cal_status_str is not None:
        calibration["balancing_nachlauf"] = is_balancing_nachlauf
    if status_changed_raw:
        calibration["status_changed_at"] = status_changed_raw
    if is_balancing_nachlauf:
        calibration["balancing_duration_s"] = _BYD_BALANCING_NACHLAUF_SECONDS
        changed_ts = _parse_iso_ts(status_changed_raw)
        if changed_ts is not None:
            ends_ts = changed_ts + _BYD_BALANCING_NACHLAUF_SECONDS
            now_ts = datetime.now(tz=timezone.utc).timestamp()
            calibration["balancing_ends_at"] = datetime.fromtimestamp(
                ends_ts, tz=timezone.utc
            ).isoformat()
            calibration["balancing_remaining_s"] = max(
                0, int(round(ends_ts - now_ts))
            )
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


_BUTTON_EVENT_LABELS: dict[str, str] = {
    "S": "1× Kurz",
    "SS": "2× Kurz",
    "SSS": "3× Kurz",
    "L": "Lang",
}

# Initial default labels/rooms for known Shelly Button1 devices (user edits always win via DeviceStore).
_KNOWN_SHELLY_BUTTON_DEFAULTS: dict[str, dict[str, str]] = {
    "349454772d7f": {
        "name": "Shelly Button Weiß",
        "room": "Partykeller",
        "ip": "192.168.178.175",
        "button_color": "white",
    },
    "485519d96397": {
        "name": "Shelly Button Schwarz",
        "room": "Garage",
        "ip": "192.168.178.61",
        "button_color": "black",
    },
}


def _compact_mac12(raw: Any) -> str:
    if not raw:
        return ""
    h = re.sub(r"[^0-9a-fA-F]", "", str(raw)).lower()
    return h if len(h) == 12 else ""


def _colon_mac(mac12: str) -> str:
    if len(mac12) != 12:
        return ""
    return ":".join(mac12[i : i + 2] for i in range(0, 12, 2)).upper()


def build_smoke_and_button_devices(
    states: list[dict[str, Any]],
    *,
    cloud_battery: dict[str, Any] | None = None,
    area_by_entity: dict[str, str] | None = None,
) -> list[Device]:
    """Build combined Rauchmelder group tile (ha_smoke) and individual Shelly Button tiles (shelly_button)."""
    areas = area_by_entity or {}
    cloud = cloud_battery if isinstance(cloud_battery, dict) else {}
    cloud_smokes = cloud.get("smoke_detectors") if isinstance(cloud.get("smoke_detectors"), list) else []
    cloud_buttons = cloud.get("buttons") if isinstance(cloud.get("buttons"), list) else []
    cloud_updated_at = cloud.get("updated_at")

    state_map: dict[str, dict[str, Any]] = {
        str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)
    }

    devices: list[Device] = []

    # ── 1) Combined Rauchmelder tile (Shelly Plus Smoke / HA smoke sensors) ──
    detectors_by_key: dict[str, dict[str, Any]] = {}

    # 1a) FRITZ!Box trackers (lowest priority, ensures all 6 known detectors always appear)
    for st in states:
        eid = str(st.get("entity_id") or "")
        m = re.match(r"^device_tracker\.shelly(?:plus)?smoke_([0-9a-f]{12})(?:_\d+)?$", eid, re.I)
        if not m:
            continue
        attrs = st.get("attributes") or {}
        mac12 = _compact_mac12(attrs.get("mac")) or m.group(1).lower()
        ip = str(attrs.get("ip") or "").strip()
        tracker_state = str(st.get("state") or "").strip().lower()
        friendly = str(attrs.get("friendly_name") or "").strip()
        if not friendly or friendly.lower().startswith("shelly"):
            friendly = f"Rauchmelder {mac12[-4:].upper()}"
        room = areas.get(eid) or ""
        detectors_by_key[mac12] = {
            "id": mac12,
            "mac": _colon_mac(mac12),
            "name": friendly,
            "room": room,
            "model": "Shelly Plus Smoke",
            "ip": ip,
            "alarm": False,
            "mute": False,
            "battery_pct": None,
            "battery_v": None,
            "rssi": None,
            "fw": None,
            "online": tracker_state == "home",
            "tracker_state": tracker_state,
            "last_seen": str(st.get("last_changed") or "").strip() or None,
            "source": "fritz",
        }

    # 1b) Shelly Cloud /device/all_status (enriches room, name, battery %, alarm, mute, last_seen, RSSI)
    for item in cloud_smokes:
        if not isinstance(item, dict):
            continue
        mac12 = _compact_mac12(item.get("id") or item.get("mac"))
        if not mac12:
            continue
        base = detectors_by_key.get(mac12) or {
            "id": mac12,
            "mac": _colon_mac(mac12),
            "model": "Shelly Plus Smoke",
            "ip": "",
            "tracker_state": None,
        }
        cloud_name = str(item.get("name") or "").strip()
        cloud_room = str(item.get("room") or "").strip()
        detectors_by_key[mac12] = {
            **base,
            "id": mac12,
            "mac": item.get("mac") or _colon_mac(mac12),
            "name": cloud_name or base.get("name") or f"Rauchmelder {mac12[-4:].upper()}",
            "room": cloud_room or base.get("room") or "",
            "model": str(item.get("model") or base.get("model") or "Shelly Plus Smoke"),
            "ip": str(item.get("ip") or base.get("ip") or "").strip(),
            "alarm": bool(item.get("alarm", False)),
            "mute": bool(item.get("mute", False)),
            "battery_pct": _safe_int(item.get("battery_pct")),
            "battery_v": _safe_float(item.get("battery_v")),
            "rssi": _safe_int(item.get("rssi")),
            "fw": item.get("fw") or base.get("fw"),
            "latest_fw": item.get("latest_fw") or base.get("latest_fw"),
            "has_update": bool(item.get("has_update", base.get("has_update", False))),
            "online": bool(item.get("online", base.get("online", False))),
            "last_seen": item.get("last_seen") or base.get("last_seen"),
            "source": "cloud",
        }

    # 1c) Local HA smoke binary_sensors (highest priority when configured locally in HA)
    for st in states:
        eid = str(st.get("entity_id") or "")
        if not eid.startswith("binary_sensor."):
            continue
        attrs = st.get("attributes") or {}
        dev_class = str(attrs.get("device_class") or "").strip().lower()
        if dev_class != "smoke" and "shellyplussmoke" not in eid.lower() and "shellysmoke" not in eid.lower():
            continue
        # Match MAC if embedded in entity_id, otherwise slug key
        m_mac = re.search(r"([0-9a-f]{12})", eid, re.I)
        key = m_mac.group(1).lower() if m_mac else eid
        base = detectors_by_key.get(key) or {
            "id": key,
            "mac": _colon_mac(key) if len(key) == 12 else "",
            "model": "Shelly Plus Smoke",
            "ip": "",
            "tracker_state": None,
        }
        ha_state = str(st.get("state") or "").strip().lower()
        friendly = str(attrs.get("friendly_name") or "").strip()
        # Clean trailing " Smoke" / " Rauch" from HA friendly_name
        friendly = re.sub(r"\s+(smoke|rauch|alarm)$", "", friendly, flags=re.I).strip()
        prefix = eid.split(".", 1)[1]
        prefix_base = re.sub(r"_(smoke|rauch|alarm)$", "", prefix, flags=re.I)

        bat_st = (
            state_map.get(f"sensor.{prefix_base}_battery")
            or state_map.get(f"sensor.{prefix_base}_batterie")
        )
        bat_pct = _safe_int((bat_st or {}).get("state")) if bat_st else base.get("battery_pct")
        room = areas.get(eid) or base.get("room") or infer_room_from_name(friendly) or ""

        detectors_by_key[key] = {
            **base,
            "id": key,
            "name": friendly or base.get("name") or f"Rauchmelder {key[-4:].upper()}",
            "room": room,
            "alarm": ha_state == "on",
            "mute": bool(base.get("mute", False)),
            "battery_pct": bat_pct,
            "online": ha_state not in ("unavailable", "unknown"),
            "ha_state": ha_state,
            "ha_entity_id": eid,
            "last_seen": str(st.get("last_changed") or "").strip() or base.get("last_seen"),
            "source": "ha",
        }

    if detectors_by_key:
        detectors: list[dict[str, Any]] = []
        alarm_count = 0
        mute_count = 0
        low_battery_count = 0
        offline_count = 0
        ok_count = 0
        bat_values: list[int] = []

        for det in detectors_by_key.values():
            bat = _safe_int(det.get("battery_pct"))
            det["battery_pct"] = bat
            if bat is not None:
                bat_values.append(bat)

            is_alarm = bool(det.get("alarm"))
            is_mute = bool(det.get("mute"))
            is_low_bat = bat is not None and bat < 20
            is_offline = (
                (det.get("source") == "fritz" and det.get("tracker_state") == "unavailable")
                or (det.get("source") == "ha" and det.get("ha_state") == "unavailable")
            )

            if is_alarm:
                det_status = "alarm"
                alarm_count += 1
            elif is_mute:
                det_status = "mute"
                mute_count += 1
            elif is_offline:
                det_status = "offline"
                offline_count += 1
            elif is_low_bat:
                det_status = "low_battery"
                low_battery_count += 1
            else:
                det_status = "ok"
                ok_count += 1

            det["status"] = det_status
            detectors.append(det)

        status_prio = {"alarm": 0, "mute": 1, "low_battery": 2, "offline": 3, "ok": 4}
        detectors.sort(
            key=lambda d: (
                status_prio.get(str(d.get("status") or "ok"), 9),
                (str(d.get("room") or "zzz")).lower(),
                (str(d.get("name") or "")).lower(),
            )
        )

        smoke_extra: dict[str, Any] = {
            "detectors": detectors,
            "total_count": len(detectors),
            "ok_count": ok_count,
            "alarm_count": alarm_count,
            "mute_count": mute_count,
            "low_battery_count": low_battery_count,
            "offline_count": offline_count,
            "min_battery_pct": min(bat_values) if bat_values else None,
            "cloud_synced": bool(cloud_smokes),
            "updated_at": cloud_updated_at,
        }

        devices.append(
            Device(
                id="shelly_smoke_group",
                ip="",
                vendor="Shelly",
                type="ha_smoke",
                name="Rauchmelder",
                room="Haus",
                category="safety",
                favorite=True,
                visible=True,
                is_on=alarm_count > 0,
                power_w=0.0,
                model="Shelly Plus Smoke",
                capabilities=["smoke_group"],
                extra=smoke_extra,
                online=True,
            )
        )

    # ── 2) Individual Shelly Button tiles (Shelly Button1) ──
    buttons_by_mac: dict[str, dict[str, Any]] = {}

    # 2a) Discover from HA entities (sensor.shellybutton1_*, device_tracker.shellybutton1_*, binary_sensor.shellybutton1_*)
    for st in states:
        eid = str(st.get("entity_id") or "")
        m = re.match(
            r"^(sensor|binary_sensor|device_tracker)\.shellybutton[0-9]*_([0-9a-f]{12})(?:_(.*))?$",
            eid,
            re.I,
        )
        if not m:
            continue
        domain, mac12, suffix = m.group(1).lower(), m.group(2).lower(), (m.group(3) or "").lower()
        attrs = st.get("attributes") or {}
        entry = buttons_by_mac.setdefault(
            mac12,
            {
                "mac12": mac12,
                "mac": _colon_mac(mac12),
                "ip": "",
                "room": "",
                "name": "",
                "ha_battery_pct": None,
                "ha_battery_entity": None,
                "ha_battery_updated": None,
                "ha_charger": None,
                "tracker_state": None,
                "tracker_updated": None,
                "rssi": None,
                "fw": None,
            },
        )
        if areas.get(eid) and not entry["room"]:
            entry["room"] = areas[eid]

        if domain == "device_tracker":
            ip_val = str(attrs.get("ip") or "").strip()
            if ip_val:
                entry["ip"] = ip_val
            entry["tracker_state"] = str(st.get("state") or "").strip().lower()
            entry["tracker_updated"] = (
                str(attrs.get("last_time_reachable") or st.get("last_changed") or "").strip() or None
            )
        elif domain == "sensor" and (
            "batter" in suffix
            or str(attrs.get("device_class") or "").lower() == "battery"
        ):
            bat_val = _safe_int(st.get("state"))
            if bat_val is not None:
                entry["ha_battery_pct"] = bat_val
            entry["ha_battery_entity"] = eid
            entry["ha_battery_updated"] = str(st.get("last_changed") or "").strip() or None
        elif domain == "sensor" and ("rssi" in suffix or "signal" in suffix):
            rssi_val = _safe_int(st.get("state"))
            if rssi_val is not None:
                entry["rssi"] = rssi_val
        elif domain == "binary_sensor" and (
            "external_power" in suffix or "charger" in suffix or "usb" in suffix or "strom" in suffix
        ):
            st_low = str(st.get("state") or "").strip().lower()
            if st_low in ("on", "off"):
                entry["ha_charger"] = st_low == "on"

    # 2b) Enrich / discover from Shelly Cloud buttons (supports 12-hex MAC, 6-hex Gen1 suffix, or IP match)
    cloud_btn_by_mac: dict[str, dict[str, Any]] = {}
    for item in cloud_buttons:
        if not isinstance(item, dict):
            continue
        mac12 = _compact_mac12(item.get("id") or item.get("mac"))
        if not mac12:
            raw_hex = re.sub(r"[^0-9a-fA-F]", "", str(item.get("id") or "")).lower()
            item_ip = str(item.get("ip") or "").strip()
            for known_mac, info in buttons_by_mac.items():
                if (len(raw_hex) == 6 and known_mac.endswith(raw_hex)) or (
                    item_ip and info.get("ip") == item_ip
                ):
                    mac12 = known_mac
                    break
            if not mac12 and len(raw_hex) == 6:
                for known_mac in _KNOWN_SHELLY_BUTTON_DEFAULTS:
                    if known_mac.endswith(raw_hex):
                        mac12 = known_mac
                        break
        if not mac12:
            continue
        cloud_btn_by_mac[mac12] = item
        buttons_by_mac.setdefault(
            mac12,
            {
                "mac12": mac12,
                "mac": _colon_mac(mac12),
                "ip": "",
                "room": "",
                "name": "",
                "ha_battery_pct": None,
                "ha_battery_entity": None,
                "ha_battery_updated": None,
                "ha_charger": None,
                "tracker_state": None,
                "tracker_updated": None,
                "rssi": None,
                "fw": None,
            },
        )

    for mac12, ha_info in sorted(buttons_by_mac.items()):
        c_info = cloud_btn_by_mac.get(mac12) or {}
        known = _KNOWN_SHELLY_BUTTON_DEFAULTS.get(mac12) or {}

        ip = str(ha_info.get("ip") or c_info.get("ip") or known.get("ip") or "").strip()
        cloud_name = str(c_info.get("name") or "").strip()
        cloud_room = str(c_info.get("room") or "").strip()

        name = known.get("name") or cloud_name or f"Shelly Button {mac12[-4:].upper()}"
        room = known.get("room") or ha_info.get("room") or cloud_room or "Sonstige"
        button_color = known.get("button_color") or (
            "white"
            if "weiß" in name.lower() or "weiss" in name.lower() or "white" in name.lower()
            else ("black" if "schwarz" in name.lower() or "black" in name.lower() else "default")
        )

        # Prefer live HA battery when available, fallback to Shelly Cloud battery
        ha_bat = ha_info.get("ha_battery_pct")
        cloud_bat = _safe_int(c_info.get("battery_pct"))
        battery_pct = ha_bat if ha_bat is not None else cloud_bat
        battery_source = "ha" if ha_bat is not None else ("cloud" if cloud_bat is not None else None)
        battery_v = _safe_float(c_info.get("battery_v"))

        charger = (
            ha_info.get("ha_charger")
            if ha_info.get("ha_charger") is not None
            else c_info.get("charger")
        )
        tracker_state = ha_info.get("tracker_state")
        cloud_online = bool(c_info.get("online", False))
        awake = bool(tracker_state == "home" or cloud_online or charger is True)
        sleeping = not awake

        last_event_code = str(c_info.get("last_event") or "").strip().upper() or None
        last_event_label = _BUTTON_EVENT_LABELS.get(last_event_code or "", last_event_code)
        event_cnt = _safe_int(c_info.get("event_cnt"))
        rssi = ha_info.get("rssi") if ha_info.get("rssi") is not None else _safe_int(c_info.get("rssi"))
        fw = c_info.get("fw") or ha_info.get("fw")
        last_seen = (
            c_info.get("last_seen")
            or ha_info.get("ha_battery_updated")
            or ha_info.get("tracker_updated")
        )

        btn_extra: dict[str, Any] = {
            "battery_pct": battery_pct,
            "battery_v": battery_v,
            "battery_source": battery_source,
            "low_battery": bool(battery_pct is not None and battery_pct < 20),
            "charger": charger,
            "sleeping": sleeping,
            "awake": awake,
            "tracker_state": tracker_state,
            "button_color": button_color,
            "last_event": last_event_code,
            "last_event_label": last_event_label,
            "event_cnt": event_cnt,
            "rssi": rssi,
            "fw": fw,
            "latest_fw": c_info.get("latest_fw"),
            "has_update": bool(c_info.get("has_update", False)),
            "last_seen": last_seen,
            "cloud_synced": bool(c_info),
            "cloud_name": cloud_name or None,
            "updated_at": cloud_updated_at,
        }

        devices.append(
            Device(
                id=f"shelly_button:{mac12}",
                ip=ip,
                mac=_colon_mac(mac12),
                vendor="Shelly",
                type="shelly_button",
                name=name,
                room=room,
                category="safety",
                visible=True,
                is_on=awake,
                power_w=0.0,
                model=str(c_info.get("model") or "Shelly Button1"),
                web_url=f"http://{ip}" if ip else None,
                ha_entity_id=ha_info.get("ha_battery_entity"),
                capabilities=["battery", "button_events"],
                extra=btn_extra,
                online=True,
            )
        )

    return devices


