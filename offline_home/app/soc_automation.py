"""Dynamic PV-Forecast BYD Emergency Reserve Automation for Fronius GEN24.

Computes an optimal BYD minimum SoC between 5% and a configurable winter emergency
reserve (e.g. 70% = ~14.3 kWh on a 20.48 kWh BYD HVS) based on:
  - Forecast.Solar PV production forecasts (Today / Tomorrow) from Home Assistant
  - Cleaned daily base load (Vitocal heat pump + household base, excluding EV Wallbox)
  - Strict flash-protection (at most 2 scheduled writes/day at 06:00 & 17:00 local time,
    and only when the target Min SoC actually changes).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DEFAULT_TZ = "Europe/Berlin"


def _local_now() -> datetime:
    tz_name = (os.environ.get("TZ") or DEFAULT_TZ).strip() or DEFAULT_TZ
    try:
        return datetime.now(ZoneInfo(tz_name))
    except Exception:  # noqa: BLE001
        return datetime.now().astimezone()


def _safe_float(val: Any) -> float | None:
    if val is None or val in ("unknown", "unavailable", ""):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_kwh(val: float | None, unit: str | None) -> float | None:
    if val is None:
        return None
    u = (unit or "").strip().lower()
    if u == "wh":
        return val / 1000.0
    return val


@dataclass
class SocAutoConfig:
    """Persisted settings & last run state for dynamic GEN24 BYD reserve automation."""

    enabled: bool = True
    notify_enabled: bool = True
    notify_service: str = "mobile_app_z_fold_8_ralf"
    winter_reserve_pct: int = 70
    battery_capacity_kwh: float = 20.48
    household_base_kwh: float = 10.0
    daytime_consumption_factor: float = 0.55
    buffer_kwh: float = 2.0
    morning_hour: int = 6
    evening_hour: int = 17
    last_slot: str = ""
    last_run_at: str | None = None
    last_applied_min_soc: int | None = None
    last_action: str = ""


class SocAutomationStore:
    """Atomic JSON persistence for GEN24 PV-Reserve automation state."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.config = SocAutoConfig()
        self._load_sync()

    def _load_sync(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            self.config = SocAutoConfig(
                enabled=bool(raw.get("enabled", True)),
                notify_enabled=bool(raw.get("notify_enabled", True)),
                notify_service=str(raw.get("notify_service") or "mobile_app_z_fold_8_ralf").strip(),
                winter_reserve_pct=max(20, min(85, int(raw.get("winter_reserve_pct", 70)))),
                battery_capacity_kwh=max(
                    2.0, min(100.0, float(raw.get("battery_capacity_kwh", 20.48)))
                ),
                household_base_kwh=max(
                    3.0, min(40.0, float(raw.get("household_base_kwh", 10.0)))
                ),
                daytime_consumption_factor=max(
                    0.2, min(0.9, float(raw.get("daytime_consumption_factor", 0.55)))
                ),
                buffer_kwh=max(0.0, min(10.0, float(raw.get("buffer_kwh", 2.0)))),
                morning_hour=max(0, min(12, int(raw.get("morning_hour", 6)))),
                evening_hour=max(13, min(23, int(raw.get("evening_hour", 17)))),
                last_slot=str(raw.get("last_slot") or ""),
                last_run_at=raw.get("last_run_at"),
                last_applied_min_soc=(
                    int(raw["last_applied_min_soc"])
                    if raw.get("last_applied_min_soc") is not None
                    else None
                ),
                last_action=str(raw.get("last_action") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Konnte soc_automation.json nicht laden: %s", exc)

    def save_sync(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(asdict(self.config), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
        except OSError as exc:
            logger.warning("Konnte soc_automation.json nicht speichern: %s", exc)


def extract_ha_pv_forecast_and_load(
    states: list[dict[str, Any]],
    *,
    vitocal_3d_avg_kwh: float | None = None,
    household_base_kwh: float = 10.0,
    now_local: datetime | None = None,
) -> dict[str, Any]:
    """Sum Forecast.Solar roof plane entities & estimate cleaned daily base load (without EV charging)."""
    today_sum = 0.0
    today_cnt = 0
    rem_sum = 0.0
    rem_cnt = 0
    tomorrow_sum = 0.0
    tomorrow_cnt = 0
    vitocal_today_kwh: float | None = None

    for st in states:
        if not isinstance(st, dict):
            continue
        eid = str(st.get("entity_id") or "").lower()
        if not eid.startswith("sensor."):
            continue
        attrs = st.get("attributes") or {}
        unit = attrs.get("unit_of_measurement")
        val = _to_kwh(_safe_float(st.get("state")), unit)
        if val is None or val < 0:
            continue

        if "energy_production_today_remaining" in eid:
            rem_sum += val
            rem_cnt += 1
        elif "energy_production_today" in eid:
            today_sum += val
            today_cnt += 1
        elif "energy_production_tomorrow" in eid:
            tomorrow_sum += val
            tomorrow_cnt += 1
        elif eid == "sensor.e3_vitocal_16_vitocal_energie_heute":
            vitocal_today_kwh = val

    # Cleaned daily base load = Vitocal heat pump + household base (deliberately excludes Wattpilot EV)
    vitocal_est: float | None = None
    load_source = "Standard"
    if vitocal_3d_avg_kwh is not None and vitocal_3d_avg_kwh >= 0:
        vitocal_est = round(max(1.0, min(60.0, vitocal_3d_avg_kwh)), 1)
        load_source = "3-Tage-Ø Vitocal + Haus"
    elif vitocal_today_kwh is not None:
        now = now_local or _local_now()
        elapsed_h = max(6.0, now.hour + now.minute / 60.0)
        projected = vitocal_today_kwh * (24.0 / elapsed_h)
        vitocal_est = round(max(2.0, min(55.0, projected)), 1)
        load_source = "Hochrechnung Vitocal + Haus"

    base_load_kwh = (
        round(max(11.0, vitocal_est + household_base_kwh), 1)
        if vitocal_est is not None
        else round(max(15.0, household_base_kwh + 12.0), 1)
    )

    return {
        "forecast_today_kwh": round(today_sum, 1) if today_cnt > 0 else None,
        "forecast_remaining_kwh": round(rem_sum, 1) if rem_cnt > 0 else None,
        "forecast_tomorrow_kwh": round(tomorrow_sum, 1) if tomorrow_cnt > 0 else None,
        "forecast_planes": max(today_cnt, tomorrow_cnt),
        "vitocal_avg_kwh": vitocal_est,
        "household_base_kwh": round(household_base_kwh, 1),
        "base_load_kwh": base_load_kwh,
        "load_source": load_source,
    }


def compute_target_min_soc(
    *,
    forecast_today_kwh: float | None,
    forecast_tomorrow_kwh: float | None,
    base_load_kwh: float,
    winter_reserve_pct: int = 70,
    battery_capacity_kwh: float = 20.48,
    daytime_factor: float = 0.55,
    buffer_kwh: float = 2.0,
    hour_local: int = 12,
    slot_override: str | None = None,
) -> dict[str, Any]:
    """Compute target BYD Min SoC (5% steps) based on expected battery surplus."""
    reserve_cap = max(20, min(85, int(round(winter_reserve_pct / 5.0) * 5)))
    use_evening = (
        slot_override == "evening"
        if slot_override in ("morning", "evening")
        else hour_local >= 14
    )

    if use_evening:
        relevant_pv = forecast_tomorrow_kwh if forecast_tomorrow_kwh is not None else forecast_today_kwh
        basis_label = "Morgen" if forecast_tomorrow_kwh is not None else "Heute"
    else:
        relevant_pv = forecast_today_kwh if forecast_today_kwh is not None else forecast_tomorrow_kwh
        basis_label = "Heute" if forecast_today_kwh is not None else "Morgen"

    if relevant_pv is None:
        return {
            "available": False,
            "target_min_soc": reserve_cap,
            "target_max_soc": 100,
            "target_mode": "manual",
            "relevant_pv_kwh": None,
            "basis_label": basis_label,
            "surplus_kwh": None,
            "needed_free_kwh": None,
            "reserve_kwh": round(battery_capacity_kwh * (reserve_cap / 100.0), 1),
            "stage_label": "Keine PV-Prognose",
            "reason": "Keine PV-Prognosedaten in Home Assistant verfügbar.",
        }

    surplus_kwh = max(0.0, float(relevant_pv) - float(base_load_kwh) * float(daytime_factor))
    needed_free_kwh = surplus_kwh + float(buffer_kwh)
    raw_min_soc = 100.0 - (needed_free_kwh / max(1.0, float(battery_capacity_kwh))) * 100.0
    rounded_soc = int(round(raw_min_soc / 5.0) * 5)
    target_min_soc = max(5, min(reserve_cap, rounded_soc))
    reserve_kwh = round(battery_capacity_kwh * (target_min_soc / 100.0), 1)

    if target_min_soc >= reserve_cap:
        stage_label = "Winter-Notstromreserve"
    elif target_min_soc >= 45:
        stage_label = "Leicht geöffnet"
    elif target_min_soc >= 25:
        stage_label = "Halb geöffnet"
    elif target_min_soc > 5:
        stage_label = "Weit geöffnet"
    else:
        stage_label = "Voll geöffnet (PV-Überschuss)"

    reason = (
        f"PV {basis_label} {relevant_pv:.1f} kWh · Basis {base_load_kwh:.1f} kWh "
        f"→ freier Bedarf ~{needed_free_kwh:.1f} kWh → Min SoC {target_min_soc} % ({reserve_kwh:.1f} kWh Reserve)"
    )

    return {
        "available": True,
        "target_min_soc": target_min_soc,
        "target_max_soc": 100,
        "target_mode": "manual",
        "relevant_pv_kwh": round(relevant_pv, 1),
        "basis_label": basis_label,
        "surplus_kwh": round(surplus_kwh, 1),
        "needed_free_kwh": round(needed_free_kwh, 1),
        "reserve_kwh": reserve_kwh,
        "stage_label": stage_label,
        "reason": reason,
    }


def active_schedule_slot(
    cfg: SocAutoConfig,
    now_local: datetime | None = None,
) -> tuple[str, str] | None:
    """Return (slot_key, 'morning'|'evening') when within a scheduled write window, else None.

    Allows a 60-minute window after morning_hour (06:00-06:59) and evening_hour (17:00-17:59)
    so short restarts never miss a run while preventing unexpected mid-day writes.
    """
    now = now_local or _local_now()
    day_str = now.strftime("%Y-%m-%d")
    if now.hour == cfg.morning_hour:
        return f"{day_str}-morning", "morning"
    if now.hour == cfg.evening_hour:
        return f"{day_str}-evening", "evening"
    return None


def build_soc_auto_payload(
    cfg: SocAutoConfig,
    ha_data: dict[str, Any] | None,
    *,
    now_local: datetime | None = None,
) -> dict[str, Any]:
    """Assemble the frontend-ready extra['soc_auto'] dictionary."""
    now = now_local or _local_now()
    if ha_data is None:
        eval_res = compute_target_min_soc(
            forecast_today_kwh=None,
            forecast_tomorrow_kwh=None,
            base_load_kwh=cfg.household_base_kwh + 12.0,
            winter_reserve_pct=cfg.winter_reserve_pct,
            battery_capacity_kwh=cfg.battery_capacity_kwh,
            daytime_factor=cfg.daytime_consumption_factor,
            buffer_kwh=cfg.buffer_kwh,
            hour_local=now.hour,
        )
        ha_fields = {
            "forecast_today_kwh": None,
            "forecast_remaining_kwh": None,
            "forecast_tomorrow_kwh": None,
            "vitocal_avg_kwh": None,
            "base_load_kwh": round(cfg.household_base_kwh + 12.0, 1),
            "load_source": "Offline",
        }
    else:
        eval_res = compute_target_min_soc(
            forecast_today_kwh=ha_data.get("forecast_today_kwh"),
            forecast_tomorrow_kwh=ha_data.get("forecast_tomorrow_kwh"),
            base_load_kwh=ha_data.get("base_load_kwh") or 22.0,
            winter_reserve_pct=cfg.winter_reserve_pct,
            battery_capacity_kwh=cfg.battery_capacity_kwh,
            daytime_factor=cfg.daytime_consumption_factor,
            buffer_kwh=cfg.buffer_kwh,
            hour_local=now.hour,
        )
        ha_fields = {
            "forecast_today_kwh": ha_data.get("forecast_today_kwh"),
            "forecast_remaining_kwh": ha_data.get("forecast_remaining_kwh"),
            "forecast_tomorrow_kwh": ha_data.get("forecast_tomorrow_kwh"),
            "vitocal_avg_kwh": ha_data.get("vitocal_avg_kwh"),
            "base_load_kwh": ha_data.get("base_load_kwh"),
            "load_source": ha_data.get("load_source"),
        }

    return {
        "enabled": cfg.enabled,
        "notify_enabled": cfg.notify_enabled,
        "notify_service": cfg.notify_service,
        "winter_reserve_pct": cfg.winter_reserve_pct,
        "battery_capacity_kwh": cfg.battery_capacity_kwh,
        "morning_hour": cfg.morning_hour,
        "evening_hour": cfg.evening_hour,
        "last_run_at": cfg.last_run_at,
        "last_applied_min_soc": cfg.last_applied_min_soc,
        "last_action": cfg.last_action,
        **ha_fields,
        **eval_res,
    }


def _fmt_de_num(val: float | int | None, decimals: int = 1) -> str:
    if val is None:
        return "–"
    return f"{float(val):.{decimals}f}".replace(".", ",")


def build_soc_auto_notification(
    eval_res: dict[str, Any],
    *,
    base_load_kwh: float | None = None,
    changed: bool = True,
    prev_min_soc: int | None = None,
    slot_kind: str | None = None,
) -> tuple[str, str]:
    """Build a human-readable German (title, message) push notification for PV-Reserve automation."""
    target_min = int(eval_res.get("target_min_soc") or 70)
    reserve_str = _fmt_de_num(eval_res.get("reserve_kwh"), 1)
    pv_str = _fmt_de_num(eval_res.get("relevant_pv_kwh"), 1)
    load_str = _fmt_de_num(base_load_kwh, 0) if base_load_kwh is not None else "–"
    basis = str(eval_res.get("basis_label") or "Heute")
    stage = str(eval_res.get("stage_label") or "Automatik")
    slot_prefix = (
        "Morgenlauf · "
        if slot_kind == "morning"
        else "Abendlauf · "
        if slot_kind == "evening"
        else ""
    )

    reason_tail = (
        f"weil die PV-Prognose für {basis} {pv_str} kWh bei ~{load_str} kWh Bedarf erwartet ({stage})."
    )
    if changed:
        title = f"🤖 BYD-Speicher auf {target_min} % gestellt"
        if prev_min_soc is not None and prev_min_soc != target_min:
            msg = (
                f"{slot_prefix}Der Speicher wurde von {prev_min_soc} % auf {target_min} % "
                f"({reserve_str} kWh Reserve) gestellt, {reason_tail}"
            )
        else:
            msg = (
                f"{slot_prefix}Der Speicher wurde auf {target_min} % "
                f"({reserve_str} kWh Reserve) gestellt, {reason_tail}"
            )
    else:
        title = f"🤖 BYD-Speicher bleibt bei {target_min} %"
        msg = (
            f"{slot_prefix}Keine Änderung nötig – der Speicher steht bereits auf {target_min} % "
            f"({reserve_str} kWh Reserve), {reason_tail}"
        )
    return title, msg


def utc_now_iso_short() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
