"""Smart PV- & Midday-Aware Domestic Hot Water (DHW) Automation for Vitocal 250-A
with 600 L Vitocell 140-E buffer tank & Fresh Water Station (Frischwasserstation).

Key design invariants:
- Pure, deterministic evaluation (`evaluate_dhw_automation`) for 100 % unit testability.
- Provider-agnostic execution via `execute_vitocal_command` + `VitocalSyncLock`
  (works identically in `vicare_cloud` now and local `open3e_mqtt` CAN-bus later).
- Active Heizstab-Wächter (backup-heater guard): snapshots `heizstab_starts` and
  immediately halts & locks out automation if an automated PV boost or midday charge
  coincides with any electric backup-heater start.
- Hard caps: strictly operates in `efficient` (Eco) WW mode and caps PV boost at <= 55 °C
  to protect the Fresh Water Station heat exchanger from limescale.
- Notstrom-safe: immediately yields to active Notstrom states without overriding them.
"""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .vitocal_provider import (
    DEFAULT_VICARE_MAP,
    VitocalProviderConfig,
    VitocalSyncLock,
    execute_vitocal_command,
)

logger = logging.getLogger(__name__)

BERLIN_TZ = ZoneInfo("Europe/Berlin")
_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_UNAVAILABLE = frozenset({"", "unknown", "unavailable", "none"})

DEFAULT_DHW_AUTO_CONFIG: dict[str, Any] = {
    "enabled": True,
    "base_temp_c": 49,
    "pv_boost_enabled": True,
    "pv_boost_temp_c": 53,
    "pv_soc_on_pct": 85,
    "pv_soc_off_pct": 78,
    "pv_power_min_w": 1400,
    "pv_power_off_w": 600,
    "midday_charge_enabled": True,
    "midday_start": "13:00",
    "midday_end": "15:30",
    "midday_trigger_below_c": 46.5,
    "min_switch_interval_min": 20,
    "heizstab_guard_enabled": True,
    "notify_enabled": True,
    "notify_service": "mobile_app_z_fold_8_ralf",
}

DEFAULT_DHW_AUTO_STATE: dict[str, Any] = {
    "active_mode": "base",  # "base" | "pv_boost" | "midday_charge" | "heizstab_lockout"
    "last_action_at": None,
    "last_action": None,
    "last_midday_date": None,
    "last_reason": "Noch keine Auswertung durchgeführt.",
    "last_evaluated_at": None,
    "last_error": None,
    "baseline_heizstab_starts": None,
    "heizstab_lockout": False,
    "heizstab_lockout_reason": None,
    "heizstab_lockout_at": None,
}

MODE_LABELS: dict[str, str] = {
    "base": "Basisbetrieb",
    "pv_boost": "PV-Boost aktiv",
    "midday_charge": "Mittags-Hauptladung",
    "paused_notstrom": "Notstrom-Pause",
    "heizstab_lockout": "Heizstab-Schutzsperre",
    "blocked_mode": "WW-Modus nicht Eco",
    "disabled": "Deaktiviert",
}


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip()
    if s.lower() in _UNAVAILABLE:
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    f = _safe_float(val)
    return int(round(f)) if f is not None else None


def _parse_hhmm_minutes(val: str) -> int:
    hh, mm = map(int, val.split(":"))
    return hh * 60 + mm


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=BERLIN_TZ)
        return dt.astimezone(BERLIN_TZ)
    except ValueError:
        return None


def sanitize_dhw_auto_config(
    raw: dict[str, Any] | None, base: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Validate and normalize Smart DHW Automation configuration."""
    cfg = deepcopy(DEFAULT_DHW_AUTO_CONFIG)
    if isinstance(base, dict):
        cfg.update(base)
    if not isinstance(raw, dict):
        return cfg

    if "enabled" in raw and raw["enabled"] is not None:
        cfg["enabled"] = bool(raw["enabled"])
    if "base_temp_c" in raw and raw["base_temp_c"] is not None:
        bt = int(round(float(raw["base_temp_c"])))
        if not (42 <= bt <= 52):
            raise ValueError("Basis-Zieltemperatur muss zwischen 42 °C und 52 °C liegen.")
        cfg["base_temp_c"] = bt
    if "pv_boost_enabled" in raw and raw["pv_boost_enabled"] is not None:
        cfg["pv_boost_enabled"] = bool(raw["pv_boost_enabled"])
    if "pv_boost_temp_c" in raw and raw["pv_boost_temp_c"] is not None:
        pt = int(round(float(raw["pv_boost_temp_c"])))
        if not (50 <= pt <= 55):
            raise ValueError("PV-Boost-Temperatur muss zwischen 50 °C und 55 °C liegen (Kalkschutz).")
        cfg["pv_boost_temp_c"] = pt
    if "pv_soc_on_pct" in raw and raw["pv_soc_on_pct"] is not None:
        son = int(round(float(raw["pv_soc_on_pct"])))
        if not (60 <= son <= 98):
            raise ValueError("BYD Ein-SoC muss zwischen 60 % und 98 % liegen.")
        cfg["pv_soc_on_pct"] = son
    if "pv_soc_off_pct" in raw and raw["pv_soc_off_pct"] is not None:
        soff = int(round(float(raw["pv_soc_off_pct"])))
        if not (50 <= soff <= 95):
            raise ValueError("BYD Aus-SoC muss zwischen 50 % und 95 % liegen.")
        cfg["pv_soc_off_pct"] = soff
    if "pv_power_min_w" in raw and raw["pv_power_min_w"] is not None:
        pmin = int(round(float(raw["pv_power_min_w"])))
        if not (400 <= pmin <= 6000):
            raise ValueError("PV-Mindestleistung muss zwischen 400 W und 6000 W liegen.")
        cfg["pv_power_min_w"] = pmin
    if "pv_power_off_w" in raw and raw["pv_power_off_w"] is not None:
        poff = int(round(float(raw["pv_power_off_w"])))
        if not (100 <= poff <= 4000):
            raise ValueError("PV-Abschaltschwelle muss zwischen 100 W und 4000 W liegen.")
        cfg["pv_power_off_w"] = poff
    if "midday_charge_enabled" in raw and raw["midday_charge_enabled"] is not None:
        cfg["midday_charge_enabled"] = bool(raw["midday_charge_enabled"])
    for key in ("midday_start", "midday_end"):
        if key in raw and raw[key] is not None:
            tm = str(raw[key]).strip()[:5]
            if not _TIME_HHMM_RE.match(tm):
                raise ValueError(f"{key} muss im Format HH:MM (00:00–23:59) liegen.")
            cfg[key] = tm
    if "midday_trigger_below_c" in raw and raw["midday_trigger_below_c"] is not None:
        trig = round(float(raw["midday_trigger_below_c"]), 1)
        if not (42.0 <= trig <= 48.5):
            raise ValueError("Mittags-Auslöseschwelle muss zwischen 42,0 °C und 48,5 °C liegen.")
        cfg["midday_trigger_below_c"] = trig
    if "min_switch_interval_min" in raw and raw["min_switch_interval_min"] is not None:
        iv = int(round(float(raw["min_switch_interval_min"])))
        if not (5 <= iv <= 60):
            raise ValueError("Mindest-Schaltabstand muss zwischen 5 und 60 Minuten liegen.")
        cfg["min_switch_interval_min"] = iv
    if "heizstab_guard_enabled" in raw and raw["heizstab_guard_enabled"] is not None:
        cfg["heizstab_guard_enabled"] = bool(raw["heizstab_guard_enabled"])
    if "notify_enabled" in raw and raw["notify_enabled"] is not None:
        cfg["notify_enabled"] = bool(raw["notify_enabled"])
    if "notify_service" in raw and raw["notify_service"] is not None:
        svc = str(raw["notify_service"]).strip()
        if svc.startswith("notify."):
            svc = svc.split(".", 1)[1]
        if svc:
            cfg["notify_service"] = svc[:120]

    # Cross-field consistency guards
    if cfg["pv_soc_off_pct"] >= cfg["pv_soc_on_pct"]:
        cfg["pv_soc_off_pct"] = max(50, cfg["pv_soc_on_pct"] - 5)
    if cfg["pv_power_off_w"] >= cfg["pv_power_min_w"]:
        cfg["pv_power_off_w"] = max(100, cfg["pv_power_min_w"] - 300)
    if cfg["pv_boost_temp_c"] <= cfg["base_temp_c"]:
        cfg["pv_boost_temp_c"] = min(55, cfg["base_temp_c"] + 2)
    if _parse_hhmm_minutes(cfg["midday_end"]) <= _parse_hhmm_minutes(cfg["midday_start"]):
        raise ValueError("Mittags-Endzeit muss nach der Startzeit liegen.")
    return cfg


def extract_dhw_auto_sensors(
    state_map: dict[str, dict[str, Any]] | None,
    provider_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Read normalized DHW, BYD, PV, and backup-heater metrics from HA state_map."""
    sm = state_map or {}
    pm = {**DEFAULT_VICARE_MAP, **(provider_map or {})}

    def _val(entity_id: str) -> Any:
        st = sm.get(entity_id)
        return st.get("state") if isinstance(st, dict) else None

    byd_soc = _safe_float(_val("sensor.byd_battery_box_premium_hv_ladezustand"))
    if byd_soc is None:
        byd_soc = _safe_float(_val("sensor.byd_state_of_charge"))

    ww_mode_raw = _val(pm["ww_mode"])
    ww_mode = str(ww_mode_raw).strip() if ww_mode_raw is not None else None
    if ww_mode and ww_mode.lower() in _UNAVAILABLE:
        ww_mode = None

    from .solar_thermal import compute_solar_thermal_snapshot

    st_snap = compute_solar_thermal_snapshot(sm)

    return {
        "ww_temp_c": _safe_float(_val(pm["ww_temp"])),
        "ww_target_c": _safe_float(_val(pm["ww_target_temp"])),
        "ww_mode": ww_mode,
        "ww_boost_active": str(_val(pm["ww_boost_active"]) or "").strip().lower() == "on",
        "outdoor_temp_c": _safe_float(_val(pm["outdoor_temp"])),
        "byd_soc_pct": byd_soc,
        "pv_power_w": _safe_float(_val("sensor.solarnet_pv_leistung")),
        "heizstab_starts": _safe_int(_val("sensor.e3_vitocal_16_heizstab_starts")),
        "heizstab_hours": _safe_float(_val("sensor.e3_vitocal_16_heizstab_stunden")),
        "solar_thermal_w": float(st_snap.get("thermal_w") or 0.0),
    }


def evaluate_dhw_automation(
    cfg: dict[str, Any],
    state: dict[str, Any],
    sensors: dict[str, Any],
    *,
    now_loc: datetime | None = None,
    notstrom_active: bool = False,
    solar_thermal_w: float | None = None,
) -> dict[str, Any]:
    """Pure decision step for Smart DHW Automation.

    Returns dict with keys:
      `mode`, `mode_label`, `action` (`set_temp`|`ww_boost_start`|`emergency_stop_boost`|None),
      `target_value`, `reason`, `state_patch`, `notify_message`, `urgent`.
    """
    now_loc = (now_loc or datetime.now(BERLIN_TZ)).astimezone(BERLIN_TZ)
    today_str = now_loc.strftime("%Y-%m-%d")
    patch: dict[str, Any] = {"last_evaluated_at": now_loc.isoformat()}

    cur_active = str(state.get("active_mode") or "base")
    ww_temp_c = _safe_float(sensors.get("ww_temp_c"))
    ww_target_c = _safe_float(sensors.get("ww_target_c"))
    ww_mode = sensors.get("ww_mode")
    ww_boost_active = bool(sensors.get("ww_boost_active"))
    outdoor_c = _safe_float(sensors.get("outdoor_temp_c"))
    byd_soc = _safe_float(sensors.get("byd_soc_pct"))
    pv_w = _safe_float(sensors.get("pv_power_w"))
    hz_starts = _safe_int(sensors.get("heizstab_starts"))
    st_w = (
        float(solar_thermal_w)
        if solar_thermal_w is not None
        else float(_safe_float(sensors.get("solar_thermal_w")) or 0.0)
    )

    # 1) Active Heizstab-Wächter (Backup-heater guard)
    if cfg.get("heizstab_guard_enabled", True) and hz_starts is not None:
        base_hz = state.get("baseline_heizstab_starts")
        if base_hz is None:
            patch["baseline_heizstab_starts"] = hz_starts
            base_hz = hz_starts

        if bool(state.get("heizstab_lockout")):
            reason = str(
                state.get("heizstab_lockout_reason")
                or f"Heizstab-Wächter aktiv (Starts {hz_starts}): Boost/Mittagsladung gesperrt bis zur Freigabe."
            )
            return {
                "mode": "heizstab_lockout",
                "mode_label": MODE_LABELS["heizstab_lockout"],
                "action": None,
                "target_value": None,
                "reason": reason,
                "state_patch": patch,
                "notify_message": None,
                "urgent": False,
            }

        last_act_dt = _parse_iso(state.get("last_action_at"))
        recent_auto_action = bool(
            last_act_dt and (now_loc - last_act_dt) <= timedelta(minutes=30)
        )
        if hz_starts > int(base_hz) and (
            cur_active in ("pv_boost", "midday_charge") or ww_boost_active or recent_auto_action
        ):
            l_reason = (
                f"Heizstab-Starts von {base_hz} auf {hz_starts} gestiegen (WW-Modus: {ww_mode or '?'}). "
                f"Boost/Mittagsladung sofort gestoppt und gesperrt!"
            )
            patch.update(
                {
                    "active_mode": "heizstab_lockout",
                    "heizstab_lockout": True,
                    "heizstab_lockout_reason": l_reason,
                    "heizstab_lockout_at": now_loc.isoformat(),
                    "baseline_heizstab_starts": hz_starts,
                    "last_reason": l_reason,
                    "last_action": "emergency_stop_boost",
                    "last_action_at": now_loc.isoformat(),
                }
            )
            return {
                "mode": "heizstab_lockout",
                "mode_label": MODE_LABELS["heizstab_lockout"],
                "action": "emergency_stop_boost",
                "target_value": int(cfg["base_temp_c"]),
                "reason": l_reason,
                "state_patch": patch,
                "notify_message": (
                    f"⚠️ Heizstab-Wächter Vitocal: Elektrischer Heizstab gestartet ({base_hz} → {hz_starts})! "
                    f"WW-Boost/Mittagsladung gestoppt & auf Basis {int(cfg['base_temp_c'])} °C (Eco) gesperrt."
                ),
                "urgent": True,
            }

        # Keep passive baseline synchronized while idle
        if cur_active == "base" and not ww_boost_active and not recent_auto_action:
            patch["baseline_heizstab_starts"] = hz_starts

    # 2) Disabled or Notstrom pause
    if not cfg.get("enabled", True):
        reason = "Warmwasser-Automatik ist deaktiviert."
        patch["last_reason"] = reason
        return {
            "mode": "disabled",
            "mode_label": MODE_LABELS["disabled"],
            "action": None,
            "target_value": None,
            "reason": reason,
            "state_patch": patch,
            "notify_message": None,
            "urgent": False,
        }

    if notstrom_active:
        reason = "Notstrom aktiv — Warmwasser-Automatik pausiert zum Schutz des BYD-Speichers."
        patch["last_reason"] = reason
        return {
            "mode": "paused_notstrom",
            "mode_label": MODE_LABELS["paused_notstrom"],
            "action": None,
            "target_value": None,
            "reason": reason,
            "state_patch": patch,
            "notify_message": None,
            "urgent": False,
        }

    # 3) Strict Eco-mode requirement (guarantees backup heater stays off)
    if ww_mode is not None and ww_mode != "efficient":
        reason = (
            f"WW-Betriebsart steht auf '{ww_mode}' statt 'efficient' (Eco) — "
            "Automatik wartet zum Schutz vor dem elektrischen Heizstab."
        )
        patch["last_reason"] = reason
        return {
            "mode": "blocked_mode",
            "mode_label": MODE_LABELS["blocked_mode"],
            "action": None,
            "target_value": None,
            "reason": reason,
            "state_patch": patch,
            "notify_message": None,
            "urgent": False,
        }

    base_t = int(cfg["base_temp_c"])
    boost_t = int(cfg["pv_boost_temp_c"])
    soc_on = int(cfg["pv_soc_on_pct"])
    soc_off = int(cfg["pv_soc_off_pct"])
    pv_on = int(cfg["pv_power_min_w"])
    pv_off = int(cfg["pv_power_off_w"])
    min_iv = timedelta(minutes=int(cfg.get("min_switch_interval_min") or 20))
    last_act_dt = _parse_iso(state.get("last_action_at"))
    cooldown_ok = (last_act_dt is None) or ((now_loc - last_act_dt) >= min_iv)

    # 4) PV Surplus Boost
    if cfg.get("pv_boost_enabled", True) and byd_soc is not None and pv_w is not None:
        if byd_soc >= soc_on and pv_w >= pv_on:
            if cur_active != "pv_boost" or (ww_target_c is not None and round(ww_target_c) < boost_t):
                if not cooldown_ok and cur_active != "pv_boost":
                    wait_min = int((min_iv - (now_loc - last_act_dt)).total_seconds() // 60) + 1
                    reason = (
                        f"PV-Überschuss erkannt (BYD {byd_soc:.0f} %, PV {pv_w:.0f} W), "
                        f"Schaltabstand läuft noch (~{wait_min} Min.)."
                    )
                    patch["last_reason"] = reason
                    return {
                        "mode": cur_active,
                        "mode_label": MODE_LABELS.get(cur_active, cur_active),
                        "action": None,
                        "target_value": None,
                        "reason": reason,
                        "state_patch": patch,
                        "notify_message": None,
                        "urgent": False,
                    }
                reason = (
                    f"PV-Überschuss aktiv: BYD {byd_soc:.0f} % (>= {soc_on} %) & PV {pv_w:.0f} W "
                    f"(>= {pv_on} W) → WW-Ziel auf {boost_t} °C (Eco)."
                )
                patch.update(
                    {
                        "active_mode": "pv_boost",
                        "last_action": "set_temp",
                        "last_action_at": now_loc.isoformat(),
                        "last_midday_date": today_str,
                        "last_reason": reason,
                    }
                )
                if hz_starts is not None:
                    patch["baseline_heizstab_starts"] = hz_starts
                return {
                    "mode": "pv_boost",
                    "mode_label": MODE_LABELS["pv_boost"],
                    "action": "set_temp",
                    "target_value": boost_t,
                    "reason": reason,
                    "state_patch": patch,
                    "notify_message": (
                        f"☀️ PV-Warmwasser-Boost aktiviert: Ziel {boost_t} °C "
                        f"(BYD {byd_soc:.0f} %, PV {pv_w:.0f} W, Modus Eco)"
                    ),
                    "urgent": False,
                }
            reason = (
                f"PV-Boost aktiv gehalten (Ziel {boost_t} °C · BYD {byd_soc:.0f} %, PV {pv_w:.0f} W)."
            )
            patch["last_reason"] = reason
            return {
                "mode": "pv_boost",
                "mode_label": MODE_LABELS["pv_boost"],
                "action": None,
                "target_value": None,
                "reason": reason,
                "state_patch": patch,
                "notify_message": None,
                "urgent": False,
            }

        if cur_active == "pv_boost" and (byd_soc < soc_off or pv_w < pv_off):
            if not cooldown_ok:
                reason = f"PV-Boost läuft noch bis zum Mindest-Schaltabstand ({int(cfg['min_switch_interval_min'])} Min.)."
                patch["last_reason"] = reason
                return {
                    "mode": "pv_boost",
                    "mode_label": MODE_LABELS["pv_boost"],
                    "action": None,
                    "target_value": None,
                    "reason": reason,
                    "state_patch": patch,
                    "notify_message": None,
                    "urgent": False,
                }
            reason = (
                f"PV-Überschuss beendet (BYD {byd_soc:.0f} %, PV {pv_w:.0f} W) → "
                f"Rückkehr auf Basis-Ziel {base_t} °C."
            )
            patch.update(
                {
                    "active_mode": "base",
                    "last_action": "set_temp",
                    "last_action_at": now_loc.isoformat(),
                    "last_reason": reason,
                }
            )
            return {
                "mode": "base",
                "mode_label": MODE_LABELS["base"],
                "action": "set_temp",
                "target_value": base_t,
                "reason": reason,
                "state_patch": patch,
                "notify_message": f"Warmwasser-Boost beendet: Basis-Ziel {base_t} °C aktiv.",
                "urgent": False,
            }

        if cur_active == "pv_boost":
            reason = (
                f"PV-Boost aktiv im Hysterese-Band (BYD {byd_soc:.0f} % / Aus < {soc_off} %, "
                f"PV {pv_w:.0f} W / Aus < {pv_off} W)."
            )
            patch["last_reason"] = reason
            return {
                "mode": "pv_boost",
                "mode_label": MODE_LABELS["pv_boost"],
                "action": None,
                "target_value": None,
                "reason": reason,
                "state_patch": patch,
                "notify_message": None,
                "urgent": False,
            }

    # 5) Daily Midday Main Charge (warmest ambient air + daytime PV peak)
    now_min = now_loc.hour * 60 + now_loc.minute
    start_min = _parse_hhmm_minutes(str(cfg.get("midday_start") or "13:00"))
    end_min = _parse_hhmm_minutes(str(cfg.get("midday_end") or "15:30"))
    trig_c = float(cfg.get("midday_trigger_below_c") or 46.5)

    if cur_active == "midday_charge":
        five_min_past = bool(last_act_dt and (now_loc - last_act_dt) >= timedelta(minutes=5))
        if ww_boost_active or not five_min_past:
            reason = (
                f"Mittags-Hauptladung läuft (Puffer {ww_temp_c:.1f} °C → {base_t} °C, Eco-Modus)."
                if ww_temp_c is not None
                else "Mittags-Hauptladung aktiv (Eco-Modus)."
            )
            patch["last_reason"] = reason
            return {
                "mode": "midday_charge",
                "mode_label": MODE_LABELS["midday_charge"],
                "action": None,
                "target_value": None,
                "reason": reason,
                "state_patch": patch,
                "notify_message": None,
                "urgent": False,
            }
        patch["active_mode"] = "base"
        cur_active = "base"

    if cfg.get("midday_charge_enabled", True) and (start_min <= now_min < end_min):
        if (
            str(state.get("last_midday_date") or "") != today_str
            and ww_temp_c is not None
            and ww_temp_c < trig_c
            and not ww_boost_active
        ):
            if st_w >= 800.0 and ww_temp_c >= 43.5:
                st_kw_txt = f"{st_w / 1000.0:.1f} kW"
                reason = (
                    f"Solarthermie aktiv (~{st_kw_txt}) – Mittags-Hauptladung verschoben "
                    f"(Puffer {ww_temp_c:.1f} °C ≥ 43,5 °C, Dachkollektoren heizen vor)."
                )
                patch["last_reason"] = reason
                return {
                    "mode": "base",
                    "mode_label": MODE_LABELS["base"],
                    "action": None,
                    "target_value": None,
                    "reason": reason,
                    "state_patch": patch,
                    "notify_message": None,
                    "urgent": False,
                }
            out_txt = f"{outdoor_c:.1f} °C" if outdoor_c is not None else "–"
            reason = (
                f"Mittagsfenster ({cfg['midday_start']}–{cfg['midday_end']}): Puffer {ww_temp_c:.1f} °C < "
                f"{trig_c:.1f} °C → 1× tägliche Hauptladung gestartet (Außen {out_txt}, Eco)."
            )
            patch.update(
                {
                    "active_mode": "midday_charge",
                    "last_action": "ww_boost_start",
                    "last_action_at": now_loc.isoformat(),
                    "last_midday_date": today_str,
                    "last_reason": reason,
                }
            )
            if hz_starts is not None:
                patch["baseline_heizstab_starts"] = hz_starts
            return {
                "mode": "midday_charge",
                "mode_label": MODE_LABELS["midday_charge"],
                "action": "ww_boost_start",
                "target_value": True,
                "reason": reason,
                "state_patch": patch,
                "notify_message": (
                    f"🌤️ Mittags-Warmwasserladung gestartet: Puffer {ww_temp_c:.1f} °C "
                    f"(Außen {out_txt}, Modus Eco)"
                ),
                "urgent": False,
            }

    # 6) Default Base Operation
    ww_txt = f"{ww_temp_c:.1f} °C" if ww_temp_c is not None else "–"
    soc_txt = f"{byd_soc:.0f} %" if byd_soc is not None else "–"
    pv_txt = f"{pv_w:.0f} W" if pv_w is not None else "–"
    reason = (
        f"Basisbetrieb ({base_t} °C · Eco): Puffer {ww_txt}, BYD {soc_txt}, PV {pv_txt}. "
        "Vitocal regelt mit breiter Hysterese autark."
    )
    patch["last_reason"] = reason
    return {
        "mode": "base",
        "mode_label": MODE_LABELS["base"],
        "action": None,
        "target_value": None,
        "reason": reason,
        "state_patch": patch,
        "notify_message": None,
        "urgent": False,
    }


class DHWAutomationManager:
    """Persists settings/state and executes periodic Smart DHW evaluations."""

    def __init__(self, *, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.file_path = self.data_dir / "dhw_automation.json"
        self._last_eval: dict[str, Any] | None = None
        self._ensure_file()

    def _ensure_file(self) -> None:
        if not self.file_path.exists():
            self._write_doc(
                {
                    "config": deepcopy(DEFAULT_DHW_AUTO_CONFIG),
                    "state": deepcopy(DEFAULT_DHW_AUTO_STATE),
                }
            )

    def _read_doc(self) -> dict[str, Any]:
        doc = {
            "config": deepcopy(DEFAULT_DHW_AUTO_CONFIG),
            "state": deepcopy(DEFAULT_DHW_AUTO_STATE),
        }
        try:
            if self.file_path.exists():
                raw = json.loads(self.file_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if isinstance(raw.get("config"), dict):
                        doc["config"] = sanitize_dhw_auto_config(raw["config"])
                    if isinstance(raw.get("state"), dict):
                        doc["state"].update(raw["state"])
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.debug("Konnte dhw_automation.json nicht lesen: %s", exc)
        return doc

    def _write_doc(self, doc: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.file_path)

    def get_config(self) -> dict[str, Any]:
        return self._read_doc()["config"]

    def get_state(self) -> dict[str, Any]:
        return self._read_doc()["state"]

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        doc = self._read_doc()
        doc["config"] = sanitize_dhw_auto_config(patch, base=doc["config"])
        self._write_doc(doc)
        return doc["config"]

    def reset_heizstab_lockout(self, current_starts: int | None = None) -> dict[str, Any]:
        doc = self._read_doc()
        st = doc["state"]
        st["heizstab_lockout"] = False
        st["heizstab_lockout_reason"] = None
        st["heizstab_lockout_at"] = None
        if st.get("active_mode") == "heizstab_lockout":
            st["active_mode"] = "base"
        if current_starts is not None:
            st["baseline_heizstab_starts"] = int(current_starts)
        st["last_reason"] = "Heizstab-Schutzsperre manuell zurückgesetzt."
        self._write_doc(doc)
        return doc["state"]

    async def tick(
        self,
        *,
        ha_client: Any,
        provider: VitocalProviderConfig,
        sync_lock: VitocalSyncLock,
        state_map: dict[str, dict[str, Any]] | None,
        notstrom_active: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        doc = self._read_doc()
        cfg = doc["config"]
        st = doc["state"]
        sensors = extract_dhw_auto_sensors(state_map, provider.active_map())
        ev = evaluate_dhw_automation(
            cfg,
            st,
            sensors,
            notstrom_active=notstrom_active,
        )
        self._last_eval = ev

        if dry_run:
            return {
                "dry_run": True,
                "config": cfg,
                "state": st,
                "sensors": sensors,
                "evaluation": ev,
            }

        action = ev.get("action")
        pmode = provider.mode
        action_error: str | None = None

        if action and ha_client and ha_client.enabled:
            try:
                import aiohttp

                async with aiohttp.ClientSession() as sess:
                    if action == "set_temp":
                        tval = int(ev["target_value"])
                        res = await execute_vitocal_command(
                            ha_client=ha_client,
                            session=sess,
                            provider=provider,
                            action="ww_target_temp",
                            value=tval,
                        )
                        sync_lock.set_pending(
                            str(res.get("sync_field") or "ww_target_c"),
                            res.get("expected_value"),
                            provider_mode=pmode,
                            label=str(res.get("sync_label") or f"WW → {tval} °C"),
                        )
                    elif action == "ww_boost_start":
                        res = await execute_vitocal_command(
                            ha_client=ha_client,
                            session=sess,
                            provider=provider,
                            action="ww_boost_start",
                            value=True,
                        )
                        sync_lock.set_pending(
                            "ww_boost_active",
                            True,
                            provider_mode=pmode,
                            label=str(res.get("sync_label") or "WW-Einmalladung"),
                        )
                    elif action == "emergency_stop_boost":
                        # Best-effort stop one-time charge, enforce Eco mode, and reset temp
                        try:
                            await execute_vitocal_command(
                                ha_client=ha_client,
                                session=sess,
                                provider=provider,
                                action="ww_boost_stop",
                                value=True,
                            )
                        except Exception:  # noqa: BLE001
                            pass
                        await execute_vitocal_command(
                            ha_client=ha_client,
                            session=sess,
                            provider=provider,
                            action="ww_mode",
                            value="efficient",
                        )
                        tval = int(ev.get("target_value") or cfg["base_temp_c"])
                        res = await execute_vitocal_command(
                            ha_client=ha_client,
                            session=sess,
                            provider=provider,
                            action="ww_target_temp",
                            value=tval,
                        )
                        sync_lock.set_pending(
                            "ww_target_c",
                            float(tval),
                            provider_mode=pmode,
                            label=f"Not-Reset WW → {tval} °C",
                        )

                    if ev.get("notify_message") and (cfg.get("notify_enabled") or ev.get("urgent")):
                        svc = str(cfg.get("notify_service") or "").strip()
                        if svc:
                            await ha_client.call_service(
                                sess,
                                "notify",
                                svc,
                                {
                                    "title": "Offline Home · Warmwasser-Automatik",
                                    "message": str(ev["notify_message"]),
                                },
                            )
            except Exception as exc:  # noqa: BLE001
                action_error = str(exc)
                logger.warning("Warmwasser-Automatik Schaltfehler (%s): %s", action, exc)

        # Persist updated state (do not commit action timestamp/mode switch if hardware command failed)
        patch = dict(ev.get("state_patch") or {})
        if action and action_error:
            patch.pop("active_mode", None)
            patch.pop("last_action_at", None)
            patch.pop("last_action", None)
            patch["last_error"] = action_error
        else:
            patch["last_error"] = None

        st.update(patch)
        self._write_doc(doc)

        return {
            "dry_run": False,
            "config": cfg,
            "state": st,
            "sensors": sensors,
            "evaluation": ev,
        }

    def build_payload(
        self,
        *,
        state_map: dict[str, dict[str, Any]] | None,
        provider: VitocalProviderConfig,
        notstrom_active: bool = False,
    ) -> dict[str, Any]:
        doc = self._read_doc()
        cfg = doc["config"]
        st = doc["state"]
        sensors = extract_dhw_auto_sensors(state_map, provider.active_map())
        ev = evaluate_dhw_automation(
            cfg,
            st,
            sensors,
            notstrom_active=notstrom_active,
        )
        hz_starts = sensors.get("heizstab_starts")
        hz_hours = sensors.get("heizstab_hours")
        return {
            "config": cfg,
            "state": st,
            "sensors": sensors,
            "evaluation": {
                "mode": ev["mode"],
                "mode_label": ev["mode_label"],
                "action": ev["action"],
                "target_value": ev["target_value"],
                "reason": ev["reason"],
            },
            "heizstab_guard": {
                "enabled": bool(cfg.get("heizstab_guard_enabled", True)),
                "lockout": bool(st.get("heizstab_lockout")),
                "lockout_reason": st.get("heizstab_lockout_reason"),
                "starts_total": hz_starts,
                "hours_total": hz_hours,
                "baseline_starts": st.get("baseline_heizstab_starts"),
                "status_label": (
                    "Schutzsperre ausgelöst!"
                    if st.get("heizstab_lockout")
                    else (
                        f"Wächter aktiv ({hz_starts} Starts · {hz_hours:.0f} h)"
                        if hz_starts is not None and hz_hours is not None
                        else "Wächter aktiv"
                    )
                ),
            },
        }
