"""Persistent monthly & yearly ViCare history archiver for Viessmann Vitocal heat pumps.

Reads Home Assistant's already-cached ViCare config-entry diagnostics (zero extra
Viessmann cloud API calls), merges monthly/yearly electricity, heat production,
heating-rod, and SCOP metrics non-destructively into `/data/vitocal_history.json`,
and builds structured payloads for both the Offline Home Control UI and the Home
Assistant `sensor.vitocal_vicare_archiv` entity used by Keller Zentrale.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

BERLIN_TZ = ZoneInfo("Europe/Berlin")

_MONTH_NAMES_SHORT = {
    1: "Jan",
    2: "Feb",
    3: "Mär",
    4: "Apr",
    5: "Mai",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Okt",
    11: "Nov",
    12: "Dez",
}


def _to_float(val: Any, digits: int = 1) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return round(num, digits)


def _shift_ym(year: int, month: int, delta_months: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta_months
    return divmod(total, 12)[0], (total % 12) + 1


def _parse_iso_to_berlin(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BERLIN_TZ)


def _collect_vicare_features(payload: Any) -> dict[str, dict[str, Any]]:
    """Recursively collect `{feature_name: properties_dict}` from HA ViCare diagnostics JSON."""
    features: dict[str, dict[str, Any]] = {}

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            feat = node.get("feature")
            props = node.get("properties")
            if isinstance(feat, str) and isinstance(props, dict):
                # Prefer entries with non-empty properties
                if feat not in features or (props and not features[feat]):
                    features[feat] = props
            for val in node.values():
                if isinstance(val, (dict, list)):
                    _walk(val)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    _walk(item)

    _walk(payload)
    return features


def _prop_val(props: dict[str, Any] | None, key: str) -> Any:
    if not isinstance(props, dict):
        return None
    entry = props.get(key)
    if isinstance(entry, dict):
        return entry.get("value")
    return entry


def parse_vicare_diagnostics(
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Parse Home Assistant ViCare diagnostics JSON into normalized monthly/yearly records."""
    if not isinstance(payload, dict):
        return None

    features = _collect_vicare_features(payload)
    if not features:
        return None

    p_heat = features.get("heating.power.consumption.heating") or {}
    p_dhw = features.get("heating.power.consumption.dhw") or {}
    p_total = features.get("heating.power.consumption.total") or {}

    h_heat_sum = features.get("heating.heat.production.summary.heating") or {}
    h_dhw_sum = features.get("heating.heat.production.summary.dhw") or {}
    rod_heat_sum = features.get("heating.heatingRod.power.consumption.summary.heating") or {}
    rod_dhw_sum = features.get("heating.heatingRod.power.consumption.summary.dhw") or {}

    scop_total = _to_float(_prop_val(features.get("heating.scop.total"), "value"), 2)
    scop_heating = _to_float(_prop_val(features.get("heating.scop.heating"), "value"), 2)
    scop_dhw = _to_float(_prop_val(features.get("heating.scop.dhw"), "value"), 2)

    heat_months_raw = _prop_val(p_heat, "month")
    dhw_months_raw = _prop_val(p_dhw, "month")
    total_months_raw = _prop_val(p_total, "month")

    heat_months = heat_months_raw if isinstance(heat_months_raw, list) else []
    dhw_months = dhw_months_raw if isinstance(dhw_months_raw, list) else []
    total_months = total_months_raw if isinstance(total_months_raw, list) else []

    if not (heat_months or dhw_months or total_months or h_heat_sum or h_dhw_sum):
        return None

    ref_now = (now or datetime.now(BERLIN_TZ)).astimezone(BERLIN_TZ)
    read_at_raw = (
        _prop_val(p_total, "monthValueReadAt")
        or _prop_val(p_heat, "monthValueReadAt")
        or _prop_val(p_dhw, "monthValueReadAt")
    )
    anchor_dt = _parse_iso_to_berlin(read_at_raw) or ref_now
    anchor_year, anchor_month = anchor_dt.year, anchor_dt.month

    months: dict[str, dict[str, Any]] = {}
    max_len = max(len(heat_months), len(dhw_months), len(total_months), 2)
    for idx in range(max_len):
        y, m = _shift_ym(anchor_year, anchor_month, -idx)
        ym = f"{y:04d}-{m:02d}"
        rec: dict[str, Any] = {}

        eh = _to_float(heat_months[idx]) if idx < len(heat_months) else None
        ed = _to_float(dhw_months[idx]) if idx < len(dhw_months) else None
        et = _to_float(total_months[idx]) if idx < len(total_months) else None
        if et is None and (eh is not None or ed is not None):
            et = round((eh or 0.0) + (ed or 0.0), 1)
        if eh is not None:
            rec["elec_heating"] = eh
        if ed is not None:
            rec["elec_dhw"] = ed
        if et is not None:
            rec["elec_total"] = et

        # Heat production & heating rod summaries cover currentMonth (idx=0) and lastMonth (idx=1)
        if idx in (0, 1):
            summary_key = "currentMonth" if idx == 0 else "lastMonth"
            hh = _to_float(_prop_val(h_heat_sum, summary_key))
            hd = _to_float(_prop_val(h_dhw_sum, summary_key))
            if hh is not None:
                rec["heat_heating"] = hh
            if hd is not None:
                rec["heat_dhw"] = hd
            if hh is not None or hd is not None:
                rec["heat_total"] = round((hh or 0.0) + (hd or 0.0), 1)

            rh = _to_float(_prop_val(rod_heat_sum, summary_key))
            rd = _to_float(_prop_val(rod_dhw_sum, summary_key))
            if rh is not None:
                rec["rod_heating"] = rh
            if rd is not None:
                rec["rod_dhw"] = rd
            if rh is not None or rd is not None:
                rec["rod_total"] = round((rh or 0.0) + (rd or 0.0), 1)

        if rec:
            if rec.get("heat_total") is not None and (rec.get("elec_total") or 0) > 0:
                rec["cop"] = round(rec["heat_total"] / rec["elec_total"], 2)
            months[ym] = rec

    # Yearly summaries (currentYear = idx 0, lastYear = idx 1)
    year_read_at_raw = (
        _prop_val(p_total, "yearValueReadAt")
        or _prop_val(p_heat, "yearValueReadAt")
        or _prop_val(p_dhw, "yearValueReadAt")
    )
    year_anchor_dt = _parse_iso_to_berlin(year_read_at_raw) or anchor_dt
    anchor_y = year_anchor_dt.year

    heat_years_raw = _prop_val(p_heat, "year")
    dhw_years_raw = _prop_val(p_dhw, "year")
    total_years_raw = _prop_val(p_total, "year")
    heat_years = heat_years_raw if isinstance(heat_years_raw, list) else []
    dhw_years = dhw_years_raw if isinstance(dhw_years_raw, list) else []
    total_years = total_years_raw if isinstance(total_years_raw, list) else []

    years: dict[str, dict[str, Any]] = {}
    for idx, summary_key in ((0, "currentYear"), (1, "lastYear")):
        y_key = str(anchor_y - idx)
        y_rec: dict[str, Any] = {}
        eh = _to_float(heat_years[idx]) if idx < len(heat_years) else None
        ed = _to_float(dhw_years[idx]) if idx < len(dhw_years) else None
        et = _to_float(total_years[idx]) if idx < len(total_years) else None
        if et is None and (eh is not None or ed is not None):
            et = round((eh or 0.0) + (ed or 0.0), 1)
        if eh is not None:
            y_rec["elec_heating"] = eh
        if ed is not None:
            y_rec["elec_dhw"] = ed
        if et is not None:
            y_rec["elec_total"] = et

        hh = _to_float(_prop_val(h_heat_sum, summary_key))
        hd = _to_float(_prop_val(h_dhw_sum, summary_key))
        if hh is not None:
            y_rec["heat_heating"] = hh
        if hd is not None:
            y_rec["heat_dhw"] = hd
        if hh is not None or hd is not None:
            y_rec["heat_total"] = round((hh or 0.0) + (hd or 0.0), 1)

        rh = _to_float(_prop_val(rod_heat_sum, summary_key))
        rd = _to_float(_prop_val(rod_dhw_sum, summary_key))
        if rh is not None:
            y_rec["rod_heating"] = rh
        if rd is not None:
            y_rec["rod_dhw"] = rd
        if rh is not None or rd is not None:
            y_rec["rod_total"] = round((rh or 0.0) + (rd or 0.0), 1)

        if y_rec.get("heat_total") is not None and (y_rec.get("elec_total") or 0) > 0:
            y_rec["jaz"] = round(y_rec["heat_total"] / y_rec["elec_total"], 2)

        if y_rec:
            years[y_key] = y_rec

    scop: dict[str, float] = {}
    if scop_total is not None:
        scop["total"] = scop_total
    if scop_heating is not None:
        scop["heating"] = scop_heating
    if scop_dhw is not None:
        scop["dhw"] = scop_dhw

    return {
        "source_read_at": str(read_at_raw or anchor_dt.isoformat()),
        "anchor_ym": f"{anchor_year:04d}-{anchor_month:02d}",
        "scop": scop,
        "months": months,
        "years": years,
    }


class VitocalHistoryStore:
    """Atomic, non-destructive JSON store for long-term ViCare monthly & yearly data."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {
            "updated_at": None,
            "source_read_at": None,
            "anchor_ym": None,
            "scop": {},
            "months": {},
            "years": {},
        }
        self._load_sync()

    def _load_sync(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.data["updated_at"] = raw.get("updated_at")
                self.data["source_read_at"] = raw.get("source_read_at")
                self.data["anchor_ym"] = raw.get("anchor_ym")
                if isinstance(raw.get("scop"), dict):
                    self.data["scop"] = raw["scop"]
                if isinstance(raw.get("months"), dict):
                    self.data["months"] = raw["months"]
                if isinstance(raw.get("years"), dict):
                    self.data["years"] = raw["years"]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Konnte vitocal_history.json nicht laden: %s", exc)

    def save_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self.data, indent=2, ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    @property
    def has_data(self) -> bool:
        return bool(self.data.get("months") or self.data.get("years"))

    def merge_snapshot(
        self,
        parsed: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> bool:
        """Non-destructively merge parsed diagnostics into the archive; returns True if changed."""
        if not isinstance(parsed, dict):
            return False

        changed = False
        months_store: dict[str, dict[str, Any]] = self.data.setdefault("months", {})
        for ym, incoming in (parsed.get("months") or {}).items():
            if not isinstance(incoming, dict):
                continue
            existing = dict(months_store.get(ym) or {})
            merged = dict(existing)
            for k, v in incoming.items():
                if v is not None:
                    merged[k] = v
            if merged.get("heat_total") is not None and (merged.get("elec_total") or 0) > 0:
                merged["cop"] = round(merged["heat_total"] / merged["elec_total"], 2)
            if merged != existing:
                months_store[ym] = merged
                changed = True

        years_store: dict[str, dict[str, Any]] = self.data.setdefault("years", {})
        for y_key, incoming in (parsed.get("years") or {}).items():
            if not isinstance(incoming, dict):
                continue
            existing = dict(years_store.get(y_key) or {})
            merged = dict(existing)
            for k, v in incoming.items():
                if v is not None:
                    merged[k] = v
            if merged.get("heat_total") is not None and (merged.get("elec_total") or 0) > 0:
                merged["jaz"] = round(merged["heat_total"] / merged["elec_total"], 2)
            if merged != existing:
                years_store[y_key] = merged
                changed = True

        new_scop = parsed.get("scop")
        if isinstance(new_scop, dict) and new_scop and new_scop != self.data.get("scop"):
            self.data["scop"] = dict(new_scop)
            changed = True

        if parsed.get("source_read_at") and parsed["source_read_at"] != self.data.get("source_read_at"):
            self.data["source_read_at"] = parsed["source_read_at"]
            changed = True

        if parsed.get("anchor_ym") and parsed["anchor_ym"] != self.data.get("anchor_ym"):
            self.data["anchor_ym"] = parsed["anchor_ym"]
            changed = True

        ts = (now or datetime.now(BERLIN_TZ)).astimezone(BERLIN_TZ).isoformat(timespec="seconds")
        if changed or not self.data.get("updated_at"):
            self.data["updated_at"] = ts
            self.save_sync()
            return True
        return False


def _format_month_entry(ym: str, rec: dict[str, Any]) -> dict[str, Any]:
    y_str, m_str = ym.split("-", 1)
    y, m = int(y_str), int(m_str)
    m_name = _MONTH_NAMES_SHORT.get(m, m_str)
    out: dict[str, Any] = {
        "ym": ym,
        "year": y,
        "month": m,
        "label": f"{m_name} {y}",
        "short_label": f"{m_name} {str(y)[-2:]}",
        "elec_heating": rec.get("elec_heating"),
        "elec_dhw": rec.get("elec_dhw"),
        "elec_total": rec.get("elec_total"),
        "heat_heating": rec.get("heat_heating"),
        "heat_dhw": rec.get("heat_dhw"),
        "heat_total": rec.get("heat_total"),
        "cop": rec.get("cop"),
        "rod_total": rec.get("rod_total"),
    }
    return out


def build_vitocal_history_payload(
    store_data: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build UI- and Home-Assistant-ready archive payload including Winter comparison."""
    months_map: dict[str, dict[str, Any]] = store_data.get("months") or {}
    years_map: dict[str, dict[str, Any]] = store_data.get("years") or {}

    sorted_yms = sorted(months_map.keys(), reverse=True)
    months_list = [_format_month_entry(ym, months_map[ym]) for ym in sorted_yms]

    sorted_years = sorted(years_map.keys(), reverse=True)
    years_list: list[dict[str, Any]] = []
    for y_key in sorted_years:
        rec = years_map[y_key]
        years_list.append(
            {
                "year": int(y_key),
                "elec_heating": rec.get("elec_heating"),
                "elec_dhw": rec.get("elec_dhw"),
                "elec_total": rec.get("elec_total"),
                "heat_heating": rec.get("heat_heating"),
                "heat_dhw": rec.get("heat_dhw"),
                "heat_total": rec.get("heat_total"),
                "jaz": rec.get("jaz"),
                "rod_heating": rec.get("rod_heating"),
                "rod_dhw": rec.get("rod_dhw"),
                "rod_total": rec.get("rod_total"),
            }
        )

    # Determine active calendar month to mark partial/ongoing month accurately
    ref_now = (now or datetime.now(BERLIN_TZ)).astimezone(BERLIN_TZ)
    current_cal_ym = f"{ref_now.year:04d}-{ref_now.month:02d}"
    anchor_ym = store_data.get("anchor_ym") or (sorted_yms[0] if sorted_yms else current_cal_ym)

    # Determine which two winter seasons (Dez, Jan, Feb, Mär) to compare dynamically:
    # always compare the current winter (Dez..Mär) against the immediately preceding winter.
    cal_winter_start = ref_now.year if ref_now.month >= 12 else (ref_now.year - 1)
    if sorted_yms:
        latest_y, latest_m = map(int, sorted_yms[0].split("-", 1))
        data_winter_start = latest_y if latest_m >= 12 else (latest_y - 1)
        curr_winter_start = max(cal_winter_start, data_winter_start)
    else:
        curr_winter_start = cal_winter_start
    prev_winter_start = curr_winter_start - 1

    prev_label = f"{str(prev_winter_start)[-2:]}/{str(prev_winter_start + 1)[-2:]}"
    curr_label = f"{str(curr_winter_start)[-2:]}/{str(curr_winter_start + 1)[-2:]}"

    winter_spec = [
        ("Dez", 12, 0),
        ("Jan", 1, 1),
        ("Feb", 2, 1),
        ("Mär", 3, 1),
    ]
    winter_rows: list[dict[str, Any]] = []
    prev_total = 0.0
    prev_has_any = False
    curr_total = 0.0
    curr_has_any = False
    comp_prev = 0.0
    comp_curr = 0.0
    comp_months = 0

    for label, m_num, y_off in winter_spec:
        p_ym = f"{prev_winter_start + y_off:04d}-{m_num:02d}"
        c_ym = f"{curr_winter_start + y_off:04d}-{m_num:02d}"
        p_rec = months_map.get(p_ym)
        c_rec = months_map.get(c_ym)

        p_val = p_rec.get("elec_total") if isinstance(p_rec, dict) else None
        c_val = c_rec.get("elec_total") if isinstance(c_rec, dict) else None
        is_partial = c_ym == anchor_ym and c_ym == current_cal_ym

        if p_val is not None:
            prev_total += p_val
            prev_has_any = True
        if c_val is not None:
            curr_total += c_val
            curr_has_any = True

        delta_pct: float | None = None
        if p_val and c_val is not None and not is_partial:
            delta_pct = round(((c_val - p_val) / p_val) * 100.0, 1)
            comp_prev += p_val
            comp_curr += c_val
            comp_months += 1

        winter_rows.append(
            {
                "month": label,
                "prev_ym": p_ym,
                "curr_ym": c_ym,
                "prev_elec": p_val,
                "prev_heat": p_rec.get("heat_total") if isinstance(p_rec, dict) else None,
                "prev_cop": p_rec.get("cop") if isinstance(p_rec, dict) else None,
                "curr_elec": c_val,
                "curr_heat": c_rec.get("heat_total") if isinstance(c_rec, dict) else None,
                "curr_cop": c_rec.get("cop") if isinstance(c_rec, dict) else None,
                "is_partial": is_partial,
                "delta_pct": delta_pct,
            }
        )

    comparable_delta_pct = (
        round(((comp_curr - comp_prev) / comp_prev) * 100.0, 1)
        if comp_months > 0 and comp_prev > 0
        else None
    )

    winter_comparison = {
        "prev_season": prev_label,
        "curr_season": curr_label,
        "rows": winter_rows,
        "prev_total_kwh": round(prev_total, 1) if prev_has_any else None,
        "curr_total_kwh": round(curr_total, 1) if curr_has_any else None,
        "comparable_months": comp_months,
        "comparable_prev_kwh": round(comp_prev, 1) if comp_months > 0 else None,
        "comparable_curr_kwh": round(comp_curr, 1) if comp_months > 0 else None,
        "comparable_delta_pct": comparable_delta_pct,
    }

    return {
        "updated_at": store_data.get("updated_at"),
        "source_read_at": store_data.get("source_read_at"),
        "month_count": len(months_list),
        "scop": dict(store_data.get("scop") or {}),
        "months": months_list,
        "years": years_list,
        "winter_comparison": winter_comparison,
        "current_month": months_list[0] if months_list else None,
        "last_month": months_list[1] if len(months_list) > 1 else None,
    }
