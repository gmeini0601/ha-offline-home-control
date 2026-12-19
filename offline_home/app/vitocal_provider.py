"""Provider abstraction for Viessmann Vitocal 250-A (ViCare Cloud now -> open3e CAN/MQTT ready).

Decouples all live telemetry, refrigeration-circuit diagnostics, and control commands
from raw Home Assistant entity IDs so switching from `vicare_cloud` to local
`open3e_mqtt` (USB-CAN adapter) requires only flipping the provider mode (and adjusting
custom open3e entity mappings if needed) — zero changes to UI, history charts, or DB.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

PROVIDER_MODES = ("vicare_cloud", "open3e_mqtt")

PROVIDER_LABELS: dict[str, str] = {
    "vicare_cloud": "ViCare Cloud (Übergang)",
    "open3e_mqtt": "Lokal CAN-Bus (open3e / MQTT)",
}

# Default entity mapping for the current HA ViCare integration (+ local Smart Meter Heizung)
DEFAULT_VICARE_MAP: dict[str, str] = {
    "climate": "climate.e3_vitocal_heizung",
    "water_heater": "water_heater.e3_vitocal_warmwasser",
    "operating_mode": "select.heizungskeller_e3_vitocal_16_betriebsart",
    "ww_mode": "select.e3_vitocal_16_warmwasser_betriebsart",
    "ww_target_temp": "number.e3_vitocal_ww_temperatur",
    "ww_hysteresis_on": "number.e3_vitocal_ww_hystereseschalter_ein",
    "ww_hysteresis_off": "number.e3_vitocal_ww_hystereseschalter_aus",
    "ww_boost_start": "button.e3_vitocal_einmalige_aufladung_aktivieren",
    "ww_boost_stop": "button.e3_vitocal_16_einmalige_ladung_deaktivieren",
    "ww_boost_active": "binary_sensor.e3_vitocal_einmalige_ladung",
    "comfort_temp": "number.e3_vitocal_komfort_heiztemperatur",
    "normal_temp": "number.e3_vitocal_normale_heiztemperatur",
    "reduced_temp": "number.e3_vitocal_reduzierte_heiztemperatur",
    "curve_slope": "number.e3_vitocal_steigung_der_heizkurve",
    "curve_shift": "number.e3_vitocal_verschiebung_der_heizkurve",
    "compressor_on": "binary_sensor.e3_vitocal_kompressor",
    "compressor_phase": "sensor.e3_vitocal_kompressorphase",
    "compressor_hours": "sensor.e3_vitocal_kompressorbetriebsstunden",
    "compressor_starts": "sensor.e3_vitocal_kompressorstarts",
    "circ_pump_on": "binary_sensor.e3_vitocal_heizkreisumwalzpumpe",
    "internal_pump_on": "binary_sensor.heizungskeller_e3_vitocal_16_interne_pumpe",
    "internal_pump_mod": "sensor.heizungskeller_e3_vitocal_16_modulation_der_internen_pumpe",
    "frost_protection": "binary_sensor.e3_vitocal_frostschutz",
    "outdoor_temp": "sensor.e3_vitocal_aussentemperatur",
    "flow_temp": "sensor.e3_vitocal_vorlauftemperatur",
    "boiler_flow_temp": "sensor.e3_vitocal_16_kesselvorlauftemperatur",
    "return_temp": "sensor.e3_vitocal_rucklauftemperatur",
    "buffer_temp": "sensor.e3_vitocal_puffertemperatur",
    "ww_temp": "sensor.e3_vitocal_ww_speichertemperatur",
    "primary_flow_temp": "sensor.e3_vitocal_primarkreis_vorlauftemperatur",
    "secondary_flow_temp": "sensor.e3_vitocal_sekundarkreis_vorlauftemperatur",
    "flow_rate": "sensor.e3_vitocal_volumenstrom",
    "pressure": "sensor.e3_vitocal_16_vorlaufdruck",
    "hot_gas_temp": "sensor.e3_vitocal_16_kompressorauslasstemperatur_heissgastemperatur",
    "suction_gas_temp": "sensor.e3_vitocal_16_kompressoreinlasstemperatur_sauggastemperatur",
    "suction_gas_pressure": "sensor.e3_vitocal_16_kompressoreinlassdruck_sauggasdruck",
    "condenser_liquid_temp": "sensor.e3_vitocal_16_flussigkeitstemperatur_des_verflussigers",
    "evaporator_liquid_temp": "sensor.e3_vitocal_16_temperatur_der_verdampferflussigkeit_flussiggastemperatur_in_degc",
    "evaporator_superheat": "sensor.e3_vitocal_16_uberhitzungstemperatur_des_verdampfers_sauggasuberhitzung_in_k",
    "inverter_power_w": "sensor.e3_vitocal_16_wechselrichter_leistung",
    "inverter_current_a": "sensor.e3_vitocal_16_wechselrichter_stromstarke",
    "inverter_temp_c": "sensor.e3_vitocal_16_wechselrichter_temperatur",
    "elec_power_w": "sensor.e3_vitocal_16_vitocal_leistung_positiv",
    "elec_power_meter_w": "sensor.smart_meter_ts_65a_3_wirkleistung_2",
    "thermal_power_w": "sensor.e3_vitocal_16_vitocal_thermische_leistung",
    "thermal_power_kw": "sensor.heizungskeller_e3_vitocal_16_warmeerzeugung",
    "cop_live": "sensor.vitocal_echter_cop",
    "cop_day": "sensor.vitocal_tages_cop",
    "scop_total": "sensor.e3_vitocal_16_saisonale_arbeitszahl",
    "scop_heating": "sensor.e3_vitocal_16_saisonale_arbeitszahl_heizung",
    "scop_dhw": "sensor.e3_vitocal_16_saisonale_arbeitszahl_warmwasser",
    "rod_starts": "sensor.e3_vitocal_16_heizstab_starts",
    "rod_hours": "sensor.e3_vitocal_16_heizstab_stunden",
    "elec_day_total_kwh": "sensor.e3_vitocal_16_vitocal_energie_heute",
    "elec_day_vicare_kwh": "sensor.e3_vitocal_stromverbrauch_heute",
    "elec_day_heat_kwh": "sensor.e3_vitocal_heizung_stromverbrauch_heute",
    "elec_day_dhw_kwh": "sensor.e3_vitocal_ww_stromverbrauch_heute",
    "heat_day_total_kwh": "sensor.e3_vitocal_16_vitocal_warmeenergie_heute",
    "heat_day_heat_kwh": "sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_heizung_heute",
    "heat_day_dhw_kwh": "sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_warmwasser_heute",
}

# Live entity mapping for open3e MQTT (MojoOli/open3e-ha via USB-CAN adapter, 100 % local)
DEFAULT_OPEN3E_MAP: dict[str, str] = {
    **DEFAULT_VICARE_MAP,
    "climate": "climate.vitocal_7471107312373120_climate_circuit_2",
    "water_heater": "water_heater.vitocal_7471107312373120_water_heater",
    "ww_target_temp": "sensor.vitocal_7471107312373120_domestic_hot_water_temperature_setpoint",
    "ww_hysteresis_on": "number.vitocal_7471107312373120_dhw_hysteresis_on",
    "ww_hysteresis_off": "number.vitocal_7471107312373120_dhw_hysteresis_off",
    "ww_boost_start": "switch.vitocal_7471107312373120_i_want_hot_water",
    "ww_boost_stop": "switch.vitocal_7471107312373120_i_want_hot_water",
    "ww_boost_active": "switch.vitocal_7471107312373120_i_want_hot_water",
    "comfort_temp": "number.vitocal_7471107312373120_circuit_2_comfort_temperature",
    "normal_temp": "number.vitocal_7471107312373120_circuit_2_standard_temperature",
    "reduced_temp": "number.vitocal_7471107312373120_circuit_2_reduced_temperature",
    "curve_slope": "number.vitocal_7471107312373120_circuit_2_heating_curve_slope",
    "curve_shift": "number.vitocal_7471107312373120_circuit_2_heating_curve_level",
    "compressor_on": "binary_sensor.vitocal_7471107312373120_heat_pump_compressor_active",
    "compressor_phase": "sensor.vitocal_7471107312373120_refrigeration_circuit_mode",
    "compressor_hours": "sensor.vitocal_7471107312373120_compressor_operating_hours",
    "compressor_starts": "sensor.vitocal_7471107312373120_compressor_starts",
    "circ_pump_on": "binary_sensor.vitocal_7471107312373120_circuit_2_pump",
    "internal_pump_mod": "sensor.vitocal_7471107312373120_central_heating_pump_speed_percentage",
    "frost_protection": "binary_sensor.vitocal_7471107312373120_circuit_frost_protection",
    "outdoor_temp": "sensor.vitocal_7471107312373120_outside_temperature",
    "flow_temp": "sensor.vitocal_7471107312373120_flow_circuit2_temperature",
    "boiler_flow_temp": "sensor.vitocal_7471107312373120_flow_temperature",
    "return_temp": "sensor.vitocal_7471107312373120_return_temperature",
    "buffer_temp": "sensor.vitocal_7471107312373120_heating_buffer_temperature",
    "ww_temp": "sensor.vitocal_7471107312373120_domestic_hot_water_temperature",
    "primary_flow_temp": "sensor.vitocal_7471107312373120_primary_inlet_temperature",
    "secondary_flow_temp": "sensor.vitocal_7471107312373120_secondary_heat_exchanger_temperature",
    "flow_rate": "sensor.vitocal_7471107312373120_allengra_flow_rate",
    "pressure": "sensor.vitocal_7471107312373120_water_pressure",
    "hot_gas_temp": "sensor.vitocal_7471107312373120_compressor_outlet_temperature",
    "suction_gas_temp": "sensor.vitocal_7471107312373120_compressor_inlet_temperature",
    "suction_gas_pressure": "sensor.vitocal_7471107312373120_compressor_inlet_pressure",
    "evaporator_liquid_temp": "sensor.vitocal_7471107312373120_evaporation_vapor_temperature",
    "elec_power_w": "sensor.e3_vitocal_16_vitocal_leistung_positiv",
    "elec_power_meter_w": "sensor.smart_meter_ts_65a_3_wirkleistung_2",
    "thermal_power_kw": "sensor.vitocal_7471107312373120_thermal_power",
    "cop_live": "sensor.vitocal_7471107312373120_cop_currently",
    "cop_day": "sensor.vitocal_7471107312373120_cop_total_today",
    "scop_total": "sensor.vitocal_7471107312373120_cop_total_current_year",
    "scop_heating": "sensor.vitocal_7471107312373120_cop_heating_current_year",
    "scop_dhw": "sensor.vitocal_7471107312373120_cop_dhw_current_year",
    "rod_active_sensor": "binary_sensor.vitocal_7471107312373120_additional_heater_active",
    "rod_starts": "sensor.vitocal_7471107312373120_additional_heater_starts",
    "rod_hours": "sensor.vitocal_7471107312373120_additional_heater_operating_hours",
    "elec_day_vicare_kwh": "sensor.vitocal_7471107312373120_energy_consumption_total_today",
    "elec_day_heat_kwh": "sensor.vitocal_7471107312373120_energy_consumption_central_heating_today",
    "elec_day_dhw_kwh": "sensor.vitocal_7471107312373120_energy_consumption_domestic_hot_water_today",
    "heat_day_heat_kwh": "sensor.vitocal_7471107312373120_thermal_output_today",
    "heat_day_dhw_kwh": "sensor.vitocal_7471107312373120_warm_water_output_today",
}


def _sf(val: Any, digits: int | None = None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip().lower()
    if s in ("", "unknown", "unavailable", "none", "nan"):
        return None
    try:
        n = float(s)
    except ValueError:
        return None
    if n != n:
        return None
    return round(n, digits) if digits is not None else n


def _sb(state_obj: dict[str, Any] | None) -> bool | None:
    if not isinstance(state_obj, dict):
        return None
    s = str(state_obj.get("state") or "").strip().lower()
    if s in ("on", "true", "1", "heating", "running", "active"):
        return True
    if s in ("off", "false", "0", "idle", "standby", "inactive"):
        return False
    return None


class VitocalProviderConfig:
    """Persists active Vitocal provider (`vicare_cloud` vs `open3e_mqtt`) & custom entity overrides."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.mode: str = "vicare_cloud"
        self.open3e_overrides: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                m = str(raw.get("mode") or "vicare_cloud").strip()
                if m in PROVIDER_MODES:
                    self.mode = m
                ov = raw.get("open3e_overrides")
                if isinstance(ov, dict):
                    self.open3e_overrides = {
                        str(k): str(v).strip()
                        for k, v in ov.items()
                        if isinstance(k, str) and isinstance(v, str) and v.strip()
                    }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Vitocal-Provider-Config konnte nicht geladen werden: %s", exc)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "mode": self.mode,
            "open3e_overrides": self.open3e_overrides,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def update(
        self,
        *,
        mode: str | None = None,
        open3e_overrides: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if mode is not None:
            m = str(mode).strip()
            if m not in PROVIDER_MODES:
                raise ValueError(f"Ungueltiger Provider-Modus: {m} (erlaubt: {', '.join(PROVIDER_MODES)})")
            self.mode = m
        if open3e_overrides is not None:
            self.open3e_overrides = {
                str(k): str(v).strip()
                for k, v in open3e_overrides.items()
                if k in DEFAULT_VICARE_MAP and isinstance(v, str) and v.strip()
            }
        self.save()
        return self.to_dict()

    def active_map(self) -> dict[str, str]:
        if self.mode == "open3e_mqtt":
            return {**DEFAULT_OPEN3E_MAP, **self.open3e_overrides}
        return dict(DEFAULT_VICARE_MAP)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "label": PROVIDER_LABELS.get(self.mode, self.mode),
            "available_modes": [
                {"id": m, "label": PROVIDER_LABELS[m]} for m in PROVIDER_MODES
            ],
            "open3e_overrides": dict(self.open3e_overrides),
            "active_entities": self.active_map(),
        }


def extract_vitocal_live_snapshot(
    state_map: dict[str, dict[str, Any]],
    provider: VitocalProviderConfig,
) -> dict[str, Any]:
    """Read a normalized Vitocal 250-A live snapshot using the active provider mapping."""
    emap = provider.active_map()

    def _st(key: str) -> dict[str, Any] | None:
        eid = emap.get(key)
        if not eid:
            return None
        obj = state_map.get(eid)
        if obj is not None:
            return obj
        # In open3e mode, gracefully fall back to default ViCare entity if open3e entity isn't present yet
        if provider.mode == "open3e_mqtt":
            fb = DEFAULT_VICARE_MAP.get(key)
            if fb and fb != eid:
                return state_map.get(fb)
        return None

    def _num(key: str, digits: int = 1) -> float | None:
        obj = _st(key)
        return _sf(obj.get("state") if obj else None, digits)

    def _str(key: str) -> str | None:
        obj = _st(key)
        if not obj:
            return None
        s = str(obj.get("state") or "").strip()
        return None if s.lower() in ("", "unknown", "unavailable", "none") else s

    clim = _st("climate") or {}
    clim_attrs = clim.get("attributes") or {}
    wh = _st("water_heater") or {}
    wh_attrs = wh.get("attributes") or {}

    # Electrical power: prefer Smart Meter Heizung (100 % local, abs() handles negative sign)
    elec_w = _num("elec_power_w", 0)
    meter_w = _num("elec_power_meter_w", 0)
    if meter_w is not None:
        meter_w = abs(meter_w)
    if elec_w is None:
        elec_w = meter_w
    inv_w = _num("inverter_power_w", 0)

    # Thermal power (W)
    th_w = _num("thermal_power_w", 0)
    if th_w is None:
        th_kw = _num("thermal_power_kw", 3)
        if th_kw is not None:
            th_w = round(th_kw * 1000.0, 0)

    # Live COP (prefer sensor.vitocal_echter_cop, fallback thermal_w / elec_w)
    cop_live = _num("cop_live", 2)
    if cop_live is None and th_w is not None and elec_w is not None and elec_w >= 150:
        cop_live = round(th_w / elec_w, 2)

    flow_c = _num("flow_temp", 1)
    ret_c = _num("return_temp", 1)
    spread_k = round(flow_c - ret_c, 1) if (flow_c is not None and ret_c is not None) else None

    ww_mode = _str("ww_mode") or "efficient"
    # Use native CAN-bus additional_heater_active sensor when available; fallback to empirical rule
    rod_sensor_obj = _st("rod_active_sensor")
    if rod_sensor_obj is not None and str(rod_sensor_obj.get("state") or "").lower() in ("on", "off"):
        rod_likely_active = bool(_sb(rod_sensor_obj))
    else:
        rod_likely_active = bool((elec_w or 0) >= 4500)
    rod_risk = ww_mode == "efficient_with_min_comfort"

    # Check if primary provider entities are actually online
    primary_online = _str("outdoor_temp") is not None or _str("flow_temp") is not None or _str("operating_mode") is not None
    open3e_detected = any(
        k.startswith("sensor.open3e_")
        or k.startswith("binary_sensor.open3e_")
        or (k.startswith("sensor.vitocal_") and k.endswith("_connection_status"))
        for k in state_map.keys()
    )

    flow_rate_raw = _num("flow_rate", 2)
    flow_rate_unit = str(((_st("flow_rate") or {}).get("attributes") or {}).get("unit_of_measurement") or "").strip().lower()
    if flow_rate_raw is not None and (flow_rate_unit in ("l/h", "l/hr", "l/hour") or flow_rate_raw > 30.0):
        flow_rate_m3h = round(flow_rate_raw / 1000.0, 2)
    else:
        flow_rate_m3h = flow_rate_raw

    elec_day_total = _num("elec_day_total_kwh", 2)
    if elec_day_total is None:
        elec_day_total = _num("elec_day_vicare_kwh", 2)
    heat_day_total = _num("heat_day_total_kwh", 2)
    heat_day_h = _num("heat_day_heat_kwh", 2)
    heat_day_w = _num("heat_day_dhw_kwh", 2)
    if heat_day_total is None and (heat_day_h is not None or heat_day_w is not None):
        heat_day_total = round((heat_day_h or 0.0) + (heat_day_w or 0.0), 2)

    return {
        "provider_mode": provider.mode,
        "provider_label": PROVIDER_LABELS.get(provider.mode, provider.mode),
        "online": primary_online,
        "open3e_detected": open3e_detected,
        "operating_mode": _str("operating_mode") or str(clim.get("state") or "auto"),
        "operating_modes": list((_st("operating_mode") or {}).get("attributes", {}).get("options") or ["heating", "dhw", "standby"]),
        "hvac_mode": str(clim.get("state") or ""),
        "active_program": str(clim_attrs.get("active_vicare_program") or ""),
        "target_temp_c": _sf(clim_attrs.get("temperature"), 1) or _num("normal_temp", 1),
        "comfort_temp_c": _num("comfort_temp", 1),
        "normal_temp_c": _num("normal_temp", 1),
        "reduced_temp_c": _num("reduced_temp", 1),
        "curve_slope": _num("curve_slope", 2),
        "curve_shift_k": _num("curve_shift", 1),
        "ww_temp_c": _num("ww_temp", 1) or _sf(wh_attrs.get("current_temperature"), 1),
        "ww_target_c": _num("ww_target_temp", 0) or _sf(wh_attrs.get("temperature"), 0),
        "ww_hysteresis_on_k": _num("ww_hysteresis_on", 1),
        "ww_hysteresis_off_k": _num("ww_hysteresis_off", 1),
        "ww_mode": ww_mode,
        "ww_modes": list((_st("ww_mode") or {}).get("attributes", {}).get("options") or ["efficient", "efficient_with_min_comfort", "off"]),
        "ww_boost_active": bool(_sb(_st("ww_boost_active"))),
        "compressor_on": bool(_sb(_st("compressor_on"))),
        "compressor_phase": _str("compressor_phase") or "",
        "compressor_hours": _num("compressor_hours", 0),
        "compressor_starts": _num("compressor_starts", 0),
        "circ_pump_on": bool(_sb(_st("circ_pump_on"))),
        "internal_pump_on": bool(_sb(_st("internal_pump_on"))),
        "internal_pump_mod_pct": _num("internal_pump_mod", 0),
        "frost_protection": bool(_sb(_st("frost_protection"))),
        "outdoor_c": _num("outdoor_temp", 1),
        "flow_c": flow_c,
        "boiler_flow_c": _num("boiler_flow_temp", 1),
        "return_c": ret_c,
        "spread_k": spread_k,
        "buffer_c": _num("buffer_temp", 1),
        "primary_flow_c": _num("primary_flow_temp", 1),
        "secondary_flow_c": _num("secondary_flow_temp", 1),
        "flow_rate_m3h": flow_rate_m3h,
        "pressure_bar": _num("pressure", 2),
        # Refrigeration circuit details
        "circuit": {
            "hot_gas_c": _num("hot_gas_temp", 1),
            "suction_gas_c": _num("suction_gas_temp", 1),
            "suction_gas_bar": _num("suction_gas_pressure", 2),
            "condenser_liquid_c": _num("condenser_liquid_temp", 1),
            "evaporator_liquid_c": _num("evaporator_liquid_temp", 1),
            "evaporator_superheat_k": _num("evaporator_superheat", 1),
            "inverter_power_w": inv_w,
            "inverter_current_a": _num("inverter_current_a", 1),
            "inverter_temp_c": _num("inverter_temp_c", 1),
        },
        # Power & Efficiency
        "elec_power_w": elec_w,
        "elec_meter_w": meter_w,
        "thermal_power_w": th_w,
        "cop_live": cop_live,
        "cop_day": _num("cop_day", 2),
        "scop_total": _num("scop_total", 2),
        "scop_heating": _num("scop_heating", 2),
        "scop_dhw": _num("scop_dhw", 2),
        # Heating rod (Heizstab)
        "rod_active": rod_likely_active,
        "rod_risk_comfort": rod_risk,
        "rod_starts": _num("rod_starts", 0),
        "rod_hours": _num("rod_hours", 0),
        # Today's counters
        "today": {
            "elec_total_kwh": elec_day_total,
            "elec_heating_kwh": _num("elec_day_heat_kwh", 2),
            "elec_dhw_kwh": _num("elec_day_dhw_kwh", 2),
            "heat_total_kwh": heat_day_total,
            "heat_heating_kwh": heat_day_h,
            "heat_dhw_kwh": heat_day_w,
        },
    }


async def execute_vitocal_command(
    *,
    ha_client: Any,
    session: Any,
    provider: VitocalProviderConfig,
    action: str,
    value: Any = None,
) -> dict[str, Any]:
    """Execute a safe Vitocal control command via the active provider's HA entities."""
    if not ha_client or not ha_client.enabled:
        raise RuntimeError("Home Assistant Verbindung nicht aktiv.")
    emap = provider.active_map()
    act = str(action or "").strip().lower()

    if act == "operating_mode":
        opt = str(value or "").strip()
        if not opt:
            raise ValueError("Kein Betriebsmodus angegeben.")
        eid = emap["operating_mode"]
        ok = await ha_client.call_service(
            session, "select", "select_option", {"entity_id": eid, "option": opt}
        )
        if not ok:
            raise RuntimeError("Betriebsmodus konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": opt,
            "entity_id": eid,
            "sync_field": "operating_mode",
            "expected_value": opt,
            "sync_label": f"Betriebsmodus → {opt}",
        }

    if act == "ww_mode":
        opt = str(value or "").strip()
        if not opt:
            raise ValueError("Kein Warmwasser-Modus angegeben.")
        eid = emap["ww_mode"]
        ok = await ha_client.call_service(
            session, "select", "select_option", {"entity_id": eid, "option": opt}
        )
        if not ok:
            raise RuntimeError("Warmwasser-Modus konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": opt,
            "entity_id": eid,
            "sync_field": "ww_mode",
            "expected_value": opt,
            "sync_label": f"WW-Modus → {opt}",
        }

    if act == "ww_target_temp":
        t = float(value)
        t = max(30.0, min(60.0, round(t, 0)))
        eid = emap["ww_target_temp"]
        if eid.startswith("number."):
            ok = await ha_client.call_service(
                session, "number", "set_value", {"entity_id": eid, "value": t}
            )
        else:
            wh_eid = emap["water_heater"]
            eid = wh_eid
            ok = await ha_client.call_service(
                session, "water_heater", "set_temperature", {"entity_id": wh_eid, "temperature": t}
            )
        if not ok:
            raise RuntimeError("Warmwasser-Solltemperatur konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": t,
            "entity_id": eid,
            "sync_field": "ww_target_c",
            "expected_value": t,
            "sync_label": f"WW-Soll → {int(t)} °C",
        }

    if act == "normal_temp":
        t = float(value)
        t = max(14.0, min(26.0, round(t, 0)))
        eid = emap["normal_temp"]
        ok = await ha_client.call_service(
            session, "number", "set_value", {"entity_id": eid, "value": t}
        )
        if not ok:
            raise RuntimeError("Heizkreis-Solltemperatur konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": t,
            "entity_id": eid,
            "sync_field": "normal_temp_c",
            "expected_value": t,
            "sync_label": f"Normal → {int(t)} °C",
        }

    if act == "comfort_temp":
        t = float(value)
        t = max(14.0, min(28.0, round(t, 0)))
        eid = emap["comfort_temp"]
        ok = await ha_client.call_service(
            session, "number", "set_value", {"entity_id": eid, "value": t}
        )
        if not ok:
            raise RuntimeError("Komfort-Temperatur konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": t,
            "entity_id": eid,
            "sync_field": "comfort_temp_c",
            "expected_value": t,
            "sync_label": f"Komfort → {int(t)} °C",
        }

    if act == "reduced_temp":
        t = float(value)
        t = max(10.0, min(24.0, round(t, 0)))
        eid = emap["reduced_temp"]
        ok = await ha_client.call_service(
            session, "number", "set_value", {"entity_id": eid, "value": t}
        )
        if not ok:
            raise RuntimeError("Reduziert-Temperatur konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": t,
            "entity_id": eid,
            "sync_field": "reduced_temp_c",
            "expected_value": t,
            "sync_label": f"Reduziert → {int(t)} °C",
        }

    if act == "ww_hysteresis_on":
        t = float(value)
        t = max(1.0, min(10.0, round(t * 2) / 2))
        eid = emap["ww_hysteresis_on"]
        ok = await ha_client.call_service(
            session, "number", "set_value", {"entity_id": eid, "value": t}
        )
        if not ok:
            raise RuntimeError("Einschalt-Hysterese konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": t,
            "entity_id": eid,
            "sync_field": "ww_hysteresis_on_k",
            "expected_value": t,
            "sync_label": f"Ein-Hysterese → {t:.1f} K",
        }

    if act == "ww_hysteresis_off":
        t = float(value)
        t = max(0.0, min(2.5, round(t * 2) / 2))
        eid = emap["ww_hysteresis_off"]
        ok = await ha_client.call_service(
            session, "number", "set_value", {"entity_id": eid, "value": t}
        )
        if not ok:
            raise RuntimeError("Ausschalt-Hysterese konnte nicht gesetzt werden.")
        return {
            "action": act,
            "value": t,
            "entity_id": eid,
            "sync_field": "ww_hysteresis_off_k",
            "expected_value": t,
            "sync_label": f"Aus-Hysterese → {t:.1f} K",
        }

    if act == "ww_boost_start":
        eid = emap["ww_boost_start"]
        if eid.startswith("switch."):
            ok = await ha_client.call_service(session, "switch", "turn_on", {"entity_id": eid})
        else:
            ok = await ha_client.call_service(session, "button", "press", {"entity_id": eid})
        if not ok:
            raise RuntimeError("Warmwasser-Einmalladung konnte nicht gestartet werden.")
        return {
            "action": act,
            "value": True,
            "entity_id": eid,
            "sync_field": "ww_boost_active",
            "expected_value": True,
            "sync_label": "WW-Einmalladung gestartet",
        }

    if act == "ww_boost_stop":
        eid = emap["ww_boost_stop"]
        if eid.startswith("switch."):
            ok = await ha_client.call_service(session, "switch", "turn_off", {"entity_id": eid})
        else:
            ok = await ha_client.call_service(session, "button", "press", {"entity_id": eid})
        if not ok:
            raise RuntimeError("Warmwasser-Einmalladung konnte nicht gestoppt werden.")
        return {
            "action": act,
            "value": False,
            "entity_id": eid,
            "sync_field": "ww_boost_active",
            "expected_value": False,
            "sync_label": "WW-Einmalladung gestoppt",
        }

    raise ValueError(f"Unbekannte Vitocal-Aktion: {act}")


# ── Optimistic UI & Cloud Sync-Lock ──────────────────────────────────────────

def _schedule_signature(sched: dict[str, Any]) -> dict[str, list[tuple[str, str, str]]]:
    if not isinstance(sched, dict):
        return {}
    sig: dict[str, list[tuple[str, str, str]]] = {}
    for d in WEEKDAYS:
        entries = sched.get(d) or []
        norm_list: list[tuple[str, str, str]] = []
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e, dict):
                    norm_list.append(
                        (
                            str(e.get("start") or ""),
                            str(e.get("end") or ""),
                            str(e.get("mode") or ""),
                        )
                    )
        sig[d] = norm_list
    return sig


def _values_match(actual: Any, expected: Any) -> bool:
    if actual is None or expected is None:
        return False
    if isinstance(expected, bool) or isinstance(actual, bool):
        return bool(actual) is bool(expected)
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(float(actual) - float(expected)) <= 0.05
    if isinstance(expected, dict) and isinstance(actual, dict):
        # Handle schedule dicts & hygiene dicts cleanly
        if any(d in expected for d in WEEKDAYS):
            return _schedule_signature(actual) == _schedule_signature(expected)
        for k, ev in expected.items():
            if not _values_match(actual.get(k), ev):
                return False
        return True
    if isinstance(expected, list) and isinstance(actual, list):
        return [str(x).lower() for x in actual] == [str(x).lower() for x in expected]
    return str(actual).strip().lower() == str(expected).strip().lower()


class VitocalSyncLock:
    """Short-lived optimistic lock holding pending ViCare Cloud targets until confirmed.

    When provider_mode == 'open3e_mqtt' (real-time local CAN bus), locks are skipped
    so confirmations happen immediately without any cloud hold window.
    """

    def __init__(self, ttl_seconds: float = 110.0) -> None:
        self.ttl_seconds = max(15.0, float(ttl_seconds))
        self._lock = threading.RLock()
        self._entries: dict[str, dict[str, Any]] = {}

    def set_pending(
        self,
        field: str,
        expected: Any,
        *,
        provider_mode: str,
        label: str = "",
    ) -> None:
        with self._lock:
            if provider_mode == "open3e_mqtt":
                self._entries.pop(field, None)
                return
            now_m = time.monotonic()
            self._entries[field] = {
                "expected": expected,
                "set_at_mono": now_m,
                "expires_at_mono": now_m + self.ttl_seconds,
                "set_at_iso": datetime.now(timezone.utc).isoformat(),
                "label": label or field,
            }

    def clear(self, field: str | None = None) -> None:
        with self._lock:
            if field is None:
                self._entries.clear()
            else:
                self._entries.pop(field, None)

    def reconcile(
        self,
        field: str,
        actual: Any,
        *,
        provider_mode: str,
    ) -> tuple[Any, dict[str, Any] | None]:
        with self._lock:
            if provider_mode == "open3e_mqtt":
                self._entries.pop(field, None)
                return (actual, None)
            entry = self._entries.get(field)
            if not entry:
                return (actual, None)
            now_m = time.monotonic()
            if now_m >= entry["expires_at_mono"]:
                self._entries.pop(field, None)
                return (actual, None)
            if _values_match(actual, entry["expected"]):
                self._entries.pop(field, None)
                return (actual, None)
            return (
                entry["expected"],
                {
                    "expected": entry["expected"],
                    "since": entry["set_at_iso"],
                    "remaining_s": max(1, int(entry["expires_at_mono"] - now_m)),
                    "label": entry["label"],
                },
            )

    def get_pending_map(self, *, provider_mode: str) -> dict[str, dict[str, Any]]:
        if provider_mode == "open3e_mqtt":
            return {}
        with self._lock:
            now_m = time.monotonic()
            out: dict[str, dict[str, Any]] = {}
            expired: list[str] = []
            for k, entry in self._entries.items():
                if now_m >= entry["expires_at_mono"]:
                    expired.append(k)
                    continue
                out[k] = {
                    "expected": entry["expected"],
                    "since": entry["set_at_iso"],
                    "remaining_s": max(1, int(entry["expires_at_mono"] - now_m)),
                    "label": entry["label"],
                }
            for k in expired:
                self._entries.pop(k, None)
            return out

    def apply_to_live_snapshot(
        self,
        snapshot: dict[str, Any],
        *,
        provider_mode: str,
    ) -> dict[str, Any]:
        out = dict(snapshot)
        reconcile_fields = (
            "operating_mode",
            "ww_mode",
            "ww_target_c",
            "normal_temp_c",
            "comfort_temp_c",
            "reduced_temp_c",
            "ww_hysteresis_on_k",
            "ww_hysteresis_off_k",
            "ww_boost_active",
        )
        pending: dict[str, dict[str, Any]] = {}
        for f in reconcile_fields:
            val, pinfo = self.reconcile(f, out.get(f), provider_mode=provider_mode)
            out[f] = val
            if pinfo:
                pending[f] = pinfo
        if "ww_mode" in out:
            out["rod_risk_comfort"] = out["ww_mode"] == "efficient_with_min_comfort"
        # Include any non-live pending locks (schedules / hygiene) as well
        for k, v in self.get_pending_map(provider_mode=provider_mode).items():
            if k not in reconcile_fields:
                pending[k] = v
        out["pending_sync"] = pending
        return out


# ── Weekly Schedules, Hygiene Program & Provider Transport ───────────────────

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
HYGIENE_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
VIESSMANN_IOT_BASE = "https://api.viessmann-climatesolutions.com/iot/v2"
_TIME_RE = re.compile(r"^([01]\d|2[0-4]):([0-5]\d)$")

DEFAULT_HEATING_SCHEDULE: dict[str, list[dict[str, Any]]] = {
    d: (
        [
            {"start": "04:00", "end": "07:00", "mode": "normal", "position": 0},
            {"start": "15:30", "end": "18:00", "mode": "normal", "position": 1},
            {"start": "18:00", "end": "22:40", "mode": "comfort", "position": 2},
        ]
        if d in ("mon", "tue", "wed", "thu", "fri")
        else [
            {"start": "06:00", "end": "16:30", "mode": "normal", "position": 0},
            {"start": "16:30", "end": "23:00", "mode": "comfort", "position": 1},
        ]
    )
    for d in WEEKDAYS
}

DEFAULT_DHW_SCHEDULE: dict[str, list[dict[str, Any]]] = {
    d: [{"start": "04:40", "end": "22:30", "mode": "on", "position": 0}]
    for d in WEEKDAYS
}


def _hhmm_to_min(hhmm: str) -> int:
    m = _TIME_RE.match(str(hhmm or "").strip())
    if not m:
        raise ValueError(f"Ungültige Uhrzeit '{hhmm}' (erwartet HH:MM).")
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh == 24 and mm != 0:
        raise ValueError(f"Ungültige Uhrzeit '{hhmm}' (nach 24:00 nicht möglich).")
    if mm % 10 != 0:
        raise ValueError(f"Uhrzeit '{hhmm}' muss im 10-Minuten-Raster liegen (z. B. :00, :10, :20).")
    return hh * 60 + mm


def _min_to_hhmm(minutes: int) -> str:
    m = max(0, min(1440, int(minutes)))
    return f"{m // 60:02d}:{m % 60:02d}"


def validate_and_normalize_schedule(
    raw_schedule: dict[str, Any],
    *,
    kind: str,
) -> dict[str, list[dict[str, Any]]]:
    """Validate & normalize ViCare 7-day schedule (`heating` or `dhw`), rejecting overlaps."""
    if not isinstance(raw_schedule, dict):
        raise ValueError("Zeitprogramm muss ein Objekt mit Wochentagen (mon..sun) sein.")
    k = str(kind or "heating").strip().lower()
    allowed_modes = ("normal", "comfort") if k == "heating" else ("on",)
    default_mode = "normal" if k == "heating" else "on"

    out: dict[str, list[dict[str, Any]]] = {}
    for day in WEEKDAYS:
        entries = raw_schedule.get(day) or []
        if not isinstance(entries, list):
            raise ValueError(f"Ungültige Einträge für Tag '{day}'.")
        if len(entries) > 4:
            raise ValueError(f"Maximal 4 Zeitfenster pro Tag erlaubt ({day} hat {len(entries)}).")
        parsed: list[tuple[int, int, str]] = []
        for idx, item in enumerate(entries):
            if not isinstance(item, dict):
                raise ValueError(f"Ungültiges Zeitfenster {idx + 1} an {day}.")
            s_min = _hhmm_to_min(str(item.get("start") or ""))
            e_min = _hhmm_to_min(str(item.get("end") or ""))
            if s_min >= e_min:
                raise ValueError(f"{day}: Startzeit ({item.get('start')}) muss vor Endzeit ({item.get('end')}) liegen.")
            mode = str(item.get("mode") or default_mode).strip().lower()
            if mode not in allowed_modes:
                raise ValueError(
                    f"{day}: Ungültiger Modus '{mode}' (erlaubt: {', '.join(allowed_modes)})."
                )
            parsed.append((s_min, e_min, mode))
        parsed.sort(key=lambda t: (t[0], t[1]))
        for i in range(1, len(parsed)):
            if parsed[i][0] < parsed[i - 1][1]:
                raise ValueError(
                    f"{day}: Zeitfenster überschneiden sich ({_min_to_hhmm(parsed[i - 1][0])}–{_min_to_hhmm(parsed[i - 1][1])} und {_min_to_hhmm(parsed[i][0])}–{_min_to_hhmm(parsed[i][1])})."
                )
        out[day] = [
            {
                "start": _min_to_hhmm(s_m),
                "end": _min_to_hhmm(e_m),
                "mode": md,
                "position": pos,
            }
            for pos, (s_m, e_m, md) in enumerate(parsed)
        ]
    return out


def convert_heating_to_dhw_schedule(
    heating_schedule: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    """Convert heating slots (normal/comfort) into merged DHW 'on' release windows (max 4/day)."""
    norm_heat = validate_and_normalize_schedule(heating_schedule, kind="heating")
    out: dict[str, list[dict[str, Any]]] = {}
    for day in WEEKDAYS:
        merged: list[list[int]] = []
        for item in norm_heat[day]:
            s_m = _hhmm_to_min(item["start"])
            e_m = _hhmm_to_min(item["end"])
            if merged and s_m <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e_m)
            else:
                merged.append([s_m, e_m])
        out[day] = [
            {
                "start": _min_to_hhmm(s_m),
                "end": _min_to_hhmm(e_m),
                "mode": "on",
                "position": idx,
            }
            for idx, (s_m, e_m) in enumerate(merged[:4])
        ]
    return out


def _collect_features_map(diag_payload: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    feats: dict[str, dict[str, Any]] = {}

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
        elif isinstance(node, dict):
            fn = node.get("feature")
            if isinstance(fn, str) and fn:
                feats[fn] = node
            for k in ("data", "features", "devices", "body"):
                if k in node:
                    _walk(node[k])

    if diag_payload:
        _walk(diag_payload)
    return feats


def _select_vitocal_iot_target(payload: dict[str, Any]) -> tuple[str, str, str] | None:
    """Pick the heatpump IoT device (e.g. id='0', E3_Vitocal_16) instead of gateway or RoomControl."""
    best: tuple[int, tuple[str, str, str]] | None = None
    for inst in payload.get("data") or []:
        inst_id = str(inst.get("id") or "")
        for gw in inst.get("gateways") or []:
            gw_serial = str(gw.get("serial") or "")
            if not (inst_id and gw_serial):
                continue
            for dev in gw.get("devices") or []:
                dev_id = str(dev.get("id") or "")
                dev_type = str(dev.get("deviceType") or "").lower()
                model_id = str(dev.get("modelId") or "").lower()
                roles_txt = " ".join(str(r).lower() for r in (dev.get("roles") or []))
                if (
                    not dev_id
                    or dev_id.lower() == "gateway"
                    or dev_type == "gateway"
                    or "roomcontrol" in dev_id.lower()
                    or "roomcontrol" in model_id
                    or "smartroomcontrol" in roles_txt
                ):
                    continue
                score = 0
                if (
                    "vitocal" in model_id
                    or "type:heatpump" in roles_txt
                    or "type:dhw" in roles_txt
                    or "type:heating" in roles_txt
                ):
                    score += 100
                if dev_id == "0":
                    score += 50
                if dev_type == "heating":
                    score += 30
                cand = (score, (inst_id, gw_serial, dev_id))
                if best is None or cand[0] > best[0]:
                    best = cand
    return best[1] if best is not None else None


class VitocalScheduleService:
    """Reads & writes Vitocal 250-A weekly schedules and hygiene settings (Cloud + open3e)."""

    def __init__(
        self,
        *,
        data_dir: Path,
        ha_config_dir: Path | None,
        provider: VitocalProviderConfig,
        sync_lock: VitocalSyncLock,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.ha_config_dir = Path(ha_config_dir) if ha_config_dir else None
        self.provider = provider
        self.sync_lock = sync_lock
        self.local_file = self.data_dir / "vitocal_schedules_local.json"
        self._iot_target_cache: tuple[str, str, str] | None = None
        self._circuit_feature_cache: str = "heating.circuits.1.heating.schedule"

    def _read_ha_vicare_access_token(self) -> str | None:
        """Read current ViCare OAuth2 access_token strictly in memory (never store or log)."""
        if not self.ha_config_dir:
            return None
        ce = self.ha_config_dir / ".storage" / "core.config_entries"
        if not ce.is_file():
            return None
        try:
            raw = json.loads(ce.read_text(encoding="utf-8"))
            for entry in (raw.get("data") or {}).get("entries") or []:
                if str(entry.get("domain") or "").lower() == "vicare":
                    tok = ((entry.get("data") or {}).get("token") or {}).get("access_token")
                    if isinstance(tok, str) and tok.strip():
                        return tok.strip()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Konnte ViCare config_entry nicht lesen: %s", exc)
        return None

    async def _discover_iot_target(
        self, sess: aiohttp.ClientSession, access_token: str
    ) -> tuple[str, str, str] | None:
        if self._iot_target_cache is not None:
            return self._iot_target_cache
        headers = {"Authorization": f"Bearer {access_token}"}
        async with sess.get(
            f"{VIESSMANN_IOT_BASE}/equipment/installations?includeGateways=true",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                return None
            payload = await resp.json()
        target = _select_vitocal_iot_target(payload)
        if target is not None:
            self._iot_target_cache = target
            return self._iot_target_cache
        return None

    async def _execute_vicare_iot_command(
        self,
        *,
        ha_client: Any,
        feature: str,
        command: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a Viessmann IoT v2 feature command using HA's OAuth2 access_token."""
        token = self._read_ha_vicare_access_token()
        if not token:
            raise RuntimeError(
                "Kein aktiver ViCare-Access-Token in Home Assistant gefunden (.storage/core.config_entries)."
            )

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as sess:
            for attempt in range(2):
                target = await self._discover_iot_target(sess, token)
                if target is None and attempt == 0 and ha_client and ha_client.enabled:
                    # Refresh HA ViCare token safely via HA integration poll and retry
                    emap = self.provider.active_map()
                    await ha_client.call_service(
                        sess,
                        "homeassistant",
                        "update_entity",
                        {"entity_id": emap["outdoor_temp"]},
                        timeout=15.0,
                    )
                    await asyncio.sleep(2.5)
                    self._iot_target_cache = None
                    token = self._read_ha_vicare_access_token() or token
                    target = await self._discover_iot_target(sess, token)
                if target is None:
                    raise RuntimeError("Viessmann Anlage/Gateway konnte über IoT v2 nicht ermittelt werden.")

                inst_id, gw_serial, dev_id = target
                url = (
                    f"{VIESSMANN_IOT_BASE}/features/installations/{inst_id}"
                    f"/gateways/{gw_serial}/devices/{dev_id}/features/{feature}/commands/{command}"
                )
                async with sess.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    json=params,
                ) as resp:
                    if resp.status == 401 and attempt == 0 and ha_client and ha_client.enabled:
                        emap = self.provider.active_map()
                        await ha_client.call_service(
                            sess,
                            "homeassistant",
                            "update_entity",
                            {"entity_id": emap["outdoor_temp"]},
                            timeout=15.0,
                        )
                        await asyncio.sleep(2.5)
                        token = self._read_ha_vicare_access_token() or token
                        continue
                    txt = await resp.text()
                    if resp.status not in (200, 201, 202, 204):
                        raise RuntimeError(
                            f"Viessmann IoT-Befehl {feature}/{command} fehlgeschlagen (HTTP {resp.status}): {txt[:240]}"
                        )
                    return {"ok": True, "status": resp.status, "feature": feature, "command": command}

        raise RuntimeError(f"Viessmann IoT-Befehl {feature}/{command} nach Token-Refresh fehlgeschlagen.")

    def _read_local_open3e_state(self) -> dict[str, Any]:
        if self.local_file.is_file():
            try:
                raw = json.loads(self.local_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except (OSError, json.JSONDecodeError):
                pass
        return {
            "heating_schedule": DEFAULT_HEATING_SCHEDULE,
            "dhw_schedule": DEFAULT_DHW_SCHEDULE,
            "hygiene": {"enabled": True, "active": False, "mode": "weekly", "weekday": "Wed", "start_hour": 2, "start_minute": 30, "target_temp_c": 60},
        }

    def _write_local_open3e_state(self, data: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.local_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.local_file)

    async def get_schedules_payload(
        self,
        *,
        ha_client: Any,
        state_map: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Return normalized heating & DHW schedules, hygiene settings, temps, hysteresis & sync locks."""
        pmode = self.provider.mode
        live = extract_vitocal_live_snapshot(state_map, self.provider)
        live = self.sync_lock.apply_to_live_snapshot(live, provider_mode=pmode)

        circuit_feat = self._circuit_feature_cache
        heating_sched: dict[str, list[dict[str, Any]]] = {d: [] for d in WEEKDAYS}
        heating_active = True
        dhw_sched: dict[str, list[dict[str, Any]]] = {d: [] for d in WEEKDAYS}
        dhw_active = True
        hygiene: dict[str, Any] = {
            "enabled": True,
            "active": False,
            "mode": "weekly",
            "weekday": "Wed",
            "start_hour": 2,
            "start_minute": 30,
            "target_temp_c": 60,
        }
        cloud_api_ready = False
        diag_source = "none"

        if pmode == "open3e_mqtt":
            local = self._read_local_open3e_state()
            heating_sched = validate_and_normalize_schedule(
                local.get("heating_schedule") or DEFAULT_HEATING_SCHEDULE, kind="heating"
            )
            dhw_sched = validate_and_normalize_schedule(
                local.get("dhw_schedule") or DEFAULT_DHW_SCHEDULE, kind="dhw"
            )
            hygiene.update(local.get("hygiene") or {})
            diag_source = "open3e_local"
        else:
            cloud_api_ready = bool(self._read_ha_vicare_access_token())
            diag_payload: dict[str, Any] | None = None
            if ha_client and ha_client.enabled:
                async with aiohttp.ClientSession() as sess:
                    diag_payload = await ha_client.fetch_vicare_diagnostics(sess, timeout=15.0)
            feats = _collect_features_map(diag_payload)
            if feats:
                diag_source = "ha_diagnostics"
                # Detect active heating circuit schedule (.1. vs .0.)
                for cand in ("heating.circuits.1.heating.schedule", "heating.circuits.0.heating.schedule"):
                    if cand in feats:
                        circuit_feat = cand
                        self._circuit_feature_cache = cand
                        break
                hs_props = (feats.get(circuit_feat) or {}).get("properties") or {}
                heating_active = bool(((hs_props.get("active") or {}).get("value")) if isinstance(hs_props.get("active"), dict) else True)
                raw_h = ((hs_props.get("entries") or {}).get("value")) or {}
                if isinstance(raw_h, dict) and any(d in raw_h for d in WEEKDAYS):
                    heating_sched = validate_and_normalize_schedule(raw_h, kind="heating")

                ds_props = (feats.get("heating.dhw.schedule") or {}).get("properties") or {}
                dhw_active = bool(((ds_props.get("active") or {}).get("value")) if isinstance(ds_props.get("active"), dict) else True)
                raw_d = ((ds_props.get("entries") or {}).get("value")) or {}
                if isinstance(raw_d, dict) and any(d in raw_d for d in WEEKDAYS):
                    dhw_sched = validate_and_normalize_schedule(raw_d, kind="dhw")

                hy_props = (feats.get("heating.dhw.hygiene") or {}).get("properties") or {}
                tr_props = (feats.get("heating.dhw.hygiene.trigger") or {}).get("properties") or {}
                ht_props = (feats.get("heating.dhw.temperature.hygiene") or {}).get("properties") or {}
                if isinstance(hy_props.get("enabled"), dict):
                    hygiene["enabled"] = bool(hy_props["enabled"].get("value"))
                if isinstance(hy_props.get("active"), dict):
                    hygiene["active"] = bool(hy_props["active"].get("value"))
                wds = ((tr_props.get("weekdays") or {}).get("value")) or []
                if isinstance(wds, list) and len(wds) == 1:
                    hygiene["mode"] = "weekly"
                    hygiene["weekday"] = str(wds[0])
                elif isinstance(wds, list) and len(wds) >= 7:
                    hygiene["mode"] = "daily"
                if isinstance(tr_props.get("startHour"), dict) and tr_props["startHour"].get("value") is not None:
                    hygiene["start_hour"] = int(tr_props["startHour"]["value"])
                if isinstance(tr_props.get("startMinute"), dict) and tr_props["startMinute"].get("value") is not None:
                    hygiene["start_minute"] = int(tr_props["startMinute"]["value"])
                if isinstance(ht_props.get("value"), dict) and ht_props["value"].get("value") is not None:
                    hygiene["target_temp_c"] = int(round(float(ht_props["value"]["value"])))

        # Reconcile optimistic Cloud Sync-Lock values
        heating_sched, hs_lock = self.sync_lock.reconcile("heating_schedule", heating_sched, provider_mode=pmode)
        dhw_sched, ds_lock = self.sync_lock.reconcile("dhw_schedule", dhw_sched, provider_mode=pmode)
        hygiene, hyg_lock = self.sync_lock.reconcile("hygiene", hygiene, provider_mode=pmode)

        pending = dict(live.get("pending_sync") or {})
        if hs_lock:
            pending["heating_schedule"] = hs_lock
        if ds_lock:
            pending["dhw_schedule"] = ds_lock
        if hyg_lock:
            pending["hygiene"] = hyg_lock

        return {
            "provider_mode": pmode,
            "cloud_api_ready": cloud_api_ready,
            "diag_source": diag_source,
            "circuit_feature": circuit_feat,
            "heating_active": heating_active,
            "heating_schedule": heating_sched,
            "dhw_active": dhw_active,
            "dhw_schedule": dhw_sched,
            "hygiene": hygiene,
            "temps": {
                "reduced_temp_c": live.get("reduced_temp_c"),
                "normal_temp_c": live.get("normal_temp_c"),
                "comfort_temp_c": live.get("comfort_temp_c"),
                "ww_target_c": live.get("ww_target_c"),
                "ww_mode": live.get("ww_mode"),
            },
            "hysteresis": {
                "on_k": live.get("ww_hysteresis_on_k"),
                "off_k": live.get("ww_hysteresis_off_k"),
            },
            "pending_sync": pending,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }

    async def apply_schedule_update(
        self,
        *,
        ha_client: Any,
        state_map: dict[str, dict[str, Any]],
        kind: str,
        action: str,
        schedule: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate & write heating/dhw weekly schedule via active provider (Cloud IoT v2 or open3e MQTT)."""
        k = str(kind or "").strip().lower()
        if k not in ("heating", "dhw"):
            raise ValueError("Ungültiger Zeitprogramm-Typ (erwartet 'heating' oder 'dhw').")
        act = str(action or "set").strip().lower()
        if act not in ("set", "reset", "copy_from_heating"):
            raise ValueError("Ungültige Aktion (erlaubt: set, reset, copy_from_heating).")

        pmode = self.provider.mode
        cur_payload = await self.get_schedules_payload(ha_client=ha_client, state_map=state_map)
        feature = cur_payload["circuit_feature"] if k == "heating" else "heating.dhw.schedule"
        sync_field = "heating_schedule" if k == "heating" else "dhw_schedule"

        if act == "reset":
            target_sched = (
                validate_and_normalize_schedule(DEFAULT_HEATING_SCHEDULE, kind="heating")
                if k == "heating"
                else validate_and_normalize_schedule(DEFAULT_DHW_SCHEDULE, kind="dhw")
            )
            if pmode == "open3e_mqtt":
                local = self._read_local_open3e_state()
                local[sync_field] = target_sched
                self._write_local_open3e_state(local)
                if ha_client and ha_client.enabled:
                    async with aiohttp.ClientSession() as sess:
                        await ha_client.call_service(
                            sess, "mqtt", "publish",
                            {"topic": "open3e/cmnd", "payload": json.dumps({"cmd": f"{k}_schedule_reset", "schedule": target_sched})},
                        )
            else:
                await self._execute_vicare_iot_command(
                    ha_client=ha_client,
                    feature=feature,
                    command="resetSchedule",
                    params={},
                )
                self.sync_lock.set_pending(
                    sync_field,
                    target_sched,
                    provider_mode=pmode,
                    label=f"Zeitprogramm {'Heizung' if k == 'heating' else 'Warmwasser'} zurücksetzen",
                )
        else:
            if act == "copy_from_heating":
                if k != "dhw":
                    raise ValueError("'copy_from_heating' ist nur für Warmwasser verfügbar.")
                target_sched = convert_heating_to_dhw_schedule(
                    schedule if isinstance(schedule, dict) else cur_payload["heating_schedule"]
                )
            else:
                if not isinstance(schedule, dict):
                    raise ValueError("Zeitprogramm-Daten fehlen.")
                target_sched = validate_and_normalize_schedule(schedule, kind=k)

            # Viessmann IoT expects clean {start, end, mode} or {start, end, mode, position}
            api_sched = {
                day: [
                    {"start": item["start"], "end": item["end"], "mode": item["mode"], "position": item["position"]}
                    for item in target_sched[day]
                ]
                for day in WEEKDAYS
            }
            if pmode == "open3e_mqtt":
                local = self._read_local_open3e_state()
                local[sync_field] = target_sched
                self._write_local_open3e_state(local)
                if ha_client and ha_client.enabled:
                    async with aiohttp.ClientSession() as sess:
                        await ha_client.call_service(
                            sess, "mqtt", "publish",
                            {"topic": "open3e/cmnd", "payload": json.dumps({"cmd": f"{k}_schedule_set", "schedule": api_sched})},
                        )
            else:
                await self._execute_vicare_iot_command(
                    ha_client=ha_client,
                    feature=feature,
                    command="setSchedule",
                    params={"newSchedule": api_sched},
                )
                self.sync_lock.set_pending(
                    sync_field,
                    target_sched,
                    provider_mode=pmode,
                    label=f"Zeitprogramm {'Heizung' if k == 'heating' else 'Warmwasser'}",
                )

        return await self.get_schedules_payload(ha_client=ha_client, state_map=state_map)

    async def apply_hygiene_update(
        self,
        *,
        ha_client: Any,
        state_map: dict[str, dict[str, Any]],
        enabled: bool | None = None,
        active: bool | None = None,
        target_temp_c: int | None = None,
        mode: str | None = None,
        weekday: str | None = None,
        start_hour: int | None = None,
        start_minute: int | None = None,
    ) -> dict[str, Any]:
        """Update Vitocal DHW Hygiene (Legionella) program settings via active provider."""
        pmode = self.provider.mode
        cur_payload = await self.get_schedules_payload(ha_client=ha_client, state_map=state_map)
        new_hyg = dict(cur_payload["hygiene"])
        if enabled is not None:
            new_hyg["enabled"] = bool(enabled)
        if active is not None:
            new_hyg["active"] = bool(active)
        if target_temp_c is not None:
            new_hyg["target_temp_c"] = max(10, min(85, int(round(float(target_temp_c)))))
        if mode is not None:
            m_clean = str(mode).strip().lower()
            if m_clean not in ("weekly", "daily"):
                raise ValueError("Hygiene-Modus muss 'weekly' oder 'daily' sein.")
            new_hyg["mode"] = m_clean
        if weekday is not None:
            wd_match = next((w for w in HYGIENE_WEEKDAYS if w.lower() == str(weekday).strip().lower()), None)
            if not wd_match:
                raise ValueError(f"Ungültiger Wochentag '{weekday}' (erlaubt: {', '.join(HYGIENE_WEEKDAYS)}).")
            new_hyg["weekday"] = wd_match
        if start_hour is not None:
            new_hyg["start_hour"] = max(0, min(23, int(start_hour)))
        if start_minute is not None:
            mm = max(0, min(50, int(start_minute)))
            if mm % 10 != 0:
                raise ValueError("Start-Minute muss im 10-Minuten-Raster liegen (0..50).")
            new_hyg["start_minute"] = mm

        if pmode == "open3e_mqtt":
            local = self._read_local_open3e_state()
            local["hygiene"] = new_hyg
            self._write_local_open3e_state(local)
            if ha_client and ha_client.enabled:
                async with aiohttp.ClientSession() as sess:
                    await ha_client.call_service(
                        sess, "mqtt", "publish",
                        {"topic": "open3e/cmnd", "payload": json.dumps({"cmd": "hygiene_set", "hygiene": new_hyg})},
                    )
        else:
            if enabled is not None:
                await self._execute_vicare_iot_command(
                    ha_client=ha_client,
                    feature="heating.dhw.hygiene",
                    command="setEnabled",
                    params={"enabled": bool(new_hyg["enabled"])},
                )
            if active is not None:
                await self._execute_vicare_iot_command(
                    ha_client=ha_client,
                    feature="heating.dhw.hygiene",
                    command="setActive",
                    params={"active": bool(new_hyg["active"])},
                )
            if target_temp_c is not None:
                await self._execute_vicare_iot_command(
                    ha_client=ha_client,
                    feature="heating.dhw.temperature.hygiene",
                    command="setTemperature",
                    params={"targetTemperature": int(new_hyg["target_temp_c"])},
                )
            if any(x is not None for x in (mode, weekday, start_hour, start_minute)):
                if new_hyg["mode"] == "daily":
                    await self._execute_vicare_iot_command(
                        ha_client=ha_client,
                        feature="heating.dhw.hygiene.trigger",
                        command="triggerDaily",
                        params={
                            "startHour": int(new_hyg["start_hour"]),
                            "startMinute": int(new_hyg["start_minute"]),
                        },
                    )
                else:
                    await self._execute_vicare_iot_command(
                        ha_client=ha_client,
                        feature="heating.dhw.hygiene.trigger",
                        command="triggerOncePerWeek",
                        params={
                            "startHour": int(new_hyg["start_hour"]),
                            "startMinute": int(new_hyg["start_minute"]),
                            "weekday": str(new_hyg["weekday"]),
                        },
                    )
            self.sync_lock.set_pending(
                "hygiene",
                new_hyg,
                provider_mode=pmode,
                label="Hygieneprogramm",
            )

        return await self.get_schedules_payload(ha_client=ha_client, state_map=state_map)
