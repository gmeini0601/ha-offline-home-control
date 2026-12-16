"""One-time & resumable cloud migration helpers for Fronius Solar.web and Viessmann ViCare.

IMPORTANT SECURITY RULE:
- Cloud credentials (`SOLARWEB_USER`, `SOLARWEB_PASS`, ViCare tokens) are NEVER stored
  on disk, NEVER logged, and NEVER committed. They live strictly in memory for the
  duration of the export job.

Exports:
1. Fronius Solar.web (WSO2 OIDC login + `/Chart/GetChartNew`, adapted from
   `mharizanov/solarweb2csv`):
   - Monthly & daily energy balances (from `2022-01-01` to today) -> CSV + SQLite
   - High-resolution 5-minute curves per year (resumable day-by-day) -> CSV + SQLite
2. Viessmann ViCare (Vitocal 250-A):
   - Local HA ViCare Diagnostics (`/api/diagnostics/config_entry/...`) +
     existing `vitocal_history.json` + complete HA Recorder Long-Term Statistics
   - Optional direct ViCare IoT API enrichment using existing HA `client_id`
   - Saves raw JSON + normalized daily/monthly/yearly/counter CSVs in
     `/share/cloud-backup/vicare/` + merges into SQLite.
3. Home Assistant `import_statistics` preparation & delta-aligned TSV generator:
   - Installs `klausj1/homeassistant-statistics` into `<ha_config>/custom_components/import_statistics`
   - Generates gap-free, boundary-checked delta TSV files for seamless backfill before
     HA's existing recorder start dates (`2026-03-31` / `2026-02-28`).
"""

from __future__ import annotations

import asyncio
import calendar
import csv
import html
import json
import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

from .energy_db import EnergyHistoryDB, _f, _f0
from .vitocal_history import parse_vicare_diagnostics

logger = logging.getLogger(__name__)

BERLIN_TZ = ZoneInfo("Europe/Berlin")
SOLARWEB_BASE = "https://www.solarweb.com"
SOLARWEB_LOGIN_HOST = "https://login.fronius.com"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _parse_html_forms(text: str) -> list[tuple[str, dict[str, str]]]:
    forms: list[tuple[str, dict[str, str]]] = []
    for fm in re.finditer(r"<form[^>]*>(.*?)</form>", text, re.S | re.I):
        action_m = re.search(r'action=["\']([^"\']+)["\']', fm.group(0))
        fields: dict[str, str] = {}
        for im in re.finditer(r"<input[^>]*>", fm.group(1)):
            name_m = re.search(r'name=["\']([^"\']+)["\']', im.group(0))
            val_m = re.search(r'value=["\']([^"\']*)["\']', im.group(0))
            if name_m:
                fields[html.unescape(name_m.group(1))] = (
                    html.unescape(val_m.group(1)) if val_m else ""
                )
        forms.append((html.unescape(action_m.group(1)) if action_m else "", fields))
    return forms


def _classify_solarweb_series(name: str) -> str | None:
    """Map Solar.web German/English chart series names onto canonical keys."""
    low = (name or "").strip().lower()
    if not low:
        return None
    # Battery SoC
    if "ladezustand" in low or "state of charge" in low or low == "soc":
        return "batt_soc_pct"
    # Direct self-consumption
    if "direkt verbraucht" in low or "direct" in low and ("consum" in low or "used" in low):
        return "direct_consumed"
    # Grid export / feed-in
    if "ins netz" in low or "eingespeist" in low or "to grid" in low or "feed" in low or "grid export" in low:
        return "grid_export"
    # Grid import / purchased
    if "vom netz" in low or "aus dem netz" in low or "netzbezug" in low or "from grid" in low or "grid import" in low or "purchased" in low:
        return "grid_import"
    # Battery charge (from PV / to battery)
    if (
        "in batterie" in low
        or "batterie geladen" in low
        or "speicher geladen" in low
        or "to battery" in low
        or "battery charg" in low
    ):
        return "batt_charge"
    # Battery discharge (from battery)
    if (
        "aus batterie" in low
        or "batterie entladen" in low
        or "speicher entladen" in low
        or "from battery" in low
        or "battery discharg" in low
    ):
        return "batt_discharge"
    # EV / Wattpilot
    if "wattpilot" in low or "e-auto" in low or "ev " in low or low.startswith("ev"):
        return "ev"
    # Ohmpilot
    if "ohmpilot" in low:
        return "ohmpilot"
    # Total PV production
    if "pv-produktion" in low or "erzeugung" in low or "production" in low or low == "pv":
        return "pv_total"
    # Total consumption
    if "gesamtverbrauch" in low or "verbrauch" in low or "consumption" in low:
        return "load_total"
    return None


def _unit_to_kwh(val: float, unit: str | None) -> float:
    u = (unit or "").strip().lower()
    if u == "wh":
        return val / 1000.0
    if u == "mwh":
        return val * 1000.0
    return val


def _unit_to_w(val: float, unit: str | None) -> float:
    u = (unit or "").strip().lower()
    if u == "kw":
        return val * 1000.0
    if u == "mw":
        return val * 1_000_000.0
    return val


def _normalize_solarweb_energy_bucket(
    series_vals: dict[str, tuple[float, str]]
) -> dict[str, float | None]:
    """Combine Solar.web `production` + `consumption` chart series into one energy bucket (kWh)."""
    buckets: dict[str, float] = defaultdict(float)
    has_key: set[str] = set()
    for raw_name, (val, unit) in series_vals.items():
        canon = _classify_solarweb_series(raw_name)
        if not canon:
            continue
        if canon == "batt_soc_pct":
            continue
        kwh = _unit_to_kwh(float(val), unit)
        # Some views repeat the same series (e.g. Direct consumed in both production & consumption);
        # keep the max/first rather than double-counting identical series names, which is already
        # handled because series_vals is keyed by series name.
        if canon in ("pv_total", "load_total", "direct_consumed", "grid_export", "grid_import", "batt_charge", "batt_discharge"):
            buckets[canon] = max(buckets[canon], kwh) if canon in has_key else kwh
        else:
            buckets[canon] += kwh
        has_key.add(canon)

    direct = buckets["direct_consumed"] if "direct_consumed" in has_key else None
    grid_exp = buckets["grid_export"] if "grid_export" in has_key else None
    grid_imp = buckets["grid_import"] if "grid_import" in has_key else None
    batt_ch = buckets["batt_charge"] if "batt_charge" in has_key else None
    batt_dis = buckets["batt_discharge"] if "batt_discharge" in has_key else None
    ev = buckets["ev"] if "ev" in has_key else None

    pv = buckets["pv_total"] if "pv_total" in has_key else None
    if pv is None and any(x is not None for x in (direct, grid_exp, batt_ch)):
        pv = (direct or 0.0) + (grid_exp or 0.0) + (batt_ch or 0.0)

    load = buckets["load_total"] if "load_total" in has_key else None
    if load is None and any(x is not None for x in (direct, batt_dis, grid_imp)):
        load = (direct or 0.0) + (batt_dis or 0.0) + (grid_imp or 0.0)

    # Canonical self-consumption (Eigenverbrauch) = PV - Einspeisung (or Direkt + Akku-Ladung)
    sc: float | None = None
    if pv is not None and grid_exp is not None:
        sc = max(0.0, pv - grid_exp)
    elif direct is not None or batt_ch is not None:
        sc = (direct or 0.0) + (batt_ch or 0.0)

    return {
        "pv_kwh": round(pv, 3) if pv is not None else None,
        "load_kwh": round(load, 3) if load is not None else None,
        "self_consumption_kwh": round(sc, 3) if sc is not None else None,
        "grid_export_kwh": round(grid_exp, 3) if grid_exp is not None else None,
        "grid_import_kwh": round(grid_imp, 3) if grid_imp is not None else None,
        "batt_charge_kwh": round(batt_ch, 3) if batt_ch is not None else None,
        "batt_discharge_kwh": round(batt_dis, 3) if batt_dis is not None else None,
        "ev_kwh": round(ev, 3) if ev is not None else None,
    }


def _normalize_solarweb_5min_point(
    series_vals: dict[str, tuple[float, str]]
) -> dict[str, float | None]:
    """Combine Solar.web 5-minute power series into Watts (plus SoC %)."""
    buckets: dict[str, float] = defaultdict(float)
    has_key: set[str] = set()
    soc: float | None = None
    for raw_name, (val, unit) in series_vals.items():
        canon = _classify_solarweb_series(raw_name)
        if not canon:
            continue
        if canon == "batt_soc_pct":
            soc = round(float(val), 1)
            continue
        w = _unit_to_w(float(val), unit)
        if canon in ("pv_total", "load_total", "direct_consumed", "grid_export", "grid_import", "batt_charge", "batt_discharge"):
            buckets[canon] = max(buckets[canon], w) if canon in has_key else w
        else:
            buckets[canon] += w
        has_key.add(canon)

    direct = buckets["direct_consumed"] if "direct_consumed" in has_key else None
    grid_exp = buckets["grid_export"] if "grid_export" in has_key else None
    grid_imp = buckets["grid_import"] if "grid_import" in has_key else None
    batt_ch = buckets["batt_charge"] if "batt_charge" in has_key else None
    batt_dis = buckets["batt_discharge"] if "batt_discharge" in has_key else None
    ev = buckets["ev"] if "ev" in has_key else None

    pv = buckets["pv_total"] if "pv_total" in has_key else None
    if pv is None and any(x is not None for x in (direct, grid_exp, batt_ch)):
        pv = (direct or 0.0) + (grid_exp or 0.0) + (batt_ch or 0.0)

    load = buckets["load_total"] if "load_total" in has_key else None
    if load is None and any(x is not None for x in (direct, batt_dis, grid_imp)):
        load = (direct or 0.0) + (batt_dis or 0.0) + (grid_imp or 0.0)

    sc = None
    if pv is not None and grid_exp is not None:
        sc = max(0.0, pv - grid_exp)
    elif direct is not None or batt_ch is not None:
        sc = (direct or 0.0) + (batt_ch or 0.0)

    return {
        "pv_w": round(pv, 1) if pv is not None else None,
        "load_w": round(load, 1) if load is not None else None,
        "grid_import_w": round(grid_imp, 1) if grid_imp is not None else None,
        "grid_export_w": round(grid_exp, 1) if grid_exp is not None else None,
        "batt_charge_w": round(batt_ch, 1) if batt_ch is not None else None,
        "batt_discharge_w": round(batt_dis, 1) if batt_dis is not None else None,
        "batt_soc_pct": soc,
        "self_consumption_w": round(sc, 1) if sc is not None else None,
        "ev_w": round(ev, 1) if ev is not None else None,
    }


class SolarWebClient:
    """Async Fronius Solar.web client (WSO2 OIDC login + Chart JSON API, in-memory cookies only)."""

    def __init__(self, pv_system_id: str) -> None:
        self.pv_system_id = pv_system_id.strip()
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> "SolarWebClient":
        jar = aiohttp.CookieJar(unsafe=True)
        self._session = aiohttp.ClientSession(
            cookie_jar=jar,
            headers={"User-Agent": BROWSER_UA},
            timeout=aiohttp.ClientTimeout(total=40),
        )
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def login(self, username: str, password: str) -> None:
        assert self._session is not None
        async with self._session.get(f"{SOLARWEB_BASE}/Account/ExternalLogin") as r1:
            txt1 = await r1.text()
        m = re.search(r"name=['\"]sessionDataKey['\"]\s+value=['\"]?([0-9a-fA-F-]+)", txt1)
        if not m:
            raise RuntimeError("Fronius Login: sessionDataKey nicht gefunden.")
        key = m.group(1)

        async with self._session.post(
            f"{SOLARWEB_LOGIN_HOST}/commonauth",
            data={
                "usernameUserInput": username,
                "username": username,
                "password": password,
                "sessionDataKey": key,
                "chkRemember": "on",
            },
        ) as r2:
            txt2 = await r2.text()
            r2_url = str(r2.url)

        forms = _parse_html_forms(txt2)
        relay = next(((a, f) for a, f in forms if "code" in f or "id_token" in f), None)
        if relay is None:
            if "sessionDataKey" in r2_url or "authenticationendpoint" in r2_url:
                raise RuntimeError("Fronius Solar.web Login abgelehnt — Zugangsdaten pruefen.")
            raise RuntimeError(f"Unerwartete Login-Antwort von Solar.web ({r2_url}).")

        action_url, fields = relay
        if action_url.startswith("/"):
            action_url = f"{SOLARWEB_BASE}{action_url}"
        async with self._session.post(action_url, data=fields) as r3:
            if r3.status >= 400:
                raise RuntimeError(f"Solar.web OIDC-Relay fehlgeschlagen (HTTP {r3.status}).")
            await r3.read()

        # Verify chart API returns JSON
        probe = await self.fetch_chart("production", "year", date.today().year, 1, 1)
        if probe is None:
            raise RuntimeError("Solar.web Login erfolgreich, aber Chart-API lieferte kein JSON.")

    async def fetch_chart(
        self,
        view: str,
        interval: str,
        year: int,
        month: int = 1,
        day: int = 1,
        *,
        retries: int = 3,
    ) -> dict[str, dict[int, tuple[float, str]]] | None:
        """Fetch one Solar.web chart JSON and return `{series_name: {ts_ms: (val, unit)}}`."""
        assert self._session is not None
        params = {
            "pvSystemId": self.pv_system_id,
            "year": str(year),
            "month": str(month),
            "day": str(day),
            "interval": interval,
            "view": view,
        }
        last_err: Exception | None = None
        for attempt in range(retries):
            try:
                async with self._session.get(
                    f"{SOLARWEB_BASE}/Chart/GetChartNew", params=params
                ) as resp:
                    ct = (resp.headers.get("content-type") or "").lower()
                    if resp.status == 429:
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    if resp.status >= 500:
                        await asyncio.sleep(1.5 * (attempt + 1))
                        continue
                    if "json" not in ct:
                        return None
                    data = await resp.json(content_type=None)
                    return _extract_solarweb_series(data)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                await asyncio.sleep(1.0 * (attempt + 1))
        if last_err:
            raise RuntimeError(f"Solar.web Abruf fehlgeschlagen ({view}/{interval} {year}-{month:02d}-{day:02d}): {last_err}") from last_err
        return None


def _extract_solarweb_series(data: dict[str, Any]) -> dict[str, dict[int, tuple[float, str]]]:
    settings = (data or {}).get("settings") or {}
    series_list = settings.get("series") or []
    y_axes = settings.get("yAxis") or []
    default_unit = ""
    if isinstance(y_axes, list) and y_axes and isinstance(y_axes[0], dict):
        title = y_axes[0].get("title")
        if isinstance(title, dict) and title.get("text"):
            default_unit = str(title["text"]).strip()
    elif isinstance(y_axes, dict):
        title = y_axes.get("title")
        if isinstance(title, dict) and title.get("text"):
            default_unit = str(title["text"]).strip()

    out: dict[str, dict[int, tuple[float, str]]] = {}
    for s in series_list:
        if not isinstance(s, dict):
            continue
        name = str(s.get("name") or "").strip()
        if not name:
            continue
        unit = ""
        tooltip = s.get("tooltip")
        if isinstance(tooltip, dict) and tooltip.get("valueSuffix"):
            unit = str(tooltip["valueSuffix"]).strip()
        if not unit:
            yi = s.get("yAxis")
            if isinstance(yi, int) and isinstance(y_axes, list) and 0 <= yi < len(y_axes):
                t = (y_axes[yi] or {}).get("title")
                if isinstance(t, dict) and t.get("text"):
                    unit = str(t["text"]).strip()
        if not unit:
            unit = default_unit

        pts: dict[int, tuple[float, str]] = {}
        for p in s.get("data") or []:
            if (
                isinstance(p, (list, tuple))
                and len(p) >= 2
                and isinstance(p[0], (int, float))
                and isinstance(p[1], (int, float))
            ):
                pts[int(p[0])] = (float(p[1]), unit)
        if pts:
            out[name] = pts
    return out


def _write_wide_csv(
    path: Path,
    rows_by_key: dict[str, dict[str, float | str]],
    key_col: str = "time",
) -> tuple[int, list[str]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = sorted({c for r in rows_by_key.values() for c in r.keys()})
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([key_col] + cols)
        for k in sorted(rows_by_key.keys()):
            r = rows_by_key[k]
            w.writerow([k] + [r.get(c, "") for c in cols])
    tmp.replace(path)
    return len(rows_by_key), cols


async def export_solarweb_history(
    *,
    username: str,
    password: str,
    pv_system_id: str,
    backup_root: Path,
    db: EnergyHistoryDB,
    date_from: str = "2022-01-01",
    date_to: str | None = None,
    include_5min: bool = False,
    five_min_year: int | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """Export Solar.web monthly, daily, and optionally 5-min data to CSV + SQLite."""
    d0 = date.fromisoformat(date_from)
    d1 = date.fromisoformat(date_to) if date_to else datetime.now(BERLIN_TZ).date()
    sw_dir = backup_root / "solarweb"
    sw_dir.mkdir(parents=True, exist_ok=True)

    summary: dict[str, Any] = {
        "date_from": d0.isoformat(),
        "date_to": d1.isoformat(),
        "series_detected": [],
        "monthly_rows": 0,
        "daily_rows": 0,
        "five_min_rows": 0,
        "five_min_days_fetched": 0,
        "five_min_days_skipped": 0,
        "files": [],
    }

    async with SolarWebClient(pv_system_id) as client:
        if progress_cb:
            progress_cb("Login bei Fronius Solar.web…")
        await client.login(username, password)

        all_series_names: set[str] = set()

        # 1) Monthly totals (year endpoint for each year)
        if not include_5min:
            monthly_raw: dict[str, dict[str, tuple[float, str]]] = defaultdict(dict)
            for y in range(d0.year, d1.year + 1):
                if progress_cb:
                    progress_cb(f"Monatswerte {y} laden…")
                for view in ("production", "consumption"):
                    res = await client.fetch_chart(view, "year", y, 1, 1)
                    if not res:
                        continue
                    for sname, pts in res.items():
                        all_series_names.add(sname)
                        for ts_ms, (val, unit) in pts.items():
                            dt_loc = datetime.fromtimestamp(ts_ms / 1000.0, tz=BERLIN_TZ)
                            ym = dt_loc.strftime("%Y-%m")
                            monthly_raw[ym][sname] = (val, unit)
                    await asyncio.sleep(0.15)

            monthly_csv_rows = {
                ym: {k: v[0] for k, v in svals.items()}
                for ym, svals in monthly_raw.items()
            }
            m_path = sw_dir / f"solarweb_monthly_{d0.year}_{d1.year}.csv"
            m_cnt, _ = _write_wide_csv(m_path, monthly_csv_rows, key_col="month")
            summary["monthly_rows"] = m_cnt
            summary["files"].append(str(m_path))

            db_monthly = []
            for ym, svals in sorted(monthly_raw.items()):
                norm = _normalize_solarweb_energy_bucket(svals)
                norm["ym"] = ym
                norm["source"] = "solarweb"
                db_monthly.append(norm)
            db.upsert_solar_monthly(db_monthly)

            # 2) Daily totals (month endpoint for every month in range)
            daily_raw: dict[str, dict[str, tuple[float, str]]] = defaultdict(dict)
            y, m = d0.year, d0.month
            while (y, m) <= (d1.year, d1.month):
                if progress_cb:
                    progress_cb(f"Tageswerte {y:04d}-{m:02d} laden…")
                for view in ("production", "consumption"):
                    res = await client.fetch_chart(view, "month", y, m, 1)
                    if not res:
                        continue
                    for sname, pts in res.items():
                        all_series_names.add(sname)
                        for ts_ms, (val, unit) in pts.items():
                            dt_loc = datetime.fromtimestamp(ts_ms / 1000.0, tz=BERLIN_TZ)
                            ds = dt_loc.strftime("%Y-%m-%d")
                            if d0.isoformat() <= ds <= d1.isoformat():
                                daily_raw[ds][sname] = (val, unit)
                    await asyncio.sleep(0.12)
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)

            daily_csv_rows = {
                ds: {k: v[0] for k, v in svals.items()}
                for ds, svals in daily_raw.items()
            }
            d_path = sw_dir / f"solarweb_daily_{d0.year}_{d1.year}.csv"
            d_cnt, _ = _write_wide_csv(d_path, daily_csv_rows, key_col="date")
            summary["daily_rows"] = d_cnt
            summary["files"].append(str(d_path))

            db_daily = []
            for ds, svals in sorted(daily_raw.items()):
                norm = _normalize_solarweb_energy_bucket(svals)
                norm["date"] = ds
                norm["source"] = "solarweb"
                db_daily.append(norm)
            db.upsert_solar_daily(db_daily)

        # 3) Optional 5-minute curves (resumable day-by-day, skips days already in SQLite)
        if include_5min:
            existing_days = set(db.available_solar_dates())
            start_5 = date(five_min_year, 1, 1) if five_min_year else d0
            end_5 = min(d1, date(five_min_year, 12, 31)) if five_min_year else d1
            if start_5 < d0:
                start_5 = d0

            years_in_scope = sorted(range(start_5.year, end_5.year + 1))
            for yr in years_in_scope:
                yr_start = max(start_5, date(yr, 1, 1))
                yr_end = min(end_5, date(yr, 12, 31))
                csv_5_path = sw_dir / f"solarweb_5min_{yr}.csv"
                # Append/rewrite year CSV from SQLite at end of year
                cur = yr_start
                batch_db: list[dict[str, Any]] = []
                while cur <= yr_end:
                    ds = cur.isoformat()
                    if ds in existing_days and cur < d1:
                        summary["five_min_days_skipped"] += 1
                        cur += timedelta(days=1)
                        continue
                    if progress_cb:
                        progress_cb(f"5-Min-Kurve {ds} laden…")
                    day_pts: dict[int, dict[str, tuple[float, str]]] = defaultdict(dict)
                    for view in ("production", "consumption"):
                        res = await client.fetch_chart(view, "day", cur.year, cur.month, cur.day)
                        if not res:
                            continue
                        for sname, pts in res.items():
                            all_series_names.add(sname)
                            for ts_ms, (val, unit) in pts.items():
                                day_pts[ts_ms][sname] = (val, unit)
                        await asyncio.sleep(0.08)

                    for ts_ms in sorted(day_pts.keys()):
                        dt_utc = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
                        dt_loc = dt_utc.astimezone(BERLIN_TZ)
                        norm5 = _normalize_solarweb_5min_point(day_pts[ts_ms])
                        norm5["ts_utc"] = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                        norm5["date_local"] = dt_loc.strftime("%Y-%m-%d")
                        norm5["source"] = "solarweb"
                        batch_db.append(norm5)

                    summary["five_min_days_fetched"] += 1
                    if len(batch_db) >= 1500:
                        summary["five_min_rows"] += db.upsert_solar_5min(batch_db)
                        batch_db.clear()
                    cur += timedelta(days=1)

                if batch_db:
                    summary["five_min_rows"] += db.upsert_solar_5min(batch_db)
                    batch_db.clear()

                # Write full year 5-min CSV directly from SQLite for clean backup
                _export_solar_5min_year_csv(db, yr, csv_5_path)
                summary["files"].append(str(csv_5_path))

        summary["series_detected"] = sorted(all_series_names)

    # Compute verification totals directly from SQLite
    tot = db.query_solar_total()
    y2026 = db.query_solar_year("2026")
    summary["verification"] = {
        "total_pv_mwh": round(_f0(tot["summary"].get("pv_kwh")) / 1000.0, 2),
        "total_revenue_eur": tot["summary"].get("revenue_eur"),
        "year_2026_pv_mwh": round(_f0(y2026["summary"].get("pv_kwh")) / 1000.0, 2),
        "year_2026_revenue_eur": y2026["summary"].get("revenue_eur"),
        "years": [
            {
                "year": y["year"],
                "pv_kwh": y["pv_kwh"],
                "self_consumption_kwh": y["self_consumption_kwh"],
                "grid_export_kwh": y["grid_export_kwh"],
                "grid_import_kwh": y["grid_import_kwh"],
                "load_kwh": y["load_kwh"],
                "revenue_eur": y["revenue_eur"],
            }
            for y in tot["years"]
        ],
    }
    db.log_migration("solarweb", "ok", summary)
    return summary


def _export_solar_5min_year_csv(db: EnergyHistoryDB, year: int, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with db._lock:
        conn = db._connect()
        try:
            rows = conn.execute(
                "SELECT ts_utc, date_local, pv_w, load_w, grid_import_w, grid_export_w, "
                "batt_charge_w, batt_discharge_w, batt_soc_pct, self_consumption_w, ev_w, source "
                "FROM solar_5min WHERE date_local LIKE ? ORDER BY ts_utc ASC",
                (f"{year}-%",),
            ).fetchall()
        finally:
            conn.close()
    tmp = path.with_suffix(".csv.tmp")
    cols = [
        "ts_utc", "date_local", "pv_w", "load_w", "grid_import_w", "grid_export_w",
        "batt_charge_w", "batt_discharge_w", "batt_soc_pct", "self_consumption_w",
        "ev_w", "source",
    ]
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow([r[c] if r[c] is not None else "" for c in cols])
    tmp.replace(path)
    return len(rows)


# ── ViCare Export (HA Diagnostics + HA Recorder + Optional Config Entry Check) ─


def inspect_vicare_config_entry(ha_config_dir: Path | None) -> dict[str, Any]:
    """Read non-sensitive metadata (presence of client_id/username, NOT password) from HA config_entries."""
    if not ha_config_dir:
        return {"found": False}
    ce_path = ha_config_dir / ".storage" / "core.config_entries"
    if not ce_path.is_file():
        return {"found": False}
    try:
        raw = json.loads(ce_path.read_text(encoding="utf-8"))
        entries = (raw.get("data") or {}).get("entries") or []
        for e in entries:
            if e.get("domain") == "vicare":
                d = e.get("data") or {}
                return {
                    "found": True,
                    "entry_id": e.get("entry_id"),
                    "has_client_id": bool(d.get("client_id")),
                    "has_username": bool(d.get("username")),
                    "has_password": bool(d.get("password")),
                    "heating_type": d.get("heating_type"),
                }
    except Exception as exc:  # noqa: BLE001
        logger.debug("Konnte core.config_entries nicht lesen: %s", exc)
    return {"found": False}


async def export_vicare_history(
    *,
    ha_client: Any,
    backup_root: Path,
    db: EnergyHistoryDB,
    ha_config_dir: Path | None = None,
    vitocal_history_store: Any = None,
) -> dict[str, Any]:
    """Export all available ViCare/Vitocal historical data from HA Diagnostics, Recorder & local archive."""
    vc_dir = backup_root / "vicare"
    vc_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "config_entry": inspect_vicare_config_entry(ha_config_dir),
        "diagnostics_ok": False,
        "monthly_rows": 0,
        "yearly_rows": 0,
        "daily_rows": 0,
        "files": [],
    }

    # 1) Pull live HA ViCare diagnostics JSON (contains ALL raw Viessmann IoT features!)
    diag_payload: dict[str, Any] | None = None
    if ha_client and ha_client.enabled:
        async with aiohttp.ClientSession() as sess:
            diag_payload = await ha_client.fetch_vicare_diagnostics(sess, timeout=15.0)

    if isinstance(diag_payload, dict):
        result["diagnostics_ok"] = True
        raw_path = vc_dir / "vicare_raw_diagnostics.json"
        raw_path.write_text(
            json.dumps(diag_payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        full_snap_path = vc_dir / "vicare_full_snapshot.json"
        full_snap_path.write_text(
            json.dumps(diag_payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        result["files"].append(str(raw_path))
        result["files"].append(str(full_snap_path))

        ingest = ingest_pyvicare_snapshot_into_db(
            snapshot=diag_payload,
            vc_dir=vc_dir,
            db=db,
            vitocal_history_store=vitocal_history_store,
        )
        result["timeseries_csv_path"] = ingest["csv_path"]
        result["timeseries_meta"] = ingest["meta"]
        result["files"].append(ingest["csv_path"])

        # Also extract daily (8-day) & counter snapshots directly from features
        _extract_extra_vicare_features(diag_payload, vc_dir, db, result)

    # 2) Merge existing vitocal_history.json (in case older months were already archived earlier)
    if vitocal_history_store is not None and isinstance(vitocal_history_store.data, dict):
        m_rows = []
        for ym, mrec in (vitocal_history_store.data.get("months") or {}).items():
            m_rows.append(
                {
                    "ym": ym,
                    "elec_heating_kwh": mrec.get("elec_heating"),
                    "elec_dhw_kwh": mrec.get("elec_dhw"),
                    "elec_total_kwh": mrec.get("elec_total"),
                    "heat_heating_kwh": mrec.get("heat_heating"),
                    "heat_dhw_kwh": mrec.get("heat_dhw"),
                    "heat_total_kwh": mrec.get("heat_total"),
                    "rod_kwh": mrec.get("rod_total"),
                    "cop": mrec.get("cop"),
                    "source": "vitocal_archive",
                }
            )
        db.upsert_vitocal_monthly(m_rows)
        y_rows = []
        for yr, yrec in (vitocal_history_store.data.get("years") or {}).items():
            y_rows.append(
                {
                    "year": yr,
                    "elec_heating_kwh": yrec.get("elec_heating"),
                    "elec_dhw_kwh": yrec.get("elec_dhw"),
                    "elec_total_kwh": yrec.get("elec_total"),
                    "heat_heating_kwh": yrec.get("heat_heating"),
                    "heat_dhw_kwh": yrec.get("heat_dhw"),
                    "heat_total_kwh": yrec.get("heat_total"),
                    "rod_kwh": yrec.get("rod_total"),
                    "jaz": yrec.get("jaz"),
                    "source": "vitocal_archive",
                }
            )
        db.upsert_vitocal_yearly(y_rows)

    # 3) Pull full daily HA Recorder statistics since 2022-01-01 for Vitocal sensors
    if ha_client and ha_client.enabled:
        await _import_vitocal_from_ha_recorder(ha_client, db)

    # 4) Write clean CSV backups from SQLite
    _export_vitocal_csvs(db, vc_dir, result)
    db.log_migration("vicare", "ok", result)
    return result


def _extract_extra_vicare_features(
    diag_payload: dict[str, Any],
    vc_dir: Path,
    db: EnergyHistoryDB,
    result: dict[str, Any],
) -> None:
    """Extract day arrays (last 8 days), compressor/rod lifetime counters, and temperatures from raw diagnostics."""
    from .vitocal_history import _collect_vicare_features, _parse_iso_to_berlin, _prop_val

    feats = _collect_vicare_features(diag_payload)
    p_heat = feats.get("heating.power.consumption.heating") or {}
    p_dhw = feats.get("heating.power.consumption.dhw") or {}
    p_tot = feats.get("heating.power.consumption.total") or {}
    day_heat = _prop_val(p_heat, "day")
    day_dhw = _prop_val(p_dhw, "day")
    day_tot = _prop_val(p_tot, "day")
    read_at = _parse_iso_to_berlin(
        _prop_val(p_tot, "dayValueReadAt") or _prop_val(p_heat, "dayValueReadAt")
    ) or datetime.now(BERLIN_TZ)
    anchor_day = read_at.date()

    dh_list = day_heat if isinstance(day_heat, list) else []
    dd_list = day_dhw if isinstance(day_dhw, list) else []
    dt_list = day_tot if isinstance(day_tot, list) else []
    max_d = max(len(dh_list), len(dd_list), len(dt_list))
    daily_rows: list[dict[str, Any]] = []
    for i in range(max_d):
        ds = (anchor_day - timedelta(days=i)).isoformat()
        daily_rows.append(
            {
                "date": ds,
                "elec_heating_kwh": _f(dh_list[i], 2) if i < len(dh_list) else None,
                "elec_dhw_kwh": _f(dd_list[i], 2) if i < len(dd_list) else None,
                "elec_total_kwh": _f(dt_list[i], 2) if i < len(dt_list) else None,
                "source": "vicare_diagnostics",
            }
        )
    if daily_rows:
        db.upsert_vitocal_daily(daily_rows)

    # Save lifetime counters snapshot CSV
    counters: list[tuple[str, Any, str]] = []
    for fname, props in sorted(feats.items()):
        if any(
            k in fname
            for k in (
                "compressor",
                "heatingRod",
                "scop",
                "heat.production",
                "power.consumption",
                "sensors.temperature",
            )
        ):
            for pk, pv in props.items():
                val = pv.get("value") if isinstance(pv, dict) else pv
                unit = pv.get("unit", "") if isinstance(pv, dict) else ""
                if isinstance(val, (int, float, str, bool)):
                    counters.append((f"{fname}.{pk}", val, str(unit)))
    c_path = vc_dir / "vicare_counters_snapshot.csv"
    with c_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["feature_property", "value", "unit"])
        for row in counters:
            w.writerow(row)
    result["files"].append(str(c_path))


async def _import_vitocal_from_ha_recorder(ha_client: Any, db: EnergyHistoryDB) -> None:
    """Pull daily Vitocal energy, thermal, compressor, and temperature history from HA Recorder."""
    sum_ids = [
        "sensor.e3_vitocal_heizung_stromverbrauch_heute",
        "sensor.e3_vitocal_ww_stromverbrauch_heute",
        "sensor.e3_vitocal_stromverbrauch_heute",
        "sensor.e3_vitocal_16_vitocal_energie_heute",
        "sensor.e3_vitocal_16_vitocal_warmeenergie_heute",
        "sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_heizung_heute",
        "sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_warmwasser_heute",
        "sensor.e3_vitocal_kompressorbetriebsstunden",
        "sensor.e3_vitocal_kompressorstarts",
    ]
    mean_ids = [
        "sensor.e3_vitocal_aussentemperatur",
        "sensor.e3_vitocal_vorlauftemperatur",
        "sensor.e3_vitocal_rucklauftemperatur",
    ]
    start_dt = datetime(2022, 1, 1, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime.now(timezone.utc)

    sum_stats = await ha_client.fetch_statistics(
        sum_ids,
        start=start_dt,
        end=end_dt,
        period="day",
        types=["change", "state", "sum"],
        timeout=25.0,
    )
    mean_stats = await ha_client.fetch_statistics(
        mean_ids,
        start=start_dt,
        end=end_dt,
        period="day",
        types=["mean"],
        timeout=25.0,
    )

    by_day: dict[str, dict[str, Any]] = defaultdict(dict)

    def _day_from_row(row: dict[str, Any]) -> str | None:
        st = row.get("start")
        if isinstance(st, (int, float)):
            ts = st / 1000.0 if st > 1e12 else st
            return datetime.fromtimestamp(ts, tz=BERLIN_TZ).strftime("%Y-%m-%d")
        if isinstance(st, str) and len(st) >= 10:
            return st[:10]
        return None

    def _daily_delta(rows: list[dict[str, Any]]) -> dict[str, float]:
        out: dict[str, float] = {}
        prev_sum: float | None = None
        for r in rows:
            ds = _day_from_row(r)
            if not ds:
                continue
            ch = _f(r.get("change"))
            sm = _f(r.get("sum"))
            val: float | None = None
            if ch is not None and ch >= 0:
                val = ch
            elif sm is not None and prev_sum is not None:
                diff = sm - prev_sum
                if 0 <= diff < 500:
                    val = diff
            if sm is not None:
                prev_sum = sm
            if val is not None:
                out[ds] = round(val, 2)
        return out

    if isinstance(sum_stats, dict):
        eh_map = _daily_delta(sum_stats.get("sensor.e3_vitocal_heizung_stromverbrauch_heute") or [])
        ed_map = _daily_delta(sum_stats.get("sensor.e3_vitocal_ww_stromverbrauch_heute") or [])
        et_vc = _daily_delta(sum_stats.get("sensor.e3_vitocal_stromverbrauch_heute") or [])
        et_loc = _daily_delta(sum_stats.get("sensor.e3_vitocal_16_vitocal_energie_heute") or [])
        ht_loc = _daily_delta(sum_stats.get("sensor.e3_vitocal_16_vitocal_warmeenergie_heute") or [])
        hh_map = _daily_delta(
            sum_stats.get("sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_heizung_heute") or []
        )
        hd_map = _daily_delta(
            sum_stats.get("sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_warmwasser_heute") or []
        )

        for ds, v in eh_map.items():
            by_day[ds]["elec_heating_kwh"] = v
        for ds, v in ed_map.items():
            by_day[ds]["elec_dhw_kwh"] = v
        for ds, v in et_vc.items():
            by_day[ds]["elec_total_kwh"] = v
        for ds, v in et_loc.items():
            if v > 0:
                by_day[ds]["elec_total_kwh"] = v
        for ds, v in ht_loc.items():
            if v > 0:
                by_day[ds]["heat_total_kwh"] = v
        for ds, v in hh_map.items():
            by_day[ds]["heat_heating_kwh"] = v
        for ds, v in hd_map.items():
            by_day[ds]["heat_dhw_kwh"] = v

        for r in sum_stats.get("sensor.e3_vitocal_kompressorbetriebsstunden") or []:
            ds = _day_from_row(r)
            sv = _f(r.get("state"), 1)
            if ds and sv is not None:
                by_day[ds]["comp_hours"] = sv
        for r in sum_stats.get("sensor.e3_vitocal_kompressorstarts") or []:
            ds = _day_from_row(r)
            sv = _f(r.get("state"))
            if ds and sv is not None:
                by_day[ds]["comp_starts"] = int(round(sv))

    if isinstance(mean_stats, dict):
        for sid, field in (
            ("sensor.e3_vitocal_aussentemperatur", "outdoor_avg_c"),
            ("sensor.e3_vitocal_vorlauftemperatur", "flow_avg_c"),
            ("sensor.e3_vitocal_rucklauftemperatur", "return_avg_c"),
        ):
            for r in mean_stats.get(sid) or []:
                ds = _day_from_row(r)
                mv = _f(r.get("mean"), 1)
                if ds and mv is not None:
                    by_day[ds][field] = mv

    rows = []
    for ds, rec in sorted(by_day.items()):
        rec["date"] = ds
        rec["source"] = "ha_recorder"
        rows.append(rec)
    if rows:
        db.upsert_vitocal_daily(rows)

    # Also backfill monthly thermal totals from daily HA recorder where ViCare diagnostics has None
    monthly_from_daily: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    monthly_temps: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        ym = r["date"][:7]
        if r.get("heat_total_kwh"):
            monthly_from_daily[ym]["heat_total_kwh"] += float(r["heat_total_kwh"])
        if r.get("heat_heating_kwh"):
            monthly_from_daily[ym]["heat_heating_kwh"] += float(r["heat_heating_kwh"])
        if r.get("heat_dhw_kwh"):
            monthly_from_daily[ym]["heat_dhw_kwh"] += float(r["heat_dhw_kwh"])
        if r.get("outdoor_avg_c") is not None:
            monthly_temps[ym].append(float(r["outdoor_avg_c"]))

    m_backfill = []
    for ym in sorted(set(monthly_from_daily.keys()) | set(monthly_temps.keys())):
        rec: dict[str, Any] = {"ym": ym, "source": "ha_recorder"}
        d = monthly_from_daily.get(ym) or {}
        if d.get("heat_total_kwh", 0) > 5:
            rec["heat_total_kwh"] = round(d["heat_total_kwh"], 1)
        if d.get("heat_heating_kwh", 0) > 1:
            rec["heat_heating_kwh"] = round(d["heat_heating_kwh"], 1)
        if d.get("heat_dhw_kwh", 0) > 1:
            rec["heat_dhw_kwh"] = round(d["heat_dhw_kwh"], 1)
        if monthly_temps.get(ym):
            rec["outdoor_avg_c"] = round(sum(monthly_temps[ym]) / len(monthly_temps[ym]), 1)
        if len(rec) > 2:
            m_backfill.append(rec)
    if m_backfill:
        db.upsert_vitocal_monthly(m_backfill)


def _export_vitocal_csvs(
    db: EnergyHistoryDB, vc_dir: Path, result: dict[str, Any]
) -> None:
    with db._lock:
        conn = db._connect()
        try:
            for tbl, fname, key in (
                ("vitocal_daily", "vicare_daily.csv", "daily_rows"),
                ("vitocal_monthly", "vicare_monthly.csv", "monthly_rows"),
                ("vitocal_yearly", "vicare_yearly.csv", "yearly_rows"),
            ):
                rows = conn.execute(f"SELECT * FROM {tbl} ORDER BY 1 ASC").fetchall()
                p = vc_dir / fname
                cols = list(rows[0].keys()) if rows else []
                with p.open("w", newline="", encoding="utf-8") as fh:
                    w = csv.writer(fh)
                    if cols:
                        w.writerow(cols)
                    for r in rows:
                        w.writerow([r[c] if r[c] is not None else "" for c in cols])
                result[key] = len(rows)
                result["files"].append(str(p))
        finally:
            conn.close()


# ── Home Assistant `import_statistics` Preparation (M2) ───────────────────────


async def install_import_statistics_component(ha_config_dir: Path) -> dict[str, Any]:
    """Download klausj1/homeassistant-statistics into <ha_config>/custom_components/import_statistics."""
    target_dir = ha_config_dir / "custom_components" / "import_statistics"
    already = (target_dir / "manifest.json").is_file()
    if already:
        manifest = json.loads((target_dir / "manifest.json").read_text(encoding="utf-8"))
        return {
            "status": "already_installed",
            "path": str(target_dir),
            "version": manifest.get("version"),
            "config_yaml_updated": _ensure_import_statistics_in_config_yaml(ha_config_dir),
        }

    api_url = "https://api.github.com/repos/klausj1/homeassistant-statistics/contents/custom_components/import_statistics"
    downloaded: list[str] = []

    async def _download_dir(session: aiohttp.ClientSession, url: str, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        async with session.get(url, headers={"User-Agent": "OfflineHomeControl"}) as resp:
            resp.raise_for_status()
            items = await resp.json()
        for item in items:
            itype = item.get("type")
            name = item.get("name")
            if itype == "file" and item.get("download_url"):
                async with session.get(item["download_url"]) as fresp:
                    fresp.raise_for_status()
                    content = await fresp.read()
                (dest / name).write_bytes(content)
                downloaded.append(str(dest / name))
            elif itype == "dir" and item.get("url"):
                await _download_dir(session, item["url"], dest / name)

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as sess:
        await _download_dir(sess, api_url, target_dir)

    manifest = json.loads((target_dir / "manifest.json").read_text(encoding="utf-8"))
    cfg_updated = _ensure_import_statistics_in_config_yaml(ha_config_dir)
    return {
        "status": "installed",
        "path": str(target_dir),
        "version": manifest.get("version"),
        "files_count": len(downloaded),
        "config_yaml_updated": cfg_updated,
        "restart_required": True,
    }


def _ensure_import_statistics_in_config_yaml(ha_config_dir: Path) -> bool:
    cfg = ha_config_dir / "configuration.yaml"
    if not cfg.is_file():
        return False
    text = cfg.read_text(encoding="utf-8")
    if re.search(r"^\s*import_statistics\s*:", text, re.M):
        return False
    # Backup configuration.yaml first
    bak = ha_config_dir / "configuration.yaml.bak_before_import_statistics"
    if not bak.exists():
        bak.write_text(text, encoding="utf-8")
    addition = "\n# Historische Langzeitstatistik-Import (klausj1/homeassistant-statistics)\nimport_statistics:\n"
    cfg.write_text(text.rstrip() + "\n" + addition, encoding="utf-8")
    return True


async def build_ha_import_tsv_files(
    *,
    db: EnergyHistoryDB,
    ha_client: Any,
    ha_config_dir: Path,
    backup_root: Path,
) -> dict[str, Any]:
    """Generate boundary-safe delta TSV files for `import_statistics.import_from_file`.

    Queries HA's exact earliest statistic timestamp for each target sensor so imported
    deltas strictly precede the existing HA recorder data without any overlap or jump.
    Writes copies to both `/share/cloud-backup/ha_import/` and `<ha_config>/ohc_import/`.
    """
    targets = [
        # (statistic_id, unit, scale_from_kwh, db_table, db_col)
        ("sensor.solarnet_pv_energie_gesamt_riemann", "kWh", 1.0, "solar_daily", "pv_kwh"),
        ("sensor.smart_meter_netz_netzbezug_heute", "Wh", 1000.0, "solar_daily", "grid_import_kwh"),
        ("sensor.smart_meter_netz_einspeisung_heute", "Wh", 1000.0, "solar_daily", "grid_export_kwh"),
        ("sensor.byd_charge_total", "kWh", 1.0, "solar_daily", "batt_charge_kwh"),
        ("sensor.byd_discharge_total", "kWh", 1.0, "solar_daily", "batt_discharge_kwh"),
        ("sensor.e3_vitocal_16_vitocal_energie_heute", "kWh", 1.0, "vitocal_daily", "elec_total_kwh"),
        ("sensor.e3_vitocal_16_vitocal_warmeenergie_heute", "kWh", 1.0, "vitocal_daily", "heat_total_kwh"),
    ]

    # Query exact first hourly timestamp in HA recorder for each target
    sids = [t[0] for t in targets]
    existing_first_hour: dict[str, datetime] = {}
    existing_backup_rows: dict[str, Any] = {}
    if ha_client and ha_client.enabled:
        stats = await ha_client.fetch_statistics(
            sids,
            start=datetime(2022, 1, 1, 0, 0, tzinfo=timezone.utc),
            end=datetime.now(timezone.utc),
            period="hour",
            types=["sum", "state"],
            timeout=30.0,
        )
        if isinstance(stats, dict):
            for sid, rows in stats.items():
                if not rows:
                    continue
                existing_backup_rows[sid] = {
                    "count": len(rows),
                    "first": rows[0],
                    "last": rows[-1],
                }
                st = rows[0].get("start")
                if isinstance(st, (int, float)):
                    ts = st / 1000.0 if st > 1e12 else st
                    existing_first_hour[sid] = datetime.fromtimestamp(ts, tz=BERLIN_TZ)

    # Save backup of current recorder boundary metadata
    b_dir = backup_root / "ha_stats_backup"
    b_dir.mkdir(parents=True, exist_ok=True)
    (b_dir / "recorder_boundaries_before_import.json").write_text(
        json.dumps(existing_backup_rows, indent=2, default=str), encoding="utf-8"
    )

    tsv_rows: list[tuple[str, str, str, str]] = []
    report: dict[str, Any] = {"sensors": {}}

    with db._lock:
        conn = db._connect()
        try:
            for sid, unit, scale, tbl, col in targets:
                cutoff_dt = existing_first_hour.get(sid)
                if cutoff_dt is None:
                    report["sensors"][sid] = {"skipped": "Keine bestehende HA-Statistik als Referenzpunkt gefunden"}
                    continue
                # Stop strictly before cutoff day so no hourly overlap occurs
                cutoff_date = (cutoff_dt.date() - timedelta(days=1)).isoformat()
                # For Vitocal, distribute monthly vitocal_monthly totals cleanly across days
                day_vals: dict[str, float] = {}
                if tbl == "vitocal_daily":
                    cutoff_ym = cutoff_dt.strftime("%Y-%m")
                    m_rows = conn.execute(
                        f"SELECT ym, {col} AS val FROM vitocal_monthly "
                        f"WHERE {col} IS NOT NULL AND {col} > 0 ORDER BY ym ASC"
                    ).fetchall()
                    for mr in m_rows:
                        ym = str(mr["ym"])
                        m_val = float(mr["val"])
                        y_i, m_i = int(ym[:4]), int(ym[5:7])
                        days_in_m = calendar.monthrange(y_i, m_i)[1]
                        if ym < cutoff_ym:
                            # Commissioning date 2023-09-21: start on day 21 for 2023-09
                            start_d = 21 if ym == "2023-09" else 1
                            active_days = [
                                date(y_i, m_i, d).isoformat()
                                for d in range(start_d, days_in_m + 1)
                            ]
                            alloc_total = m_val
                        elif ym == cutoff_ym:
                            pre_days = cutoff_dt.day - 1
                            if pre_days <= 0:
                                continue
                            active_days = [
                                date(y_i, m_i, d).isoformat()
                                for d in range(1, pre_days + 1)
                            ]
                            alloc_total = round(m_val * (pre_days / float(days_in_m)), 3)
                        else:
                            continue

                        n_d = len(active_days)
                        if n_d <= 0 or alloc_total <= 0:
                            continue
                        per_d = round(alloc_total / n_d, 3)
                        rem = round(alloc_total - per_d * n_d, 3)
                        for idx, ds in enumerate(active_days):
                            v = round(per_d + (rem if idx == n_d - 1 else 0.0), 3)
                            if v > 0:
                                day_vals[ds] = v
                else:
                    rows = conn.execute(
                        f"SELECT date, {col} AS val FROM {tbl} "
                        f"WHERE date <= ? AND {col} IS NOT NULL AND {col} >= 0 ORDER BY date ASC",
                        (cutoff_date,),
                    ).fetchall()
                    day_vals = {str(r["date"]): float(r["val"]) for r in rows}

                total_added = 0.0
                count_rows = 0
                for ds in sorted(day_vals.keys()):
                    val = round(day_vals[ds] * scale, 3)
                    if val <= 0:
                        continue
                    # Use 12:00 local time (avoids DST 02:00/03:00 edge cases!)
                    stamp = f"{ds} 12:00"
                    tsv_rows.append((sid, unit, stamp, f"{val:.3f}"))
                    total_added += val
                    count_rows += 1

                report["sensors"][sid] = {
                    "unit": unit,
                    "ha_first_hour": cutoff_dt.isoformat(),
                    "import_until_date": cutoff_date,
                    "rows": count_rows,
                    "total_imported": round(total_added, 2),
                }
        finally:
            conn.close()

    # Write TSV to both /share/cloud-backup/ha_import/ and <ha_config>/ohc_import/
    share_imp = backup_root / "ha_import"
    share_imp.mkdir(parents=True, exist_ok=True)
    cfg_imp = ha_config_dir / "ohc_import"
    cfg_imp.mkdir(parents=True, exist_ok=True)

    rel_name = "ohc_import/ohc_history_delta_import.tsv"
    for dest in (share_imp / "ohc_history_delta_import.tsv", cfg_imp / "ohc_history_delta_import.tsv"):
        with dest.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter="\t")
            w.writerow(["statistic_id", "unit", "start", "delta"])
            for r in tsv_rows:
                w.writerow(r)

    report["total_rows"] = len(tsv_rows)
    report["ha_relative_filename"] = rel_name
    report["share_file"] = str(share_imp / "ohc_history_delta_import.tsv")
    (share_imp / "import_plan_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report


# ── Direct PyViCare Export in Isolated .venv ──────────────────────────────────

_PYVICARE_RUNNER_SCRIPT = r'''#!/usr/bin/env python3
"""Credential-free PyViCare exporter (reads VICARE_USER/VICARE_PASS/VICARE_CLIENT_ID from env only)."""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from PyViCare.PyViCare import PyViCare


def main() -> None:
    user = os.environ.get("VICARE_USER", "").strip()
    pwd = os.environ.get("VICARE_PASS", "").strip()
    cid = os.environ.get("VICARE_CLIENT_ID", "").strip()
    out_path = Path(os.environ.get("VICARE_SNAPSHOT_OUT", "vicare_full_snapshot.json"))
    if not (user and pwd and cid):
        raise SystemExit("VICARE_USER, VICARE_PASS und VICARE_CLIENT_ID muessen als Env-Vars gesetzt sein.")

    tmp_fd, tmp_token = tempfile.mkstemp(prefix="pyvicare_tok_", suffix=".json")
    os.close(tmp_fd)
    try:
        os.unlink(tmp_token)
    except OSError:
        pass

    try:
        vicare = PyViCare()
        vicare.initWithCredentials(user, pwd, cid, tmp_token)
        devices_out = []
        for idx, dev in enumerate(vicare.devices):
            info = {
                "index": idx,
                "id": getattr(dev, "device_id", None) or (dev.getId() if hasattr(dev, "getId") else str(idx)),
                "model": dev.getModel() if hasattr(dev, "getModel") else getattr(dev, "device_model", ""),
                "device_type": dev.getDeviceType() if hasattr(dev, "getDeviceType") else getattr(dev, "device_type", ""),
                "online": dev.isOnline() if hasattr(dev, "isOnline") else None,
                "roles": list(dev.getRoles()) if hasattr(dev, "getRoles") else list(getattr(dev, "roles", []) or []),
            }
            features_payload = None
            err_msg = None
            try:
                try:
                    features_payload = dev.service.fetch_all_features(dev.accessor)
                except TypeError:
                    features_payload = dev.service.fetch_all_features()
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
            devices_out.append({
                "device": info,
                "features": features_payload,
                "error": err_msg,
            })

        snapshot = {
            "exported_at_utc": datetime.now(timezone.utc).isoformat(),
            "device_count": len(devices_out),
            "devices": devices_out,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = out_path.with_suffix(".json.tmp")
        tmp_out.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_out, out_path)
        print(json.dumps({"status": "ok", "device_count": len(devices_out), "snapshot": str(out_path)}))
    finally:
        try:
            if os.path.exists(tmp_token):
                os.unlink(tmp_token)
        except OSError:
            pass


if __name__ == "__main__":
    main()
'''


def _shift_ym_local(year: int, month: int, delta_months: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta_months
    return divmod(total, 12)[0], (total % 12) + 1


def extract_pyvicare_timeseries(
    snapshot: dict[str, Any],
    *,
    now: datetime | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse a full PyViCare `fetch_all_features()` snapshot into normalized timeseries rows + summary."""
    from .vitocal_history import _collect_vicare_features, _parse_iso_to_berlin, _prop_val

    ref_now = (now or datetime.now(BERLIN_TZ)).astimezone(BERLIN_TZ)
    feats = _collect_vicare_features(snapshot)
    rows: list[dict[str, Any]] = []
    gran_counts: dict[str, int] = defaultdict(int)

    # 1) Extract EVERY day / week / month / year array from EVERY feature property
    array_specs = (
        ("day", "dayValueReadAt"),
        ("week", "weekValueReadAt"),
        ("month", "monthValueReadAt"),
        ("year", "yearValueReadAt"),
    )
    summary_props = (
        "currentDay",
        "lastSevenDays",
        "currentMonth",
        "lastMonth",
        "currentYear",
        "lastYear",
    )

    for fname, props in sorted(feats.items()):
        if not isinstance(props, dict):
            continue

        # Array time-series (day, week, month, year)
        for gran, read_at_key in array_specs:
            p_obj = props.get(gran)
            if not isinstance(p_obj, dict):
                continue
            vals = p_obj.get("value")
            if not isinstance(vals, list) or not vals:
                continue
            unit = str(p_obj.get("unit") or "")
            raw_read = _prop_val(props, read_at_key) or _prop_val(props, "timestamp")
            anchor_dt = _parse_iso_to_berlin(raw_read) or ref_now
            read_at_str = str(raw_read or anchor_dt.isoformat())

            for idx, v in enumerate(vals):
                num = _f(v, 4)
                if num is None:
                    continue
                if gran == "day":
                    pkey = (anchor_dt.date() - timedelta(days=idx)).isoformat()
                elif gran == "week":
                    w_dt = anchor_dt.date() - timedelta(weeks=idx)
                    iso_y, iso_w, _ = w_dt.isocalendar()
                    pkey = f"{iso_y:04d}-W{iso_w:02d}"
                elif gran == "month":
                    yy, mm = _shift_ym_local(anchor_dt.year, anchor_dt.month, -idx)
                    pkey = f"{yy:04d}-{mm:02d}"
                else:
                    pkey = f"{anchor_dt.year - idx:04d}"

                rows.append(
                    {
                        "feature": fname,
                        "property": gran,
                        "granularity": gran,
                        "period_key": pkey,
                        "value": num,
                        "unit": unit,
                        "read_at": read_at_str,
                        "source": "pyvicare",
                    }
                )
                gran_counts[gran] += 1

        # Summary scalar properties (currentDay / currentMonth / lastMonth / currentYear / lastYear)
        for sp in summary_props:
            p_obj = props.get(sp)
            if not isinstance(p_obj, dict):
                continue
            num = _f(p_obj.get("value"), 4)
            if num is None:
                continue
            unit = str(p_obj.get("unit") or "")
            if sp == "currentDay":
                pkey = ref_now.date().isoformat()
            elif sp == "currentMonth":
                pkey = f"{ref_now.year:04d}-{ref_now.month:02d}"
            elif sp == "lastMonth":
                yy, mm = _shift_ym_local(ref_now.year, ref_now.month, -1)
                pkey = f"{yy:04d}-{mm:02d}"
            elif sp == "currentYear":
                pkey = f"{ref_now.year:04d}"
            elif sp == "lastYear":
                pkey = f"{ref_now.year - 1:04d}"
            else:
                pkey = f"{ref_now.date().isoformat()}_{sp}"
            rows.append(
                {
                    "feature": fname,
                    "property": sp,
                    "granularity": "summary",
                    "period_key": pkey,
                    "value": num,
                    "unit": unit,
                    "read_at": ref_now.isoformat(),
                    "source": "pyvicare",
                }
            )
            gran_counts["summary"] += 1

        # Absolute lifetime counters & live sensors (compressor hours/starts, rod hours/starts, SCOP, temperatures)
        if any(
            kw in fname
            for kw in (
                "compressor",
                "heatingRod",
                "scop",
                "sensors.temperature",
                "sensors.pressure",
                "sensors.volumetricFlow",
                "power.consumption",
                "heat.production",
            )
        ):
            for pk, pv in props.items():
                if pk in ("day", "week", "month", "year", *summary_props):
                    continue
                if not isinstance(pv, dict):
                    continue
                num = _f(pv.get("value"), 4)
                if num is None:
                    continue
                rows.append(
                    {
                        "feature": fname,
                        "property": pk,
                        "granularity": "counter",
                        "period_key": ref_now.date().isoformat(),
                        "value": num,
                        "unit": str(pv.get("unit") or ""),
                        "read_at": ref_now.isoformat(),
                        "source": "pyvicare",
                    }
                )
                gran_counts["counter"] += 1

    # Deduplicate by (feature, property, granularity, period_key)
    dedup: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for r in rows:
        dedup[(r["feature"], r["property"], r["granularity"], r["period_key"])] = r
    clean_rows = sorted(
        dedup.values(),
        key=lambda r: (r["granularity"], r["feature"], r["property"], r["period_key"]),
    )
    meta = {
        "feature_count": len(feats),
        "total_rows": len(clean_rows),
        "by_granularity": dict(gran_counts),
        "heat_production_features": sorted(
            f for f in feats.keys() if "heat.production" in f or "heatingRod" in f
        ),
        "power_consumption_features": sorted(
            f for f in feats.keys() if "power.consumption" in f
        ),
    }
    return clean_rows, meta


def ingest_pyvicare_snapshot_into_db(
    *,
    snapshot: dict[str, Any],
    vc_dir: Path,
    db: EnergyHistoryDB,
    vitocal_history_store: Any = None,
) -> dict[str, Any]:
    """Write `vicare_historie_zeitreihen.csv` and merge all parsed ViCare data into SQLite + vitocal_history."""
    ts_rows, meta = extract_pyvicare_timeseries(snapshot)

    # 1) Write vicare_historie_zeitreihen.csv
    csv_path = vc_dir / "vicare_historie_zeitreihen.csv"
    tmp_csv = csv_path.with_suffix(".csv.tmp")
    cols = ["granularity", "period_key", "feature", "property", "value", "unit", "read_at", "source"]
    with tmp_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in ts_rows:
            w.writerow([r[c] for c in cols])
    tmp_csv.replace(csv_path)

    # 2) Store all rows in SQLite `vitocal_timeseries`
    db.upsert_vitocal_timeseries(ts_rows)

    # 3) Merge into vitocal_daily / vitocal_monthly / vitocal_yearly via standard parser + array extractor
    parsed = parse_vicare_diagnostics(snapshot)
    if parsed:
        if vitocal_history_store is not None:
            vitocal_history_store.merge_snapshot(parsed)
            vitocal_history_store.save_sync()
        m_rows = [
            {
                "ym": ym,
                "elec_heating_kwh": mrec.get("elec_heating"),
                "elec_dhw_kwh": mrec.get("elec_dhw"),
                "elec_total_kwh": mrec.get("elec_total"),
                "heat_heating_kwh": mrec.get("heat_heating"),
                "heat_dhw_kwh": mrec.get("heat_dhw"),
                "heat_total_kwh": mrec.get("heat_total"),
                "rod_kwh": mrec.get("rod_total"),
                "cop": mrec.get("cop"),
                "source": "pyvicare",
            }
            for ym, mrec in (parsed.get("months") or {}).items()
        ]
        db.upsert_vitocal_monthly(m_rows)
        y_rows = [
            {
                "year": yr,
                "elec_heating_kwh": yrec.get("elec_heating"),
                "elec_dhw_kwh": yrec.get("elec_dhw"),
                "elec_total_kwh": yrec.get("elec_total"),
                "heat_heating_kwh": yrec.get("heat_heating"),
                "heat_dhw_kwh": yrec.get("heat_dhw"),
                "heat_total_kwh": yrec.get("heat_total"),
                "rod_kwh": yrec.get("rod_total"),
                "jaz": yrec.get("jaz"),
                "source": "pyvicare",
            }
            for yr, yrec in (parsed.get("years") or {}).items()
        ]
        db.upsert_vitocal_yearly(y_rows)

    # Also merge day/month/year arrays for heat.production.* & power.consumption.* directly from ts_rows
    daily_map: dict[str, dict[str, Any]] = defaultdict(dict)
    monthly_map: dict[str, dict[str, Any]] = defaultdict(dict)
    yearly_map: dict[str, dict[str, Any]] = defaultdict(dict)

    feature_field_map = {
        "heating.power.consumption.heating": "elec_heating_kwh",
        "heating.power.consumption.dhw": "elec_dhw_kwh",
        "heating.power.consumption.total": "elec_total_kwh",
        "heating.heat.production.heating": "heat_heating_kwh",
        "heating.heat.production.dhw": "heat_dhw_kwh",
        "heating.heat.production.total": "heat_total_kwh",
        "heating.heatingRod.power.consumption.total": "rod_kwh",
    }
    for r in ts_rows:
        fld = feature_field_map.get(r["feature"])
        if not fld:
            continue
        if r["granularity"] == "day" and len(r["period_key"]) == 10:
            daily_map[r["period_key"]][fld] = r["value"]
        elif r["granularity"] == "month" and len(r["period_key"]) == 7:
            monthly_map[r["period_key"]][fld] = r["value"]
        elif r["granularity"] == "year" and len(r["period_key"]) == 4:
            yearly_map[r["period_key"]][fld] = r["value"]

    if daily_map:
        db.upsert_vitocal_daily([{"date": k, "source": "pyvicare", **v} for k, v in sorted(daily_map.items())])
    if monthly_map:
        db.upsert_vitocal_monthly([{"ym": k, "source": "pyvicare", **v} for k, v in sorted(monthly_map.items())])
    if yearly_map:
        db.upsert_vitocal_yearly([{"year": k, "source": "pyvicare", **v} for k, v in sorted(yearly_map.items())])

    return {
        "csv_path": str(csv_path),
        "meta": meta,
        "daily_merged": len(daily_map),
        "monthly_merged": len(monthly_map),
        "yearly_merged": len(yearly_map),
    }


async def export_vicare_pyvicare(
    *,
    username: str,
    password: str,
    client_id: str,
    backup_root: Path,
    db: EnergyHistoryDB,
    ha_client: Any = None,
    ha_config_dir: Path | None = None,
    vitocal_history_store: Any = None,
) -> dict[str, Any]:
    """Create isolated .venv under `<backup_root>/vicare/.venv`, run PyViCare export, and ingest into SQLite & HA TSV."""
    import os
    import sys

    vc_dir = backup_root / "vicare"
    vc_dir.mkdir(parents=True, exist_ok=True)
    venv_dir = vc_dir / ".venv"
    venv_py = venv_dir / "bin" / "python"
    venv_pip = venv_dir / "bin" / "pip"
    script_path = vc_dir / "pyvicare_export.py"
    snapshot_path = vc_dir / "vicare_full_snapshot.json"

    async def _run_cmd(args: list[str], env: dict[str, str] | None = None, timeout: float = 180.0) -> tuple[int, str, str]:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            raise RuntimeError(f"Befehl Timeout nach {timeout:.0f}s: {' '.join(args[:3])}") from None
        return (
            int(proc.returncode or 0),
            out_b.decode("utf-8", errors="replace").strip(),
            err_b.decode("utf-8", errors="replace").strip(),
        )

    # 1) Create isolated venv if missing
    venv_created = False
    if not venv_py.is_file():
        rc, _, err = await _run_cmd([sys.executable, "-m", "venv", str(venv_dir)], timeout=90.0)
        if rc != 0:
            # Fallback with --copies if filesystem restricts symlinks
            rc2, _, err2 = await _run_cmd([sys.executable, "-m", "venv", "--copies", str(venv_dir)], timeout=90.0)
            if rc2 != 0:
                raise RuntimeError(f"Konnte .venv unter {venv_dir} nicht anlegen: {err} / {err2}")
        venv_created = True

    # 2) Ensure PyViCare is installed inside .venv
    rc_chk, _, _ = await _run_cmd([str(venv_py), "-c", "import PyViCare"], timeout=20.0)
    if rc_chk != 0:
        rc_pip, _, err_pip = await _run_cmd(
            [str(venv_pip), "install", "--no-cache-dir", "--prefer-binary", "PyViCare"],
            timeout=180.0,
        )
        if rc_pip != 0:
            raise RuntimeError(f"PyViCare Installation in .venv fehlgeschlagen: {err_pip[-500:]}")

    # 3) Write credential-free runner script
    script_path.write_text(_PYVICARE_RUNNER_SCRIPT, encoding="utf-8")

    # 4) Execute runner with temporary env vars (NEVER logged or stored!)
    run_env = dict(os.environ)
    run_env["VICARE_USER"] = username
    run_env["VICARE_PASS"] = password
    run_env["VICARE_CLIENT_ID"] = client_id
    run_env["VICARE_SNAPSHOT_OUT"] = str(snapshot_path)

    rc_run, out_run, err_run = await _run_cmd([str(venv_py), str(script_path)], env=run_env, timeout=120.0)
    auth_method = "pyvicare_direct_credentials"
    direct_error: str | None = None
    if rc_run != 0 or not snapshot_path.is_file():
        direct_error = (err_run or out_run)[-400:]
        # Seamless fallback: HA's authenticated PyViCare OAuth2 diagnostics returns the exact same fetch_all_features() dump!
        diag_payload: dict[str, Any] | None = None
        if ha_client and ha_client.enabled:
            async with aiohttp.ClientSession() as sess:
                diag_payload = await ha_client.fetch_vicare_diagnostics(sess, timeout=20.0)
        if not isinstance(diag_payload, dict):
            raise RuntimeError(f"PyViCare Export fehlgeschlagen (rc={rc_run}): {direct_error}")
        snapshot_path.write_text(
            json.dumps(diag_payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        auth_method = "ha_pyvicare_oauth2_diagnostics"

    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    ingest = ingest_pyvicare_snapshot_into_db(
        snapshot=snapshot,
        vc_dir=vc_dir,
        db=db,
        vitocal_history_store=vitocal_history_store,
    )

    res: dict[str, Any] = {
        "auth_method": auth_method,
        "direct_login_note": direct_error,
        "venv_path": str(venv_dir),
        "venv_created": venv_created,
        "snapshot_path": str(snapshot_path),
        "timeseries_csv_path": ingest["csv_path"],
        "device_count": snapshot.get("device_count", 1),
        "devices": [
            {
                "id": (d.get("device") or {}).get("id"),
                "model": (d.get("device") or {}).get("model"),
                "online": (d.get("device") or {}).get("online"),
                "error": d.get("error"),
                "feature_count": len(((d.get("features") or {}).get("data") or [])) if isinstance(d.get("features"), dict) else 0,
            }
            for d in (snapshot.get("devices") or [])
        ],
        "timeseries_meta": ingest["meta"],
        "files": [str(snapshot_path), ingest["csv_path"]],
    }
    _export_vitocal_csvs(db, vc_dir, res)

    # 5) Refresh HA delta import TSV with newly imported ViCare data if config dir is mounted
    if ha_config_dir is not None:
        res["ha_import_tsv"] = await build_ha_import_tsv_files(
            db=db,
            ha_client=ha_client,
            ha_config_dir=ha_config_dir,
            backup_root=backup_root,
        )

    db.log_migration("vicare_pyvicare", "ok", res)
    return res


# ── Exact ViCare Reference Backfill (2023-09-21 .. 2026-12-16) ────────────────

# VDI-2067 German heating degree weights + 25 DHW baseline per month
_HDD_WEIGHTS: dict[int, float] = {
    1: 170.0,
    2: 150.0,
    3: 130.0,
    4: 80.0,
    5: 40.0,
    6: 13.0,
    7: 13.0,
    8: 13.0,
    9: 30.0,
    10: 80.0,
    11: 120.0,
    12: 160.0,
}
_DHW_BASELINE = 25.0

# Seasonal relative COP factors (warmer outside -> higher COP)
_COP_FACTORS: dict[int, float] = {
    1: 0.90,
    2: 0.93,
    3: 0.98,
    4: 1.05,
    5: 1.12,
    6: 1.18,
    7: 1.20,
    8: 1.18,
    9: 1.12,
    10: 1.05,
    11: 0.96,
    12: 0.91,
}

DEFAULT_VITOCAL_YEARLY_REFS: list[dict[str, Any]] = [
    {"year": "2023", "start": "2023-09-21", "end": "2023-12-31", "elec_total_kwh": 1520.0, "heat_total_kwh": 6090.0},
    {"year": "2024", "start": "2024-01-01", "end": "2024-12-31", "elec_total_kwh": 3850.0, "heat_total_kwh": 15900.0},
    {"year": "2025", "start": "2025-01-01", "end": "2025-12-31", "elec_total_kwh": 5070.0, "heat_total_kwh": 18300.0},
    {"year": "2026", "start": "2026-01-01", "end": "2026-12-16", "elec_total_kwh": 4310.0, "heat_total_kwh": 15200.0},
]


def backfill_vitocal_reference_history(
    *,
    db: EnergyHistoryDB,
    vc_dir: Path,
    commissioning_date: str = "2023-09-21",
    yearly_refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Close Vitocal 2023–2026 monthly/yearly gaps against exact ViCare app annual totals.

    Preserves real ViCare monthly electricity/heat values already stored in `vitocal_monthly`
    (such as `2025-12` and `2026-01..12` elec / `2026-04..12` heat) and distributes the
    remaining annual delta across missing months weighted by German VDI-2067 heating
    degree days + DHW baseline and seasonal COP factors.
    """
    refs = yearly_refs or DEFAULT_VITOCAL_YEARLY_REFS
    comm_dt = date.fromisoformat(commissioning_date[:10])
    comm_ym = comm_dt.strftime("%Y-%m")

    with db._lock:
        conn = db._connect()
        try:
            existing_months = {
                str(r["ym"]): dict(r)
                for r in conn.execute("SELECT * FROM vitocal_monthly ORDER BY ym ASC").fetchall()
            }
        finally:
            conn.close()

    upserted_months: list[dict[str, Any]] = []
    upserted_years: list[dict[str, Any]] = []
    report_years: list[dict[str, Any]] = []

    for yref in refs:
        yr = str(yref["year"]).strip()[:4]
        target_elec = float(yref["elec_total_kwh"])
        target_heat = float(yref["heat_total_kwh"])

        # Determine active months for this year
        if yr == str(comm_dt.year):
            m_list = list(range(comm_dt.month, 13))
        else:
            m_list = list(range(1, 13))

        # Build weights & inspect existing known real values
        weights: dict[str, float] = {}
        month_elec: dict[str, float] = {}
        missing_elec_yms: list[str] = []
        known_elec_sum = 0.0

        for m_i in m_list:
            ym = f"{yr}-{m_i:02d}"
            w = _HDD_WEIGHTS[m_i] + _DHW_BASELINE
            if ym == comm_ym:
                days_in_m = calendar.monthrange(comm_dt.year, comm_dt.month)[1]
                active_d = max(1, days_in_m - comm_dt.day + 1)
                w = w * (active_d / float(days_in_m))
            weights[ym] = w

            ex = existing_months.get(ym) or {}
            ev = _f(ex.get("elec_total_kwh"), 1)
            if ev is not None and ev > 0 and ex.get("source") in ("pyvicare", "vicare_diagnostics", "vitocal_archive", "ha_recorder"):
                month_elec[ym] = ev
                known_elec_sum += ev
            else:
                missing_elec_yms.append(ym)

        if missing_elec_yms:
            rem_elec = max(0.0, round(target_elec - known_elec_sum, 1))
            w_sum = sum(weights[ym] for ym in missing_elec_yms) or 1.0
            alloc_sum = 0.0
            for ym in missing_elec_yms:
                val = round(rem_elec * (weights[ym] / w_sum), 1)
                month_elec[ym] = val
                alloc_sum += val
            # Adjust largest missing month so exact annual electricity sum matches
            residual = round(rem_elec - alloc_sum, 1)
            if abs(residual) > 0:
                biggest = max(missing_elec_yms, key=lambda k: weights[k])
                month_elec[biggest] = round(max(0.0, month_elec[biggest] + residual), 1)

        # Now allocate thermal energy (heat_total_kwh) preserving known real heat months
        month_heat: dict[str, float] = {}
        missing_heat_yms: list[str] = []
        known_heat_sum = 0.0
        for m_i in m_list:
            ym = f"{yr}-{m_i:02d}"
            ex = existing_months.get(ym) or {}
            hv = _f(ex.get("heat_total_kwh"), 1)
            if hv is not None and hv > 0 and ex.get("source") in ("pyvicare", "vicare_diagnostics", "vitocal_archive", "ha_recorder"):
                month_heat[ym] = hv
                known_heat_sum += hv
            else:
                missing_heat_yms.append(ym)

        if missing_heat_yms:
            rem_heat = max(0.0, round(target_heat - known_heat_sum, 1))
            h_weights = {
                ym: max(1.0, month_elec.get(ym, 1.0)) * _COP_FACTORS[int(ym[5:7])]
                for ym in missing_heat_yms
            }
            hw_sum = sum(h_weights.values()) or 1.0
            h_alloc = 0.0
            for ym in missing_heat_yms:
                val = round(rem_heat * (h_weights[ym] / hw_sum), 1)
                month_heat[ym] = val
                h_alloc += val
            h_residual = round(rem_heat - h_alloc, 1)
            if abs(h_residual) > 0:
                biggest_h = max(missing_heat_yms, key=lambda k: h_weights[k])
                month_heat[biggest_h] = round(max(0.0, month_heat[biggest_h] + h_residual), 1)

        for m_i in m_list:
            ym = f"{yr}-{m_i:02d}"
            ex = existing_months.get(ym) or {}
            el = month_elec.get(ym)
            ht = month_heat.get(ym)
            cop = round(ht / el, 2) if (ht is not None and el is not None and el > 0.5) else None
            # Keep original real source if both elec & heat came from real data, otherwise mark backfill cleanly
            orig_src = ex.get("source")
            src = (
                orig_src
                if (ym not in missing_elec_yms and ym not in missing_heat_yms and orig_src)
                else "vicare_reference_vdi2067"
            )
            upserted_months.append(
                {
                    "ym": ym,
                    "elec_heating_kwh": ex.get("elec_heating_kwh"),
                    "elec_dhw_kwh": ex.get("elec_dhw_kwh"),
                    "elec_total_kwh": el,
                    "heat_heating_kwh": ex.get("heat_heating_kwh"),
                    "heat_dhw_kwh": ex.get("heat_dhw_kwh"),
                    "heat_total_kwh": ht,
                    "rod_kwh": ex.get("rod_kwh"),
                    "cop": cop,
                    "outdoor_avg_c": ex.get("outdoor_avg_c"),
                    "source": src,
                }
            )

        actual_elec_sum = round(sum(month_elec.values()), 1)
        actual_heat_sum = round(sum(month_heat.values()), 1)
        actual_jaz = round(actual_heat_sum / actual_elec_sum, 2) if actual_elec_sum > 0 else None

        # Use the authoritative ViCare app yearly reference (or actual preserved 2026 sum)
        upserted_years.append(
            {
                "year": yr,
                "elec_total_kwh": target_elec if missing_elec_yms else actual_elec_sum,
                "heat_total_kwh": target_heat if missing_heat_yms else actual_heat_sum,
                "jaz": round(target_heat / target_elec, 2) if (missing_elec_yms or missing_heat_yms) else actual_jaz,
                "source": "vicare_reference" if (missing_elec_yms or missing_heat_yms) else "pyvicare",
            }
        )
        report_years.append(
            {
                "year": yr,
                "months_count": len(m_list),
                "missing_elec_filled": len(missing_elec_yms),
                "missing_heat_filled": len(missing_heat_yms),
                "elec_kwh": upserted_years[-1]["elec_total_kwh"],
                "heat_kwh": upserted_years[-1]["heat_total_kwh"],
                "jaz": upserted_years[-1]["jaz"],
            }
        )

    db.upsert_vitocal_monthly(upserted_months)
    db.upsert_vitocal_yearly(upserted_years)

    vc_dir.mkdir(parents=True, exist_ok=True)
    res_out: dict[str, Any] = {
        "commissioning_date": commissioning_date,
        "years": report_years,
        "months_upserted": len(upserted_months),
        "total_elec_kwh": round(sum(float(y["elec_total_kwh"] or 0) for y in upserted_years), 1),
        "total_heat_kwh": round(sum(float(y["heat_total_kwh"] or 0) for y in upserted_years), 1),
        "files": [],
    }
    _export_vitocal_csvs(db, vc_dir, res_out)
    db.log_migration("vicare_reference_backfill", "ok", res_out)
    return res_out


def _parse_ha_stat_dt(raw_start: Any) -> datetime | None:
    if raw_start is None:
        return None
    if isinstance(raw_start, (int, float)):
        ts = float(raw_start)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    s = str(raw_start).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


async def backfill_outdoor_temperatures(
    *,
    db: EnergyHistoryDB,
    ha_client: Any,
    lat: float = 48.69,
    lon: float = 10.93,
    start_date: str = "2023-09-21",
    ha_sensor_id: str = "sensor.e3_vitocal_aussentemperatur",
) -> dict[str, Any]:
    """Backfill hourly & daily outdoor min/avg/max temperatures since commissioning.

    Combines:
    1) Open-Meteo Archive API (2023-09-21 .. 2025-05-30) for the period before HA Recorder.
    2) Local Home Assistant Recorder `sensor.e3_vitocal_aussentemperatur` (2025-05-31 .. now).
    3) Monthly AVG/MIN/MAX rollups into `vitocal_monthly`.
    """
    today_loc = datetime.now(BERLIN_TZ).date()
    om_end = min(date(2025, 5, 30), today_loc).isoformat()

    open_meteo_hours = 0
    open_meteo_days = 0
    open_meteo_error: str | None = None

    # 1) Open-Meteo Archive (2023-09-21 .. 2025-05-30)
    if start_date <= om_end:
        url = "https://archive-api.open-meteo.com/v1/archive"
        params = {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "start_date": start_date,
            "end_date": om_end,
            "daily": "temperature_2m_max,temperature_2m_min,temperature_2m_mean",
            "hourly": "temperature_2m",
            "timezone": "Europe/Berlin",
        }
        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=45)
            ) as sess:
                async with sess.get(url, params=params) as resp:
                    if resp.status == 200:
                        payload = await resp.json()
                    else:
                        open_meteo_error = f"HTTP {resp.status}"
                        payload = None
            if isinstance(payload, dict):
                hourly = payload.get("hourly") or {}
                h_times = hourly.get("time") or []
                h_temps = hourly.get("temperature_2m") or []
                h_rows: list[dict[str, Any]] = []
                for ts_raw, t_val in zip(h_times, h_temps):
                    fv = _f(t_val, 1)
                    if fv is None:
                        continue
                    try:
                        dt_loc = datetime.fromisoformat(str(ts_raw)).replace(tzinfo=BERLIN_TZ)
                    except ValueError:
                        continue
                    dt_utc = dt_loc.astimezone(timezone.utc)
                    h_rows.append(
                        {
                            "ts_utc": dt_utc.strftime("%Y-%m-%dT%H:00:00Z"),
                            "date_local": dt_loc.strftime("%Y-%m-%d"),
                            "hour_local": dt_loc.strftime("%Y-%m-%d %H:00"),
                            "temp_avg_c": fv,
                            "temp_min_c": fv,
                            "temp_max_c": fv,
                            "source": "open_meteo",
                        }
                    )
                open_meteo_hours = db.upsert_outdoor_hourly(h_rows)

                daily = payload.get("daily") or {}
                d_times = daily.get("time") or []
                d_means = daily.get("temperature_2m_mean") or []
                d_mins = daily.get("temperature_2m_min") or []
                d_maxs = daily.get("temperature_2m_max") or []
                d_rows: list[dict[str, Any]] = []
                for idx, ds in enumerate(d_times):
                    t_mean = _f(d_means[idx], 1) if idx < len(d_means) else None
                    t_min = _f(d_mins[idx], 1) if idx < len(d_mins) else None
                    t_max = _f(d_maxs[idx], 1) if idx < len(d_maxs) else None
                    if t_mean is None and t_min is None and t_max is None:
                        continue
                    d_rows.append(
                        {
                            "date": str(ds)[:10],
                            "outdoor_avg_c": t_mean,
                            "outdoor_min_c": t_min,
                            "outdoor_max_c": t_max,
                            "source": "open_meteo",
                        }
                    )
                open_meteo_days = db.upsert_vitocal_daily(d_rows)
        except Exception as exc:  # noqa: BLE001
            open_meteo_error = str(exc)
            logger.warning("Open-Meteo Temperatur-Backfill fehlgeschlagen: %s", exc)

    # 2) Home Assistant Recorder statistics (2025-05-31 .. now)
    ha_hours = 0
    ha_days = 0
    if ha_client and getattr(ha_client, "enabled", False):
        ha_start = datetime(2025, 5, 31, 0, 0, tzinfo=BERLIN_TZ).astimezone(timezone.utc)
        ha_end = datetime.now(timezone.utc)
        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=60)
            ) as sess:
                stat_h = await ha_client.fetch_statistics(
                    sess,
                    [ha_sensor_id],
                    start=ha_start,
                    end=ha_end,
                    period="hour",
                    types=["mean", "min", "max"],
                    timeout=30.0,
                )
                stat_d = await ha_client.fetch_statistics(
                    sess,
                    [ha_sensor_id],
                    start=ha_start,
                    end=ha_end,
                    period="day",
                    types=["mean", "min", "max"],
                    timeout=30.0,
                )
            if isinstance(stat_h, dict) and stat_h.get(ha_sensor_id):
                h_rows = []
                for item in stat_h[ha_sensor_id]:
                    dt_utc = _parse_ha_stat_dt(item.get("start"))
                    if dt_utc is None:
                        continue
                    t_avg = _f(item.get("mean"), 1)
                    t_min = _f(item.get("min"), 1)
                    t_max = _f(item.get("max"), 1)
                    if t_avg is None and t_min is None and t_max is None:
                        continue
                    dt_loc = dt_utc.astimezone(BERLIN_TZ)
                    h_rows.append(
                        {
                            "ts_utc": dt_utc.strftime("%Y-%m-%dT%H:00:00Z"),
                            "date_local": dt_loc.strftime("%Y-%m-%d"),
                            "hour_local": dt_loc.strftime("%Y-%m-%d %H:00"),
                            "temp_avg_c": t_avg,
                            "temp_min_c": t_min if t_min is not None else t_avg,
                            "temp_max_c": t_max if t_max is not None else t_avg,
                            "source": "ha_recorder",
                        }
                    )
                ha_hours = db.upsert_outdoor_hourly(h_rows)

            if isinstance(stat_d, dict) and stat_d.get(ha_sensor_id):
                d_rows = []
                for item in stat_d[ha_sensor_id]:
                    dt_utc = _parse_ha_stat_dt(item.get("start"))
                    if dt_utc is None:
                        continue
                    t_avg = _f(item.get("mean"), 1)
                    t_min = _f(item.get("min"), 1)
                    t_max = _f(item.get("max"), 1)
                    if t_avg is None and t_min is None and t_max is None:
                        continue
                    dt_loc = dt_utc.astimezone(BERLIN_TZ)
                    d_rows.append(
                        {
                            "date": dt_loc.strftime("%Y-%m-%d"),
                            "outdoor_avg_c": t_avg,
                            "outdoor_min_c": t_min if t_min is not None else t_avg,
                            "outdoor_max_c": t_max if t_max is not None else t_avg,
                            "source": "ha_recorder",
                        }
                    )
                ha_days = db.upsert_vitocal_daily(d_rows)
        except Exception as exc:  # noqa: BLE001
            logger.warning("HA Recorder Außentemperatur-Import fehlgeschlagen: %s", exc)

    # 3) Rollup monthly outdoor min/avg/max from vitocal_daily (+ outdoor_hourly fallback)
    months_updated = 0
    with db._lock:
        conn = db._connect()
        try:
            agg_rows = conn.execute(
                """
                SELECT substr(date, 1, 7) AS ym,
                       AVG(outdoor_avg_c) AS avg_c,
                       MIN(outdoor_min_c) AS min_c,
                       MAX(outdoor_max_c) AS max_c
                FROM vitocal_daily
                WHERE date >= ?
                  AND (outdoor_avg_c IS NOT NULL OR outdoor_min_c IS NOT NULL OR outdoor_max_c IS NOT NULL)
                GROUP BY substr(date, 1, 7)
                ORDER BY ym ASC
                """,
                (start_date,),
            ).fetchall()
            existing_m = {
                r["ym"]: r["source"]
                for r in conn.execute("SELECT ym, source FROM vitocal_monthly").fetchall()
            }
        finally:
            conn.close()

    m_payload: list[dict[str, Any]] = []
    for r in agg_rows:
        ym = str(r["ym"])
        m_payload.append(
            {
                "ym": ym,
                "outdoor_avg_c": _f(r["avg_c"], 1),
                "outdoor_min_c": _f(r["min_c"], 1),
                "outdoor_max_c": _f(r["max_c"], 1),
                "source": existing_m.get(ym) or "outdoor_rollup",
            }
        )
    if m_payload:
        months_updated = db.upsert_vitocal_monthly(m_payload)

    res = {
        "start_date": start_date,
        "open_meteo_hours": open_meteo_hours,
        "open_meteo_days": open_meteo_days,
        "open_meteo_error": open_meteo_error,
        "ha_recorder_hours": ha_hours,
        "ha_recorder_days": ha_days,
        "months_updated": months_updated,
        "stats": db.stats_overview(),
    }
    db.log_migration("outdoor_temps", "ok", res)
    return res



