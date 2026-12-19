"""Energy & Heating Portal backend (Solar.web 100 % local clone + ViCare/Vitocal clone).

Provides:
- 5-node live energy flow payload (PV 22 kWp [GEN24 + Symo], GEN24 inverter,
  BYD HVS 20 kWh, Public Grid, Home Load with live breakdown: Vitocal, Wattpilot 1,
  Wattpilot 2, Rest-Haus) — 100 % local via Fronius/HA entities.
- Seamless historical queries (`day` / `month` / `year` / `total`) combining
  `/share/cloud-backup/energy_history.db` (imported from Solar.web & ViCare) with
  today's live local HA counters.
- 5-minute background sampler so high-resolution local history keeps growing
  indefinitely without any cloud subscriptions.
"""

from __future__ import annotations

import calendar
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .energy_db import (
    EnergyHistoryDB,
    _f,
    _f0,
    compute_ev_vs_ice_comparison,
    compute_solar_revenue_eur,
    lookup_tariff_for_date,
    resolve_cloud_backup_root,
)
from .solar_thermal import SolarThermalTracker, compute_solar_thermal_snapshot
from .vitocal_provider import (
    VitocalProviderConfig,
    VitocalScheduleService,
    VitocalSyncLock,
    extract_vitocal_live_snapshot,
)

logger = logging.getLogger(__name__)

BERLIN_TZ = ZoneInfo("Europe/Berlin")


def _st_float(state_map: dict[str, dict[str, Any]], entity_id: str, digits: int | None = None) -> float | None:
    obj = state_map.get(entity_id)
    if not isinstance(obj, dict):
        return None
    s = str(obj.get("state") or "").strip().lower()
    if s in ("", "unknown", "unavailable", "none", "nan"):
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if v != v:
        return None
    return round(v, digits) if digits is not None else v


def _sum_forecast_kwh(state_map: dict[str, dict[str, Any]], suffix: str) -> float | None:
    """Sum all forecast_solar sensors matching `energy_production_<suffix>`."""
    vals: list[float] = []
    for eid, obj in state_map.items():
        if not eid.startswith("sensor."):
            continue
        if suffix not in eid:
            continue
        if "energieproduktion" not in eid and "energy_production" not in eid and "pv_prognose" not in eid:
            continue
        # Avoid double-counting a combined "home" sensor if individual roof arrays exist
        v = _st_float(state_map, eid, 2)
        if v is not None and v >= 0:
            vals.append(v)
    if not vals:
        return None
    return round(sum(vals), 1)


def extract_solar_live_flow(
    state_map: dict[str, dict[str, Any]],
    latest_energy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build 5-node live Solar.web energy flow + today counters from 100 % local Fronius/HA states."""
    le = latest_energy if isinstance(latest_energy, dict) else {}

    # Check if local Fronius site telemetry (combined GEN24 + Symo from ControllerManager) is fresh (< 25s)
    le_fresh = False
    if le and le.get("updated_at") and le.get("grid_w") is not None:
        try:
            le_ts = datetime.fromisoformat(str(le["updated_at"]).replace("Z", "+00:00"))
            le_fresh = (datetime.now(timezone.utc) - le_ts.astimezone(timezone.utc)).total_seconds() <= 25.0
        except Exception:
            le_fresh = False

    # 1) PV Total (21.89 kWp: GEN24 10 kW + Symo 12.5 kW)
    ha_gen24_w = _st_float(state_map, "sensor.solarnet_pv_leistung", 0)
    if ha_gen24_w is None:
        m1 = _st_float(state_map, "sensor.heizungskeller_gemeinholzer_mppt_1_dc_leistung", 0) or 0.0
        m2 = _st_float(state_map, "sensor.heizungskeller_gemeinholzer_mppt_2_dc_leistung", 0) or 0.0
        ha_gen24_w = round(m1 + m2, 0)
    ha_symo_raw = _st_float(state_map, "sensor.solarnet_pv_leistung_2", 0)
    ha_pv_total = _st_float(state_map, "sensor.solarnet_pv_leistung_gesamt_echtzeit", 0)

    if le_fresh and isinstance(le.get("gen24_w"), (int, float)) and isinstance(le.get("symo_w"), (int, float)):
        gen24_pv_w = round(max(0.0, float(le["gen24_w"])), 0)
        symo_pv_w = round(max(0.0, float(le["symo_w"])), 0)
        symo_online = (symo_pv_w > 0) or (ha_symo_raw is not None)
        pv_total_w = round(gen24_pv_w + symo_pv_w, 0)
    else:
        gen24_pv_w = round(max(0.0, float(ha_gen24_w or 0.0)), 0)
        symo_online = ha_symo_raw is not None
        symo_pv_w = round(max(0.0, float(ha_symo_raw or 0.0)), 0)
        if ha_pv_total is not None and ha_pv_total >= max(gen24_pv_w, symo_pv_w):
            pv_total_w = round(max(0.0, float(ha_pv_total)), 0)
        elif _f(le.get("pv_w"), 0) is not None:
            pv_total_w = round(max(0.0, float(_f(le.get("pv_w"), 0) or 0.0)), 0)
        else:
            pv_total_w = round(gen24_pv_w + symo_pv_w, 0)
    pv_total_w = max(0.0, float(pv_total_w))

    # 2) Public Grid (+ = import from grid, - = export to grid)
    if le_fresh and isinstance(le.get("grid_w"), (int, float)):
        grid_w = round(float(le["grid_w"]), 0)
    else:
        grid_w = _st_float(state_map, "sensor.smart_meter_ts_65a_3_wirkleistung", 0)
        if grid_w is None:
            grid_w = _st_float(state_map, "sensor.solarnet_leistung_vom_netz", 0)
        if grid_w is None:
            grid_w = _f(le.get("grid_w"), 0) or 0.0
    grid_import_w = round(max(0.0, grid_w), 0)
    grid_export_w = round(max(0.0, -grid_w), 0)
    grid_freq_hz = _st_float(state_map, "sensor.smart_meter_ts_65a_3_netzfrequenz", 2)

    # 3) BYD HVS 20.48 kWh (Fronius convention: negative battery_w = charging, positive = discharging)
    byd_soc = _f(le.get("battery_soc"), 1) if (le_fresh and le.get("battery_soc") is not None) else None
    if byd_soc is None:
        byd_soc = _st_float(state_map, "sensor.byd_battery_box_premium_hv_ladezustand", 1)
    if byd_soc is None:
        byd_soc = _f(le.get("battery_soc"), 1)

    if le_fresh and isinstance(le.get("battery_w"), (int, float)):
        raw_p = float(le["battery_w"])
        batt_charge_w = round(max(0.0, -raw_p), 0)
        batt_discharge_w = round(max(0.0, raw_p), 0)
    else:
        batt_charge_w = _st_float(state_map, "sensor.solarnet_ladeleistung", 0)
        batt_discharge_w = _st_float(state_map, "sensor.solarnet_entladeleistung", 0)
        if batt_charge_w is None or batt_discharge_w is None:
            raw_p = _st_float(state_map, "sensor.solarnet_leistung_speicher", 0)
            if raw_p is None:
                raw_p = _f(le.get("battery_w"), 0) or 0.0
            batt_charge_w = round(max(0.0, -raw_p), 0)
            batt_discharge_w = round(max(0.0, raw_p), 0)
    batt_charge_w = max(0.0, float(batt_charge_w or 0.0))
    batt_discharge_w = max(0.0, float(batt_discharge_w or 0.0))
    byd_temp_c = _st_float(state_map, "sensor.byd_battery_box_premium_hv_temperatur", 1)
    byd_voltage_v = _st_float(state_map, "sensor.byd_battery_box_premium_hv_spannung_dc", 1)
    byd_standby = str((state_map.get("binary_sensor.heizungskeller_solarnet_akku_standby") or {}).get("state") or "").lower() == "on"
    backup_mode = str((state_map.get("binary_sensor.heizungskeller_solarnet_backup_modus") or {}).get("state") or "").lower() == "on"

    # 4) Live Consumer Breakdown inside Home Load (compute before load_w so load_w >= known consumers)
    vitocal_w = _st_float(state_map, "sensor.e3_vitocal_16_vitocal_leistung_positiv", 0)
    if vitocal_w is None:
        sm2 = _st_float(state_map, "sensor.smart_meter_ts_65a_3_wirkleistung_2", 0)
        vitocal_w = abs(sm2) if sm2 is not None else 0.0
    vitocal_w = round(max(0.0, float(vitocal_w or 0.0)), 0)

    wp1_w = _st_float(state_map, "sensor.wattpilot_1_live_leistung", 0)
    if wp1_w is None:
        wp1_w = _st_float(state_map, "sensor.wattpilot_33053865_wattpilot_1_charging_power", 0)
    if wp1_w is None:
        wp1_w = _st_float(state_map, "sensor.wattpilot_1_charging_power", 0) or 0.0
    wp1_w = round(max(0.0, float(wp1_w or 0.0)), 0)

    wp2_w = _st_float(state_map, "sensor.wattpilot_2_live_leistung", 0)
    if wp2_w is None:
        wp2_w = _st_float(state_map, "sensor.wattpilot_2_charging_power", 0) or 0.0
    wp2_w = round(max(0.0, float(wp2_w or 0.0)), 0)

    known_consumers_w = vitocal_w + wp1_w + wp2_w

    # 5) Total Home Load: always use exact physical site balance (PV + Grid + Battery),
    # because Fronius GEN24's sensor.solarnet_leistung_verbrauch drops to 0 W whenever Symo AC surplus > house load.
    calc_load_w = max(0.0, pv_total_w + grid_import_w + batt_discharge_w - grid_export_w - batt_charge_w)
    if calc_load_w > 0 or symo_pv_w > 0 or le_fresh:
        load_w = max(calc_load_w, known_consumers_w)
    else:
        ha_load = _st_float(state_map, "sensor.solarnet_leistung_verbrauch", 0)
        if ha_load is None or ha_load <= 0:
            raw_l = _st_float(state_map, "sensor.solarnet_leistung_last", 0)
            ha_load = abs(raw_l) if raw_l is not None else None
        load_w = max(float(ha_load or 0.0), known_consumers_w)
    load_w = round(max(0.0, float(load_w)), 0)

    rest_house_w = round(max(0.0, load_w - known_consumers_w), 0)

    # Live Autarky & Self-consumption ratios
    autarky_live = (
        round(max(0.0, min(100.0, (1.0 - grid_import_w / load_w) * 100.0)), 1)
        if load_w > 5
        else (100.0 if pv_total_w > 0 else 0.0)
    )
    sc_live_w = round(max(0.0, pv_total_w - grid_export_w), 0)
    sc_live_pct = (
        round(max(0.0, min(100.0, (sc_live_w / pv_total_w) * 100.0)), 1)
        if pv_total_w > 5
        else 0.0
    )

    # Today's cumulative counters (100 % local HA sensors)
    pv_today_kwh = _st_float(state_map, "sensor.solarnet_pv_erzeugung_heute", 2)
    imp_today_wh = _st_float(state_map, "sensor.smart_meter_netz_netzbezug_heute", 1)
    exp_today_wh = _st_float(state_map, "sensor.smart_meter_netz_einspeisung_heute", 1)
    imp_today_kwh = round(imp_today_wh / 1000.0, 2) if imp_today_wh is not None else None
    exp_today_kwh = round(exp_today_wh / 1000.0, 2) if exp_today_wh is not None else None
    batt_ch_today_kwh = _st_float(state_map, "sensor.byd_battery_p030t020z2202170549_batterie_ladung_tag", 2)
    batt_dis_today_kwh = _st_float(state_map, "sensor.byd_battery_p030t020z2202170549_batterie_entladung_tag", 2)
    wp1_today_kwh = _st_float(state_map, "sensor.wattpilot_33053865_wattpilot_1_energie_heute", 2) or 0.0
    wp2_today_kwh = _st_float(state_map, "sensor.wattpilot_2_energie_heute_veredelt", 2) or 0.0
    vitocal_today_kwh = _st_float(state_map, "sensor.e3_vitocal_16_vitocal_energie_heute", 2)

    sc_today_kwh: float | None = None
    load_today_kwh: float | None = None
    if pv_today_kwh is not None and exp_today_kwh is not None:
        sc_today_kwh = round(max(0.0, pv_today_kwh - exp_today_kwh), 2)
        if imp_today_kwh is not None:
            load_today_kwh = round(max(0.0, sc_today_kwh + imp_today_kwh), 2)

    # PV Forecast (today / tomorrow from Forecast.Solar if present)
    fc_today = _sum_forecast_kwh(state_map, "heute") or _sum_forecast_kwh(state_map, "today")
    fc_tomorrow = _sum_forecast_kwh(state_map, "morgen") or _sum_forecast_kwh(state_map, "tomorrow")

    return {
        "ts_iso": datetime.now(BERLIN_TZ).isoformat(),
        "backup_mode": backup_mode,
        "pv": {
            "total_w": pv_total_w,
            "gen24_w": round(gen24_pv_w or 0.0, 0),
            "symo_w": round(symo_pv_w, 0),
            "symo_online": symo_online,
            "peak_kwp": 21.89,
        },
        "battery": {
            "soc_pct": byd_soc,
            "capacity_kwh": 20.48,
            "charge_w": batt_charge_w,
            "discharge_w": batt_discharge_w,
            "net_w": round(batt_discharge_w - batt_charge_w, 0),
            "temp_c": byd_temp_c,
            "voltage_v": byd_voltage_v,
            "standby": byd_standby,
        },
        "grid": {
            "net_w": round(grid_w, 0),
            "import_w": grid_import_w,
            "export_w": grid_export_w,
            "freq_hz": grid_freq_hz,
        },
        "load": {
            "total_w": load_w,
            "vitocal_w": vitocal_w,
            "wattpilot_1_w": wp1_w,
            "wattpilot_2_w": wp2_w,
            "rest_house_w": rest_house_w,
        },
        "live_ratios": {
            "autarky_pct": autarky_live,
            "self_consumption_pct": sc_live_pct,
            "self_consumption_w": sc_live_w,
        },
        "today": {
            "date": datetime.now(BERLIN_TZ).strftime("%Y-%m-%d"),
            "pv_kwh": pv_today_kwh,
            "load_kwh": load_today_kwh,
            "self_consumption_kwh": sc_today_kwh,
            "grid_import_kwh": imp_today_kwh,
            "grid_export_kwh": exp_today_kwh,
            "batt_charge_kwh": batt_ch_today_kwh,
            "batt_discharge_kwh": batt_dis_today_kwh,
            "ev_kwh": round(wp1_today_kwh + wp2_today_kwh, 2),
            "wattpilot_1_kwh": wp1_today_kwh,
            "wattpilot_2_kwh": wp2_today_kwh,
            "vitocal_kwh": vitocal_today_kwh,
            "forecast_today_kwh": fc_today,
            "forecast_tomorrow_kwh": fc_tomorrow,
        },
    }


def compute_proportional_mix(flow: dict[str, Any]) -> dict[str, Any]:
    """Compute proportional PV / BYD / Grid source shares for current house load."""
    pv_w = max(0.0, float((flow.get("pv") or {}).get("total_w") or 0.0))
    grid = flow.get("grid") or {}
    grid_export_w = max(0.0, float(grid.get("export_w") or 0.0))
    grid_import_w = max(0.0, float(grid.get("import_w") or 0.0))
    batt = flow.get("battery") or {}
    batt_charge_w = max(0.0, float(batt.get("charge_w") or 0.0))
    batt_discharge_w = max(0.0, float(batt.get("discharge_w") or 0.0))

    src_pv = max(0.0, pv_w - grid_export_w - batt_charge_w)
    src_byd = max(0.0, batt_discharge_w)
    src_grid = max(0.0, grid_import_w)
    src_total = src_pv + src_byd + src_grid

    if src_total > 1.0:
        f_pv = src_pv / src_total
        f_byd = src_byd / src_total
        f_grid = src_grid / src_total
    else:
        f_pv = 0.0
        f_byd = 0.0
        f_grid = 0.0

    load = flow.get("load") or {}
    consumers_w = {
        "wattpilot_1": max(0.0, float(load.get("wattpilot_1_w") or 0.0)),
        "wattpilot_2": max(0.0, float(load.get("wattpilot_2_w") or 0.0)),
        "vitocal": max(0.0, float(load.get("vitocal_w") or 0.0)),
        "rest_house": max(0.0, float(load.get("rest_house_w") or 0.0)),
    }
    return {
        "sources_w": {
            "pv_w": round(src_pv, 1),
            "byd_w": round(src_byd, 1),
            "grid_w": round(src_grid, 1),
            "total_w": round(src_total, 1),
        },
        "shares": {"pv": f_pv, "byd": f_byd, "grid": f_grid},
        "consumers_w": consumers_w,
    }


def _detect_wallbox_connected(
    state_map: dict[str, dict[str, Any]],
    idx: int,
    power_w: float,
) -> bool:
    """Detect if a vehicle is currently connected/charging at Wattpilot 1 or 2."""
    if power_w > 50.0:
        return True
    token = f"wattpilot_{idx}_"
    for eid, obj in state_map.items():
        if not eid.startswith("sensor.") or token not in eid:
            continue
        if not isinstance(obj, dict):
            continue
        val = str(obj.get("state") or "").strip().lower()
        if eid.endswith("carconnected"):
            if val in ("true", "on", "1", "yes", "connected"):
                return True
            if val in ("false", "off", "0", "no", "disconnected"):
                return False
        elif eid.endswith("carstate"):
            if val not in ("", "idle", "no car", "unknown", "unavailable", "none", "0", "1"):
                return True
    return False


class EnergyPortalManager:
    """Coordinates SQLite archive, Vitocal provider, 5-min local sampler, and portal API payloads."""

    def __init__(self, *, data_dir: Path, ha_config_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.ha_config_dir = ha_config_dir
        self.backup_root = resolve_cloud_backup_root(self.data_dir)
        self.db = EnergyHistoryDB(self.backup_root / "energy_history.db")
        self.vitocal_provider = VitocalProviderConfig(self.data_dir / "vitocal_provider.json")
        self.vitocal_sync = VitocalSyncLock(ttl_seconds=110.0)
        self.vitocal_schedules = VitocalScheduleService(
            data_dir=self.data_dir,
            ha_config_dir=self.ha_config_dir,
            provider=self.vitocal_provider,
            sync_lock=self.vitocal_sync,
        )
        self._last_sample_slot: str | None = None
        self._mix_lock = threading.RLock()
        self._mix_last_ts: float | None = None
        self._mix_last_flush_ts: float = 0.0
        self._mix_pending_date: str | None = None
        self._mix_pending: dict[str, dict[str, float]] = {}
        self.solar_thermal = SolarThermalTracker()
        self._st_pending_kwh: float = 0.0
        self._st_pending_min: float = 0.0
        self._st_pending_peak: float = 0.0
        self._st_pending_bdk: float = 0.0
        self._wb_sessions: dict[str, dict[str, Any]] = {}
        self._wb_sessions_dirty: set[str] = set()
        self._load_wallbox_sessions_from_db()
        self.migration_status: dict[str, Any] = {
            "running": False,
            "task": None,
            "progress": "",
            "last_result": None,
            "last_error": None,
        }

    def _load_wallbox_sessions_from_db(self) -> None:
        try:
            existing = self.db.get_wallbox_sessions(tariffs=[])
            for c in ("wattpilot_1", "wattpilot_2"):
                s = existing.get(c) or {}
                self._wb_sessions[c] = {
                    "active": bool(s.get("active")),
                    "started_at": str(s.get("started_at") or ""),
                    "ended_at": str(s.get("ended_at") or ""),
                    "pv_kwh": float(s.get("pv_kwh") or 0.0),
                    "byd_kwh": float(s.get("byd_kwh") or 0.0),
                    "grid_kwh": float(s.get("grid_kwh") or 0.0),
                }
        except Exception:
            self._wb_sessions = {
                c: {"active": False, "started_at": "", "ended_at": "", "pv_kwh": 0.0, "byd_kwh": 0.0, "grid_kwh": 0.0}
                for c in ("wattpilot_1", "wattpilot_2")
            }

    def integrate_consumer_sources(
        self,
        state_map: dict[str, dict[str, Any]],
        latest_energy: dict[str, Any] | None = None,
        *,
        now_ts: float | None = None,
        now_local: datetime | None = None,
    ) -> bool:
        """Integrate proportional PV/BYD/Grid energy per consumer (~10s tick) & track wallbox sessions."""
        if not state_map and not latest_energy:
            return False
        ts = float(now_ts) if now_ts is not None else time.monotonic()
        loc_dt = now_local if now_local is not None else datetime.now(BERLIN_TZ)
        day_local = loc_dt.strftime("%Y-%m-%d")
        now_iso = loc_dt.isoformat()

        flow = extract_solar_live_flow(state_map, latest_energy)
        mix = compute_proportional_mix(flow)
        shares = mix["shares"]
        consumers_w = mix["consumers_w"]
        has_sources = (shares["pv"] + shares["byd"] + shares["grid"]) > 0.0

        with self._mix_lock:
            if self._mix_last_ts is None:
                self._mix_last_ts = ts
                self._mix_last_flush_ts = ts
                self._mix_pending_date = day_local
                # Still check initial wallbox connected state without adding kWh
                for idx, c in ((1, "wattpilot_1"), (2, "wattpilot_2")):
                    conn = _detect_wallbox_connected(state_map, idx, consumers_w[c])
                    sess = self._wb_sessions.setdefault(
                        c,
                        {"active": False, "started_at": "", "ended_at": "", "pv_kwh": 0.0, "byd_kwh": 0.0, "grid_kwh": 0.0},
                    )
                    if conn and not sess["active"]:
                        sess.update({"active": True, "started_at": now_iso, "ended_at": "", "pv_kwh": 0.0, "byd_kwh": 0.0, "grid_kwh": 0.0})
                        self._wb_sessions_dirty.add(c)
                if self._wb_sessions_dirty:
                    self.flush_consumer_sources()
                return False

            dt = ts - self._mix_last_ts
            if dt < 0.5:
                return False
            self._mix_last_ts = ts
            dt = min(dt, 120.0)

            force_flush = False
            if self._mix_pending_date and self._mix_pending_date != day_local:
                self.flush_consumer_sources()
                self._mix_pending_date = day_local
            elif not self._mix_pending_date:
                self._mix_pending_date = day_local

            # Accumulate daily consumer source deltas
            for c, w in consumers_w.items():
                if w <= 0.5 or not has_sources:
                    continue
                dkwh = (w * dt) / 3_600_000.0
                bucket = self._mix_pending.setdefault(c, {"pv_kwh": 0.0, "byd_kwh": 0.0, "grid_kwh": 0.0})
                bucket["pv_kwh"] += dkwh * shares["pv"]
                bucket["byd_kwh"] += dkwh * shares["byd"]
                bucket["grid_kwh"] += dkwh * shares["grid"]

            # Virtual solar thermal integration & buffer health check
            comp_state = str(
                (state_map.get("binary_sensor.e3_vitocal_16_verdichter") or {}).get("state") or ""
            ).strip().lower()
            comp_on = (comp_state == "on") or (float(consumers_w.get("vitocal") or 0.0) > 250.0)
            st_res = self.solar_thermal.tick(
                state_map,
                compressor_on=comp_on,
                now_ts=ts,
                now_local=loc_dt,
            )
            self._st_pending_kwh += float(st_res.get("dkwh") or 0.0)
            self._st_pending_min += float(st_res.get("dsun_min") or 0.0)
            self._st_pending_peak = max(self._st_pending_peak, float(st_res.get("peak_w") or 0.0))
            self._st_pending_bdk = max(self._st_pending_bdk, float(st_res.get("buffer_delta_k") or 0.0))

            # Update Wattpilot 1 & 2 charging sessions
            for idx, c in ((1, "wattpilot_1"), (2, "wattpilot_2")):
                w = consumers_w[c]
                conn = _detect_wallbox_connected(state_map, idx, w)
                sess = self._wb_sessions.setdefault(
                    c,
                    {"active": False, "started_at": "", "ended_at": "", "pv_kwh": 0.0, "byd_kwh": 0.0, "grid_kwh": 0.0},
                )
                if conn:
                    if not sess["active"]:
                        sess.update(
                            {
                                "active": True,
                                "started_at": now_iso,
                                "ended_at": "",
                                "pv_kwh": 0.0,
                                "byd_kwh": 0.0,
                                "grid_kwh": 0.0,
                            }
                        )
                        self._wb_sessions_dirty.add(c)
                        force_flush = True
                    if w > 0.5 and has_sources:
                        dkwh = (w * dt) / 3_600_000.0
                        sess["pv_kwh"] += dkwh * shares["pv"]
                        sess["byd_kwh"] += dkwh * shares["byd"]
                        sess["grid_kwh"] += dkwh * shares["grid"]
                        self._wb_sessions_dirty.add(c)
                elif sess["active"]:
                    sess["active"] = False
                    sess["ended_at"] = now_iso
                    self._wb_sessions_dirty.add(c)
                    try:
                        self.db.record_live_wallbox_session(c, sess)
                    except Exception:
                        pass
                    force_flush = True

            if force_flush or (ts - self._mix_last_flush_ts) >= 60.0:
                self.flush_consumer_sources()
                self._mix_last_flush_ts = ts
            return True

    def flush_consumer_sources(self) -> int:
        """Persist buffered consumer-source deltas, solar thermal yield, and dirty wallbox sessions to SQLite."""
        with self._mix_lock:
            written = 0
            if self._mix_pending and self._mix_pending_date:
                written = self.db.add_consumer_source_deltas(self._mix_pending_date, self._mix_pending)
                self._mix_pending = {}
            if self._mix_pending_date and (
                self._st_pending_kwh > 1e-9 or self._st_pending_peak > 1.0 or self._st_pending_bdk > 0.01
            ):
                self.db.add_solar_thermal_delta(
                    self._mix_pending_date,
                    dkwh=self._st_pending_kwh,
                    peak_w=self._st_pending_peak,
                    dsun_min=self._st_pending_min,
                    buffer_delta_k=self._st_pending_bdk,
                )
                self._st_pending_kwh = 0.0
                self._st_pending_min = 0.0
                self._st_pending_peak = 0.0
                self._st_pending_bdk = 0.0
            if self._wb_sessions_dirty:
                for c in list(self._wb_sessions_dirty):
                    sess = self._wb_sessions.get(c)
                    if sess:
                        self.db.upsert_wallbox_session(c, sess)
                self._wb_sessions_dirty.clear()
            return written

    def _snapshot_pending_mix(self) -> tuple[str | None, dict[str, dict[str, float]], dict[str, dict[str, Any]]]:
        with self._mix_lock:
            p_date = self._mix_pending_date
            p_deltas = {c: dict(v) for c, v in self._mix_pending.items()}
            p_sessions = {c: dict(v) for c, v in self._wb_sessions.items()}
            return p_date, p_deltas, p_sessions

    def build_consumer_mix_payload(
        self,
        *,
        range_kind: str = "day",
        ref_date: str | None = None,
    ) -> dict[str, Any]:
        """Lightweight payload for device detail sheets (today + current month + wallbox sessions + recent 5)."""
        today_str = datetime.now(BERLIN_TZ).strftime("%Y-%m-%d")
        tariffs = self.db.list_tariffs()
        p_date, p_deltas, p_sessions = self._snapshot_pending_mix()
        pending_for_today = p_deltas if (p_date == today_str) else None
        day_mix = self.db.query_consumer_source(
            range_kind="day",
            ref_date=(ref_date or today_str)[:10],
            tariffs=tariffs,
            pending_today=pending_for_today,
            today_str=today_str,
        )
        month_mix = self.db.query_consumer_source(
            range_kind="month",
            ref_date=(ref_date or today_str)[:7],
            tariffs=tariffs,
            pending_today=pending_for_today,
            today_str=today_str,
        )
        sessions = self.db.get_wallbox_sessions(tariffs=tariffs, pending_sessions=p_sessions)
        recent_sessions = {
            c: self.db.query_wallbox_history(
                consumer=c, range_kind="total", limit=5, offset=0, tariffs=tariffs
            ).get("items", [])
            for c in ("wattpilot_1", "wattpilot_2")
        }
        ev_cfg = self.db.get_ev_comparison_config()
        _, exp_p = lookup_tariff_for_date(ref_date or today_str, tariffs)
        ev_cmp: dict[str, Any] = {}
        for c in ("wattpilot_1", "wattpilot_2"):
            s_entry = sessions.get(c) or {}
            m_entry = (month_mix.get("consumers") or {}).get(c) or {}
            ev_cmp[c] = {
                "session": compute_ev_vs_ice_comparison([s_entry], ev_cfg, export_eur_kwh=exp_p, range_kind="day"),
                "month": compute_ev_vs_ice_comparison([m_entry], ev_cfg, export_eur_kwh=exp_p, range_kind="month"),
            }
        return {
            "today": day_mix,
            "month": month_mix,
            "wallbox_sessions": sessions,
            "recent_sessions": recent_sessions,
            "ev_comparison": ev_cmp,
            "ev_comparison_config": ev_cfg,
            "model": "proportional",
        }

    def sample_live_5min(
        self,
        state_map: dict[str, dict[str, Any]],
        latest_energy: dict[str, Any] | None = None,
    ) -> bool:
        """Record a local 5-minute snapshot & update today's daily row (idempotent per 5-min slot)."""
        if not state_map and not latest_energy:
            return False
        now_utc = datetime.now(timezone.utc)
        # Floor to 5-minute boundary
        slot_min = (now_utc.minute // 5) * 5
        slot_utc = now_utc.replace(minute=slot_min, second=0, microsecond=0)
        slot_key = slot_utc.strftime("%Y-%m-%dT%H:%M:00Z")
        if slot_key == self._last_sample_slot:
            return False
        self._last_sample_slot = slot_key

        loc_dt = slot_utc.astimezone(BERLIN_TZ)
        day_local = loc_dt.strftime("%Y-%m-%d")

        flow = extract_solar_live_flow(state_map, latest_energy)
        self.db.upsert_solar_5min(
            [
                {
                    "ts_utc": slot_key,
                    "date_local": day_local,
                    "pv_w": flow["pv"]["total_w"],
                    "load_w": flow["load"]["total_w"],
                    "grid_import_w": flow["grid"]["import_w"],
                    "grid_export_w": flow["grid"]["export_w"],
                    "batt_charge_w": flow["battery"]["charge_w"],
                    "batt_discharge_w": flow["battery"]["discharge_w"],
                    "batt_soc_pct": flow["battery"]["soc_pct"],
                    "self_consumption_w": flow["live_ratios"]["self_consumption_w"],
                    "ev_w": round(flow["load"]["wattpilot_1_w"] + flow["load"]["wattpilot_2_w"], 0),
                    "vitocal_w": flow["load"]["vitocal_w"],
                    "source": "local",
                }
            ]
        )

        # Update today's running solar_daily row from local HA counters
        td = flow["today"]
        if td.get("pv_kwh") is not None or td.get("grid_import_kwh") is not None:
            self.db.upsert_solar_daily(
                [
                    {
                        "date": day_local,
                        "pv_kwh": td.get("pv_kwh"),
                        "load_kwh": td.get("load_kwh"),
                        "self_consumption_kwh": td.get("self_consumption_kwh"),
                        "grid_export_kwh": td.get("grid_export_kwh"),
                        "grid_import_kwh": td.get("grid_import_kwh"),
                        "batt_charge_kwh": td.get("batt_charge_kwh"),
                        "batt_discharge_kwh": td.get("batt_discharge_kwh"),
                        "ev_kwh": td.get("ev_kwh"),
                        "source": "local",
                    }
                ]
            )

        # Record Vitocal 5-min snapshot & today's running vitocal_daily row
        vsnap = extract_vitocal_live_snapshot(state_map, self.vitocal_provider)
        if vsnap.get("outdoor_c") is not None:
            self.db.record_live_outdoor_temp(slot_key, vsnap.get("outdoor_c"))
        if vsnap.get("online") or vsnap.get("elec_power_w") is not None:
            self.db.upsert_vitocal_5min(
                [
                    {
                        "ts_utc": slot_key,
                        "date_local": day_local,
                        "elec_w": vsnap.get("elec_power_w"),
                        "thermal_w": vsnap.get("thermal_power_w"),
                        "cop": vsnap.get("cop_live"),
                        "outdoor_c": vsnap.get("outdoor_c"),
                        "flow_c": vsnap.get("flow_c"),
                        "return_c": vsnap.get("return_c"),
                        "ww_c": vsnap.get("ww_temp_c"),
                        "buffer_c": vsnap.get("buffer_c"),
                        "compressor_on": vsnap.get("compressor_on"),
                        "source": self.vitocal_provider.mode,
                    }
                ]
            )
            vt = vsnap.get("today") or {}
            if vt.get("elec_total_kwh") is not None or vt.get("heat_total_kwh") is not None:
                self.db.upsert_vitocal_daily(
                    [
                        {
                            "date": day_local,
                            "elec_heating_kwh": vt.get("elec_heating_kwh"),
                            "elec_dhw_kwh": vt.get("elec_dhw_kwh"),
                            "elec_total_kwh": vt.get("elec_total_kwh"),
                            "heat_heating_kwh": vt.get("heat_heating_kwh"),
                            "heat_dhw_kwh": vt.get("heat_dhw_kwh"),
                            "heat_total_kwh": vt.get("heat_total_kwh"),
                            "cop": vsnap.get("cop_day"),
                            "comp_hours": vsnap.get("compressor_hours"),
                            "comp_starts": vsnap.get("compressor_starts"),
                            "source": self.vitocal_provider.mode,
                        }
                    ]
                )
        return True

    def build_solar_payload(
        self,
        *,
        state_map: dict[str, dict[str, Any]],
        latest_energy: dict[str, Any] | None = None,
        range_kind: str = "day",
        ref_date: str | None = None,
    ) -> dict[str, Any]:
        today_str = datetime.now(BERLIN_TZ).strftime("%Y-%m-%d")
        rk = (range_kind or "day").strip().lower()
        if rk not in ("day", "month", "year", "total"):
            rk = "day"

        live = extract_solar_live_flow(state_map, latest_energy)
        tariffs = self.db.list_tariffs()

        # Enrich today's live summary with EUR revenue
        td = live["today"]
        imp_p, exp_p = lookup_tariff_for_date(today_str, tariffs)
        td["revenue_eur"] = compute_solar_revenue_eur(
            _f0(td.get("self_consumption_kwh")),
            _f0(td.get("grid_export_kwh")),
            imp_p,
            exp_p,
        )
        if td.get("load_kwh") and td.get("grid_import_kwh") is not None and float(td["load_kwh"]) > 0:
            td["autarky_pct"] = round(
                max(0.0, min(100.0, (1.0 - float(td["grid_import_kwh"]) / float(td["load_kwh"])) * 100.0)),
                1,
            )
        else:
            td["autarky_pct"] = None
        if td.get("pv_kwh") and td.get("self_consumption_kwh") is not None and float(td["pv_kwh"]) > 0:
            td["self_consumption_pct"] = round(
                max(0.0, min(100.0, (float(td["self_consumption_kwh"]) / float(td["pv_kwh"])) * 100.0)),
                1,
            )
        else:
            td["self_consumption_pct"] = None

        p_date, p_deltas, p_sessions = self._snapshot_pending_mix()
        pending_for_today = p_deltas if (p_date == today_str) else None

        if rk == "day":
            d_key = (ref_date or today_str)[:10]
            history = self.db.query_solar_day(d_key)
            # Merge live today counters into summary if viewing today and live values are fresher
            if d_key == today_str and td.get("pv_kwh") is not None:
                if _f0(td.get("pv_kwh")) >= _f0(history["summary"].get("pv_kwh")):
                    for k in ("pv_kwh", "load_kwh", "self_consumption_kwh", "grid_import_kwh", "grid_export_kwh", "batt_charge_kwh", "batt_discharge_kwh", "ev_kwh", "autarky_pct", "self_consumption_pct", "revenue_eur"):
                        if td.get(k) is not None:
                            history["summary"][k] = td[k]
                    history["summary"] = self.db._enrich_solar_revenue(history["summary"], d_key, tariffs)
        elif rk == "month":
            ym_key = (ref_date or today_str)[:7]
            history = self.db.query_solar_month(
                ym_key, pending_today=pending_for_today, today_str=today_str
            )
            try:
                y_i, m_i = int(ym_key[:4]), int(ym_key[5:7])
                history["days_in_month"] = calendar.monthrange(y_i, m_i)[1]
            except (ValueError, IndexError):
                history["days_in_month"] = 31
            forecast_bars: dict[str, float] = {}
            if ym_key == today_str[:7]:
                if td.get("forecast_today_kwh") is not None and float(td["forecast_today_kwh"]) > 0.05:
                    forecast_bars[today_str] = round(float(td["forecast_today_kwh"]), 2)
                if td.get("forecast_tomorrow_kwh") is not None and float(td["forecast_tomorrow_kwh"]) > 0.05:
                    tom_str = (datetime.now(BERLIN_TZ).date() + timedelta(days=1)).isoformat()
                    if tom_str.startswith(f"{ym_key}-"):
                        forecast_bars[tom_str] = round(float(td["forecast_tomorrow_kwh"]), 2)
            history["forecast_bars"] = forecast_bars
        elif rk == "year":
            y_key = (ref_date or today_str)[:4]
            history = self.db.query_solar_year(
                y_key, pending_today=pending_for_today, today_str=today_str
            )
        else:
            history = self.db.query_solar_total(
                pending_today=pending_for_today, today_str=today_str
            )

        consumer_mix = self.db.query_consumer_source(
            range_kind=rk,
            ref_date=ref_date or today_str,
            tariffs=tariffs,
            pending_today=pending_for_today,
            today_str=today_str,
        )
        wallbox_sessions = self.db.get_wallbox_sessions(
            tariffs=tariffs,
            pending_sessions=p_sessions,
        )

        wb_hist_sum = self.db.query_wallbox_history(
            consumer="all",
            range_kind=rk,
            ref_date=ref_date or today_str,
            limit=1,
            offset=0,
            tariffs=tariffs,
        )

        ev_cfg = self.db.get_ev_comparison_config()
        _, exp_p = lookup_tariff_for_date(ref_date or today_str, tariffs)
        cm_cons = consumer_mix.get("consumers") or {}
        ev_comparison = compute_ev_vs_ice_comparison(
            [cm_cons.get("wattpilot_1") or {}, cm_cons.get("wattpilot_2") or {}],
            ev_cfg,
            export_eur_kwh=exp_p,
            range_kind=rk,
        )

        # Compact 4-period KPI snapshot (Heute / Aktueller Monat / Aktuelles Jahr / Gesamt) for live carousel cards
        cur_ym = today_str[:7]
        cur_yr = today_str[:4]
        _MONTH_DE = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")
        try:
            m_lbl = f"{_MONTH_DE[max(0, min(11, int(cur_ym[5:7]) - 1))]} {cur_yr}"
        except ValueError:
            m_lbl = cur_ym

        m_sol = self.db.query_solar_month(cur_ym, pending_today=pending_for_today, today_str=today_str).get("summary") or {}
        y_sol = self.db.query_solar_year(cur_yr, pending_today=pending_for_today, today_str=today_str).get("summary") or {}
        t_sol = self.db.query_solar_total(pending_today=pending_for_today, today_str=today_str).get("summary") or {}

        m_vc = self.db.query_vitocal_month(cur_ym).get("summary") or {}
        y_vc = self.db.query_vitocal_year(cur_yr).get("summary") or {}
        t_vc = self.db.query_vitocal_total().get("summary") or {}

        def _cycles(dis_kwh: Any) -> float | None:
            v = _f(dis_kwh, 2)
            return round(v / 20.48, 1) if (v is not None and v >= 0) else None

        def _pack_kpi(
            lbl: str,
            s: dict[str, Any],
            vc_kwh: Any,
            *,
            forecast_kwh: Any = None,
        ) -> dict[str, Any]:
            return {
                "label": lbl,
                "pv_kwh": _f(s.get("pv_kwh"), 2),
                "export_kwh": _f(s.get("grid_export_kwh"), 1),
                "forecast_kwh": _f(forecast_kwh, 1),
                "revenue_eur": _f(s.get("revenue_eur"), 2),
                "autarky_pct": _f(s.get("autarky_pct"), 1),
                "batt_charge_kwh": _f(s.get("batt_charge_kwh"), 1),
                "batt_discharge_kwh": _f(s.get("batt_discharge_kwh"), 1),
                "batt_cycles": _cycles(s.get("batt_discharge_kwh")),
                "ev_kwh": _f(s.get("ev_kwh"), 1),
                "vitocal_kwh": _f(vc_kwh, 1),
            }

        live_kpis = {
            "day": _pack_kpi("heute", td, td.get("vitocal_kwh"), forecast_kwh=td.get("forecast_today_kwh")),
            "month": _pack_kpi(m_lbl, m_sol, m_vc.get("elec_total_kwh")),
            "year": _pack_kpi(cur_yr, y_sol, y_vc.get("elec_total_kwh")),
            "total": _pack_kpi("Gesamt", t_sol, t_vc.get("elec_total_kwh")),
        }

        return {
            "range": rk,
            "ref_date": ref_date or today_str,
            "live": live,
            "live_kpis": live_kpis,
            "history": history,
            "consumer_mix": consumer_mix,
            "wallbox_sessions": wallbox_sessions,
            "wallbox_history_summary": {
                "total_count": wb_hist_sum["total_count"],
                "total_kwh": wb_hist_sum["total_kwh"],
                "avg_eco_pct": wb_hist_sum["avg_eco_pct"],
                "wp1_kwh": wb_hist_sum["wp1_kwh"],
                "wp2_kwh": wb_hist_sum["wp2_kwh"],
            },
            "ev_comparison": ev_comparison,
            "tariffs": tariffs,
            "db_stats": self.db.stats_overview(),
        }

    def build_vitocal_payload(
        self,
        *,
        state_map: dict[str, dict[str, Any]],
        vitocal_history_data: dict[str, Any] | None = None,
        range_kind: str = "month",
        ref_date: str | None = None,
    ) -> dict[str, Any]:
        today_str = datetime.now(BERLIN_TZ).strftime("%Y-%m-%d")
        rk = (range_kind or "month").strip().lower()
        if rk not in ("day", "month", "year", "total"):
            rk = "month"

        live = extract_vitocal_live_snapshot(state_map, self.vitocal_provider)
        live = self.vitocal_sync.apply_to_live_snapshot(
            live, provider_mode=self.vitocal_provider.mode
        )

        if rk == "day":
            d_key = (ref_date or today_str)[:10]
            history = self.db.query_vitocal_day(d_key)
            if d_key == today_str and live.get("today"):
                for k, v in live["today"].items():
                    if v is not None:
                        history["summary"][k] = v
                if live.get("cop_day") is not None:
                    history["summary"]["cop"] = live["cop_day"]
        elif rk == "month":
            ym_key = (ref_date or today_str)[:7]
            history = self.db.query_vitocal_month(ym_key)
        elif rk == "year":
            y_key = (ref_date or today_str)[:4]
            history = self.db.query_vitocal_year(y_key)
        else:
            history = self.db.query_vitocal_total()

        from .vitocal_history import build_vitocal_history_payload

        winter_payload = (
            build_vitocal_history_payload(vitocal_history_data)
            if isinstance(vitocal_history_data, dict)
            else None
        )

        tariffs = self.db.list_tariffs()
        p_date, p_deltas, _ = self._snapshot_pending_mix()
        pending_for_today = p_deltas if (p_date == today_str) else None
        ref_eff = ref_date or today_str

        def _build_vit_mix(scope: str) -> dict[str, Any]:
            c_res = self.db.query_consumer_source(
                range_kind=scope,
                ref_date=ref_eff,
                tariffs=tariffs,
                pending_today=pending_for_today,
                today_str=today_str,
            )
            vm = dict((c_res.get("consumers") or {}).get("vitocal") or {})
            vm["range"] = c_res.get("range")
            vm["ref_date"] = c_res.get("ref_date")
            vm["first_date"] = c_res.get("first_date")
            vm["has_data"] = float(vm.get("total_kwh") or 0.0) > 0.0
            vm["has_estimated"] = bool(c_res.get("has_estimated"))
            vm["model"] = "proportional"
            return vm

        energy_mix_scopes = {sc: _build_vit_mix(sc) for sc in ("day", "month", "year", "total")}
        vit_mix = energy_mix_scopes.get(rk) or energy_mix_scopes["month"]

        with self._mix_lock:
            st_pending_today = self._st_pending_kwh if (self._mix_pending_date == today_str) else 0.0
            st_latest = dict(self.solar_thermal.latest or {})
        st_snap = compute_solar_thermal_snapshot(state_map)
        st_snap["buffer_verified"] = bool(st_latest.get("buffer_verified"))
        st_snap["buffer_delta_k"] = float(st_latest.get("buffer_delta_k") or 0.0)
        st_snap["fault_hint"] = st_latest.get("fault_hint")
        st_snap["yield"] = self.db.query_solar_thermal(
            ref_eff,
            pending_today_kwh=st_pending_today,
            today_str=today_str,
        )

        return {
            "range": rk,
            "ref_date": ref_eff,
            "live": live,
            "provider": self.vitocal_provider.to_dict(),
            "history": history,
            "energy_mix": vit_mix,
            "energy_mix_scopes": energy_mix_scopes,
            "solar_thermal": st_snap,
            "winter_comparison": (winter_payload or {}).get("winter_comparison"),
            "db_stats": self.db.stats_overview(),
        }

    def build_vitocal_report_payload(
        self,
        *,
        date_from: str = "2023-09-21",
        date_to: str | None = None,
        granularity: str = "month",
        metric: str = "elec",
    ) -> dict[str, Any]:
        return self.db.query_vitocal_report(
            date_from=date_from,
            date_to=date_to,
            granularity=granularity,
            metric=metric,
        )
