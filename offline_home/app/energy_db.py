"""Persistent SQLite long-term archive for Solar.web & Vitocal/ViCare energy history.

Stores high-resolution 5-minute curves, daily/monthly energy balances, configurable
electricity tariff periods (for exact EUR revenue calculation), and migration audit logs.
Default location on Home Assistant OS is `/share/cloud-backup/energy_history.db`
(visible via Samba, persistent across add-on rebuilds) with automatic fallback to
`<data_dir>/energy_history.db` in isolated/test environments.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

BERLIN_TZ = ZoneInfo("Europe/Berlin")

# Default tariff schedule (2026 values from user's HA Energy Dashboard)
DEFAULT_TARIFFS: list[dict[str, Any]] = [
    {
        "valid_from": "2022-01-01",
        "import_eur_kwh": 0.2551,
        "export_eur_kwh": 0.1115,
        "label": "Standardtarif (ab 2022)",
    },
]


def resolve_cloud_backup_root(data_dir: Path | None = None) -> Path:
    """Resolve persistent backup root (`/share/cloud-backup` on HA OS, fallback `<data_dir>/cloud-backup`)."""
    env_dir = os.environ.get("CLOUD_BACKUP_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    share_root = Path("/share")
    if share_root.is_dir() and os.access(share_root, os.W_OK):
        return share_root / "cloud-backup"
    base = data_dir if data_dir is not None else Path(os.environ.get("DATA_DIR", "/data"))
    return base / "cloud-backup"


def _f(val: Any, digits: int | None = None) -> float | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        n = float(val)
    except (TypeError, ValueError):
        return None
    if n != n:  # NaN
        return None
    return round(n, digits) if digits is not None else n


def _f0(val: Any) -> float:
    v = _f(val)
    return v if v is not None else 0.0


def lookup_tariff_for_date(
    iso_date: str, tariffs: list[dict[str, Any]]
) -> tuple[float, float]:
    """Return `(import_eur_kwh, export_eur_kwh)` active on `iso_date` (`YYYY-MM-DD` or `YYYY-MM`)."""
    if not tariffs:
        return (0.2551, 0.1115)
    key = str(iso_date or "")[:10]
    if len(key) == 7:
        key = f"{key}-15"
    elif len(key) == 4:
        key = f"{key}-07-01"
    ordered = sorted(tariffs, key=lambda t: str(t.get("valid_from") or "0000-01-01"))
    chosen = ordered[0]
    for t in ordered:
        vf = str(t.get("valid_from") or "")
        if vf and vf <= key:
            chosen = t
        elif vf > key:
            break
    return (
        _f0(chosen.get("import_eur_kwh")) or 0.2551,
        _f0(chosen.get("export_eur_kwh")) or 0.1115,
    )


def compute_solar_revenue_eur(
    self_consumption_kwh: float,
    grid_export_kwh: float,
    import_eur_kwh: float,
    export_eur_kwh: float,
) -> float:
    """Solar.web standard revenue formula: (Eigenverbrauch * Bezugspreis) + (Einspeisung * Einspeiseverguetung)."""
    sc = max(0.0, float(self_consumption_kwh or 0.0))
    ex = max(0.0, float(grid_export_kwh or 0.0))
    return round(sc * float(import_eur_kwh) + ex * float(export_eur_kwh), 2)


class EnergyHistoryDB:
    """Thread-safe SQLite store for Solar.web & Vitocal/ViCare history."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS solar_5min (
                        ts_utc TEXT PRIMARY KEY,
                        date_local TEXT NOT NULL,
                        pv_w REAL,
                        load_w REAL,
                        grid_import_w REAL,
                        grid_export_w REAL,
                        batt_charge_w REAL,
                        batt_discharge_w REAL,
                        batt_soc_pct REAL,
                        self_consumption_w REAL,
                        ev_w REAL,
                        source TEXT NOT NULL DEFAULT 'local'
                    );
                    CREATE INDEX IF NOT EXISTS idx_solar_5min_date ON solar_5min(date_local);

                    CREATE TABLE IF NOT EXISTS solar_daily (
                        date TEXT PRIMARY KEY,
                        pv_kwh REAL,
                        load_kwh REAL,
                        self_consumption_kwh REAL,
                        grid_export_kwh REAL,
                        grid_import_kwh REAL,
                        batt_charge_kwh REAL,
                        batt_discharge_kwh REAL,
                        ev_kwh REAL,
                        autarky_pct REAL,
                        self_consumption_pct REAL,
                        solarweb_revenue_eur REAL,
                        source TEXT NOT NULL DEFAULT 'local'
                    );

                    CREATE TABLE IF NOT EXISTS solar_monthly (
                        ym TEXT PRIMARY KEY,
                        pv_kwh REAL,
                        load_kwh REAL,
                        self_consumption_kwh REAL,
                        grid_export_kwh REAL,
                        grid_import_kwh REAL,
                        batt_charge_kwh REAL,
                        batt_discharge_kwh REAL,
                        ev_kwh REAL,
                        autarky_pct REAL,
                        self_consumption_pct REAL,
                        solarweb_revenue_eur REAL,
                        source TEXT NOT NULL DEFAULT 'local'
                    );

                    CREATE TABLE IF NOT EXISTS solar_tariffs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        valid_from TEXT NOT NULL UNIQUE,
                        import_eur_kwh REAL NOT NULL,
                        export_eur_kwh REAL NOT NULL,
                        label TEXT NOT NULL DEFAULT ''
                    );

                    CREATE TABLE IF NOT EXISTS vitocal_5min (
                        ts_utc TEXT PRIMARY KEY,
                        date_local TEXT NOT NULL,
                        elec_w REAL,
                        thermal_w REAL,
                        cop REAL,
                        outdoor_c REAL,
                        flow_c REAL,
                        return_c REAL,
                        ww_c REAL,
                        buffer_c REAL,
                        compressor_on INTEGER,
                        source TEXT NOT NULL DEFAULT 'vicare_cloud'
                    );
                    CREATE INDEX IF NOT EXISTS idx_vitocal_5min_date ON vitocal_5min(date_local);

                    CREATE TABLE IF NOT EXISTS vitocal_daily (
                        date TEXT PRIMARY KEY,
                        elec_heating_kwh REAL,
                        elec_dhw_kwh REAL,
                        elec_total_kwh REAL,
                        heat_heating_kwh REAL,
                        heat_dhw_kwh REAL,
                        heat_total_kwh REAL,
                        rod_kwh REAL,
                        cop REAL,
                        outdoor_avg_c REAL,
                        flow_avg_c REAL,
                        return_avg_c REAL,
                        comp_hours REAL,
                        comp_starts INTEGER,
                        source TEXT NOT NULL DEFAULT 'vicare_cloud'
                    );

                    CREATE TABLE IF NOT EXISTS vitocal_monthly (
                        ym TEXT PRIMARY KEY,
                        elec_heating_kwh REAL,
                        elec_dhw_kwh REAL,
                        elec_total_kwh REAL,
                        heat_heating_kwh REAL,
                        heat_dhw_kwh REAL,
                        heat_total_kwh REAL,
                        rod_kwh REAL,
                        cop REAL,
                        outdoor_avg_c REAL,
                        source TEXT NOT NULL DEFAULT 'vicare_cloud'
                    );

                    CREATE TABLE IF NOT EXISTS vitocal_yearly (
                        year TEXT PRIMARY KEY,
                        elec_heating_kwh REAL,
                        elec_dhw_kwh REAL,
                        elec_total_kwh REAL,
                        heat_heating_kwh REAL,
                        heat_dhw_kwh REAL,
                        heat_total_kwh REAL,
                        rod_kwh REAL,
                        jaz REAL,
                        source TEXT NOT NULL DEFAULT 'vicare_cloud'
                    );

                    CREATE TABLE IF NOT EXISTS vitocal_timeseries (
                        feature TEXT NOT NULL,
                        property TEXT NOT NULL,
                        granularity TEXT NOT NULL,
                        period_key TEXT NOT NULL,
                        value REAL,
                        unit TEXT NOT NULL DEFAULT '',
                        read_at TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT 'pyvicare',
                        PRIMARY KEY (feature, property, granularity, period_key)
                    );
                    CREATE INDEX IF NOT EXISTS idx_vitocal_ts_gran ON vitocal_timeseries(granularity, period_key);

                    CREATE TABLE IF NOT EXISTS migration_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts_utc TEXT NOT NULL,
                        source TEXT NOT NULL,
                        status TEXT NOT NULL,
                        details_json TEXT NOT NULL DEFAULT '{}'
                    );
                    """
                )
                cnt = conn.execute("SELECT COUNT(*) FROM solar_tariffs").fetchone()[0]
                if cnt == 0:
                    for t in DEFAULT_TARIFFS:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO solar_tariffs
                            (valid_from, import_eur_kwh, export_eur_kwh, label)
                            VALUES (?, ?, ?, ?)
                            """,
                            (
                                t["valid_from"],
                                float(t["import_eur_kwh"]),
                                float(t["export_eur_kwh"]),
                                str(t.get("label") or ""),
                            ),
                        )
                conn.commit()
            finally:
                conn.close()

    # ── Tariffs ───────────────────────────────────────────────────────────────

    def list_tariffs(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, valid_from, import_eur_kwh, export_eur_kwh, label "
                    "FROM solar_tariffs ORDER BY valid_from ASC"
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def replace_tariffs(self, tariffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[tuple[str, float, float, str]] = []
        seen_dates: set[str] = set()
        for raw in tariffs:
            if not isinstance(raw, dict):
                continue
            vf = str(raw.get("valid_from") or "").strip()[:10]
            try:
                date.fromisoformat(vf)
            except ValueError:
                continue
            if vf in seen_dates:
                continue
            seen_dates.add(vf)
            imp = _f(raw.get("import_eur_kwh"), 4)
            exp = _f(raw.get("export_eur_kwh"), 4)
            if imp is None or imp < 0 or exp is None or exp < 0:
                continue
            lbl = str(raw.get("label") or "").strip()[:80]
            cleaned.append((vf, imp, exp, lbl))
        if not cleaned:
            raise ValueError("Mindestens ein gueltiger Tarif-Zeitraum (YYYY-MM-DD) erforderlich.")
        cleaned.sort(key=lambda x: x[0])
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM solar_tariffs")
                conn.executemany(
                    "INSERT INTO solar_tariffs (valid_from, import_eur_kwh, export_eur_kwh, label) "
                    "VALUES (?, ?, ?, ?)",
                    cleaned,
                )
                conn.commit()
            finally:
                conn.close()
        return self.list_tariffs()

    # ── Solar Writes ──────────────────────────────────────────────────────────

    def upsert_solar_5min(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for r in rows:
            ts = str(r.get("ts_utc") or "").strip()
            dl = str(r.get("date_local") or ts[:10]).strip()[:10]
            if not ts or len(dl) != 10:
                continue
            payload.append(
                (
                    ts,
                    dl,
                    _f(r.get("pv_w"), 1),
                    _f(r.get("load_w"), 1),
                    _f(r.get("grid_import_w"), 1),
                    _f(r.get("grid_export_w"), 1),
                    _f(r.get("batt_charge_w"), 1),
                    _f(r.get("batt_discharge_w"), 1),
                    _f(r.get("batt_soc_pct"), 1),
                    _f(r.get("self_consumption_w"), 1),
                    _f(r.get("ev_w"), 1),
                    str(r.get("source") or "local"),
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO solar_5min (
                        ts_utc, date_local, pv_w, load_w, grid_import_w, grid_export_w,
                        batt_charge_w, batt_discharge_w, batt_soc_pct, self_consumption_w,
                        ev_w, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ts_utc) DO UPDATE SET
                        date_local = excluded.date_local,
                        pv_w = COALESCE(excluded.pv_w, solar_5min.pv_w),
                        load_w = COALESCE(excluded.load_w, solar_5min.load_w),
                        grid_import_w = COALESCE(excluded.grid_import_w, solar_5min.grid_import_w),
                        grid_export_w = COALESCE(excluded.grid_export_w, solar_5min.grid_export_w),
                        batt_charge_w = COALESCE(excluded.batt_charge_w, solar_5min.batt_charge_w),
                        batt_discharge_w = COALESCE(excluded.batt_discharge_w, solar_5min.batt_discharge_w),
                        batt_soc_pct = COALESCE(excluded.batt_soc_pct, solar_5min.batt_soc_pct),
                        self_consumption_w = COALESCE(excluded.self_consumption_w, solar_5min.self_consumption_w),
                        ev_w = COALESCE(excluded.ev_w, solar_5min.ev_w),
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def _finalize_solar_row(self, r: dict[str, Any]) -> dict[str, Any]:
        pv = _f(r.get("pv_kwh"), 3)
        load = _f(r.get("load_kwh"), 3)
        sc = _f(r.get("self_consumption_kwh"), 3)
        exp = _f(r.get("grid_export_kwh"), 3)
        imp = _f(r.get("grid_import_kwh"), 3)
        b_ch = _f(r.get("batt_charge_kwh"), 3)
        b_dis = _f(r.get("batt_discharge_kwh"), 3)
        ev = _f(r.get("ev_kwh"), 3)

        # Derive missing canonical fields safely
        if sc is None and pv is not None and exp is not None:
            sc = round(max(0.0, pv - exp), 3)
        if load is None and sc is not None and imp is not None:
            load = round(max(0.0, sc + imp), 3)
        elif load is None and pv is not None and imp is not None and exp is not None:
            load = round(max(0.0, pv - exp + imp), 3)
        if sc is None and load is not None and imp is not None:
            sc = round(max(0.0, load - imp), 3)

        autarky = _f(r.get("autarky_pct"), 1)
        if autarky is None and load is not None and load > 0 and imp is not None:
            autarky = round(max(0.0, min(100.0, (1.0 - imp / load) * 100.0)), 1)
        sc_pct = _f(r.get("self_consumption_pct"), 1)
        if sc_pct is None and pv is not None and pv > 0 and sc is not None:
            sc_pct = round(max(0.0, min(100.0, (sc / pv) * 100.0)), 1)

        return {
            "pv_kwh": pv,
            "load_kwh": load,
            "self_consumption_kwh": sc,
            "grid_export_kwh": exp,
            "grid_import_kwh": imp,
            "batt_charge_kwh": b_ch,
            "batt_discharge_kwh": b_dis,
            "ev_kwh": ev,
            "autarky_pct": autarky,
            "self_consumption_pct": sc_pct,
            "solarweb_revenue_eur": _f(r.get("solarweb_revenue_eur"), 2),
            "source": str(r.get("source") or "local"),
        }

    def upsert_solar_daily(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for raw in rows:
            d = str(raw.get("date") or "").strip()[:10]
            if len(d) != 10:
                continue
            r = self._finalize_solar_row(raw)
            payload.append(
                (
                    d,
                    r["pv_kwh"],
                    r["load_kwh"],
                    r["self_consumption_kwh"],
                    r["grid_export_kwh"],
                    r["grid_import_kwh"],
                    r["batt_charge_kwh"],
                    r["batt_discharge_kwh"],
                    r["ev_kwh"],
                    r["autarky_pct"],
                    r["self_consumption_pct"],
                    r["solarweb_revenue_eur"],
                    r["source"],
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO solar_daily (
                        date, pv_kwh, load_kwh, self_consumption_kwh, grid_export_kwh,
                        grid_import_kwh, batt_charge_kwh, batt_discharge_kwh, ev_kwh,
                        autarky_pct, self_consumption_pct, solarweb_revenue_eur, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(date) DO UPDATE SET
                        pv_kwh = COALESCE(excluded.pv_kwh, solar_daily.pv_kwh),
                        load_kwh = COALESCE(excluded.load_kwh, solar_daily.load_kwh),
                        self_consumption_kwh = COALESCE(excluded.self_consumption_kwh, solar_daily.self_consumption_kwh),
                        grid_export_kwh = COALESCE(excluded.grid_export_kwh, solar_daily.grid_export_kwh),
                        grid_import_kwh = COALESCE(excluded.grid_import_kwh, solar_daily.grid_import_kwh),
                        batt_charge_kwh = COALESCE(excluded.batt_charge_kwh, solar_daily.batt_charge_kwh),
                        batt_discharge_kwh = COALESCE(excluded.batt_discharge_kwh, solar_daily.batt_discharge_kwh),
                        ev_kwh = COALESCE(excluded.ev_kwh, solar_daily.ev_kwh),
                        autarky_pct = COALESCE(excluded.autarky_pct, solar_daily.autarky_pct),
                        self_consumption_pct = COALESCE(excluded.self_consumption_pct, solar_daily.self_consumption_pct),
                        solarweb_revenue_eur = COALESCE(excluded.solarweb_revenue_eur, solar_daily.solarweb_revenue_eur),
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def upsert_solar_monthly(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for raw in rows:
            ym = str(raw.get("ym") or "").strip()[:7]
            if len(ym) != 7:
                continue
            r = self._finalize_solar_row(raw)
            payload.append(
                (
                    ym,
                    r["pv_kwh"],
                    r["load_kwh"],
                    r["self_consumption_kwh"],
                    r["grid_export_kwh"],
                    r["grid_import_kwh"],
                    r["batt_charge_kwh"],
                    r["batt_discharge_kwh"],
                    r["ev_kwh"],
                    r["autarky_pct"],
                    r["self_consumption_pct"],
                    r["solarweb_revenue_eur"],
                    r["source"],
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO solar_monthly (
                        ym, pv_kwh, load_kwh, self_consumption_kwh, grid_export_kwh,
                        grid_import_kwh, batt_charge_kwh, batt_discharge_kwh, ev_kwh,
                        autarky_pct, self_consumption_pct, solarweb_revenue_eur, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ym) DO UPDATE SET
                        pv_kwh = COALESCE(excluded.pv_kwh, solar_monthly.pv_kwh),
                        load_kwh = COALESCE(excluded.load_kwh, solar_monthly.load_kwh),
                        self_consumption_kwh = COALESCE(excluded.self_consumption_kwh, solar_monthly.self_consumption_kwh),
                        grid_export_kwh = COALESCE(excluded.grid_export_kwh, solar_monthly.grid_export_kwh),
                        grid_import_kwh = COALESCE(excluded.grid_import_kwh, solar_monthly.grid_import_kwh),
                        batt_charge_kwh = COALESCE(excluded.batt_charge_kwh, solar_monthly.batt_charge_kwh),
                        batt_discharge_kwh = COALESCE(excluded.batt_discharge_kwh, solar_monthly.batt_discharge_kwh),
                        ev_kwh = COALESCE(excluded.ev_kwh, solar_monthly.ev_kwh),
                        autarky_pct = COALESCE(excluded.autarky_pct, solar_monthly.autarky_pct),
                        self_consumption_pct = COALESCE(excluded.self_consumption_pct, solar_monthly.self_consumption_pct),
                        solarweb_revenue_eur = COALESCE(excluded.solarweb_revenue_eur, solar_monthly.solarweb_revenue_eur),
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    # ── Vitocal Writes ────────────────────────────────────────────────────────

    def upsert_vitocal_5min(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for r in rows:
            ts = str(r.get("ts_utc") or "").strip()
            dl = str(r.get("date_local") or ts[:10]).strip()[:10]
            if not ts or len(dl) != 10:
                continue
            comp_raw = r.get("compressor_on")
            comp_i = None if comp_raw is None else (1 if comp_raw else 0)
            payload.append(
                (
                    ts,
                    dl,
                    _f(r.get("elec_w"), 1),
                    _f(r.get("thermal_w"), 1),
                    _f(r.get("cop"), 2),
                    _f(r.get("outdoor_c"), 1),
                    _f(r.get("flow_c"), 1),
                    _f(r.get("return_c"), 1),
                    _f(r.get("ww_c"), 1),
                    _f(r.get("buffer_c"), 1),
                    comp_i,
                    str(r.get("source") or "vicare_cloud"),
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO vitocal_5min (
                        ts_utc, date_local, elec_w, thermal_w, cop, outdoor_c,
                        flow_c, return_c, ww_c, buffer_c, compressor_on, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ts_utc) DO UPDATE SET
                        date_local = excluded.date_local,
                        elec_w = COALESCE(excluded.elec_w, vitocal_5min.elec_w),
                        thermal_w = COALESCE(excluded.thermal_w, vitocal_5min.thermal_w),
                        cop = COALESCE(excluded.cop, vitocal_5min.cop),
                        outdoor_c = COALESCE(excluded.outdoor_c, vitocal_5min.outdoor_c),
                        flow_c = COALESCE(excluded.flow_c, vitocal_5min.flow_c),
                        return_c = COALESCE(excluded.return_c, vitocal_5min.return_c),
                        ww_c = COALESCE(excluded.ww_c, vitocal_5min.ww_c),
                        buffer_c = COALESCE(excluded.buffer_c, vitocal_5min.buffer_c),
                        compressor_on = COALESCE(excluded.compressor_on, vitocal_5min.compressor_on),
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def upsert_vitocal_daily(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for r in rows:
            d = str(r.get("date") or "").strip()[:10]
            if len(d) != 10:
                continue
            eh = _f(r.get("elec_heating_kwh"), 2)
            ed = _f(r.get("elec_dhw_kwh"), 2)
            et = _f(r.get("elec_total_kwh"), 2)
            if et is None and (eh is not None or ed is not None):
                et = round((eh or 0.0) + (ed or 0.0), 2)
            hh = _f(r.get("heat_heating_kwh"), 2)
            hd = _f(r.get("heat_dhw_kwh"), 2)
            ht = _f(r.get("heat_total_kwh"), 2)
            if ht is None and (hh is not None or hd is not None):
                ht = round((hh or 0.0) + (hd or 0.0), 2)
            cop = _f(r.get("cop"), 2)
            if cop is None and ht is not None and et is not None and et > 0.2:
                cop = round(ht / et, 2)
            cs_raw = r.get("comp_starts")
            cs = int(round(float(cs_raw))) if cs_raw is not None and cs_raw != "" else None
            payload.append(
                (
                    d,
                    eh,
                    ed,
                    et,
                    hh,
                    hd,
                    ht,
                    _f(r.get("rod_kwh"), 2),
                    cop,
                    _f(r.get("outdoor_avg_c"), 1),
                    _f(r.get("flow_avg_c"), 1),
                    _f(r.get("return_avg_c"), 1),
                    _f(r.get("comp_hours"), 1),
                    cs,
                    str(r.get("source") or "vicare_cloud"),
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO vitocal_daily (
                        date, elec_heating_kwh, elec_dhw_kwh, elec_total_kwh,
                        heat_heating_kwh, heat_dhw_kwh, heat_total_kwh, rod_kwh, cop,
                        outdoor_avg_c, flow_avg_c, return_avg_c, comp_hours, comp_starts, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(date) DO UPDATE SET
                        elec_heating_kwh = COALESCE(excluded.elec_heating_kwh, vitocal_daily.elec_heating_kwh),
                        elec_dhw_kwh = COALESCE(excluded.elec_dhw_kwh, vitocal_daily.elec_dhw_kwh),
                        elec_total_kwh = COALESCE(excluded.elec_total_kwh, vitocal_daily.elec_total_kwh),
                        heat_heating_kwh = COALESCE(excluded.heat_heating_kwh, vitocal_daily.heat_heating_kwh),
                        heat_dhw_kwh = COALESCE(excluded.heat_dhw_kwh, vitocal_daily.heat_dhw_kwh),
                        heat_total_kwh = COALESCE(excluded.heat_total_kwh, vitocal_daily.heat_total_kwh),
                        rod_kwh = COALESCE(excluded.rod_kwh, vitocal_daily.rod_kwh),
                        cop = COALESCE(excluded.cop, vitocal_daily.cop),
                        outdoor_avg_c = COALESCE(excluded.outdoor_avg_c, vitocal_daily.outdoor_avg_c),
                        flow_avg_c = COALESCE(excluded.flow_avg_c, vitocal_daily.flow_avg_c),
                        return_avg_c = COALESCE(excluded.return_avg_c, vitocal_daily.return_avg_c),
                        comp_hours = COALESCE(excluded.comp_hours, vitocal_daily.comp_hours),
                        comp_starts = COALESCE(excluded.comp_starts, vitocal_daily.comp_starts),
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def upsert_vitocal_monthly(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for r in rows:
            ym = str(r.get("ym") or "").strip()[:7]
            if len(ym) != 7:
                continue
            eh = _f(r.get("elec_heating_kwh"), 2)
            ed = _f(r.get("elec_dhw_kwh"), 2)
            et = _f(r.get("elec_total_kwh"), 2)
            if et is None and (eh is not None or ed is not None):
                et = round((eh or 0.0) + (ed or 0.0), 2)
            hh = _f(r.get("heat_heating_kwh"), 2)
            hd = _f(r.get("heat_dhw_kwh"), 2)
            ht = _f(r.get("heat_total_kwh"), 2)
            if ht is None and (hh is not None or hd is not None):
                ht = round((hh or 0.0) + (hd or 0.0), 2)
            cop = _f(r.get("cop"), 2)
            if cop is None and ht is not None and et is not None and et > 0.5:
                cop = round(ht / et, 2)
            payload.append(
                (
                    ym,
                    eh,
                    ed,
                    et,
                    hh,
                    hd,
                    ht,
                    _f(r.get("rod_kwh"), 2),
                    cop,
                    _f(r.get("outdoor_avg_c"), 1),
                    str(r.get("source") or "vicare_cloud"),
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO vitocal_monthly (
                        ym, elec_heating_kwh, elec_dhw_kwh, elec_total_kwh,
                        heat_heating_kwh, heat_dhw_kwh, heat_total_kwh, rod_kwh, cop,
                        outdoor_avg_c, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ym) DO UPDATE SET
                        elec_heating_kwh = COALESCE(excluded.elec_heating_kwh, vitocal_monthly.elec_heating_kwh),
                        elec_dhw_kwh = COALESCE(excluded.elec_dhw_kwh, vitocal_monthly.elec_dhw_kwh),
                        elec_total_kwh = COALESCE(excluded.elec_total_kwh, vitocal_monthly.elec_total_kwh),
                        heat_heating_kwh = COALESCE(excluded.heat_heating_kwh, vitocal_monthly.heat_heating_kwh),
                        heat_dhw_kwh = COALESCE(excluded.heat_dhw_kwh, vitocal_monthly.heat_dhw_kwh),
                        heat_total_kwh = COALESCE(excluded.heat_total_kwh, vitocal_monthly.heat_total_kwh),
                        rod_kwh = COALESCE(excluded.rod_kwh, vitocal_monthly.rod_kwh),
                        cop = COALESCE(excluded.cop, vitocal_monthly.cop),
                        outdoor_avg_c = COALESCE(excluded.outdoor_avg_c, vitocal_monthly.outdoor_avg_c),
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def upsert_vitocal_yearly(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for r in rows:
            y = str(r.get("year") or "").strip()[:4]
            if len(y) != 4 or not y.isdigit():
                continue
            eh = _f(r.get("elec_heating_kwh"), 1)
            ed = _f(r.get("elec_dhw_kwh"), 1)
            et = _f(r.get("elec_total_kwh"), 1)
            if et is None and (eh is not None or ed is not None):
                et = round((eh or 0.0) + (ed or 0.0), 1)
            hh = _f(r.get("heat_heating_kwh"), 1)
            hd = _f(r.get("heat_dhw_kwh"), 1)
            ht = _f(r.get("heat_total_kwh"), 1)
            if ht is None and (hh is not None or hd is not None):
                ht = round((hh or 0.0) + (hd or 0.0), 1)
            jaz = _f(r.get("jaz"), 2)
            if jaz is None and ht is not None and et is not None and et > 1.0:
                jaz = round(ht / et, 2)
            payload.append(
                (
                    y,
                    eh,
                    ed,
                    et,
                    hh,
                    hd,
                    ht,
                    _f(r.get("rod_kwh"), 1),
                    jaz,
                    str(r.get("source") or "vicare_cloud"),
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO vitocal_yearly (
                        year, elec_heating_kwh, elec_dhw_kwh, elec_total_kwh,
                        heat_heating_kwh, heat_dhw_kwh, heat_total_kwh, rod_kwh, jaz, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(year) DO UPDATE SET
                        elec_heating_kwh = COALESCE(excluded.elec_heating_kwh, vitocal_yearly.elec_heating_kwh),
                        elec_dhw_kwh = COALESCE(excluded.elec_dhw_kwh, vitocal_yearly.elec_dhw_kwh),
                        elec_total_kwh = COALESCE(excluded.elec_total_kwh, vitocal_yearly.elec_total_kwh),
                        heat_heating_kwh = COALESCE(excluded.heat_heating_kwh, vitocal_yearly.heat_heating_kwh),
                        heat_dhw_kwh = COALESCE(excluded.heat_dhw_kwh, vitocal_yearly.heat_dhw_kwh),
                        heat_total_kwh = COALESCE(excluded.heat_total_kwh, vitocal_yearly.heat_total_kwh),
                        rod_kwh = COALESCE(excluded.rod_kwh, vitocal_yearly.rod_kwh),
                        jaz = COALESCE(excluded.jaz, vitocal_yearly.jaz),
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def upsert_vitocal_timeseries(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for r in rows:
            feat = str(r.get("feature") or "").strip()
            prop = str(r.get("property") or "").strip()
            gran = str(r.get("granularity") or "").strip()
            pkey = str(r.get("period_key") or "").strip()
            val = _f(r.get("value"), 4)
            if not (feat and prop and gran and pkey) or val is None:
                continue
            payload.append(
                (
                    feat,
                    prop,
                    gran,
                    pkey,
                    val,
                    str(r.get("unit") or ""),
                    str(r.get("read_at") or ""),
                    str(r.get("source") or "pyvicare"),
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO vitocal_timeseries (
                        feature, property, granularity, period_key, value, unit, read_at, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(feature, property, granularity, period_key) DO UPDATE SET
                        value = excluded.value,
                        unit = CASE WHEN excluded.unit != '' THEN excluded.unit ELSE vitocal_timeseries.unit END,
                        read_at = CASE WHEN excluded.read_at != '' THEN excluded.read_at ELSE vitocal_timeseries.read_at END,
                        source = excluded.source
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def log_migration(self, source: str, status: str, details: dict[str, Any]) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO migration_log (ts_utc, source, status, details_json) "
                    "VALUES (?, ?, ?, ?)",
                    (ts, source, status, json.dumps(details, ensure_ascii=False)),
                )
                conn.commit()
            finally:
                conn.close()

    # ── Read / Query Helpers ──────────────────────────────────────────────────

    def _enrich_solar_revenue(
        self, row: dict[str, Any], date_key: str, tariffs: list[dict[str, Any]]
    ) -> dict[str, Any]:
        out = dict(row)
        imp_p, exp_p = lookup_tariff_for_date(date_key, tariffs)
        sc = _f0(out.get("self_consumption_kwh"))
        ex = _f0(out.get("grid_export_kwh"))
        pv = _f0(out.get("pv_kwh"))
        if sc == 0.0 and pv > 0.0 and ex >= 0.0:
            sc = max(0.0, pv - ex)
            out["self_consumption_kwh"] = round(sc, 3)
        out["revenue_eur"] = compute_solar_revenue_eur(sc, ex, imp_p, exp_p)
        out["tariff_import_eur"] = imp_p
        out["tariff_export_eur"] = exp_p
        load = _f0(out.get("load_kwh"))
        imp = _f0(out.get("grid_import_kwh"))
        if load > 0:
            out["autarky_pct"] = round(max(0.0, min(100.0, (1.0 - imp / load) * 100.0)), 1)
        if pv > 0:
            out["self_consumption_pct"] = round(max(0.0, min(100.0, (sc / pv) * 100.0)), 1)
        return out

    def query_solar_day(self, day_str: str) -> dict[str, Any]:
        tariffs = self.list_tariffs()
        with self._lock:
            conn = self._connect()
            try:
                pts = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM solar_5min WHERE date_local = ? ORDER BY ts_utc ASC",
                        (day_str,),
                    ).fetchall()
                ]
                daily_row = conn.execute(
                    "SELECT * FROM solar_daily WHERE date = ?", (day_str,)
                ).fetchone()
            finally:
                conn.close()

        summary: dict[str, Any] = dict(daily_row) if daily_row else {"date": day_str}
        # If no daily row yet but 5-min points exist, integrate 5-min W -> kWh (1/12 h per slot)
        if not daily_row and pts:
            factor = 5.0 / 60.0 / 1000.0
            pv_kwh = sum(max(0.0, _f0(p.get("pv_w"))) * factor for p in pts)
            load_kwh = sum(max(0.0, _f0(p.get("load_w"))) * factor for p in pts)
            imp_kwh = sum(max(0.0, _f0(p.get("grid_import_w"))) * factor for p in pts)
            exp_kwh = sum(max(0.0, _f0(p.get("grid_export_w"))) * factor for p in pts)
            b_ch = sum(max(0.0, _f0(p.get("batt_charge_w"))) * factor for p in pts)
            b_dis = sum(max(0.0, _f0(p.get("batt_discharge_w"))) * factor for p in pts)
            sc_kwh = max(0.0, pv_kwh - exp_kwh)
            summary.update(
                {
                    "pv_kwh": round(pv_kwh, 3),
                    "load_kwh": round(load_kwh, 3),
                    "self_consumption_kwh": round(sc_kwh, 3),
                    "grid_export_kwh": round(exp_kwh, 3),
                    "grid_import_kwh": round(imp_kwh, 3),
                    "batt_charge_kwh": round(b_ch, 3),
                    "batt_discharge_kwh": round(b_dis, 3),
                }
            )
        summary = self._enrich_solar_revenue(summary, day_str, tariffs)
        return {"date": day_str, "points": pts, "summary": summary}

    def query_solar_month(self, ym: str) -> dict[str, Any]:
        tariffs = self.list_tariffs()
        prefix = f"{ym}-"
        with self._lock:
            conn = self._connect()
            try:
                days = [
                    self._enrich_solar_revenue(dict(r), r["date"], tariffs)
                    for r in conn.execute(
                        "SELECT * FROM solar_daily WHERE date LIKE ? ORDER BY date ASC",
                        (f"{prefix}%",),
                    ).fetchall()
                ]
                m_row = conn.execute(
                    "SELECT * FROM solar_monthly WHERE ym = ?", (ym,)
                ).fetchone()
            finally:
                conn.close()

        if days:
            totals = self._sum_solar_rows(days, ym, tariffs)
        elif m_row:
            totals = self._enrich_solar_revenue(dict(m_row), ym, tariffs)
        else:
            totals = self._enrich_solar_revenue({"ym": ym}, ym, tariffs)
        return {"ym": ym, "days": days, "summary": totals}

    def query_solar_year(self, year: str) -> dict[str, Any]:
        tariffs = self.list_tariffs()
        with self._lock:
            conn = self._connect()
            try:
                m_rows = {
                    r["ym"]: dict(r)
                    for r in conn.execute(
                        "SELECT * FROM solar_monthly WHERE ym LIKE ? ORDER BY ym ASC",
                        (f"{year}-%",),
                    ).fetchall()
                }
                d_agg = conn.execute(
                    """
                    SELECT substr(date, 1, 7) AS ym,
                           SUM(COALESCE(pv_kwh, 0)) AS pv_kwh,
                           SUM(COALESCE(load_kwh, 0)) AS load_kwh,
                           SUM(COALESCE(self_consumption_kwh, 0)) AS self_consumption_kwh,
                           SUM(COALESCE(grid_export_kwh, 0)) AS grid_export_kwh,
                           SUM(COALESCE(grid_import_kwh, 0)) AS grid_import_kwh,
                           SUM(COALESCE(batt_charge_kwh, 0)) AS batt_charge_kwh,
                           SUM(COALESCE(batt_discharge_kwh, 0)) AS batt_discharge_kwh,
                           SUM(COALESCE(ev_kwh, 0)) AS ev_kwh,
                           COUNT(*) AS day_count
                    FROM solar_daily
                    WHERE date LIKE ?
                    GROUP BY substr(date, 1, 7)
                    ORDER BY ym ASC
                    """,
                    (f"{year}-%",),
                ).fetchall()
            finally:
                conn.close()

        # Merge monthly rows (prefer daily aggregation when full/higher or monthly missing)
        merged: dict[str, dict[str, Any]] = dict(m_rows)
        for dr in d_agg:
            ym = dr["ym"]
            d_dict = dict(dr)
            if ym not in merged or (
                _f0(d_dict.get("pv_kwh")) > _f0(merged[ym].get("pv_kwh")) + 0.1
            ):
                merged[ym] = d_dict

        months = [
            self._enrich_solar_revenue(merged[k], k, tariffs)
            for k in sorted(merged.keys())
        ]
        summary = self._sum_solar_rows(months, year, tariffs)
        return {"year": year, "months": months, "summary": summary}

    def query_solar_total(self) -> dict[str, Any]:
        tariffs = self.list_tariffs()
        with self._lock:
            conn = self._connect()
            try:
                y_set: set[str] = set()
                for tbl, col in (("solar_monthly", "ym"), ("solar_daily", "date")):
                    for r in conn.execute(
                        f"SELECT DISTINCT substr({col}, 1, 4) AS y FROM {tbl}"
                    ).fetchall():
                        if r["y"]:
                            y_set.add(str(r["y"]))
            finally:
                conn.close()

        years_list: list[dict[str, Any]] = []
        for y in sorted(y_set):
            yr = self.query_solar_year(y)
            s = dict(yr["summary"])
            s["year"] = y
            years_list.append(s)
        summary = self._sum_solar_rows(years_list, "total", tariffs)
        return {"years": years_list, "summary": summary}

    def _sum_solar_rows(
        self, rows: list[dict[str, Any]], key: str, tariffs: list[dict[str, Any]]
    ) -> dict[str, Any]:
        pv = round(sum(_f0(r.get("pv_kwh")) for r in rows), 2)
        load = round(sum(_f0(r.get("load_kwh")) for r in rows), 2)
        sc = round(sum(_f0(r.get("self_consumption_kwh")) for r in rows), 2)
        exp = round(sum(_f0(r.get("grid_export_kwh")) for r in rows), 2)
        imp = round(sum(_f0(r.get("grid_import_kwh")) for r in rows), 2)
        b_ch = round(sum(_f0(r.get("batt_charge_kwh")) for r in rows), 2)
        b_dis = round(sum(_f0(r.get("batt_discharge_kwh")) for r in rows), 2)
        ev = round(sum(_f0(r.get("ev_kwh")) for r in rows), 2)
        rev = round(sum(_f0(r.get("revenue_eur")) for r in rows), 2)
        if rev == 0.0 and (sc > 0 or exp > 0):
            imp_p, exp_p = lookup_tariff_for_date(key, tariffs)
            rev = compute_solar_revenue_eur(sc, exp, imp_p, exp_p)
        autarky = (
            round(max(0.0, min(100.0, (1.0 - imp / load) * 100.0)), 1)
            if load > 0
            else None
        )
        sc_pct = (
            round(max(0.0, min(100.0, (sc / pv) * 100.0)), 1) if pv > 0 else None
        )
        return {
            "key": key,
            "pv_kwh": pv,
            "load_kwh": load,
            "self_consumption_kwh": sc,
            "grid_export_kwh": exp,
            "grid_import_kwh": imp,
            "batt_charge_kwh": b_ch,
            "batt_discharge_kwh": b_dis,
            "ev_kwh": ev,
            "autarky_pct": autarky,
            "self_consumption_pct": sc_pct,
            "revenue_eur": rev,
        }

    # ── Vitocal Queries ───────────────────────────────────────────────────────

    def query_vitocal_day(self, day_str: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                pts = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM vitocal_5min WHERE date_local = ? ORDER BY ts_utc ASC",
                        (day_str,),
                    ).fetchall()
                ]
                d_row = conn.execute(
                    "SELECT * FROM vitocal_daily WHERE date = ?", (day_str,)
                ).fetchone()
            finally:
                conn.close()
        return {
            "date": day_str,
            "points": pts,
            "summary": dict(d_row) if d_row else {"date": day_str},
        }

    def query_vitocal_month(self, ym: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                days = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM vitocal_daily WHERE date LIKE ? ORDER BY date ASC",
                        (f"{ym}-%",),
                    ).fetchall()
                ]
                m_row = conn.execute(
                    "SELECT * FROM vitocal_monthly WHERE ym = ?", (ym,)
                ).fetchone()
            finally:
                conn.close()

        summary: dict[str, Any] = dict(m_row) if m_row else {"ym": ym}
        if days and not m_row:
            et = round(sum(_f0(d.get("elec_total_kwh")) for d in days), 1)
            eh = round(sum(_f0(d.get("elec_heating_kwh")) for d in days), 1)
            ed = round(sum(_f0(d.get("elec_dhw_kwh")) for d in days), 1)
            ht = round(sum(_f0(d.get("heat_total_kwh")) for d in days), 1)
            hh = round(sum(_f0(d.get("heat_heating_kwh")) for d in days), 1)
            hd = round(sum(_f0(d.get("heat_dhw_kwh")) for d in days), 1)
            summary.update(
                {
                    "elec_total_kwh": et,
                    "elec_heating_kwh": eh or None,
                    "elec_dhw_kwh": ed or None,
                    "heat_total_kwh": ht or None,
                    "heat_heating_kwh": hh or None,
                    "heat_dhw_kwh": hd or None,
                    "cop": round(ht / et, 2) if ht > 0 and et > 0 else None,
                }
            )
        return {"ym": ym, "days": days, "summary": summary}

    def query_vitocal_year(self, year: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                months = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM vitocal_monthly WHERE ym LIKE ? ORDER BY ym ASC",
                        (f"{year}-%",),
                    ).fetchall()
                ]
                y_row = conn.execute(
                    "SELECT * FROM vitocal_yearly WHERE year = ?", (year,)
                ).fetchone()
            finally:
                conn.close()

        summary: dict[str, Any] = dict(y_row) if y_row else {"year": year}
        if months:
            et = round(sum(_f0(m.get("elec_total_kwh")) for m in months), 1)
            eh = round(sum(_f0(m.get("elec_heating_kwh")) for m in months), 1)
            ed = round(sum(_f0(m.get("elec_dhw_kwh")) for m in months), 1)
            ht_rows = [m for m in months if m.get("heat_total_kwh") is not None]
            ht = round(sum(_f0(m.get("heat_total_kwh")) for m in ht_rows), 1) if ht_rows else None
            if not summary.get("elec_total_kwh") and et > 0:
                summary["elec_total_kwh"] = et
            if not summary.get("elec_heating_kwh") and eh > 0:
                summary["elec_heating_kwh"] = eh
            if not summary.get("elec_dhw_kwh") and ed > 0:
                summary["elec_dhw_kwh"] = ed
            if not summary.get("heat_total_kwh") and ht is not None and ht > 0:
                summary["heat_total_kwh"] = ht
            if not summary.get("jaz") and summary.get("heat_total_kwh") and summary.get("elec_total_kwh"):
                if float(summary["elec_total_kwh"]) > 0:
                    summary["jaz"] = round(
                        float(summary["heat_total_kwh"]) / float(summary["elec_total_kwh"]), 2
                    )
        return {"year": year, "months": months, "summary": summary}

    def query_vitocal_total(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                y_set: set[str] = set()
                for tbl, col in (
                    ("vitocal_yearly", "year"),
                    ("vitocal_monthly", "ym"),
                    ("vitocal_daily", "date"),
                ):
                    for r in conn.execute(
                        f"SELECT DISTINCT substr({col}, 1, 4) AS y FROM {tbl}"
                    ).fetchall():
                        if r["y"]:
                            y_set.add(str(r["y"]))
            finally:
                conn.close()

        years = []
        for y in sorted(y_set):
            yr = self.query_vitocal_year(y)
            s = dict(yr["summary"])
            s["year"] = y
            years.append(s)

        et = round(sum(_f0(y.get("elec_total_kwh")) for y in years), 1)
        ht = round(sum(_f0(y.get("heat_total_kwh")) for y in years), 1)
        rod = round(sum(_f0(y.get("rod_kwh")) for y in years), 1)
        summary = {
            "elec_total_kwh": et,
            "heat_total_kwh": ht or None,
            "rod_kwh": rod,
            "jaz": round(ht / et, 2) if ht > 0 and et > 0 else None,
        }
        return {"years": years, "summary": summary}

    # ── Status & Diagnostics ──────────────────────────────────────────────────

    def stats_overview(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                out: dict[str, Any] = {"db_path": str(self.db_path)}
                for tbl, col in (
                    ("solar_5min", "date_local"),
                    ("solar_daily", "date"),
                    ("solar_monthly", "ym"),
                    ("vitocal_5min", "date_local"),
                    ("vitocal_daily", "date"),
                    ("vitocal_monthly", "ym"),
                    ("vitocal_yearly", "year"),
                    ("vitocal_timeseries", "period_key"),
                ):
                    r = conn.execute(
                        f"SELECT COUNT(*) AS cnt, MIN({col}) AS first_k, MAX({col}) AS last_k FROM {tbl}"
                    ).fetchone()
                    out[tbl] = {
                        "count": int(r["cnt"]),
                        "first": r["first_k"],
                        "last": r["last_k"],
                    }
                logs = conn.execute(
                    "SELECT ts_utc, source, status, details_json FROM migration_log "
                    "ORDER BY id DESC LIMIT 10"
                ).fetchall()
                out["recent_migrations"] = [
                    {
                        "ts_utc": r["ts_utc"],
                        "source": r["source"],
                        "status": r["status"],
                        "details": json.loads(r["details_json"] or "{}"),
                    }
                    for r in logs
                ]
                return out
            finally:
                conn.close()

    def available_solar_dates(self) -> list[str]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT DISTINCT date_local FROM solar_5min ORDER BY date_local DESC LIMIT 10000"
                ).fetchall()
                return [str(r[0]) for r in rows]
            finally:
                conn.close()
