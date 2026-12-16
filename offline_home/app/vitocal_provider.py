"""Provider abstraction for Viessmann Vitocal 250-A (ViCare Cloud now -> open3e CAN/MQTT ready).

Decouples all live telemetry, refrigeration-circuit diagnostics, and control commands
from raw Home Assistant entity IDs so switching from `vicare_cloud` to local
`open3e_mqtt` (USB-CAN adapter) requires only flipping the provider mode (and adjusting
custom open3e entity mappings if needed) — zero changes to UI, history charts, or DB.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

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

# Prepared default mapping template for open3e MQTT entities (customizable once USB-CAN is wired)
DEFAULT_OPEN3E_MAP: dict[str, str] = {
    **DEFAULT_VICARE_MAP,
    "outdoor_temp": "sensor.open3e_outsidetemperature",
    "flow_temp": "sensor.open3e_flowtemperaturesensor",
    "return_temp": "sensor.open3e_returntemperaturesensor",
    "buffer_temp": "sensor.open3e_buffertemperaturesensor",
    "ww_temp": "sensor.open3e_domestic_hot_water_sensor",
    "flow_rate": "sensor.open3e_volumeflow",
    "compressor_on": "binary_sensor.open3e_compressor_active",
    "elec_power_w": "sensor.e3_vitocal_16_vitocal_leistung_positiv",
    "elec_power_meter_w": "sensor.smart_meter_ts_65a_3_wirkleistung_2",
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
    # Empirical Vitocal 250-A rule: Heizstab only fires when WW mode is Komfort OR elec_w >= 4500 W
    rod_likely_active = bool((elec_w or 0) >= 4500)
    rod_risk = ww_mode == "efficient_with_min_comfort"

    # Check if primary provider entities are actually online
    primary_online = _str("outdoor_temp") is not None or _str("flow_temp") is not None or _str("operating_mode") is not None
    open3e_detected = any(
        k.startswith("sensor.open3e_") or k.startswith("binary_sensor.open3e_")
        for k in state_map.keys()
    )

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
        "flow_rate_m3h": _num("flow_rate", 2),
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
        ok = await ha_client.call_service(
            session, "select", "select_option", {"entity_id": emap["operating_mode"], "option": opt}
        )
        if not ok:
            raise RuntimeError("Betriebsmodus konnte nicht gesetzt werden.")
        return {"action": act, "value": opt}

    if act == "ww_mode":
        opt = str(value or "").strip()
        if not opt:
            raise ValueError("Kein Warmwasser-Modus angegeben.")
        ok = await ha_client.call_service(
            session, "select", "select_option", {"entity_id": emap["ww_mode"], "option": opt}
        )
        if not ok:
            raise RuntimeError("Warmwasser-Modus konnte nicht gesetzt werden.")
        return {"action": act, "value": opt}

    if act == "ww_target_temp":
        t = float(value)
        t = max(30.0, min(60.0, round(t, 0)))
        ok = await ha_client.call_service(
            session, "number", "set_value", {"entity_id": emap["ww_target_temp"], "value": t}
        )
        if not ok:
            raise RuntimeError("Warmwasser-Solltemperatur konnte nicht gesetzt werden.")
        return {"action": act, "value": t}

    if act == "normal_temp":
        t = float(value)
        t = max(14.0, min(26.0, round(t * 2) / 2))
        ok = await ha_client.call_service(
            session, "number", "set_value", {"entity_id": emap["normal_temp"], "value": t}
        )
        if not ok:
            raise RuntimeError("Heizkreis-Solltemperatur konnte nicht gesetzt werden.")
        return {"action": act, "value": t}

    if act == "ww_boost_start":
        ok = await ha_client.call_service(
            session, "button", "press", {"entity_id": emap["ww_boost_start"]}
        )
        if not ok:
            raise RuntimeError("Warmwasser-Einmalladung konnte nicht gestartet werden.")
        return {"action": act, "value": True}

    if act == "ww_boost_stop":
        ok = await ha_client.call_service(
            session, "button", "press", {"entity_id": emap["ww_boost_stop"]}
        )
        if not ok:
            raise RuntimeError("Warmwasser-Einmalladung konnte nicht gestoppt werden.")
        return {"action": act, "value": False}

    raise ValueError(f"Unbekannte Vitocal-Aktion: {act}")
