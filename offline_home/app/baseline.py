"""Stufe 2 des Hausmeister-Meldungsmodells: statistische Baselines aus dem HA-Recorder.

Rein deterministisch (keine KI): Aus den Langzeit-Statistiken der letzten ~30 Tage wird gelernt,
was in *diesem* Haus normal ist – z. B. die nächtlichen Warmwasser-Einbrüche zwischen 02 und 04 Uhr
oder der zur Außentemperatur passende Tages-COP der Wärmepumpe. Die harten Regeln (Stufe 1) bleiben
maßgeblich; die Baseline darf eine Warnung nur dann entschärfen, wenn der Wert nachweislich im
üblichen Bereich liegt, oder eine Auffälligkeit melden, die die festen Schwellen übersehen.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

WW_STAT_ID = "sensor.e3_vitocal_ww_speichertemperatur"
OUTDOOR_STAT_ID = "sensor.e3_vitocal_aussentemperatur"
HEAT_DAY_STAT_ID = "sensor.heizungskeller_e3_vitocal_16_vitocal_waerme_tag_lokal"
ELEC_DAY_STAT_ID = "sensor.heizungskeller_e3_vitocal_16_vitocal_strom_tag_lokal"

BASELINE_DAYS = 30
BASELINE_REFRESH_S = 6 * 3600
BASELINE_RETRY_S = 30 * 60
WW_MIN_SAMPLES_PER_HOUR = 10
COP_MIN_POINTS = 7


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def percentile(values: Iterable[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in 0..1)."""
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    pos = max(0.0, min(1.0, q)) * (len(vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def _row_local_dt(row: dict[str, Any], tz: ZoneInfo) -> datetime | None:
    start = row.get("start")
    if isinstance(start, (int, float)):
        return datetime.fromtimestamp(float(start) / 1000.0, tz=timezone.utc).astimezone(tz)
    if isinstance(start, str):
        try:
            dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz)
    return None


# ---------------------------------------------------------------------------
# Warmwasser: Stundenprofil der Speichertemperatur
# ---------------------------------------------------------------------------
def build_ww_hour_profile(
    rows: list[dict[str, Any]],
    tz: ZoneInfo,
    *,
    min_samples: int = WW_MIN_SAMPLES_PER_HOUR,
) -> dict[str, Any] | None:
    """Hourly WW tank profile from recorder ``period=hour`` rows (``min``/``mean``).

    Per local hour: 10th percentile (p10) and median of the hourly minimum. p10 is robust against
    single outliers (e.g. one-off defrost or legionella cycles) and describes the usual floor.
    """
    by_hour: dict[int, list[float]] = {}
    days: set[date] = set()
    for row in rows or []:
        dt = _row_local_dt(row, tz)
        v = _num(row.get("min"))
        if v is None:
            v = _num(row.get("mean"))
        if dt is None or v is None:
            continue
        by_hour.setdefault(dt.hour, []).append(v)
        days.add(dt.date())
    hours: dict[str, dict[str, Any]] = {}
    for h in range(24):
        vals = by_hour.get(h) or []
        if len(vals) < min_samples:
            continue
        hours[str(h)] = {
            "p10": round(float(percentile(vals, 0.10)), 1),
            "median": round(float(percentile(vals, 0.5)), 1),
            "n": len(vals),
        }
    if not hours:
        return None
    return {"hours": hours, "days": len(days), "statistic_id": WW_STAT_ID}


def ww_floor_for_hour(profile: dict[str, Any] | None, hour: int) -> dict[str, Any] | None:
    """Usual WW floor for a local hour (min of p10 over hour−1..hour+1 to tolerate timing jitter)."""
    if not isinstance(profile, dict):
        return None
    hours = profile.get("hours") or {}
    cand: list[tuple[float, float]] = []
    for dh in (-1, 0, 1):
        e = hours.get(str((int(hour) + dh) % 24))
        if isinstance(e, dict) and _num(e.get("p10")) is not None:
            cand.append((float(e["p10"]), float(_num(e.get("median")) or e["p10"])))
    if not cand:
        return None
    floor = min(c[0] for c in cand)
    own = hours.get(str(int(hour) % 24)) or {}
    return {
        "floor_c": round(floor, 1),
        "median_c": _num(own.get("median")),
        "days": int(profile.get("days") or 0),
    }


def ww_baseline_verdict(
    profile: dict[str, Any] | None,
    *,
    hour: int,
    temp_c: float | None,
    margin_k: float = 1.0,
    abs_floor_c: float = 25.0,
) -> dict[str, Any] | None:
    """``usual`` when the current WW temperature is inside this hour's historical range."""
    if temp_c is None:
        return None
    fl = ww_floor_for_hour(profile, hour)
    if not fl:
        return None
    limit = round(fl["floor_c"] - max(0.0, float(margin_k)), 1)
    usual = float(temp_c) >= limit and float(temp_c) >= float(abs_floor_c)
    return {
        "usual": bool(usual),
        "limit_c": limit,
        "floor_c": fl["floor_c"],
        "median_c": fl["median_c"],
        "days": fl["days"],
        "hour": int(hour) % 24,
        "below_abs_floor": float(temp_c) < float(abs_floor_c),
    }


# ---------------------------------------------------------------------------
# Tages-COP abhängig von der Außentemperatur (lineare Regression)
# ---------------------------------------------------------------------------
def build_cop_model(
    heat_rows: list[dict[str, Any]],
    elec_rows: list[dict[str, Any]],
    temp_rows: list[dict[str, Any]],
    tz: ZoneInfo,
    *,
    today: date | None = None,
    min_heat_kwh: float = 5.0,
    min_points: int = COP_MIN_POINTS,
) -> dict[str, Any] | None:
    """Fit ``COP = a + b · T_außen`` over completed local days (``period=day`` rows)."""

    def _by_day(rows: list[dict[str, Any]], key: str) -> dict[date, float]:
        out: dict[date, float] = {}
        for r in rows or []:
            dt = _row_local_dt(r, tz)
            v = _num(r.get(key))
            if dt is not None and v is not None:
                out[dt.date()] = v
        return out

    heat = _by_day(heat_rows, "change")
    elec = _by_day(elec_rows, "change")
    temps = _by_day(temp_rows, "mean")
    pts: list[tuple[float, float, str]] = []
    for d, t in sorted(temps.items()):
        if today is not None and d >= today:
            continue
        h = heat.get(d)
        e = elec.get(d)
        if h is None or e is None or h < float(min_heat_kwh) or e < 0.5:
            continue
        cop = h / e
        if not (0.8 <= cop <= 8.0):
            continue
        pts.append((float(t), float(cop), d.isoformat()))
    if len(pts) < int(min_points):
        return None
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    if sxx < 1e-6:
        b = 0.0
    else:
        b = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    # Physically a heat pump never gets less efficient when it is warmer outside
    b = max(0.0, b)
    a = my - b * mx
    resid = [p[1] - (a + b * p[0]) for p in pts]
    sigma = (sum(r * r for r in resid) / max(1, n - 2)) ** 0.5
    return {
        "a": round(a, 3),
        "b": round(b, 3),
        "sigma": round(sigma, 3),
        "n": n,
        "t_min": round(min(p[0] for p in pts), 1),
        "t_max": round(max(p[0] for p in pts), 1),
        "points": [[round(p[0], 1), round(p[1], 2), p[2]] for p in pts[-40:]],
    }


def cop_expected(
    model: dict[str, Any] | None,
    outdoor_c: float | None,
    *,
    band_min: float = 0.4,
) -> dict[str, Any] | None:
    """Expected daily COP at ``outdoor_c`` (clamped to the learned range ±3 K, no wild extrapolation)."""
    if not isinstance(model, dict) or outdoor_c is None:
        return None
    a = _num(model.get("a"))
    b = _num(model.get("b"))
    if a is None or b is None:
        return None
    t_lo = (_num(model.get("t_min")) or float(outdoor_c)) - 3.0
    t_hi = (_num(model.get("t_max")) or float(outdoor_c)) + 3.0
    t_eff = max(t_lo, min(t_hi, float(outdoor_c)))
    exp = a + b * t_eff
    band = max(float(band_min), 2.0 * float(_num(model.get("sigma")) or 0.0))
    return {
        "expected": round(exp, 2),
        "band": round(band, 2),
        "low_limit": round(exp - band, 2),
        "outdoor_c": round(float(outdoor_c), 1),
        "n": int(model.get("n") or 0),
    }


def summarize_baselines(bl: dict[str, Any] | None) -> dict[str, Any]:
    """Compact UI/API summary of the cached baselines."""
    bl = bl if isinstance(bl, dict) else {}
    prof = bl.get("ww_profile") if isinstance(bl.get("ww_profile"), dict) else None
    model = bl.get("cop_model") if isinstance(bl.get("cop_model"), dict) else None
    return {
        "refreshed_at": bl.get("refreshed_at"),
        "error": bl.get("error"),
        "ww_profile": prof,
        "cop_model": {k: v for k, v in model.items() if k != "points"} if model else None,
        "cop_points": (model or {}).get("points") or [],
    }
