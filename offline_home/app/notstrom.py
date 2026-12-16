"""Weather- and season-aware emergency backup power (Notstrom) state machine for Fronius GEN24 + Viessmann Vitocal 250-A.

Key design invariants:
- 100% deterministic, side-effect-free state machine (`step_notstrom_state_machine`) for full unit testability.
- Dual-source local outage confirmation: GEN24 BackupMode (local LAN or HA) + Smart Meter grid plausibility (>= 15 s)
  with pre-warning state `UMSCHALTUNG` during the 90-120 s GEN24 full-backup transfer pause.
- Persistent enforcement loop: Vitocal 250-A reboots after backup transfer and reconnects to FRITZ!Box Wi-Fi later,
  so target commands are re-emitted until HA reports matching states.
- Proven plant-specific Heizstab lock: on the Vitocal 250-A, the electric backup heater only fires when DHW mode is
  `efficient_with_min_comfort` (Komfort). Even in Stage 0 (Normal), Komfort is downgraded to `efficient`; in Stages 1/2,
  DHW is switched to `off` and any one-time boost is cancelled.
- Local offline fallback: Smart Meter Heizung (`sensor.smart_meter_ts_65a_3_wirkleistung_2`, normalized with `abs()`)
  detects continued Vitocal draw (> 400 W) during internet/ViCare outage -> urgent push + optional local Shelly EVU lock.
- Dry-run simulator (`simulate_notstrom_scenario`) evaluates arbitrary weather/SoC/outage scenarios without touching hardware.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from .soc_automation import extract_ha_pv_forecast_and_load

# Physical plant constants (BYD HVS 20.48 kWh, ~10 kWh/day base household load)
BATTERY_CAPACITY_KWH = 20.48
BATTERY_FLOOR_PCT = 5.0
HOUSE_BASE_LOAD_W = 420.0

# Verified Home Assistant entity IDs
HA_GEN24_BACKUP_ENTITY = "binary_sensor.heizungskeller_solarnet_backup_modus"
HA_SM_GRID_FREQ_ENTITY = "sensor.smart_meter_ts_65a_3_netzfrequenz"
HA_SM_GRID_POWER_ENTITY = "sensor.smart_meter_ts_65a_3_wirkleistung"
HA_SM_HEAT_POWER_ENTITY = "sensor.smart_meter_ts_65a_3_wirkleistung_2"
HA_SM_HEAT_FREQ_ENTITY = "sensor.smart_meter_ts_65a_3_netzfrequenz_2"
HA_BYD_SOC_ENTITY = "sensor.byd_battery_box_premium_hv_ladezustand"
HA_PV_POWER_ENTITY = "sensor.solarnet_pv_leistung"

HA_VITOCAL_CLIMATE_ENTITY = "climate.e3_vitocal_heizung"
HA_VITOCAL_MODE_ENTITY = "select.heizungskeller_e3_vitocal_16_betriebsart"
HA_VITOCAL_WW_MODE_ENTITY = "select.e3_vitocal_16_warmwasser_betriebsart"
HA_VITOCAL_WW_CANCEL_BUTTON = "button.e3_vitocal_16_einmalige_ladung_deaktivieren"
HA_VITOCAL_OUTDOOR_ENTITY = "sensor.e3_vitocal_aussentemperatur"
HA_VITOCAL_COMPRESSOR_ENTITY = "binary_sensor.e3_vitocal_kompressor"
HA_VITOCAL_FROST_ENTITY = "binary_sensor.e3_vitocal_frostschutz"
HA_VITOCAL_HEIZSTAB_HOURS_ENTITY = "sensor.e3_vitocal_16_heizstab_stunden"

# State machine states
STATE_NORMAL = "NORMAL"
STATE_UMSCHALTUNG = "UMSCHALTUNG"
STATE_NOTSTROM_AKTIV = "NOTSTROM_AKTIV"
STATE_RUECKKEHR_HYSTERESE = "RUECKKEHR_HYSTERESE"
STATE_WIEDERHERSTELLUNG = "WIEDERHERSTELLUNG"

VALID_STATES = frozenset(
    {
        STATE_NORMAL,
        STATE_UMSCHALTUNG,
        STATE_NOTSTROM_AKTIV,
        STATE_RUECKKEHR_HYSTERESE,
        STATE_WIEDERHERSTELLUNG,
    }
)

STATE_LABELS: dict[str, str] = {
    STATE_NORMAL: "Normalbetrieb (Netz)",
    STATE_UMSCHALTUNG: "Netzausfall · GEN24 schaltet um",
    STATE_NOTSTROM_AKTIV: "Notstrom aktiv (Ersatzstrom)",
    STATE_RUECKKEHR_HYSTERESE: "Netz zurück · Stabilisierungs-Hysterese",
    STATE_WIEDERHERSTELLUNG: "Netz stabil · Vitocal wird wiederhergestellt",
}

STAGE_LABELS: dict[int, str] = {
    0: "Stufe 0 · Normal (mit Heizstab-Schutz)",
    1: "Stufe 1 · Sparbetrieb (WW Aus · Heizung Reduziert)",
    2: "Stufe 2 · Not-Standby (Kompressor Aus · Frostschutz aktiv)",
}

OVERRIDE_MODES = ("auto", "force_normal", "force_standby")
OVERRIDE_LABELS: dict[str, str] = {
    "auto": "Automatik",
    "force_normal": "Normal erzwingen",
    "force_standby": "Not-Standby erzwingen",
}

UNAVAILABLE_VALUES = frozenset({"", "unknown", "unavailable", "none"})


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in UNAVAILABLE_VALUES:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    f = _safe_float(val)
    return int(round(f)) if f is not None else None


def _clean_state(st_obj: dict[str, Any] | None) -> str:
    if not isinstance(st_obj, dict):
        return ""
    raw = str(st_obj.get("state") or "").strip().lower()
    return "" if raw in UNAVAILABLE_VALUES else raw


def default_notstrom_config() -> dict[str, Any]:
    """Return default GEN24/Vitocal Notstrom configuration calibrated to 20.48 kWh BYD HVS."""
    return {
        "enabled": True,
        "override_mode": "auto",
        # Stage 0 (Normal with Heizstab lock): summer / sunny PV coverage
        "stage0_min_soc_pct": 60,
        "stage0_min_pv_w": 2500,
        "stage0_min_forecast_kwh": 15.0,
        "stage0_min_outdoor_c": 10.0,
        # Stage 2 (Not-Standby): low SoC or frost + dark forecast
        "stage2_soc_pct": 35,
        "stage2_frost_soc_pct": 50,
        "stage2_frost_temp_c": 0.0,
        "stage2_dark_forecast_kwh": 8.0,
        "soc_hysteresis_pct": 10,
        # Confirmation, pre-warning & recovery hysteresis
        "confirm_outage_s": 15,
        "grid_loss_prewarn_s": 30,
        "restore_hysteresis_min": 5,
        "cloud_alert_after_s": 180,
        "enforce_retry_s": 30,
        "high_load_alert_w": 4500,
        # Optional pre-wired local Shelly EVU lock contact (inactive by default)
        "evu_shelly_device_id": "",
        "evu_shelly_invert": False,
    }


def sanitize_notstrom_config(
    raw: dict[str, Any] | None, *, base: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Merge and clamp incoming Notstrom configuration onto `base` (or defaults)."""
    cfg = default_notstrom_config()
    if isinstance(base, dict):
        for k in cfg:
            if k in base:
                cfg[k] = deepcopy(base[k])
    if not isinstance(raw, dict):
        return cfg

    if "enabled" in raw:
        cfg["enabled"] = bool(raw["enabled"])
    if raw.get("override_mode") in OVERRIDE_MODES:
        cfg["override_mode"] = str(raw["override_mode"])

    int_clamps = {
        "stage0_min_soc_pct": (30, 95),
        "stage0_min_pv_w": (500, 15000),
        "stage2_soc_pct": (10, 80),
        "stage2_frost_soc_pct": (15, 85),
        "soc_hysteresis_pct": (3, 25),
        "confirm_outage_s": (5, 120),
        "grid_loss_prewarn_s": (10, 180),
        "restore_hysteresis_min": (1, 60),
        "cloud_alert_after_s": (30, 900),
        "enforce_retry_s": (10, 300),
        "high_load_alert_w": (2500, 12000),
    }
    for key, (lo, hi) in int_clamps.items():
        if key in raw:
            iv = _safe_int(raw[key])
            if iv is not None:
                cfg[key] = max(lo, min(hi, iv))

    float_clamps = {
        "stage0_min_forecast_kwh": (2.0, 80.0),
        "stage0_min_outdoor_c": (-10.0, 30.0),
        "stage2_frost_temp_c": (-15.0, 15.0),
        "stage2_dark_forecast_kwh": (1.0, 40.0),
    }
    for key, (lo, hi) in float_clamps.items():
        if key in raw:
            fv = _safe_float(raw[key])
            if fv is not None:
                cfg[key] = round(max(lo, min(hi, fv)), 1)

    # Keep frost SoC threshold >= general Stage-2 SoC threshold
    if cfg["stage2_frost_soc_pct"] < cfg["stage2_soc_pct"]:
        cfg["stage2_frost_soc_pct"] = cfg["stage2_soc_pct"]

    if "evu_shelly_device_id" in raw:
        cfg["evu_shelly_device_id"] = str(raw.get("evu_shelly_device_id") or "").strip()[:80]
    if "evu_shelly_invert" in raw:
        cfg["evu_shelly_invert"] = bool(raw["evu_shelly_invert"])

    return cfg


def default_notstrom_runtime() -> dict[str, Any]:
    """Return clean initial persisted runtime state for Notstrom."""
    return {
        "state": STATE_NORMAL,
        "stage": None,
        "stage_reason": "",
        "active_since": None,
        "outage_seen_since_ts": None,
        "prewarn_seen_since_ts": None,
        "grid_back_since_ts": None,
        "restore_started_ts": None,
        "enforce_unmet_since_ts": None,
        "saved_vitocal": None,
        "ww_cancel_sent_for_stage": None,
        "evu_active": False,
        "cloud_alert_sent": False,
        "high_load_alert_sent": False,
        "wattpilot_alert_sent": False,
        "last_enforce_ts": None,
        "last_enforce_error": None,
    }


def estimate_backup_runtime(
    *,
    soc_pct: float | None,
    load_w: float | None,
    pv_w: float | None,
    vitocal_live_w: float | None,
    capacity_kwh: float = BATTERY_CAPACITY_KWH,
) -> dict[str, Any]:
    """Estimate remaining BYD backup hours at current load vs. Vitocal standby base load."""
    if soc_pct is None:
        return {
            "usable_kwh": None,
            "current_net_draw_w": None,
            "standby_net_draw_w": None,
            "hours_current": None,
            "hours_standby": None,
            "pv_covering": False,
        }
    usable_pct = max(0.0, float(soc_pct) - BATTERY_FLOOR_PCT)
    usable_kwh = round(capacity_kwh * (usable_pct / 100.0), 1)
    pv = max(0.0, float(pv_w or 0.0))
    vit = max(0.0, float(vitocal_live_w or 0.0))
    eff_load = float(load_w) if load_w is not None else (HOUSE_BASE_LOAD_W + vit)
    standby_load = max(HOUSE_BASE_LOAD_W, eff_load - vit)

    cur_net = eff_load - pv
    stby_net = standby_load - pv
    pv_covering = cur_net <= 50.0

    hours_current = (
        None
        if pv_covering
        else round(min(99.9, (usable_kwh * 1000.0) / max(150.0, cur_net)), 1)
    )
    hours_standby = (
        None
        if stby_net <= 50.0
        else round(min(99.9, (usable_kwh * 1000.0) / max(150.0, stby_net)), 1)
    )
    return {
        "usable_kwh": usable_kwh,
        "current_net_draw_w": round(cur_net, 0),
        "standby_net_draw_w": round(stby_net, 0),
        "hours_current": hours_current,
        "hours_standby": hours_standby,
        "pv_covering": pv_covering,
    }


def extract_notstrom_snapshot(
    *,
    state_map: dict[str, dict[str, Any]],
    energy: dict[str, Any] | None = None,
    devices: list[Any] | None = None,
    now_local: datetime | None = None,
) -> dict[str, Any]:
    """Collect all local GEN24, Smart Meter, BYD, PV forecast, Vitocal, and Wattpilot signals."""
    en = energy if isinstance(energy, dict) else {}
    now_l = now_local or datetime.now(timezone.utc).astimezone()

    # 1. GEN24 BackupMode (local LAN + HA entity)
    backup_local_raw = en.get("backup_mode")
    backup_local: bool | None = bool(backup_local_raw) if isinstance(backup_local_raw, bool) else None
    ha_bm_st = _clean_state(state_map.get(HA_GEN24_BACKUP_ENTITY))
    backup_ha: bool | None = (
        True if ha_bm_st == "on" else (False if ha_bm_st == "off" else None)
    )
    backup_active = (backup_local is True) or (backup_ha is True)

    # 2. Smart Meter Netz (plausibility & recovery frequency check)
    grid_freq_hz = _safe_float((state_map.get(HA_SM_GRID_FREQ_ENTITY) or {}).get("state"))
    grid_power_w = _safe_float((state_map.get(HA_SM_GRID_POWER_ENTITY) or {}).get("state"))
    if grid_power_w is None:
        grid_power_w = _safe_float(en.get("grid_w"))

    grid_freq_ok = grid_freq_hz is not None and 49.0 <= grid_freq_hz <= 51.0
    grid_freq_zero = grid_freq_hz is not None and grid_freq_hz < 1.0
    grid_lost_plausible = (not grid_freq_ok) and (
        grid_freq_zero
        or (grid_freq_hz is None and (grid_power_w is None or abs(grid_power_w) < 50.0))
        or (backup_active and (grid_power_w is None or abs(grid_power_w) < 50.0))
    )

    # 3. Smart Meter Heizung (Vitocal live power — HA reports negative values when consuming!)
    raw_heat_w = _safe_float((state_map.get(HA_SM_HEAT_POWER_ENTITY) or {}).get("state"))
    vitocal_live_w = round(abs(raw_heat_w), 0) if raw_heat_w is not None else None
    heat_freq_hz = _safe_float((state_map.get(HA_SM_HEAT_FREQ_ENTITY) or {}).get("state"))

    # 4. BYD SoC, PV live, House load
    soc_pct = _safe_float((state_map.get(HA_BYD_SOC_ENTITY) or {}).get("state"))
    if soc_pct is None:
        soc_pct = _safe_float(en.get("battery_soc"))
    if soc_pct is not None:
        soc_pct = round(max(0.0, min(100.0, soc_pct)), 1)

    pv_w = _safe_float(en.get("pv_w"))
    if pv_w is None:
        pv_w = _safe_float((state_map.get(HA_PV_POWER_ENTITY) or {}).get("state"))
    pv_w = round(max(0.0, pv_w), 0) if pv_w is not None else 0.0

    load_w = _safe_float(en.get("load_w"))
    if load_w is not None:
        load_w = round(abs(load_w), 0)

    # 5. Forecast.Solar PV prognosis (reuses proven soc_automation extractor)
    ha_list = list(state_map.values())
    fc = extract_ha_pv_forecast_and_load(ha_list, now_local=now_l) if ha_list else {}
    fc_today = _safe_float(fc.get("forecast_today_kwh"))
    fc_rem = _safe_float(fc.get("forecast_remaining_kwh"))
    fc_tomorrow = _safe_float(fc.get("forecast_tomorrow_kwh"))
    if now_l.hour < 15:
        relevant_fc = fc_rem if fc_rem is not None else fc_today
    else:
        relevant_fc = (
            fc_tomorrow
            if fc_tomorrow is not None
            else (fc_rem if fc_rem is not None else fc_today)
        )

    # 6. Outdoor temperature & Vitocal ViCare state
    outdoor_c = _safe_float((state_map.get(HA_VITOCAL_OUTDOOR_ENTITY) or {}).get("state"))
    if outdoor_c is not None:
        outdoor_c = round(outdoor_c, 1)

    clim_obj = state_map.get(HA_VITOCAL_CLIMATE_ENTITY) or {}
    clim_st = _clean_state(clim_obj)
    clim_attrs = clim_obj.get("attributes") if isinstance(clim_obj.get("attributes"), dict) else {}
    preset_mode = str(clim_attrs.get("preset_mode") or "").strip().lower()
    if preset_mode in UNAVAILABLE_VALUES:
        preset_mode = ""

    betriebsart = _clean_state(state_map.get(HA_VITOCAL_MODE_ENTITY))
    ww_betriebsart = _clean_state(state_map.get(HA_VITOCAL_WW_MODE_ENTITY))
    comp_st = _clean_state(state_map.get(HA_VITOCAL_COMPRESSOR_ENTITY))
    frost_st = _clean_state(state_map.get(HA_VITOCAL_FROST_ENTITY))
    heizstab_h = _safe_float((state_map.get(HA_VITOCAL_HEIZSTAB_HOURS_ENTITY) or {}).get("state"))

    vicare_online = bool(betriebsart or clim_st or ww_betriebsart)

    # 7. Passive Wattpilot check (info/warning only — currently being rewired out of backup circuit)
    wattpilot_active: list[dict[str, Any]] = []
    seen_wp: set[str] = set()
    for dev in devices or ():
        if getattr(dev, "type", "") != "ha_wallbox" or not getattr(dev, "visible", True):
            continue
        wp_w = _safe_float(getattr(dev, "power_w", None))
        if wp_w is None:
            wp_w = _safe_float((getattr(dev, "extra", None) or {}).get("power_w"))
        if wp_w is not None and wp_w > 200.0:
            nm = str(getattr(dev, "name", "Wattpilot"))
            seen_wp.add(nm.lower())
            wattpilot_active.append({"name": nm, "power_w": round(wp_w, 0)})
    for eid, st_obj in state_map.items():
        el = eid.lower()
        if "wattpilot" in el and ("charging_energy" not in el) and (
            "power" in el or "leistung" in el
        ):
            wp_w = _safe_float((st_obj or {}).get("state"))
            unit = str(((st_obj or {}).get("attributes") or {}).get("unit_of_measurement") or "").lower()
            if wp_w is not None:
                if unit == "kw":
                    wp_w *= 1000.0
                if wp_w > 200.0:
                    fn = str(((st_obj or {}).get("attributes") or {}).get("friendly_name") or eid)
                    if fn.lower() not in seen_wp and not any("wattpilot" in s for s in seen_wp):
                        seen_wp.add(fn.lower())
                        wattpilot_active.append({"name": fn, "power_w": round(wp_w, 0)})

    runtime_est = estimate_backup_runtime(
        soc_pct=soc_pct,
        load_w=load_w,
        pv_w=pv_w,
        vitocal_live_w=vitocal_live_w,
    )

    return {
        "backup_mode_local": backup_local,
        "backup_mode_ha": backup_ha,
        "backup_mode_active": backup_active,
        "grid_freq_hz": round(grid_freq_hz, 2) if grid_freq_hz is not None else None,
        "grid_power_w": round(grid_power_w, 0) if grid_power_w is not None else None,
        "grid_freq_ok": grid_freq_ok,
        "grid_freq_zero": grid_freq_zero,
        "grid_lost_plausible": grid_lost_plausible,
        "vitocal_live_w": vitocal_live_w,
        "heat_freq_hz": round(heat_freq_hz, 2) if heat_freq_hz is not None else None,
        "byd_soc_pct": soc_pct,
        "pv_w": pv_w,
        "load_w": load_w,
        "forecast_today_kwh": fc_today,
        "forecast_remaining_kwh": fc_rem,
        "forecast_tomorrow_kwh": fc_tomorrow,
        "relevant_forecast_kwh": relevant_fc,
        "outdoor_c": outdoor_c,
        "vitocal": {
            "vicare_online": vicare_online,
            "climate_state": clim_st,
            "betriebsart": betriebsart,
            "preset_mode": preset_mode,
            "ww_betriebsart": ww_betriebsart,
            "kompressor": True if comp_st == "on" else (False if comp_st == "off" else None),
            "frostschutz": True if frost_st == "on" else (False if frost_st == "off" else None),
            "heizstab_hours": round(heizstab_h, 1) if heizstab_h is not None else None,
        },
        "wattpilot_active": wattpilot_active,
        "runtime_estimate": runtime_est,
    }


def _decide_stage(
    *,
    cfg: dict[str, Any],
    prev_stage: int | None,
    snapshot: dict[str, Any],
) -> tuple[int, str]:
    """Choose dynamic Notstrom stage (0, 1, or 2) with hysteresis and manual override support."""
    override = str(cfg.get("override_mode") or "auto")
    if override == "force_normal":
        return 0, "Manueller Override: Normalbetrieb erzwungen"
    if override == "force_standby":
        return 2, "Manueller Override: Not-Standby erzwungen"

    soc = _safe_float(snapshot.get("byd_soc_pct"))
    pv_w = float(snapshot.get("pv_w") or 0.0)
    load_w = _safe_float(snapshot.get("load_w"))
    fc_kwh = _safe_float(snapshot.get("relevant_forecast_kwh"))
    outdoor_c = _safe_float(snapshot.get("outdoor_c"))

    s0_soc = float(cfg.get("stage0_min_soc_pct", 60))
    s0_pv = float(cfg.get("stage0_min_pv_w", 2500))
    s0_fc = float(cfg.get("stage0_min_forecast_kwh", 15.0))
    s0_out = float(cfg.get("stage0_min_outdoor_c", 10.0))

    s2_soc = float(cfg.get("stage2_soc_pct", 35))
    s2_frost_soc = float(cfg.get("stage2_frost_soc_pct", 50))
    s2_frost_temp = float(cfg.get("stage2_frost_temp_c", 0.0))
    s2_dark_fc = float(cfg.get("stage2_dark_forecast_kwh", 8.0))
    hyst = float(cfg.get("soc_hysteresis_pct", 10))

    is_frost = outdoor_c is not None and outdoor_c < s2_frost_temp
    is_dark = fc_kwh is None or fc_kwh < s2_dark_fc
    is_frost_dark = is_frost and is_dark

    # 1. Stage 2 (Not-Standby) triggers
    if soc is not None and soc < s2_soc:
        return 2, f"BYD-SoC kritisch ({soc:.0f} % < {s2_soc:.0f} %) → Kompressor aus, Frostschutz aktiv"
    if is_frost_dark and soc is not None and soc < s2_frost_soc:
        fc_lbl = f"{fc_kwh:.1f} kWh" if fc_kwh is not None else "keine Prognose"
        return (
            2,
            f"Frost ({outdoor_c:.1f} °C) & dunkle PV-Prognose ({fc_lbl}) bei {soc:.0f} % SoC (< {s2_frost_soc:.0f} %)",
        )

    # Hysteresis: stay in Stage 2 until SoC recovered by +hyst OR strong live PV returns
    if prev_stage == 2:
        pv_recovery = pv_w >= s0_pv and (soc is None or soc >= 40.0)
        soc_recovered = (
            soc is not None
            and soc >= (s2_soc + hyst)
            and (not is_frost_dark or soc >= (s2_frost_soc + hyst))
        )
        if not (pv_recovery or soc_recovered):
            return (
                2,
                f"Not-Standby gehalten (Hysterese: Freigabe ab {int(s2_frost_soc + hyst if is_frost_dark else s2_soc + hyst)} % SoC oder ≥ {int(s0_pv)} W PV)",
            )

    # 2. Stage 0 (Normal with Heizstab lock) triggers
    strong_pv = pv_w >= s0_pv
    warm_sunny = (
        fc_kwh is not None
        and fc_kwh >= s0_fc
        and outdoor_c is not None
        and outdoor_c > s0_out
    )
    pv_surplus = (
        load_w is not None
        and pv_w > (load_w + 500.0)
        and (soc is None or soc >= 50.0)
    )

    if prev_stage == 0:
        # Mild downward hysteresis so passing clouds don't flap
        s0_stay_soc = soc is None or soc >= (s0_soc - 5.0)
        if (s0_stay_soc and (strong_pv or warm_sunny)) or pv_surplus:
            if pv_surplus:
                return 0, f"PV-Überschuss ({int(pv_w)} W > {int(load_w or 0)} W Last) · Heizstab gesperrt"
            if strong_pv:
                return 0, f"Starke PV-Leistung ({int(pv_w)} W) & SoC {soc:.0f} % · Heizstab gesperrt" if soc is not None else f"Starke PV ({int(pv_w)} W)"
            return 0, f"Sonnige Prognose ({fc_kwh:.1f} kWh) & mild ({outdoor_c:.1f} °C) · Heizstab gesperrt"
    else:
        entry_soc_ok = soc is None or soc >= (s0_soc + (5.0 if prev_stage in (1, 2) else 0.0))
        surplus_ok = pv_surplus and (soc is None or soc >= (55.0 if prev_stage in (1, 2) else 50.0))
        if (entry_soc_ok and (strong_pv or warm_sunny)) or surplus_ok:
            if surplus_ok:
                return 0, f"PV-Überschuss ({int(pv_w)} W > {int(load_w or 0)} W Last) · Heizstab gesperrt"
            if strong_pv:
                return 0, f"Starke PV ({int(pv_w)} W) & BYD {soc:.0f} % · Heizstab gesperrt" if soc is not None else f"Starke PV ({int(pv_w)} W)"
            return 0, f"Sonnige Prognose ({fc_kwh:.1f} kWh) & mild ({outdoor_c:.1f} °C) · Heizstab gesperrt"

    # 3. Default: Stage 1 (Sparbetrieb)
    parts: list[str] = []
    if soc is not None:
        parts.append(f"BYD {soc:.0f} %")
    parts.append(f"PV {int(pv_w)} W")
    if outdoor_c is not None:
        parts.append(f"Außen {outdoor_c:.1f} °C")
    return 1, f"Sparbetrieb ({' · '.join(parts)}) → WW Aus, Heizung Reduziert"


def _compute_stage_commands(
    *,
    stage: int,
    cfg: dict[str, Any],
    vitocal: dict[str, Any],
    saved_vitocal: dict[str, Any] | None,
    evu_active: bool,
    ww_cancel_sent_for_stage: int | None,
    cloud_fallback_evu: bool = False,
) -> list[dict[str, Any]]:
    """Compute idempotent list of commands still needed to reach `stage`."""
    cmds: list[dict[str, Any]] = []
    cur_mode = str(vitocal.get("betriebsart") or "")
    cur_preset = str(vitocal.get("preset_mode") or "")
    cur_ww = str(vitocal.get("ww_betriebsart") or "")
    override = str(cfg.get("override_mode") or "auto")
    evu_dev_id = str(cfg.get("evu_shelly_device_id") or "").strip()

    if stage == 0:
        # Recover compressor if coming back up from Stage 2
        if cur_mode == "standby":
            cmds.append(
                {
                    "kind": "vitocal_select",
                    "entity_id": HA_VITOCAL_MODE_ENTITY,
                    "option": "heating",
                    "label": "Vitocal Betriebsart → Heizen",
                }
            )
        # Restore heating preset if previously forced to sleep during outage
        saved_preset = str((saved_vitocal or {}).get("preset_mode") or "")
        if saved_preset and saved_preset != "sleep" and cur_preset == "sleep":
            cmds.append(
                {
                    "kind": "vitocal_preset",
                    "entity_id": HA_VITOCAL_CLIMATE_ENTITY,
                    "preset_mode": saved_preset,
                    "label": f"Vitocal Heizprogramm → {saved_preset}",
                }
            )
        # Proven Heizstab lock: NEVER allow WW Komfort (`efficient_with_min_comfort`) in Notstrom (unless force_normal)
        if override != "force_normal" and cur_ww == "efficient_with_min_comfort":
            cmds.append(
                {
                    "kind": "vitocal_select",
                    "entity_id": HA_VITOCAL_WW_MODE_ENTITY,
                    "option": "efficient",
                    "label": "Warmwasser Komfort → Eco (Heizstab-Schutz)",
                }
            )
        if evu_active and evu_dev_id:
            cmds.append(
                {
                    "kind": "evu_shelly",
                    "device_id": evu_dev_id,
                    "lock": False,
                    "label": "Shelly EVU-Sperre lösen",
                }
            )

    elif stage == 1:
        if cur_ww != "off":
            if ww_cancel_sent_for_stage != 1:
                cmds.append(
                    {
                        "kind": "vitocal_button",
                        "entity_id": HA_VITOCAL_WW_CANCEL_BUTTON,
                        "label": "WW-Einmalladung abbrechen",
                    }
                )
            cmds.append(
                {
                    "kind": "vitocal_select",
                    "entity_id": HA_VITOCAL_WW_MODE_ENTITY,
                    "option": "off",
                    "label": "Warmwasser → Aus (Heizstab-Schutz)",
                }
            )
        if cur_mode == "standby":
            cmds.append(
                {
                    "kind": "vitocal_select",
                    "entity_id": HA_VITOCAL_MODE_ENTITY,
                    "option": "heating",
                    "label": "Vitocal Betriebsart → Heizen (Sparbetrieb)",
                }
            )
        if cur_preset != "sleep":
            cmds.append(
                {
                    "kind": "vitocal_preset",
                    "entity_id": HA_VITOCAL_CLIMATE_ENTITY,
                    "preset_mode": "sleep",
                    "label": "Vitocal Heizung → Reduziert (sleep)",
                }
            )
        if evu_dev_id:
            if cloud_fallback_evu and not evu_active:
                cmds.append(
                    {
                        "kind": "evu_shelly",
                        "device_id": evu_dev_id,
                        "lock": True,
                        "label": "Shelly EVU-Sperre aktivieren (Cloud-Fallback)",
                    }
                )
            elif (not cloud_fallback_evu) and evu_active:
                cmds.append(
                    {
                        "kind": "evu_shelly",
                        "device_id": evu_dev_id,
                        "lock": False,
                        "label": "Shelly EVU-Sperre lösen",
                    }
                )

    elif stage == 2:
        if cur_ww != "off":
            if ww_cancel_sent_for_stage != 2:
                cmds.append(
                    {
                        "kind": "vitocal_button",
                        "entity_id": HA_VITOCAL_WW_CANCEL_BUTTON,
                        "label": "WW-Einmalladung abbrechen",
                    }
                )
            cmds.append(
                {
                    "kind": "vitocal_select",
                    "entity_id": HA_VITOCAL_WW_MODE_ENTITY,
                    "option": "off",
                    "label": "Warmwasser → Aus",
                }
            )
        if cur_mode != "standby":
            cmds.append(
                {
                    "kind": "vitocal_select",
                    "entity_id": HA_VITOCAL_MODE_ENTITY,
                    "option": "standby",
                    "label": "Vitocal Betriebsart → Standby (Frostschutz bleibt aktiv)",
                }
            )
        if evu_dev_id and not evu_active:
            cmds.append(
                {
                    "kind": "evu_shelly",
                    "device_id": evu_dev_id,
                    "lock": True,
                    "label": "Shelly EVU-Sperre aktivieren",
                }
            )

    return cmds


def _compute_restore_commands(
    *,
    cfg: dict[str, Any],
    vitocal: dict[str, Any],
    saved_vitocal: dict[str, Any] | None,
    evu_active: bool,
) -> list[dict[str, Any]]:
    """Compute commands needed to restore Vitocal and optional Shelly EVU back to pre-outage state."""
    cmds: list[dict[str, Any]] = []
    evu_dev_id = str(cfg.get("evu_shelly_device_id") or "").strip()
    if evu_active and evu_dev_id:
        cmds.append(
            {
                "kind": "evu_shelly",
                "device_id": evu_dev_id,
                "lock": False,
                "label": "Shelly EVU-Sperre lösen",
            }
        )
    if not isinstance(saved_vitocal, dict) or not saved_vitocal:
        return cmds

    cur_mode = str(vitocal.get("betriebsart") or "")
    cur_preset = str(vitocal.get("preset_mode") or "")
    cur_ww = str(vitocal.get("ww_betriebsart") or "")

    want_mode = str(saved_vitocal.get("betriebsart") or "")
    want_preset = str(saved_vitocal.get("preset_mode") or "")
    want_ww = str(saved_vitocal.get("ww_betriebsart") or "")

    if want_mode and cur_mode != want_mode:
        cmds.append(
            {
                "kind": "vitocal_select",
                "entity_id": HA_VITOCAL_MODE_ENTITY,
                "option": want_mode,
                "label": f"Vitocal Betriebsart → {want_mode}",
            }
        )
    if want_preset and cur_preset != want_preset:
        cmds.append(
            {
                "kind": "vitocal_preset",
                "entity_id": HA_VITOCAL_CLIMATE_ENTITY,
                "preset_mode": want_preset,
                "label": f"Vitocal Heizprogramm → {want_preset}",
            }
        )
    if want_ww and cur_ww != want_ww:
        cmds.append(
            {
                "kind": "vitocal_select",
                "entity_id": HA_VITOCAL_WW_MODE_ENTITY,
                "option": want_ww,
                "label": f"Warmwasser → {want_ww}",
            }
        )
    return cmds


def step_notstrom_state_machine(
    *,
    cfg: dict[str, Any],
    rt_in: dict[str, Any] | None,
    snapshot: dict[str, Any],
    now_ts: float,
    now_iso: str,
) -> dict[str, Any]:
    """Advance the Notstrom state machine by one deterministic tick.

    Returns a dict with:
      - `next_runtime`: updated persistent runtime dict
      - `commands`: list of enforcement/restore commands to execute now
      - `push_events`: list of `{event_id, title, message, severity, emergency}`
      - `finding`: `{severity, message, detail}` for the Hausmeister `notstrom_guard` watcher
      - `status`: rich UI payload for the Hausmeister Notstrom card
      - `block_presence_heating`: bool (True whenever state != NORMAL)
      - `fast_poll`: bool (True whenever state != NORMAL -> 20 s loop interval)
    """
    rt = default_notstrom_runtime()
    if isinstance(rt_in, dict):
        for k in rt:
            if k in rt_in:
                rt[k] = deepcopy(rt_in[k])
    if rt["state"] not in VALID_STATES:
        rt["state"] = STATE_NORMAL

    enabled = bool(cfg.get("enabled", True))
    confirm_s = float(cfg.get("confirm_outage_s", 15))
    prewarn_s = float(cfg.get("grid_loss_prewarn_s", 30))
    restore_hyst_s = float(cfg.get("restore_hysteresis_min", 5)) * 60.0
    cloud_alert_s = float(cfg.get("cloud_alert_after_s", 180))
    high_load_w = float(cfg.get("high_load_alert_w", 4500))

    outage_raw = bool(snapshot.get("backup_mode_active")) and bool(snapshot.get("grid_lost_plausible"))
    grid_back_raw = (not bool(snapshot.get("backup_mode_active"))) and bool(snapshot.get("grid_freq_ok"))
    prewarn_raw = (not bool(snapshot.get("backup_mode_active"))) and bool(snapshot.get("grid_freq_zero"))

    # Update confirmation timers
    if outage_raw:
        if rt["outage_seen_since_ts"] is None:
            rt["outage_seen_since_ts"] = now_ts
    else:
        rt["outage_seen_since_ts"] = None

    if prewarn_raw:
        if rt["prewarn_seen_since_ts"] is None:
            rt["prewarn_seen_since_ts"] = now_ts
    else:
        rt["prewarn_seen_since_ts"] = None

    outage_elapsed = (
        (now_ts - float(rt["outage_seen_since_ts"]))
        if rt["outage_seen_since_ts"] is not None
        else 0.0
    )
    prewarn_elapsed = (
        (now_ts - float(rt["prewarn_seen_since_ts"]))
        if rt["prewarn_seen_since_ts"] is not None
        else 0.0
    )
    outage_confirmed = outage_raw and outage_elapsed >= confirm_s
    prewarn_confirmed = prewarn_raw and prewarn_elapsed >= prewarn_s

    push_events: list[dict[str, Any]] = []
    commands: list[dict[str, Any]] = []
    vit = snapshot.get("vitocal") or {}
    vit_w = _safe_float(snapshot.get("vitocal_live_w"))
    soc = _safe_float(snapshot.get("byd_soc_pct"))
    grid_freq = _safe_float(snapshot.get("grid_freq_hz"))
    wp_active = snapshot.get("wattpilot_active") or []

    prev_state = str(rt["state"])
    prev_stage = rt.get("stage") if isinstance(rt.get("stage"), int) else None

    if not enabled:
        # Passive monitoring only while disabled
        rt["state"] = STATE_NORMAL
        rt["stage"] = None
        rt["stage_reason"] = "Notstrom-Prozedur deaktiviert"
        rt["grid_back_since_ts"] = None
        rt["enforce_unmet_since_ts"] = None
        rt["cloud_alert_sent"] = False
        rt["high_load_alert_sent"] = False
        rt["wattpilot_alert_sent"] = False
        finding = {
            "severity": "ok",
            "message": "Notstrom-Prozedur deaktiviert (passiv)",
            "detail": "",
        }
        return _build_step_result(
            cfg=cfg,
            rt=rt,
            snapshot=snapshot,
            commands=[],
            push_events=[],
            finding=finding,
            now_ts=now_ts,
            cloud_fallback_active=False,
            high_load_active=False,
        )

    # ── State transitions ──────────────────────────────────────────────
    if prev_state == STATE_NORMAL:
        if outage_confirmed:
            rt["state"] = STATE_NOTSTROM_AKTIV
            rt["active_since"] = now_iso
            rt["grid_back_since_ts"] = None
            rt["restore_started_ts"] = None
            rt["enforce_unmet_since_ts"] = None
            rt["cloud_alert_sent"] = False
            rt["high_load_alert_sent"] = False
            rt["wattpilot_alert_sent"] = False
            rt["ww_cancel_sent_for_stage"] = None
        elif prewarn_confirmed:
            rt["state"] = STATE_UMSCHALTUNG
            push_events.append(
                {
                    "event_id": "notstrom_prewarn",
                    "title": "⚡ Netzausfall erkannt (GEN24 schaltet um)",
                    "message": (
                        f"Smart Meter meldet 0 Hz seit {int(prewarn_elapsed)} s. "
                        "Fronius GEN24 schaltet in ca. 90–120 s auf Full-Backup um."
                    ),
                    "severity": "warning",
                    "emergency": True,
                }
            )

    elif prev_state == STATE_UMSCHALTUNG:
        if outage_confirmed:
            rt["state"] = STATE_NOTSTROM_AKTIV
            rt["active_since"] = now_iso
            rt["grid_back_since_ts"] = None
            rt["restore_started_ts"] = None
            rt["enforce_unmet_since_ts"] = None
            rt["cloud_alert_sent"] = False
            rt["high_load_alert_sent"] = False
            rt["wattpilot_alert_sent"] = False
            rt["ww_cancel_sent_for_stage"] = None
        elif grid_back_raw:
            rt["state"] = STATE_NORMAL
            push_events.append(
                {
                    "event_id": "notstrom_prewarn_cleared",
                    "title": "✅ Netz wieder vorhanden (keine Umschaltung nötig)",
                    "message": f"Netzfrequenz wieder stabil ({grid_freq:.1f} Hz)." if grid_freq is not None else "Netz wieder stabil.",
                    "severity": "info",
                    "emergency": False,
                }
            )

    elif prev_state == STATE_NOTSTROM_AKTIV:
        if grid_back_raw:
            rt["state"] = STATE_RUECKKEHR_HYSTERESE
            rt["grid_back_since_ts"] = now_ts
            push_events.append(
                {
                    "event_id": "notstrom_grid_returned",
                    "title": "🔄 Stromnetz zurück · Stabilisierung läuft",
                    "message": (
                        f"Netz wieder bei {grid_freq:.1f} Hz. Warte {int(cfg.get('restore_hysteresis_min', 5))} Min. "
                        "stabile Versorgung, bevor die Vitocal zurückgesetzt wird."
                    )
                    if grid_freq is not None
                    else f"Netz wieder vorhanden. Warte {int(cfg.get('restore_hysteresis_min', 5))} Min. Stabilisierung.",
                    "severity": "info",
                    "emergency": False,
                }
            )

    elif prev_state == STATE_RUECKKEHR_HYSTERESE:
        if outage_confirmed or outage_raw:
            # Grid dropped again during hysteresis -> immediately back to active backup!
            rt["state"] = STATE_NOTSTROM_AKTIV
            rt["grid_back_since_ts"] = None
            push_events.append(
                {
                    "event_id": "notstrom_relapse",
                    "title": "🚨 Erneuter Netzausfall während Rückkehr-Hysterese",
                    "message": "GEN24 wieder im Notstrom-Betrieb – Vitocal bleibt gedrosselt.",
                    "severity": "critical",
                    "emergency": True,
                }
            )
        elif grid_back_raw:
            if rt["grid_back_since_ts"] is None:
                rt["grid_back_since_ts"] = now_ts
            stable_s = now_ts - float(rt["grid_back_since_ts"])
            if stable_s >= restore_hyst_s:
                rt["state"] = STATE_WIEDERHERSTELLUNG
                rt["restore_started_ts"] = now_ts
                rt["enforce_unmet_since_ts"] = None
        else:
            # Transient unknown frequency -> keep waiting without resetting active backup
            rt["grid_back_since_ts"] = None

    elif prev_state == STATE_WIEDERHERSTELLUNG:
        if outage_confirmed:
            rt["state"] = STATE_NOTSTROM_AKTIV
            rt["grid_back_since_ts"] = None
            rt["restore_started_ts"] = None
            rt["enforce_unmet_since_ts"] = None

    # ── Stage evaluation & command generation ──────────────────────────
    cur_state = str(rt["state"])
    cloud_fallback_active = False
    high_load_active = False

    if cur_state in (STATE_NOTSTROM_AKTIV, STATE_RUECKKEHR_HYSTERESE):
        # Snapshot pre-outage Vitocal settings once (when ViCare reports valid values)
        if rt["saved_vitocal"] is None and vit.get("vicare_online"):
            rt["saved_vitocal"] = {
                "betriebsart": str(vit.get("betriebsart") or "heating"),
                "preset_mode": str(vit.get("preset_mode") or "comfort"),
                "ww_betriebsart": str(vit.get("ww_betriebsart") or "efficient"),
            }

        # During RUECKKEHR_HYSTERESE keep the current stage locked unless manual override changed
        if cur_state == STATE_RUECKKEHR_HYSTERESE and prev_stage is not None and cfg.get("override_mode") == "auto":
            stage = prev_stage
            stage_reason = rt.get("stage_reason") or STAGE_LABELS.get(stage, "")
        else:
            stage, stage_reason = _decide_stage(cfg=cfg, prev_stage=prev_stage, snapshot=snapshot)

        rt["stage"] = stage
        rt["stage_reason"] = stage_reason

        # Notify on entry into NOTSTROM_AKTIV or stage change
        if prev_state not in (STATE_NOTSTROM_AKTIV, STATE_RUECKKEHR_HYSTERESE):
            soc_txt = f"BYD {soc:.0f} %" if soc is not None else "BYD ?"
            est = snapshot.get("runtime_estimate") or {}
            hrs_txt = (
                f" · Restlaufzeit ~{est['hours_standby']} h (Standby)"
                if est.get("hours_standby") is not None
                else ""
            )
            push_events.append(
                {
                    "event_id": "notstrom_started",
                    "title": f"🚨 NOTSTROM AKTIV · {STAGE_LABELS[stage]}",
                    "message": f"GEN24 im Ersatzstrom ({soc_txt}{hrs_txt}). {stage_reason}",
                    "severity": "critical",
                    "emergency": True,
                }
            )
        elif prev_stage is not None and stage != prev_stage:
            push_events.append(
                {
                    "event_id": f"notstrom_stage_{stage}",
                    "title": f"⚡ Notstrom-Stufe gewechselt: {STAGE_LABELS[stage]}",
                    "message": stage_reason,
                    "severity": "critical" if stage == 2 else "warning",
                    "emergency": True,
                }
            )
            rt["enforce_unmet_since_ts"] = None
            rt["cloud_alert_sent"] = False

        # Compute Vitocal / EVU commands needed right now
        prelim_cmds = _compute_stage_commands(
            stage=stage,
            cfg=cfg,
            vitocal=vit,
            saved_vitocal=rt.get("saved_vitocal"),
            evu_active=bool(rt.get("evu_active")),
            ww_cancel_sent_for_stage=rt.get("ww_cancel_sent_for_stage"),
            cloud_fallback_evu=False,
        )
        vitocal_cmds_pending = any(c["kind"].startswith("vitocal_") for c in prelim_cmds)

        # Track how long Vitocal target state remains unmet (handles Wi-Fi reboot & Cloud outage)
        if vitocal_cmds_pending or (stage in (1, 2) and not vit.get("vicare_online")):
            if rt["enforce_unmet_since_ts"] is None:
                rt["enforce_unmet_since_ts"] = now_ts
        else:
            rt["enforce_unmet_since_ts"] = None
            rt["cloud_alert_sent"] = False

        unmet_s = (
            (now_ts - float(rt["enforce_unmet_since_ts"]))
            if rt["enforce_unmet_since_ts"] is not None
            else 0.0
        )

        # Local Smart Meter Heizung check: detects continued Vitocal draw despite ViCare outage!
        if stage in (1, 2) and unmet_s >= cloud_alert_s and vit_w is not None and vit_w > 400.0:
            cloud_fallback_active = True
            if not rt.get("cloud_alert_sent"):
                rt["cloud_alert_sent"] = True
                evu_hint = (
                    " Lokaler Shelly-EVU-Sperrkontakt wird per LAN ausgelöst!"
                    if cfg.get("evu_shelly_device_id")
                    else " Bitte Vitocal manuell am Display/Sicherung drosseln!"
                )
                push_events.append(
                    {
                        "event_id": "notstrom_cloud_fallback",
                        "title": "🚨 ViCare offline · Vitocal läuft im Notstrom weiter!",
                        "message": (
                            f"Smart Meter Heizung misst {int(vit_w)} W, obwohl {STAGE_LABELS[stage]} "
                            f"aktiv sein sollte (ViCare/Internet seit {int(unmet_s)} s ohne Bestätigung).{evu_hint}"
                        ),
                        "severity": "critical",
                        "emergency": True,
                    }
                )

        # Recompute commands with cloud_fallback_evu (triggers local Shelly EVU even in Stage 1 if configured)
        commands = _compute_stage_commands(
            stage=stage,
            cfg=cfg,
            vitocal=vit,
            saved_vitocal=rt.get("saved_vitocal"),
            evu_active=bool(rt.get("evu_active")),
            ww_cancel_sent_for_stage=rt.get("ww_cancel_sent_for_stage"),
            cloud_fallback_evu=cloud_fallback_active,
        )

        # Proven Heizstab / high-load emergency check (> 4500 W on Smart Meter Heizung)
        if vit_w is not None and vit_w >= high_load_w:
            high_load_active = True
            if not rt.get("high_load_alert_sent"):
                rt["high_load_alert_sent"] = True
                push_events.append(
                    {
                        "event_id": "notstrom_high_load",
                        "title": f"🚨 Vitocal Hochlast im Notstrom ({int(vit_w)} W)!",
                        "message": (
                            f"Smart Meter Heizung misst {int(vit_w)} W (Schwelle {int(high_load_w)} W — "
                            "Verdacht auf Heizstab oder Volllast). Bitte sofort prüfen!"
                        ),
                        "severity": "critical",
                        "emergency": True,
                    }
                )
        elif vit_w is not None and vit_w < (high_load_w - 500.0):
            rt["high_load_alert_sent"] = False

        # Passive Wattpilot warning (no active control while rewiring is in progress)
        if wp_active and not rt.get("wattpilot_alert_sent"):
            rt["wattpilot_alert_sent"] = True
            wp_desc = ", ".join(f"{w['name']} ({int(w['power_w'])} W)" for w in wp_active)
            push_events.append(
                {
                    "event_id": "notstrom_wattpilot_hint",
                    "title": "⚠️ Hinweis: Wattpilot zieht Leistung im Notstrom",
                    "message": f"Passiver Hinweis: {wp_desc} aktiv während Ersatzstrombetrieb.",
                    "severity": "warning",
                    "emergency": True,
                }
            )

    elif cur_state == STATE_WIEDERHERSTELLUNG:
        commands = _compute_restore_commands(
            cfg=cfg,
            vitocal=vit,
            saved_vitocal=rt.get("saved_vitocal"),
            evu_active=bool(rt.get("evu_active")),
        )
        if not commands:
            # Restoration complete!
            rt["state"] = STATE_NORMAL
            rt["stage"] = None
            rt["stage_reason"] = ""
            rt["active_since"] = None
            rt["grid_back_since_ts"] = None
            rt["restore_started_ts"] = None
            rt["enforce_unmet_since_ts"] = None
            rt["saved_vitocal"] = None
            rt["ww_cancel_sent_for_stage"] = None
            rt["cloud_alert_sent"] = False
            rt["high_load_alert_sent"] = False
            rt["wattpilot_alert_sent"] = False
            push_events.append(
                {
                    "event_id": "notstrom_restored",
                    "title": "✅ Notstrom beendet · Vitocal wieder im Normalbetrieb",
                    "message": "Stromnetz stabil und Vitocal 250-A erfolgreich auf Originalzustand zurückgesetzt.",
                    "severity": "info",
                    "emergency": False,
                }
            )
            cur_state = STATE_NORMAL

    # ── Build Hausmeister finding ──────────────────────────────────────
    if cur_state == STATE_NORMAL:
        parts = []
        if grid_freq is not None:
            parts.append(f"Netz {grid_freq:.1f} Hz")
        if soc is not None:
            parts.append(f"BYD {soc:.0f} %")
        if vit_w is not None:
            parts.append(f"Vitocal {int(vit_w)} W")
        finding = {
            "severity": "ok",
            "message": f"Netzbetrieb normal ({' · '.join(parts)})" if parts else "Netzbetrieb normal (Notstrom bereit)",
            "detail": "GEN24 Backup-Modus inaktiv · automatische Vitocal-Notstrom-Prozedur scharf.",
        }
    elif cur_state == STATE_UMSCHALTUNG:
        finding = {
            "severity": "warning",
            "message": f"Netzausfall erkannt (0 Hz seit {int(prewarn_elapsed)} s) · GEN24 schaltet auf Ersatzstrom um",
            "detail": "Warte auf GEN24 Backup-Bestätigung (typ. 90–120 s).",
        }
    elif cur_state == STATE_NOTSTROM_AKTIV:
        st_lbl = STAGE_LABELS.get(int(rt["stage"] or 0), "Aktiv")
        extra_warn = ""
        if cloud_fallback_active:
            extra_warn = f" · ⚠️ ViCare offline (Vitocal {int(vit_w or 0)} W!)"
        elif high_load_active:
            extra_warn = f" · 🚨 Hochlast {int(vit_w or 0)} W!"
        finding = {
            "severity": "critical",
            "message": f"NOTSTROM AKTIV · {st_lbl}{extra_warn}",
            "detail": str(rt.get("stage_reason") or ""),
        }
    elif cur_state == STATE_RUECKKEHR_HYSTERESE:
        rem_s = max(
            0,
            int(restore_hyst_s - (now_ts - float(rt["grid_back_since_ts"] or now_ts))),
        )
        rem_min = rem_s // 60
        rem_sec = rem_s % 60
        finding = {
            "severity": "warning",
            "message": f"Stromnetz zurück · Stabilisierungs-Hysterese (noch {rem_min}:{rem_sec:02d} Min.)",
            "detail": f"Vitocal bleibt vorerst in {STAGE_LABELS.get(int(rt['stage'] or 1), 'Sparbetrieb')}.",
        }
    else:  # STATE_WIEDERHERSTELLUNG
        finding = {
            "severity": "warning",
            "message": f"Netz stabil · Vitocal wird auf Originalzustand zurückgesetzt ({len(commands)} offen)",
            "detail": ", ".join(c["label"] for c in commands),
        }

    return _build_step_result(
        cfg=cfg,
        rt=rt,
        snapshot=snapshot,
        commands=commands,
        push_events=push_events,
        finding=finding,
        now_ts=now_ts,
        cloud_fallback_active=cloud_fallback_active,
        high_load_active=high_load_active,
    )


def _build_step_result(
    *,
    cfg: dict[str, Any],
    rt: dict[str, Any],
    snapshot: dict[str, Any],
    commands: list[dict[str, Any]],
    push_events: list[dict[str, Any]],
    finding: dict[str, Any],
    now_ts: float,
    cloud_fallback_active: bool,
    high_load_active: bool,
) -> dict[str, Any]:
    cur_state = str(rt["state"])
    hyst_rem_s: int | None = None
    if cur_state == STATE_RUECKKEHR_HYSTERESE and rt.get("grid_back_since_ts") is not None:
        total_s = float(cfg.get("restore_hysteresis_min", 5)) * 60.0
        hyst_rem_s = max(0, int(round(total_s - (now_ts - float(rt["grid_back_since_ts"])))))

    stage = rt.get("stage")
    status = {
        "enabled": bool(cfg.get("enabled", True)),
        "state": cur_state,
        "state_label": STATE_LABELS.get(cur_state, cur_state),
        "stage": stage,
        "stage_label": STAGE_LABELS.get(stage) if isinstance(stage, int) else None,
        "stage_reason": str(rt.get("stage_reason") or ""),
        "override_mode": str(cfg.get("override_mode") or "auto"),
        "override_label": OVERRIDE_LABELS.get(str(cfg.get("override_mode") or "auto"), "Automatik"),
        "active_since": rt.get("active_since"),
        "hysteresis_remaining_s": hyst_rem_s,
        "pending_commands": [c["label"] for c in commands],
        "cloud_fallback_active": cloud_fallback_active,
        "high_load_active": high_load_active,
        "evu_configured": bool(cfg.get("evu_shelly_device_id")),
        "evu_shelly_device_id": str(cfg.get("evu_shelly_device_id") or ""),
        "evu_active": bool(rt.get("evu_active")),
        "saved_vitocal": rt.get("saved_vitocal"),
        "last_enforce_error": rt.get("last_enforce_error"),
        "snapshot": snapshot,
    }
    return {
        "next_runtime": rt,
        "commands": commands,
        "push_events": push_events,
        "finding": finding,
        "status": status,
        "block_presence_heating": cur_state != STATE_NORMAL,
        "fast_poll": cur_state != STATE_NORMAL,
    }


def simulate_notstrom_scenario(
    *,
    cfg: dict[str, Any],
    soc_pct: float = 45.0,
    outdoor_c: float = -2.0,
    pv_w: float = 0.0,
    forecast_kwh: float = 3.0,
    load_w: float | None = None,
    vitocal_live_w: float = 2400.0,
    vicare_online: bool = True,
    ww_betriebsart: str = "efficient_with_min_comfort",
    override_mode: str | None = None,
) -> dict[str, Any]:
    """Pure dry-run simulation for the UI test panel — NEVER mutates runtime or switches real devices."""
    sim_cfg = sanitize_notstrom_config(
        {"override_mode": override_mode} if override_mode in OVERRIDE_MODES else None,
        base=cfg,
    )
    sim_cfg["enabled"] = True

    eff_load = float(load_w) if load_w is not None else (HOUSE_BASE_LOAD_W + max(0.0, float(vitocal_live_w)))
    est = estimate_backup_runtime(
        soc_pct=soc_pct,
        load_w=eff_load,
        pv_w=pv_w,
        vitocal_live_w=vitocal_live_w,
    )
    vit_snap = {
        "vicare_online": bool(vicare_online),
        "climate_state": "auto" if vicare_online else "",
        "betriebsart": "heating" if vicare_online else "",
        "preset_mode": "comfort" if vicare_online else "",
        "ww_betriebsart": ww_betriebsart if vicare_online else "",
        "kompressor": vitocal_live_w > 400.0 if vicare_online else None,
        "frostschutz": False if vicare_online else None,
        "heizstab_hours": 18.0,
    }
    sim_snapshot = {
        "backup_mode_local": True,
        "backup_mode_ha": True,
        "backup_mode_active": True,
        "grid_freq_hz": 0.0,
        "grid_power_w": 0.0,
        "grid_freq_ok": False,
        "grid_freq_zero": True,
        "grid_lost_plausible": True,
        "vitocal_live_w": round(max(0.0, float(vitocal_live_w)), 0),
        "heat_freq_hz": 50.0,
        "byd_soc_pct": round(max(0.0, min(100.0, float(soc_pct))), 1),
        "pv_w": round(max(0.0, float(pv_w)), 0),
        "load_w": round(eff_load, 0),
        "forecast_today_kwh": round(max(0.0, float(forecast_kwh)), 1),
        "forecast_remaining_kwh": round(max(0.0, float(forecast_kwh)), 1),
        "forecast_tomorrow_kwh": round(max(0.0, float(forecast_kwh)), 1),
        "relevant_forecast_kwh": round(max(0.0, float(forecast_kwh)), 1),
        "outdoor_c": round(float(outdoor_c), 1),
        "vitocal": vit_snap,
        "wattpilot_active": [],
        "runtime_estimate": est,
    }

    stage, reason = _decide_stage(cfg=sim_cfg, prev_stage=None, snapshot=sim_snapshot)
    cloud_fallback = (not vicare_online) and stage in (1, 2) and vitocal_live_w > 400.0
    high_load = vitocal_live_w >= float(sim_cfg.get("high_load_alert_w", 4500))
    cmds = _compute_stage_commands(
        stage=stage,
        cfg=sim_cfg,
        vitocal=vit_snap,
        saved_vitocal=None,
        evu_active=False,
        ww_cancel_sent_for_stage=None,
        cloud_fallback_evu=cloud_fallback,
    )

    warnings: list[str] = []
    if cloud_fallback:
        if sim_cfg.get("evu_shelly_device_id"):
            warnings.append(
                f"ViCare offline bei {int(vitocal_live_w)} W Vitocal-Last → Notfall-Push + lokaler Shelly-EVU-Sperrkontakt per LAN!"
            )
        else:
            warnings.append(
                f"ViCare offline bei {int(vitocal_live_w)} W Vitocal-Last → Notfall-Push: Vitocal manuell am Display/Sicherung drosseln!"
            )
    if high_load:
        warnings.append(
            f"Hochlast-Alarm: {int(vitocal_live_w)} W ≥ {int(sim_cfg.get('high_load_alert_w', 4500))} W (Heizstab-/Volllast-Verdacht)!"
        )
    if stage == 0 and ww_betriebsart == "efficient_with_min_comfort" and sim_cfg.get("override_mode") != "force_normal":
        warnings.append(
            "Heizstab-Schutz aktiv: Warmwasser Komfort wird auf Eco (efficient) begrenzt."
        )

    return {
        "dry_run": True,
        "stage": stage,
        "stage_label": STAGE_LABELS[stage],
        "stage_reason": reason,
        "override_mode": sim_cfg["override_mode"],
        "commands": [c["label"] for c in cmds],
        "warnings": warnings,
        "cloud_fallback_active": cloud_fallback,
        "high_load_active": high_load,
        "runtime_estimate": est,
        "inputs": {
            "soc_pct": sim_snapshot["byd_soc_pct"],
            "outdoor_c": sim_snapshot["outdoor_c"],
            "pv_w": sim_snapshot["pv_w"],
            "forecast_kwh": sim_snapshot["relevant_forecast_kwh"],
            "vitocal_live_w": sim_snapshot["vitocal_live_w"],
            "vicare_online": vicare_online,
            "ww_betriebsart": ww_betriebsart,
        },
    }
