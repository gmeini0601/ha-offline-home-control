"""Persistent SQLite long-term archive for Solar.web & Vitocal/ViCare energy history.

Stores high-resolution 5-minute curves, daily/monthly energy balances, configurable
electricity tariff periods (for exact EUR revenue calculation), and migration audit logs.
Default location on Home Assistant OS is `/share/cloud-backup/energy_history.db`
(visible via Samba, persistent across add-on rebuilds) with automatic fallback to
`<data_dir>/energy_history.db` in isolated/test environments.
"""

from __future__ import annotations

import csv
import io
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


def lookup_tariff_full_for_date(
    iso_date: str, tariffs: list[dict[str, Any]]
) -> tuple[float, float, float]:
    """Return `(import_eur_kwh, export_eur_kwh, self_consumption_bonus_eur_kwh)` active on `iso_date`."""
    if not tariffs:
        return (0.2551, 0.1115, 0.0)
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
        max(0.0, _f0(chosen.get("self_consumption_bonus_eur_kwh"))),
    )


def lookup_tariff_for_date(
    iso_date: str, tariffs: list[dict[str, Any]]
) -> tuple[float, float]:
    """Return `(import_eur_kwh, export_eur_kwh)` active on `iso_date` (`YYYY-MM-DD` or `YYYY-MM`)."""
    imp, exp, _ = lookup_tariff_full_for_date(iso_date, tariffs)
    return (imp, exp)


def compute_solar_revenue_eur(
    self_consumption_kwh: float,
    grid_export_kwh: float,
    import_eur_kwh: float,
    export_eur_kwh: float,
    self_consumption_bonus_eur_kwh: float = 0.0,
) -> float:
    """Solar.web revenue formula: Eigenverbrauch * (Bezugspreis + EV-Bonus) + Einspeisung * Einspeiseverguetung."""
    sc = max(0.0, float(self_consumption_kwh or 0.0))
    ex = max(0.0, float(grid_export_kwh or 0.0))
    evb = max(0.0, float(self_consumption_bonus_eur_kwh or 0.0))
    return round(sc * (float(import_eur_kwh) + evb) + ex * float(export_eur_kwh), 2)


DEFAULT_EV_COMPARISON_CONFIG: dict[str, Any] = {
    "bev_kwh_per_100km": 20.0,
    "ice_l_per_100km": 6.8,
    "fuel_type": "diesel",  # "diesel" | "petrol"
    "fuel_price_eur_l": 1.65,
    "annual_km": 15000.0,
    "cost_mode": "opportunity",  # "opportunity" (inkl. entg. Einspeisung) | "cash" (nur Netz)
}


def sanitize_ev_comparison_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    bev = _f(src.get("bev_kwh_per_100km"), 1)
    if bev is None or bev < 8.0 or bev > 60.0:
        bev = DEFAULT_EV_COMPARISON_CONFIG["bev_kwh_per_100km"]
    ice = _f(src.get("ice_l_per_100km"), 1)
    if ice is None or ice < 2.0 or ice > 30.0:
        ice = DEFAULT_EV_COMPARISON_CONFIG["ice_l_per_100km"]
    ft = str(src.get("fuel_type") or "diesel").strip().lower()
    if ft not in ("diesel", "petrol"):
        ft = "diesel"
    fp = _f(src.get("fuel_price_eur_l"), 2)
    if fp is None or fp < 0.5 or fp > 5.0:
        fp = DEFAULT_EV_COMPARISON_CONFIG["fuel_price_eur_l"]
    akm = _f(src.get("annual_km"), 0)
    if akm is None or akm < 1000.0 or akm > 200000.0:
        akm = DEFAULT_EV_COMPARISON_CONFIG["annual_km"]
    cm = str(src.get("cost_mode") or "opportunity").strip().lower()
    if cm not in ("opportunity", "cash"):
        cm = "opportunity"
    return {
        "bev_kwh_per_100km": float(bev),
        "ice_l_per_100km": float(ice),
        "fuel_type": ft,
        "fuel_price_eur_l": float(fp),
        "annual_km": float(akm),
        "cost_mode": cm,
    }


def compute_ev_vs_ice_comparison(
    mix_entries: list[dict[str, Any]],
    cfg: dict[str, Any],
    *,
    export_eur_kwh: float = 0.1122,
    range_kind: str = "month",
) -> dict[str, Any]:
    """Compare real Wattpilot EV charging (PV/BYD/Grid mix) against an ICE vehicle."""
    c = sanitize_ev_comparison_config(cfg)
    pv_kwh = sum(max(0.0, _f0(m.get("pv_kwh"))) for m in mix_entries if isinstance(m, dict))
    byd_kwh = sum(max(0.0, _f0(m.get("byd_kwh"))) for m in mix_entries if isinstance(m, dict))
    grid_kwh = sum(max(0.0, _f0(m.get("grid_kwh"))) for m in mix_entries if isinstance(m, dict))
    total_kwh = pv_kwh + byd_kwh + grid_kwh
    grid_cost_eur = sum(max(0.0, _f0(m.get("grid_cost_eur"))) for m in mix_entries if isinstance(m, dict))

    bev_per_100 = c["bev_kwh_per_100km"]
    ice_per_100 = c["ice_l_per_100km"]
    fuel_price = c["fuel_price_eur_l"]
    annual_km = c["annual_km"]
    fuel_label = "Diesel" if c["fuel_type"] == "diesel" else "Benzin"
    co2_per_l = 2.65 if c["fuel_type"] == "diesel" else 2.37  # kg CO2 / L (Tank-to-Wheel)
    grid_co2_per_kwh = 0.38  # kg CO2 / kWh German grid mix

    charged_km = (total_kwh / bev_per_100) * 100.0 if bev_per_100 > 0 else 0.0
    solar_kwh = pv_kwh + byd_kwh
    solar_share_pct = round((solar_kwh / total_kwh) * 100.0, 1) if total_kwh > 0 else 0.0

    bev_cost_cash = grid_cost_eur
    bev_cost_opp = grid_cost_eur + solar_kwh * max(0.0, float(export_eur_kwh))

    ice_liters = (charged_km / 100.0) * ice_per_100
    ice_cost_eur = ice_liters * fuel_price
    ice_eur_per_100 = ice_per_100 * fuel_price

    if charged_km > 0.1:
        bev_eur_100_cash = (bev_cost_cash / charged_km) * 100.0
        bev_eur_100_opp = (bev_cost_opp / charged_km) * 100.0
    else:
        bev_eur_100_cash = 0.0
        bev_eur_100_opp = 0.0

    co2_ice_kg = ice_liters * co2_per_l
    co2_bev_kg = grid_kwh * grid_co2_per_kwh
    co2_saved_kg = max(0.0, co2_ice_kg - co2_bev_kg)

    # Annual projection using the real EUR/100km from the active period (or 0 if no data yet)
    ann_ice_liters = (annual_km / 100.0) * ice_per_100
    ann_ice_eur = ann_ice_liters * fuel_price
    ann_bev_cash = (annual_km / 100.0) * bev_eur_100_cash if charged_km > 0.1 else None
    ann_bev_opp = (annual_km / 100.0) * bev_eur_100_opp if charged_km > 0.1 else None
    home_cov_pct = round((charged_km / annual_km) * 100.0, 1) if (range_kind == "year" and annual_km > 0) else None

    return {
        "config": c,
        "fuel_label": fuel_label,
        "has_data": total_kwh > 0.05,
        "total_kwh": round(total_kwh, 2),
        "solar_kwh": round(solar_kwh, 2),
        "grid_kwh": round(grid_kwh, 2),
        "solar_share_pct": solar_share_pct,
        "charged_km": round(charged_km, 0),
        "ice_liters": round(ice_liters, 1),
        "ice_cost_eur": round(ice_cost_eur, 2),
        "ice_eur_per_100km": round(ice_eur_per_100, 2),
        "bev_cost_cash_eur": round(bev_cost_cash, 2),
        "bev_cost_opp_eur": round(bev_cost_opp, 2),
        "bev_eur_per_100km_cash": round(bev_eur_100_cash, 2),
        "bev_eur_per_100km_opp": round(bev_eur_100_opp, 2),
        "savings_cash_eur": round(ice_cost_eur - bev_cost_cash, 2),
        "savings_opp_eur": round(ice_cost_eur - bev_cost_opp, 2),
        "co2_saved_kg": round(co2_saved_kg, 1),
        "export_eur_kwh": round(float(export_eur_kwh), 4),
        "annual": {
            "annual_km": round(annual_km, 0),
            "home_coverage_pct": home_cov_pct,
            "ice_liters": round(ann_ice_liters, 0),
            "ice_cost_eur": round(ann_ice_eur, 0),
            "bev_cost_cash_eur": round(ann_bev_cash, 0) if ann_bev_cash is not None else None,
            "bev_cost_opp_eur": round(ann_bev_opp, 0) if ann_bev_opp is not None else None,
            "savings_cash_eur": round(ann_ice_eur - ann_bev_cash, 0) if ann_bev_cash is not None else None,
            "savings_opp_eur": round(ann_ice_eur - ann_bev_opp, 0) if ann_bev_opp is not None else None,
        },
    }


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
                        outdoor_min_c REAL,
                        outdoor_max_c REAL,
                        source TEXT NOT NULL DEFAULT 'vicare_cloud'
                    );

                    CREATE TABLE IF NOT EXISTS outdoor_hourly (
                        ts_utc TEXT PRIMARY KEY,
                        date_local TEXT NOT NULL,
                        hour_local TEXT NOT NULL,
                        temp_avg_c REAL,
                        temp_min_c REAL,
                        temp_max_c REAL,
                        source TEXT NOT NULL DEFAULT 'ha_recorder'
                    );
                    CREATE INDEX IF NOT EXISTS idx_outdoor_hourly_date ON outdoor_hourly(date_local);
                    CREATE INDEX IF NOT EXISTS idx_outdoor_hourly_hour ON outdoor_hourly(hour_local);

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

                    CREATE TABLE IF NOT EXISTS consumer_source_daily (
                        date TEXT NOT NULL,
                        consumer TEXT NOT NULL,
                        pv_kwh REAL NOT NULL DEFAULT 0.0,
                        byd_kwh REAL NOT NULL DEFAULT 0.0,
                        grid_kwh REAL NOT NULL DEFAULT 0.0,
                        total_kwh REAL NOT NULL DEFAULT 0.0,
                        updated_at TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY (date, consumer)
                    );
                    CREATE INDEX IF NOT EXISTS idx_consumer_source_date ON consumer_source_daily(date);

                    CREATE TABLE IF NOT EXISTS wallbox_sessions (
                        consumer TEXT PRIMARY KEY,
                        active INTEGER NOT NULL DEFAULT 0,
                        started_at TEXT NOT NULL DEFAULT '',
                        ended_at TEXT NOT NULL DEFAULT '',
                        pv_kwh REAL NOT NULL DEFAULT 0.0,
                        byd_kwh REAL NOT NULL DEFAULT 0.0,
                        grid_kwh REAL NOT NULL DEFAULT 0.0,
                        total_kwh REAL NOT NULL DEFAULT 0.0,
                        updated_at TEXT NOT NULL DEFAULT ''
                    );

                    CREATE TABLE IF NOT EXISTS wallbox_session_history (
                        consumer TEXT NOT NULL,
                        session_no INTEGER NOT NULL,
                        date_local TEXT NOT NULL,
                        started_at TEXT NOT NULL,
                        ended_at TEXT NOT NULL,
                        total_duration TEXT NOT NULL DEFAULT '',
                        charge_duration TEXT NOT NULL DEFAULT '',
                        energy_kwh REAL NOT NULL DEFAULT 0.0,
                        eco_pct REAL NOT NULL DEFAULT 0.0,
                        next_trip_pct REAL NOT NULL DEFAULT 0.0,
                        max_kw REAL,
                        max_a REAL,
                        meter_start_kwh REAL,
                        meter_end_kwh REAL,
                        chip_name TEXT NOT NULL DEFAULT '',
                        pv_kwh REAL,
                        byd_kwh REAL,
                        grid_kwh REAL,
                        estimated INTEGER NOT NULL DEFAULT 1,
                        source TEXT NOT NULL DEFAULT 'wattpilot_csv',
                        PRIMARY KEY (consumer, session_no)
                    );
                    CREATE INDEX IF NOT EXISTS idx_wb_hist_date ON wallbox_session_history(date_local);

                    CREATE TABLE IF NOT EXISTS solar_thermal_daily (
                        date TEXT PRIMARY KEY,
                        heat_kwh REAL NOT NULL DEFAULT 0.0,
                        peak_w REAL NOT NULL DEFAULT 0.0,
                        sun_minutes REAL NOT NULL DEFAULT 0.0,
                        buffer_delta_k REAL NOT NULL DEFAULT 0.0,
                        updated_at TEXT NOT NULL DEFAULT ''
                    );

                    CREATE TABLE IF NOT EXISTS portal_settings (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL DEFAULT ''
                    );
                    """
                )
                for tbl, col, cdef in (
                    ("solar_5min", "vitocal_w", "REAL"),
                    ("consumer_source_daily", "estimated", "INTEGER NOT NULL DEFAULT 0"),
                    ("solar_tariffs", "self_consumption_bonus_eur_kwh", "REAL NOT NULL DEFAULT 0.0"),
                    ("vitocal_daily", "outdoor_min_c", "REAL"),
                    ("vitocal_daily", "outdoor_max_c", "REAL"),
                    ("vitocal_monthly", "outdoor_min_c", "REAL"),
                    ("vitocal_monthly", "outdoor_max_c", "REAL"),
                ):
                    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                    if col not in cols:
                        conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {cdef}")
                cnt = conn.execute("SELECT COUNT(*) FROM solar_tariffs").fetchone()[0]
                if cnt == 0:
                    for t in DEFAULT_TARIFFS:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO solar_tariffs
                            (valid_from, import_eur_kwh, export_eur_kwh, self_consumption_bonus_eur_kwh, label)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                t["valid_from"],
                                float(t["import_eur_kwh"]),
                                float(t["export_eur_kwh"]),
                                float(t.get("self_consumption_bonus_eur_kwh") or 0.0),
                                str(t.get("label") or ""),
                            ),
                        )
                self._maybe_repair_april_2026_heat(conn)
                conn.commit()
            finally:
                conn.close()

    def _maybe_repair_april_2026_heat(self, conn: sqlite3.Connection) -> dict[str, Any] | None:
        """One-time idempotent repair for the 6 missing heat-meter days in 2026-04 (01-05 & 22)."""
        flag_key = "migration_vitocal_2026_04_repaired_v1"
        already = conn.execute(
            "SELECT 1 FROM portal_settings WHERE key = ?", (flag_key,)
        ).fetchone()
        if already:
            return None
        res = self._repair_vitocal_missing_heat_month_conn(conn, "2026-04")
        if res.get("repaired_days", 0) > 0:
            conn.execute(
                """
                INSERT INTO portal_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (flag_key, json.dumps(res, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
            )
        return res

    def _repair_vitocal_missing_heat_month_conn(
        self, conn: sqlite3.Connection, ym: str
    ) -> dict[str, Any]:
        """Fill missing vitocal_daily heat_total_kwh days using the month's measured real COP and sync monthly/yearly totals."""
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM vitocal_daily WHERE date LIKE ? ORDER BY date ASC",
                (f"{ym}-%",),
            ).fetchall()
        ]
        if not rows:
            return {"ym": ym, "repaired_days": 0}

        valid = [
            r
            for r in rows
            if r.get("heat_total_kwh") is not None
            and float(r["heat_total_kwh"]) > 0
            and r.get("elec_total_kwh") is not None
            and float(r["elec_total_kwh"]) > 0
        ]
        missing = [r for r in rows if r.get("heat_total_kwh") is None]
        if not valid or not missing:
            return {"ym": ym, "repaired_days": 0}

        valid_elec = sum(float(r["elec_total_kwh"]) for r in valid)
        valid_heat = sum(float(r["heat_total_kwh"]) for r in valid)
        if valid_elec <= 0:
            return {"ym": ym, "repaired_days": 0}
        real_cop = valid_heat / valid_elec
        real_cop_r = round(real_cop, 2)

        m_row = conn.execute("SELECT * FROM vitocal_monthly WHERE ym = ?", (ym,)).fetchone()
        monthly_elec = float(m_row["elec_total_kwh"]) if (m_row and m_row["elec_total_kwh"]) else None
        daily_elec_sum = sum(float(r.get("elec_total_kwh") or 0.0) for r in rows)
        zero_elec_missing = [r for r in missing if float(r.get("elec_total_kwh") or 0.0) <= 0.0]
        extra_elec_per_zero_day = 0.0
        if monthly_elec is not None and monthly_elec > daily_elec_sum + 0.5 and zero_elec_missing:
            extra_elec_per_zero_day = round((monthly_elec - daily_elec_sum) / len(zero_elec_missing), 2)

        repaired_dates: list[str] = []
        for r in missing:
            day_elec = float(r.get("elec_total_kwh") or 0.0)
            if day_elec <= 0.0 and extra_elec_per_zero_day > 0.0:
                day_elec = extra_elec_per_zero_day
            day_heat = round(day_elec * real_cop, 2) if day_elec > 0.0 else 0.0
            conn.execute(
                """
                UPDATE vitocal_daily
                SET elec_total_kwh = ?, heat_total_kwh = ?, cop = ?, source = ?
                WHERE date = ?
                """,
                (
                    round(day_elec, 2),
                    day_heat,
                    real_cop_r if day_elec > 0.0 else None,
                    "estimated_missing_heat",
                    r["date"],
                ),
            )
            repaired_dates.append(str(r["date"]))

        # Recompute monthly row from updated daily rows (preserving monthly pyvicare elec_total_kwh)
        updated_days = conn.execute(
            "SELECT elec_total_kwh, heat_total_kwh FROM vitocal_daily WHERE date LIKE ?",
            (f"{ym}-%",),
        ).fetchall()
        new_month_heat = round(sum(float(d["heat_total_kwh"] or 0.0) for d in updated_days), 1)
        new_month_elec = (
            round(monthly_elec, 1)
            if monthly_elec is not None
            else round(sum(float(d["elec_total_kwh"] or 0.0) for d in updated_days), 1)
        )
        new_month_cop = round(new_month_heat / new_month_elec, 2) if new_month_elec > 0 else None
        if m_row is not None:
            conn.execute(
                """
                UPDATE vitocal_monthly
                SET heat_total_kwh = ?, cop = ?
                WHERE ym = ?
                """,
                (new_month_heat, new_month_cop, ym),
            )

        # Sync vitocal_yearly for the same year if present
        yr = ym[:4]
        y_row = conn.execute("SELECT * FROM vitocal_yearly WHERE year = ?", (yr,)).fetchone()
        if y_row is not None:
            m_all = conn.execute(
                "SELECT elec_total_kwh, heat_total_kwh FROM vitocal_monthly WHERE ym LIKE ?",
                (f"{yr}-%",),
            ).fetchall()
            yr_elec = round(sum(float(m["elec_total_kwh"] or 0.0) for m in m_all), 1)
            yr_heat = round(sum(float(m["heat_total_kwh"] or 0.0) for m in m_all), 1)
            yr_jaz = round(yr_heat / yr_elec, 2) if yr_elec > 0 else None
            conn.execute(
                """
                UPDATE vitocal_yearly
                SET elec_total_kwh = ?, heat_total_kwh = ?, jaz = ?
                WHERE year = ?
                """,
                (yr_elec, yr_heat, yr_jaz, yr),
            )

        return {
            "ym": ym,
            "repaired_days": len(repaired_dates),
            "dates": repaired_dates,
            "real_cop": real_cop_r,
            "new_month_heat_kwh": new_month_heat,
            "new_month_cop": new_month_cop,
        }

    # ── Tariffs ───────────────────────────────────────────────────────────────

    def list_tariffs(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, valid_from, import_eur_kwh, export_eur_kwh, "
                    "COALESCE(self_consumption_bonus_eur_kwh, 0.0) AS self_consumption_bonus_eur_kwh, label "
                    "FROM solar_tariffs ORDER BY valid_from ASC"
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def replace_tariffs(self, tariffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[tuple[str, float, float, float, str]] = []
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
            evb = _f(raw.get("self_consumption_bonus_eur_kwh"), 4)
            if evb is None or evb < 0:
                evb = 0.0
            if imp is None or imp < 0 or exp is None or exp < 0:
                continue
            lbl = str(raw.get("label") or "").strip()[:80]
            cleaned.append((vf, imp, exp, evb, lbl))
        if not cleaned:
            raise ValueError("Mindestens ein gueltiger Tarif-Zeitraum (YYYY-MM-DD) erforderlich.")
        cleaned.sort(key=lambda x: x[0])
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM solar_tariffs")
                conn.executemany(
                    "INSERT INTO solar_tariffs "
                    "(valid_from, import_eur_kwh, export_eur_kwh, self_consumption_bonus_eur_kwh, label) "
                    "VALUES (?, ?, ?, ?, ?)",
                    cleaned,
                )
                conn.commit()
            finally:
                conn.close()
        return self.list_tariffs()

    def get_ev_comparison_config(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT value_json FROM portal_settings WHERE key = 'ev_comparison'"
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return dict(DEFAULT_EV_COMPARISON_CONFIG)
        try:
            raw = json.loads(str(row["value_json"] or "{}"))
        except Exception:
            raw = {}
        return sanitize_ev_comparison_config(raw)

    def save_ev_comparison_config(self, raw: dict[str, Any]) -> dict[str, Any]:
        cfg = sanitize_ev_comparison_config(raw)
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO portal_settings (key, value_json, updated_at)
                    VALUES ('ev_comparison', ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (json.dumps(cfg, ensure_ascii=False), now_iso),
                )
                conn.commit()
            finally:
                conn.close()
        return cfg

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
                    _f(r.get("vitocal_w"), 1),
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
                        ev_w, vitocal_w, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        vitocal_w = COALESCE(excluded.vitocal_w, solar_5min.vitocal_w),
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
                    _f(r.get("outdoor_min_c"), 1),
                    _f(r.get("outdoor_max_c"), 1),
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
                        outdoor_avg_c, outdoor_min_c, outdoor_max_c,
                        flow_avg_c, return_avg_c, comp_hours, comp_starts, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        outdoor_min_c = COALESCE(excluded.outdoor_min_c, vitocal_daily.outdoor_min_c),
                        outdoor_max_c = COALESCE(excluded.outdoor_max_c, vitocal_daily.outdoor_max_c),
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
                    _f(r.get("outdoor_min_c"), 1),
                    _f(r.get("outdoor_max_c"), 1),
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
                        outdoor_avg_c, outdoor_min_c, outdoor_max_c, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        outdoor_min_c = COALESCE(excluded.outdoor_min_c, vitocal_monthly.outdoor_min_c),
                        outdoor_max_c = COALESCE(excluded.outdoor_max_c, vitocal_monthly.outdoor_max_c),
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

    def upsert_outdoor_hourly(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        payload = []
        for r in rows:
            ts = str(r.get("ts_utc") or "").strip()
            dl = str(r.get("date_local") or ts[:10]).strip()[:10]
            hl = str(r.get("hour_local") or "").strip()[:16]
            if not ts or len(dl) != 10 or not hl:
                continue
            avg_c = _f(r.get("temp_avg_c"), 1)
            min_c = _f(r.get("temp_min_c"), 1)
            max_c = _f(r.get("temp_max_c"), 1)
            if avg_c is None and min_c is None and max_c is None:
                continue
            if min_c is None:
                min_c = avg_c
            if max_c is None:
                max_c = avg_c
            if avg_c is None and min_c is not None and max_c is not None:
                avg_c = round((min_c + max_c) / 2.0, 1)
            payload.append(
                (
                    ts,
                    dl,
                    hl,
                    avg_c,
                    min_c,
                    max_c,
                    str(r.get("source") or "ha_recorder"),
                )
            )
        if not payload:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO outdoor_hourly (
                        ts_utc, date_local, hour_local, temp_avg_c, temp_min_c, temp_max_c, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ts_utc) DO UPDATE SET
                        date_local = excluded.date_local,
                        hour_local = excluded.hour_local,
                        temp_avg_c = CASE
                            WHEN outdoor_hourly.source IN ('ha_recorder', 'local') AND excluded.source = 'open_meteo'
                                THEN COALESCE(outdoor_hourly.temp_avg_c, excluded.temp_avg_c)
                            ELSE COALESCE(excluded.temp_avg_c, outdoor_hourly.temp_avg_c)
                        END,
                        temp_min_c = CASE
                            WHEN outdoor_hourly.source IN ('ha_recorder', 'local') AND excluded.source = 'open_meteo'
                                THEN COALESCE(outdoor_hourly.temp_min_c, excluded.temp_min_c)
                            ELSE COALESCE(excluded.temp_min_c, outdoor_hourly.temp_min_c)
                        END,
                        temp_max_c = CASE
                            WHEN outdoor_hourly.source IN ('ha_recorder', 'local') AND excluded.source = 'open_meteo'
                                THEN COALESCE(outdoor_hourly.temp_max_c, excluded.temp_max_c)
                            ELSE COALESCE(excluded.temp_max_c, outdoor_hourly.temp_max_c)
                        END,
                        source = CASE
                            WHEN outdoor_hourly.source IN ('ha_recorder', 'local') AND excluded.source = 'open_meteo'
                                THEN outdoor_hourly.source
                            ELSE excluded.source
                        END
                    """,
                    payload,
                )
                conn.commit()
                return len(payload)
            finally:
                conn.close()

    def record_live_outdoor_temp(self, ts_utc_slot: str, temp_c: float | None) -> None:
        """Update hourly and daily outdoor min/avg/max from a 5-min Vitocal reading."""
        val = _f(temp_c, 1)
        if val is None:
            return
        try:
            dt_utc = datetime.fromisoformat(ts_utc_slot.replace("Z", "+00:00"))
        except ValueError:
            dt_utc = datetime.now(timezone.utc)
        dt_loc = dt_utc.astimezone(BERLIN_TZ)
        hour_utc = dt_utc.replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:00:00Z")
        date_loc = dt_loc.strftime("%Y-%m-%d")
        hour_loc = dt_loc.strftime("%Y-%m-%d %H:00")
        with self._lock:
            conn = self._connect()
            try:
                cur_h = conn.execute(
                    "SELECT temp_avg_c, temp_min_c, temp_max_c FROM outdoor_hourly WHERE ts_utc = ?",
                    (hour_utc,),
                ).fetchone()
                if cur_h is None:
                    h_min = h_max = h_avg = val
                else:
                    h_min = min(val, _f(cur_h["temp_min_c"], 1) if cur_h["temp_min_c"] is not None else val)
                    h_max = max(val, _f(cur_h["temp_max_c"], 1) if cur_h["temp_max_c"] is not None else val)
                    h_avg = round(((_f(cur_h["temp_avg_c"], 1) if cur_h["temp_avg_c"] is not None else val) + val) / 2.0, 1)
                conn.execute(
                    """
                    INSERT INTO outdoor_hourly (ts_utc, date_local, hour_local, temp_avg_c, temp_min_c, temp_max_c, source)
                    VALUES (?, ?, ?, ?, ?, ?, 'local')
                    ON CONFLICT(ts_utc) DO UPDATE SET
                        temp_avg_c = excluded.temp_avg_c,
                        temp_min_c = excluded.temp_min_c,
                        temp_max_c = excluded.temp_max_c,
                        source = 'local'
                    """,
                    (hour_utc, date_loc, hour_loc, h_avg, h_min, h_max),
                )
                day_stats = conn.execute(
                    "SELECT AVG(temp_avg_c) AS avg_c, MIN(temp_min_c) AS min_c, MAX(temp_max_c) AS max_c "
                    "FROM outdoor_hourly WHERE date_local = ?",
                    (date_loc,),
                ).fetchone()
                if day_stats and day_stats["avg_c"] is not None:
                    conn.execute(
                        """
                        INSERT INTO vitocal_daily (date, outdoor_avg_c, outdoor_min_c, outdoor_max_c, source)
                        VALUES (?, ?, ?, ?, 'local')
                        ON CONFLICT(date) DO UPDATE SET
                            outdoor_avg_c = excluded.outdoor_avg_c,
                            outdoor_min_c = excluded.outdoor_min_c,
                            outdoor_max_c = excluded.outdoor_max_c
                        """,
                        (
                            date_loc,
                            round(float(day_stats["avg_c"]), 1),
                            round(float(day_stats["min_c"]), 1) if day_stats["min_c"] is not None else val,
                            round(float(day_stats["max_c"]), 1) if day_stats["max_c"] is not None else val,
                        ),
                    )
                conn.commit()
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
        imp_p, exp_p, ev_bonus = lookup_tariff_full_for_date(date_key, tariffs)
        sc = _f0(out.get("self_consumption_kwh"))
        ex = _f0(out.get("grid_export_kwh"))
        pv = _f0(out.get("pv_kwh"))
        if sc == 0.0 and pv > 0.0 and ex >= 0.0:
            sc = max(0.0, pv - ex)
            out["self_consumption_kwh"] = round(sc, 3)
        out["revenue_eur"] = compute_solar_revenue_eur(sc, ex, imp_p, exp_p, ev_bonus)
        out["tariff_import_eur"] = imp_p
        out["tariff_export_eur"] = exp_p
        out["tariff_ev_bonus_eur"] = ev_bonus
        load = _f0(out.get("load_kwh"))
        imp = _f0(out.get("grid_import_kwh"))
        batt_ch = max(0.0, _f0(out.get("batt_charge_kwh")))
        batt_dis = max(0.0, _f0(out.get("batt_discharge_kwh")))
        # Stacked bar breakdown fields (v1.36.0 Solar.web perspectives)
        direct_prod = max(0.0, pv - ex - batt_ch)
        direct_cons = max(0.0, load - imp - batt_dis) if load > 0 else direct_prod
        out["direct_prod_kwh"] = round(direct_prod, 3)
        out["direct_cons_kwh"] = round(direct_cons, 3)
        ev_bonus_eur = round(max(0.0, sc) * ev_bonus, 2)
        out["ev_bonus_eur"] = ev_bonus_eur
        out["feedin_revenue_eur"] = round(ex * exp_p + ev_bonus_eur, 2)
        out["savings_eur"] = round(max(0.0, sc) * imp_p, 2)
        out["grid_cost_eur"] = round(max(0.0, imp) * imp_p, 2)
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
                        """
                        SELECT s.ts_utc, s.date_local, s.pv_w, s.load_w,
                               s.grid_import_w, s.grid_export_w,
                               s.batt_charge_w, s.batt_discharge_w,
                               s.batt_soc_pct, s.self_consumption_w,
                               s.ev_w,
                               COALESCE(s.vitocal_w, v.elec_w) AS vitocal_w,
                               s.source
                        FROM solar_5min s
                        LEFT JOIN vitocal_5min v ON v.ts_utc = s.ts_utc
                        WHERE s.date_local = ?
                        ORDER BY s.ts_utc ASC
                        """,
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

    def _attach_consumer_breakdowns(
        self,
        conn: sqlite3.Connection,
        rows: list[dict[str, Any]],
        *,
        key_field: str,
        prefix: str | None = None,
        pending_today: dict[str, dict[str, float]] | None = None,
        today_str: str | None = None,
    ) -> None:
        """Attach ev_pv_kwh, vitocal_pv_kwh, ev_total_kwh, vitocal_total_kwh, rest_total_kwh to solar buckets."""
        if not rows:
            return
        k_len = 10 if key_field == "date" else 7
        t_str = (today_str or datetime.now(BERLIN_TZ).strftime("%Y-%m-%d"))[:10]
        t_bucket = t_str[:k_len]

        # 1) Exact consumer_source_daily data (available from v1.41.0 onwards)
        csd_map: dict[str, dict[str, dict[str, float]]] = {}
        if prefix:
            csd_rows = conn.execute(
                f"""
                SELECT substr(date, 1, {k_len}) AS bkey, consumer,
                       SUM(pv_kwh) AS pv_kwh, SUM(total_kwh) AS total_kwh
                FROM consumer_source_daily
                WHERE date LIKE ?
                GROUP BY substr(date, 1, {k_len}), consumer
                """,
                (f"{prefix}%",),
            ).fetchall()
        else:
            csd_rows = conn.execute(
                f"""
                SELECT substr(date, 1, {k_len}) AS bkey, consumer,
                       SUM(pv_kwh) AS pv_kwh, SUM(total_kwh) AS total_kwh
                FROM consumer_source_daily
                GROUP BY substr(date, 1, {k_len}), consumer
                """
            ).fetchall()
        for r in csd_rows:
            bk = str(r["bkey"] or "")
            c = str(r["consumer"] or "")
            csd_map.setdefault(bk, {})[c] = {
                "pv": max(0.0, float(r["pv_kwh"] or 0.0)),
                "tot": max(0.0, float(r["total_kwh"] or 0.0)),
            }

        if pending_today:
            b_t = csd_map.setdefault(t_bucket, {})
            for c, vals in pending_today.items():
                if not isinstance(vals, dict):
                    continue
                pv = max(0.0, float(vals.get("pv_kwh") or 0.0))
                byd = max(0.0, float(vals.get("byd_kwh") or 0.0))
                grid = max(0.0, float(vals.get("grid_kwh") or 0.0))
                if pv + byd + grid <= 1e-9:
                    continue
                cur = b_t.setdefault(c, {"pv": 0.0, "tot": 0.0})
                cur["pv"] += pv
                cur["tot"] += pv + byd + grid

        # 2) Historical Vitocal electricity fallback (vitocal_daily / vitocal_monthly)
        vit_fb: dict[str, float] = {}
        if key_field == "date":
            q = "SELECT date AS bkey, elec_total_kwh FROM vitocal_daily"
            args: tuple[Any, ...] = ()
            if prefix:
                q += " WHERE date LIKE ?"
                args = (f"{prefix}%",)
            for r in conn.execute(q, args).fetchall():
                if r["elec_total_kwh"] is not None:
                    vit_fb[str(r["bkey"])] = max(0.0, float(r["elec_total_kwh"]))
        else:
            q_m = "SELECT ym AS bkey, elec_total_kwh FROM vitocal_monthly"
            args_m: tuple[Any, ...] = ()
            if prefix:
                q_m += " WHERE ym LIKE ?"
                args_m = (f"{prefix}%",)
            for r in conn.execute(q_m, args_m).fetchall():
                if r["elec_total_kwh"] is not None:
                    vit_fb[str(r["bkey"])] = max(0.0, float(r["elec_total_kwh"]))
            q_d = "SELECT substr(date, 1, 7) AS bkey, SUM(COALESCE(elec_total_kwh, 0)) AS elec_total_kwh FROM vitocal_daily"
            args_d: tuple[Any, ...] = ()
            if prefix:
                q_d += " WHERE date LIKE ?"
                args_d = (f"{prefix}%",)
            q_d += " GROUP BY substr(date, 1, 7)"
            for r in conn.execute(q_d, args_d).fetchall():
                bk = str(r["bkey"] or "")
                val = max(0.0, float(r["elec_total_kwh"] or 0.0))
                if bk and val > vit_fb.get(bk, 0.0):
                    vit_fb[bk] = val

        for row in rows:
            bk = str(row.get(key_field) or "")[:k_len]
            load_kwh = max(0.0, _f0(row.get("load_kwh")))
            dir_prod = max(
                0.0,
                _f(row.get("direct_prod_kwh"))
                if row.get("direct_prod_kwh") is not None
                else (_f0(row.get("pv_kwh")) - _f0(row.get("grid_export_kwh")) - _f0(row.get("batt_charge_kwh"))),
            )
            csd_b = csd_map.get(bk) or {}
            has_csd = bool(csd_b)

            wp1 = csd_b.get("wattpilot_1") or {"pv": 0.0, "tot": 0.0}
            wp2 = csd_b.get("wattpilot_2") or {"pv": 0.0, "tot": 0.0}
            vit = csd_b.get("vitocal") or {"pv": 0.0, "tot": 0.0}

            ev_tot_csd = wp1["tot"] + wp2["tot"]
            ev_tot_fb = max(0.0, _f0(row.get("ev_kwh")))
            ev_tot = ev_tot_csd if ev_tot_csd > 0.001 else ev_tot_fb

            vit_tot_csd = vit["tot"]
            vit_tot_fb = vit_fb.get(bk, 0.0)
            vit_tot = vit_tot_csd if vit_tot_csd > 0.001 else vit_tot_fb
            if load_kwh > 0 and (ev_tot + vit_tot) > load_kwh:
                # Cap consumer sub-totals gently so stacked consumer bars stay consistent with total load
                scale = load_kwh / (ev_tot + vit_tot)
                ev_tot *= scale
                vit_tot *= scale

            pv_ratio = (dir_prod / load_kwh) if (load_kwh > 0.01 and dir_prod > 0.0) else 0.0
            ev_pv = (wp1["pv"] + wp2["pv"]) if (has_csd and ev_tot_csd > 0.001) else (ev_tot * pv_ratio)
            vit_pv = vit["pv"] if (has_csd and vit_tot_csd > 0.001) else (vit_tot * pv_ratio)

            if (ev_pv + vit_pv) > dir_prod and (ev_pv + vit_pv) > 1e-6:
                sc = dir_prod / (ev_pv + vit_pv)
                ev_pv *= sc
                vit_pv *= sc

            row["ev_total_kwh"] = round(ev_tot, 2)
            row["vitocal_total_kwh"] = round(vit_tot, 2)
            row["rest_total_kwh"] = round(max(0.0, load_kwh - ev_tot - vit_tot), 2)
            row["ev_pv_kwh"] = round(ev_pv, 2)
            row["vitocal_pv_kwh"] = round(vit_pv, 2)
            row["direct_rest_pv_kwh"] = round(max(0.0, dir_prod - ev_pv - vit_pv), 2)

    def query_solar_month(
        self,
        ym: str,
        *,
        pending_today: dict[str, dict[str, float]] | None = None,
        today_str: str | None = None,
    ) -> dict[str, Any]:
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
                self._attach_consumer_breakdowns(
                    conn,
                    days,
                    key_field="date",
                    prefix=prefix,
                    pending_today=pending_today,
                    today_str=today_str,
                )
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

    def query_solar_year(
        self,
        year: str,
        *,
        pending_today: dict[str, dict[str, float]] | None = None,
        today_str: str | None = None,
    ) -> dict[str, Any]:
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
                self._attach_consumer_breakdowns(
                    conn,
                    months,
                    key_field="ym",
                    prefix=f"{year}-",
                    pending_today=pending_today,
                    today_str=today_str,
                )
            finally:
                conn.close()

        summary = self._sum_solar_rows(months, year, tariffs)
        return {"year": year, "months": months, "summary": summary}

    def query_solar_total(
        self,
        *,
        pending_today: dict[str, dict[str, float]] | None = None,
        today_str: str | None = None,
    ) -> dict[str, Any]:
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
            yr = self.query_solar_year(y, pending_today=pending_today, today_str=today_str)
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
        ev_tot = round(sum(_f0(r.get("ev_total_kwh")) for r in rows), 2)
        vit_tot = round(sum(_f0(r.get("vitocal_total_kwh")) for r in rows), 2)
        rest_tot = round(sum(_f0(r.get("rest_total_kwh")) for r in rows), 2)
        ev_pv = round(sum(_f0(r.get("ev_pv_kwh")) for r in rows), 2)
        vit_pv = round(sum(_f0(r.get("vitocal_pv_kwh")) for r in rows), 2)
        rev = round(sum(_f0(r.get("revenue_eur")) for r in rows), 2)
        imp_p, exp_p, ev_bonus = lookup_tariff_full_for_date(key, tariffs)
        if rev == 0.0 and (sc > 0 or exp > 0):
            rev = compute_solar_revenue_eur(sc, exp, imp_p, exp_p, ev_bonus)
        d_prod = round(
            sum(
                _f(r.get("direct_prod_kwh")) if r.get("direct_prod_kwh") is not None else max(0.0, _f0(r.get("pv_kwh")) - _f0(r.get("grid_export_kwh")) - _f0(r.get("batt_charge_kwh")))
                for r in rows
            ),
            2,
        )
        d_cons = round(
            sum(
                _f(r.get("direct_cons_kwh")) if r.get("direct_cons_kwh") is not None else max(0.0, _f0(r.get("load_kwh")) - _f0(r.get("grid_import_kwh")) - _f0(r.get("batt_discharge_kwh")))
                for r in rows
            ),
            2,
        )
        ev_bonus_eur = round(sum(_f0(r.get("ev_bonus_eur")) for r in rows), 2)
        if ev_bonus_eur == 0.0 and sc > 0 and ev_bonus > 0:
            ev_bonus_eur = round(sc * ev_bonus, 2)
        feed_eur = round(sum(_f0(r.get("feedin_revenue_eur")) for r in rows), 2)
        if feed_eur == 0.0 and (exp > 0 or ev_bonus_eur > 0):
            feed_eur = round(exp * exp_p + ev_bonus_eur, 2)
        sav_eur = round(sum(_f0(r.get("savings_eur")) for r in rows), 2)
        if sav_eur == 0.0 and sc > 0:
            sav_eur = round(sc * imp_p, 2)
        cost_eur = round(sum(_f0(r.get("grid_cost_eur")) for r in rows), 2)
        if cost_eur == 0.0 and imp > 0:
            cost_eur = round(imp * imp_p, 2)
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
            "direct_prod_kwh": d_prod,
            "direct_cons_kwh": d_cons,
            "direct_rest_pv_kwh": round(max(0.0, d_prod - ev_pv - vit_pv), 2),
            "ev_kwh": ev,
            "ev_total_kwh": ev_tot,
            "vitocal_total_kwh": vit_tot,
            "rest_total_kwh": rest_tot,
            "ev_pv_kwh": ev_pv,
            "vitocal_pv_kwh": vit_pv,
            "autarky_pct": autarky,
            "self_consumption_pct": sc_pct,
            "revenue_eur": rev,
            "ev_bonus_eur": ev_bonus_eur,
            "feedin_revenue_eur": feed_eur,
            "savings_eur": sav_eur,
            "grid_cost_eur": cost_eur,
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

    def _summarize_report_series(
        self,
        items: list[dict[str, Any]],
        metric: str,
        *,
        override_elec_total: float | None = None,
        override_heat_total: float | None = None,
    ) -> dict[str, Any]:
        sel_key = "heat_total_kwh" if metric == "heat" else "elec_total_kwh"
        el_vals = [float(it["elec_total_kwh"]) for it in items if it.get("elec_total_kwh") is not None]
        ht_vals = [float(it["heat_total_kwh"]) for it in items if it.get("heat_total_kwh") is not None]
        et = round(override_elec_total if override_elec_total is not None else sum(el_vals), 1)
        ht = (
            round(override_heat_total, 1)
            if override_heat_total is not None
            else (round(sum(ht_vals), 1) if ht_vals else None)
        )
        jaz = round(ht / et, 2) if (ht is not None and et > 0) else None

        sel_pairs = [
            (float(it[sel_key]), str(it.get("label") or it.get("key") or ""))
            for it in items
            if it.get(sel_key) is not None
        ]
        sel_total = round(sum(v for v, _ in sel_pairs), 1) if sel_pairs else None
        if override_elec_total is not None and metric == "elec":
            sel_total = et
        elif override_heat_total is not None and metric == "heat":
            sel_total = ht
        sel_max = max(sel_pairs, key=lambda p: p[0]) if sel_pairs else None
        sel_min = min(sel_pairs, key=lambda p: p[0]) if sel_pairs else None
        sel_avg = round(sum(v for v, _ in sel_pairs) / len(sel_pairs), 1) if sel_pairs else None

        t_avgs = [float(it["outdoor_avg_c"]) for it in items if it.get("outdoor_avg_c") is not None]
        t_maxs = [
            (float(it["outdoor_max_c"]), str(it.get("label") or it.get("key") or ""))
            for it in items
            if it.get("outdoor_max_c") is not None
        ]
        t_mins = [
            (float(it["outdoor_min_c"]), str(it.get("label") or it.get("key") or ""))
            for it in items
            if it.get("outdoor_min_c") is not None
        ]
        t_avg = round(sum(t_avgs) / len(t_avgs), 1) if t_avgs else None
        t_max = max(t_maxs, key=lambda p: p[0]) if t_maxs else None
        t_min = min(t_mins, key=lambda p: p[0]) if t_mins else None

        return {
            "energy": {
                "elec_total_kwh": et,
                "heat_total_kwh": ht,
                "jaz": jaz,
                "selected_metric": metric,
                "selected_total_kwh": sel_total,
                "selected_max_kwh": round(sel_max[0], 1) if sel_max else None,
                "selected_max_label": sel_max[1] if sel_max else None,
                "selected_min_kwh": round(sel_min[0], 1) if sel_min else None,
                "selected_min_label": sel_min[1] if sel_min else None,
                "selected_avg_kwh": sel_avg,
                "bucket_count": len(sel_pairs),
            },
            "outdoor": {
                "avg_c": t_avg,
                "max_c": round(t_max[0], 1) if t_max else None,
                "max_label": t_max[1] if t_max else None,
                "min_c": round(t_min[0], 1) if t_min else None,
                "min_label": t_min[1] if t_min else None,
                "sample_count": max(len(t_avgs), len(t_maxs), len(t_mins)),
            },
        }

    def query_vitocal_report(
        self,
        *,
        date_from: str = "2023-09-21",
        date_to: str | None = None,
        granularity: str = "month",
        metric: str = "elec",
    ) -> dict[str, Any]:
        """Flexible ViCare 'Erweiterte Berichte' query with energy + outdoor min/avg/max correlation."""
        today_loc = datetime.now(BERLIN_TZ).date()
        try:
            d0 = date.fromisoformat((date_from or "2023-09-21")[:10])
        except ValueError:
            d0 = date(2023, 9, 21)
        try:
            d1 = date.fromisoformat((date_to or today_loc.isoformat())[:10])
        except ValueError:
            d1 = today_loc
        if d0 > d1:
            d0, d1 = d1, d0

        gran = (granularity or "month").strip().lower()
        if gran not in ("hour", "day", "week", "month", "year"):
            gran = "month"
        met = "heat" if (metric or "").strip().lower() == "heat" else "elec"

        d0_str = d0.isoformat()
        d1_str = d1.isoformat()
        clamped_from: str | None = None
        eff_d0 = d0
        if gran == "hour" and (d1 - d0).days > 14:
            eff_d0 = d1 - timedelta(days=13)
            clamped_from = eff_d0.isoformat()
        eff_d0_str = eff_d0.isoformat()

        items: list[dict[str, Any]] = []
        with self._lock:
            conn = self._connect()
            try:
                if gran == "hour":
                    oh_rows = conn.execute(
                        "SELECT ts_utc, date_local, hour_local, temp_avg_c, temp_min_c, temp_max_c "
                        "FROM outdoor_hourly WHERE date_local BETWEEN ? AND ? ORDER BY hour_local ASC",
                        (eff_d0_str, d1_str),
                    ).fetchall()
                    v5_rows = conn.execute(
                        "SELECT ts_utc, date_local, elec_w, thermal_w, cop, outdoor_c "
                        "FROM vitocal_5min WHERE date_local BETWEEN ? AND ? ORDER BY ts_utc ASC",
                        (eff_d0_str, d1_str),
                    ).fetchall()

                    by_hour: dict[str, dict[str, Any]] = {}
                    for r in oh_rows:
                        hl = str(r["hour_local"])
                        by_hour[hl] = {
                            "key": hl,
                            "label": f"{hl[8:10]}.{hl[5:7]} {hl[11:16]}",
                            "date_from": str(r["date_local"]),
                            "date_to": str(r["date_local"]),
                            "elec_total_kwh": None,
                            "elec_heating_kwh": None,
                            "elec_dhw_kwh": None,
                            "heat_total_kwh": None,
                            "heat_heating_kwh": None,
                            "heat_dhw_kwh": None,
                            "cop": None,
                            "outdoor_avg_c": _f(r["temp_avg_c"], 1),
                            "outdoor_min_c": _f(r["temp_min_c"], 1),
                            "outdoor_max_c": _f(r["temp_max_c"], 1),
                        }
                    e_acc: dict[str, dict[str, Any]] = {}
                    factor = 5.0 / 60.0 / 1000.0
                    for r in v5_rows:
                        ts_raw = str(r["ts_utc"])
                        try:
                            dt_loc = datetime.fromisoformat(ts_raw.replace("Z", "+00:00")).astimezone(BERLIN_TZ)
                            hl = dt_loc.strftime("%Y-%m-%d %H:00")
                            dl = dt_loc.strftime("%Y-%m-%d")
                        except ValueError:
                            hl = f"{r['date_local']} 00:00"
                            dl = str(r["date_local"])
                        b = e_acc.setdefault(hl, {"dl": dl, "el": 0.0, "ht": 0.0, "has_el": False, "has_ht": False, "temps": []})
                        if r["elec_w"] is not None:
                            b["el"] += max(0.0, float(r["elec_w"])) * factor
                            b["has_el"] = True
                        if r["thermal_w"] is not None:
                            b["ht"] += max(0.0, float(r["thermal_w"])) * factor
                            b["has_ht"] = True
                        if r["outdoor_c"] is not None:
                            b["temps"].append(float(r["outdoor_c"]))
                    for hl, b in e_acc.items():
                        it = by_hour.setdefault(
                            hl,
                            {
                                "key": hl,
                                "label": f"{hl[8:10]}.{hl[5:7]} {hl[11:16]}",
                                "date_from": b["dl"],
                                "date_to": b["dl"],
                                "elec_total_kwh": None,
                                "elec_heating_kwh": None,
                                "elec_dhw_kwh": None,
                                "heat_total_kwh": None,
                                "heat_heating_kwh": None,
                                "heat_dhw_kwh": None,
                                "cop": None,
                                "outdoor_avg_c": round(sum(b["temps"]) / len(b["temps"]), 1) if b["temps"] else None,
                                "outdoor_min_c": round(min(b["temps"]), 1) if b["temps"] else None,
                                "outdoor_max_c": round(max(b["temps"]), 1) if b["temps"] else None,
                            },
                        )
                        if b["has_el"]:
                            it["elec_total_kwh"] = round(b["el"], 2)
                        if b["has_ht"]:
                            it["heat_total_kwh"] = round(b["ht"], 2)
                        if it["heat_total_kwh"] and it["elec_total_kwh"] and it["elec_total_kwh"] > 0.05:
                            it["cop"] = round(it["heat_total_kwh"] / it["elec_total_kwh"], 2)
                    items = [by_hour[k] for k in sorted(by_hour.keys())]

                elif gran in ("day", "week"):
                    d_rows = {
                        str(r["date"]): dict(r)
                        for r in conn.execute(
                            "SELECT * FROM vitocal_daily WHERE date BETWEEN ? AND ? ORDER BY date ASC",
                            (d0_str, d1_str),
                        ).fetchall()
                    }
                    oh_day = {
                        str(r["date_local"]): dict(r)
                        for r in conn.execute(
                            "SELECT date_local, AVG(temp_avg_c) AS avg_c, MIN(temp_min_c) AS min_c, MAX(temp_max_c) AS max_c "
                            "FROM outdoor_hourly WHERE date_local BETWEEN ? AND ? GROUP BY date_local",
                            (d0_str, d1_str),
                        ).fetchall()
                    }
                    all_days = sorted(set(d_rows.keys()) | set(oh_day.keys()))
                    daily_items: list[dict[str, Any]] = []
                    for ds in all_days:
                        dr = d_rows.get(ds) or {}
                        oh = oh_day.get(ds) or {}
                        o_avg = _f(dr.get("outdoor_avg_c"), 1)
                        if o_avg is None:
                            o_avg = _f(oh.get("avg_c"), 1)
                        o_min = _f(dr.get("outdoor_min_c"), 1)
                        if o_min is None:
                            o_min = _f(oh.get("min_c"), 1)
                        o_max = _f(dr.get("outdoor_max_c"), 1)
                        if o_max is None:
                            o_max = _f(oh.get("max_c"), 1)
                        el = _f(dr.get("elec_total_kwh"), 2)
                        ht = _f(dr.get("heat_total_kwh"), 2)
                        cop = _f(dr.get("cop"), 2)
                        if cop is None and ht is not None and el is not None and el > 0.2:
                            cop = round(ht / el, 2)
                        daily_items.append(
                            {
                                "key": ds,
                                "label": f"{ds[8:10]}.{ds[5:7]}.{ds[2:4]}",
                                "date_from": ds,
                                "date_to": ds,
                                "elec_total_kwh": el,
                                "elec_heating_kwh": _f(dr.get("elec_heating_kwh"), 2),
                                "elec_dhw_kwh": _f(dr.get("elec_dhw_kwh"), 2),
                                "heat_total_kwh": ht,
                                "heat_heating_kwh": _f(dr.get("heat_heating_kwh"), 2),
                                "heat_dhw_kwh": _f(dr.get("heat_dhw_kwh"), 2),
                                "cop": cop,
                                "outdoor_avg_c": o_avg,
                                "outdoor_min_c": o_min,
                                "outdoor_max_c": o_max,
                            }
                        )
                    if gran == "day":
                        items = daily_items
                    else:
                        wk_map: dict[str, list[dict[str, Any]]] = {}
                        for it in daily_items:
                            iso_y, iso_w, _ = date.fromisoformat(it["key"]).isocalendar()
                            wk = f"{iso_y}-W{iso_w:02d}"
                            wk_map.setdefault(wk, []).append(it)
                        for wk in sorted(wk_map.keys()):
                            grp = wk_map[wk]
                            el_l = [float(x["elec_total_kwh"]) for x in grp if x["elec_total_kwh"] is not None]
                            eh_l = [float(x["elec_heating_kwh"]) for x in grp if x["elec_heating_kwh"] is not None]
                            ed_l = [float(x["elec_dhw_kwh"]) for x in grp if x["elec_dhw_kwh"] is not None]
                            ht_l = [float(x["heat_total_kwh"]) for x in grp if x["heat_total_kwh"] is not None]
                            hh_l = [float(x["heat_heating_kwh"]) for x in grp if x["heat_heating_kwh"] is not None]
                            hd_l = [float(x["heat_dhw_kwh"]) for x in grp if x["heat_dhw_kwh"] is not None]
                            t_a = [float(x["outdoor_avg_c"]) for x in grp if x["outdoor_avg_c"] is not None]
                            t_mn = [float(x["outdoor_min_c"]) for x in grp if x["outdoor_min_c"] is not None]
                            t_mx = [float(x["outdoor_max_c"]) for x in grp if x["outdoor_max_c"] is not None]
                            et_s = round(sum(el_l), 1) if el_l else None
                            ht_s = round(sum(ht_l), 1) if ht_l else None
                            items.append(
                                {
                                    "key": wk,
                                    "label": f"KW {wk[6:]} '{wk[2:4]}",
                                    "date_from": grp[0]["key"],
                                    "date_to": grp[-1]["key"],
                                    "elec_total_kwh": et_s,
                                    "elec_heating_kwh": round(sum(eh_l), 1) if eh_l else None,
                                    "elec_dhw_kwh": round(sum(ed_l), 1) if ed_l else None,
                                    "heat_total_kwh": ht_s,
                                    "heat_heating_kwh": round(sum(hh_l), 1) if hh_l else None,
                                    "heat_dhw_kwh": round(sum(hd_l), 1) if hd_l else None,
                                    "cop": round(ht_s / et_s, 2) if (ht_s and et_s and et_s > 0.5) else None,
                                    "outdoor_avg_c": round(sum(t_a) / len(t_a), 1) if t_a else None,
                                    "outdoor_min_c": round(min(t_mn), 1) if t_mn else None,
                                    "outdoor_max_c": round(max(t_mx), 1) if t_mx else None,
                                }
                            )

                elif gran == "month":
                    ym0, ym1 = d0_str[:7], d1_str[:7]
                    m_rows = {
                        str(r["ym"]): dict(r)
                        for r in conn.execute(
                            "SELECT * FROM vitocal_monthly WHERE ym BETWEEN ? AND ? ORDER BY ym ASC",
                            (ym0, ym1),
                        ).fetchall()
                    }
                    d_temp = {
                        str(r["ym"]): dict(r)
                        for r in conn.execute(
                            "SELECT substr(date, 1, 7) AS ym, AVG(outdoor_avg_c) AS avg_c, "
                            "MIN(outdoor_min_c) AS min_c, MAX(outdoor_max_c) AS max_c "
                            "FROM vitocal_daily WHERE substr(date, 1, 7) BETWEEN ? AND ? GROUP BY substr(date, 1, 7)",
                            (ym0, ym1),
                        ).fetchall()
                    }
                    oh_temp = {
                        str(r["ym"]): dict(r)
                        for r in conn.execute(
                            "SELECT substr(date_local, 1, 7) AS ym, AVG(temp_avg_c) AS avg_c, "
                            "MIN(temp_min_c) AS min_c, MAX(temp_max_c) AS max_c "
                            "FROM outdoor_hourly WHERE substr(date_local, 1, 7) BETWEEN ? AND ? GROUP BY substr(date_local, 1, 7)",
                            (ym0, ym1),
                        ).fetchall()
                    }
                    m_names = ["", "Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
                    for ym in sorted(set(m_rows.keys()) | set(d_temp.keys()) | set(oh_temp.keys())):
                        mr = m_rows.get(ym) or {}
                        dt_r = d_temp.get(ym) or {}
                        oh_r = oh_temp.get(ym) or {}
                        o_avg = _f(mr.get("outdoor_avg_c"), 1)
                        if o_avg is None:
                            o_avg = _f(dt_r.get("avg_c"), 1) or _f(oh_r.get("avg_c"), 1)
                        o_min = _f(mr.get("outdoor_min_c"), 1)
                        if o_min is None:
                            o_min = _f(dt_r.get("min_c"), 1) or _f(oh_r.get("min_c"), 1)
                        o_max = _f(mr.get("outdoor_max_c"), 1)
                        if o_max is None:
                            o_max = _f(dt_r.get("max_c"), 1) or _f(oh_r.get("max_c"), 1)
                        el = _f(mr.get("elec_total_kwh"), 1)
                        ht = _f(mr.get("heat_total_kwh"), 1)
                        cop = _f(mr.get("cop"), 2)
                        if cop is None and ht is not None and el is not None and el > 0.5:
                            cop = round(ht / el, 2)
                        m_idx = int(ym[5:7]) if len(ym) == 7 and ym[5:7].isdigit() else 0
                        m_lbl = f"{m_names[m_idx] if 1 <= m_idx <= 12 else ym[5:7]} {ym[2:4]}"
                        items.append(
                            {
                                "key": ym,
                                "label": m_lbl,
                                "date_from": f"{ym}-01",
                                "date_to": f"{ym}-31",
                                "elec_total_kwh": el,
                                "elec_heating_kwh": _f(mr.get("elec_heating_kwh"), 1),
                                "elec_dhw_kwh": _f(mr.get("elec_dhw_kwh"), 1),
                                "heat_total_kwh": ht,
                                "heat_heating_kwh": _f(mr.get("heat_heating_kwh"), 1),
                                "heat_dhw_kwh": _f(mr.get("heat_dhw_kwh"), 1),
                                "cop": cop,
                                "outdoor_avg_c": o_avg,
                                "outdoor_min_c": o_min,
                                "outdoor_max_c": o_max,
                            }
                        )

                else:  # year
                    y0, y1 = d0_str[:4], d1_str[:4]
                    tot_data = self.query_vitocal_total()
                    y_rows = {
                        str(r["year"]): dict(r)
                        for r in (tot_data.get("years") or [])
                        if y0 <= str(r.get("year") or "") <= y1
                    }
                    d_temp = {
                        str(r["yr"]): dict(r)
                        for r in conn.execute(
                            "SELECT substr(date, 1, 4) AS yr, AVG(outdoor_avg_c) AS avg_c, "
                            "MIN(outdoor_min_c) AS min_c, MAX(outdoor_max_c) AS max_c "
                            "FROM vitocal_daily WHERE substr(date, 1, 4) BETWEEN ? AND ? GROUP BY substr(date, 1, 4)",
                            (y0, y1),
                        ).fetchall()
                    }
                    m_temp = {
                        str(r["yr"]): dict(r)
                        for r in conn.execute(
                            "SELECT substr(ym, 1, 4) AS yr, AVG(outdoor_avg_c) AS avg_c, "
                            "MIN(outdoor_min_c) AS min_c, MAX(outdoor_max_c) AS max_c "
                            "FROM vitocal_monthly WHERE substr(ym, 1, 4) BETWEEN ? AND ? GROUP BY substr(ym, 1, 4)",
                            (y0, y1),
                        ).fetchall()
                    }
                    for yr in sorted(set(y_rows.keys()) | set(d_temp.keys()) | set(m_temp.keys())):
                        yr_r = y_rows.get(yr) or {}
                        dt_r = d_temp.get(yr) or {}
                        mt_r = m_temp.get(yr) or {}
                        o_avg = _f(dt_r.get("avg_c"), 1)
                        if o_avg is None:
                            o_avg = _f(mt_r.get("avg_c"), 1)
                        o_min = _f(dt_r.get("min_c"), 1)
                        if o_min is None:
                            o_min = _f(mt_r.get("min_c"), 1)
                        o_max = _f(dt_r.get("max_c"), 1)
                        if o_max is None:
                            o_max = _f(mt_r.get("max_c"), 1)
                        el = _f(yr_r.get("elec_total_kwh"), 1)
                        ht = _f(yr_r.get("heat_total_kwh"), 1)
                        cop = _f(yr_r.get("jaz"), 2) or _f(yr_r.get("cop"), 2)
                        if cop is None and ht is not None and el is not None and el > 1.0:
                            cop = round(ht / el, 2)
                        items.append(
                            {
                                "key": yr,
                                "label": yr,
                                "date_from": f"{yr}-01-01",
                                "date_to": f"{yr}-12-31",
                                "elec_total_kwh": el,
                                "elec_heating_kwh": _f(yr_r.get("elec_heating_kwh"), 1),
                                "elec_dhw_kwh": _f(yr_r.get("elec_dhw_kwh"), 1),
                                "heat_total_kwh": ht,
                                "heat_heating_kwh": _f(yr_r.get("heat_heating_kwh"), 1),
                                "heat_dhw_kwh": _f(yr_r.get("heat_dhw_kwh"), 1),
                                "cop": cop,
                                "outdoor_avg_c": o_avg,
                                "outdoor_min_c": o_min,
                                "outdoor_max_c": o_max,
                            }
                        )

                # All-time outdoor extremes & total stats (independent of view filter)
                all_m_rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT ym, elec_total_kwh, heat_total_kwh, outdoor_avg_c, outdoor_min_c, outdoor_max_c "
                        "FROM vitocal_monthly ORDER BY ym ASC"
                    ).fetchall()
                ]
                all_d_temp = conn.execute(
                    "SELECT AVG(outdoor_avg_c) AS avg_c, MIN(outdoor_min_c) AS min_c, MAX(outdoor_max_c) AS max_c "
                    "FROM vitocal_daily WHERE outdoor_avg_c IS NOT NULL OR outdoor_min_c IS NOT NULL OR outdoor_max_c IS NOT NULL"
                ).fetchone()
                all_d_min_row = conn.execute(
                    "SELECT date, outdoor_min_c FROM vitocal_daily WHERE outdoor_min_c IS NOT NULL ORDER BY outdoor_min_c ASC LIMIT 1"
                ).fetchone()
                all_d_max_row = conn.execute(
                    "SELECT date, outdoor_max_c FROM vitocal_daily WHERE outdoor_max_c IS NOT NULL ORDER BY outdoor_max_c DESC LIMIT 1"
                ).fetchone()
            finally:
                conn.close()

        tot_summary = (self.query_vitocal_total() or {}).get("summary") or {}
        # Build all-time items list from monthly archive for max/min bucket stats, overriding exact annual totals & daily extremes
        all_m_items = [
            {
                "key": r["ym"],
                "label": r["ym"],
                "elec_total_kwh": _f(r.get("elec_total_kwh"), 1),
                "heat_total_kwh": _f(r.get("heat_total_kwh"), 1),
                "outdoor_avg_c": _f(r.get("outdoor_avg_c"), 1),
                "outdoor_min_c": _f(r.get("outdoor_min_c"), 1),
                "outdoor_max_c": _f(r.get("outdoor_max_c"), 1),
            }
            for r in all_m_rows
        ]
        total_stats = self._summarize_report_series(
            all_m_items,
            met,
            override_elec_total=_f(tot_summary.get("elec_total_kwh"), 1),
            override_heat_total=_f(tot_summary.get("heat_total_kwh"), 1),
        )
        if all_d_temp and all_d_temp["avg_c"] is not None:
            total_stats["outdoor"]["avg_c"] = round(float(all_d_temp["avg_c"]), 1)
        if all_d_min_row and all_d_min_row["outdoor_min_c"] is not None:
            d_m = str(all_d_min_row["date"])
            total_stats["outdoor"]["min_c"] = round(float(all_d_min_row["outdoor_min_c"]), 1)
            total_stats["outdoor"]["min_label"] = f"{d_m[8:10]}.{d_m[5:7]}.{d_m[:4]}"
        if all_d_max_row and all_d_max_row["outdoor_max_c"] is not None:
            d_x = str(all_d_max_row["date"])
            total_stats["outdoor"]["max_c"] = round(float(all_d_max_row["outdoor_max_c"]), 1)
            total_stats["outdoor"]["max_label"] = f"{d_x[8:10]}.{d_x[5:7]}.{d_x[:4]}"

        view_stats = self._summarize_report_series(items, met)
        return {
            "date_from": d0_str,
            "date_to": d1_str,
            "effective_from": clamped_from or d0_str,
            "granularity": gran,
            "metric": met,
            "items": items,
            "view_stats": view_stats,
            "total_stats": total_stats,
        }

    # ── Consumer Source Mix & Wallbox Sessions (v1.41.0) ──────────────────────

    CONSUMER_KEYS: tuple[str, ...] = ("wattpilot_1", "wattpilot_2", "vitocal", "rest_house")
    CONSUMER_META: dict[str, dict[str, str]] = {
        "wattpilot_1": {"label": "Wattpilot 1", "icon": "🔌"},
        "wattpilot_2": {"label": "Wattpilot 2", "icon": "🔌"},
        "vitocal": {
            "label": "Heizung (Vitocal + Vitotrans)",
            "icon": "🔥",
            "note": "Smart Meter Heizung inkl. Frischwassermodul Vitotrans & Zirkulation",
        },
        "rest_house": {"label": "Rest-Haushalt", "icon": "🏠"},
    }

    @staticmethod
    def _format_mix_entry(
        *,
        pv_kwh: float,
        byd_kwh: float,
        grid_kwh: float,
        grid_cost_eur: float,
        savings_eur: float,
        meta: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        pv = max(0.0, float(pv_kwh or 0.0))
        byd = max(0.0, float(byd_kwh or 0.0))
        grid = max(0.0, float(grid_kwh or 0.0))
        tot = pv + byd + grid
        if tot > 1e-6:
            pv_pct = round((pv / tot) * 100.0, 1)
            byd_pct = round((byd / tot) * 100.0, 1)
            grid_pct = round(max(0.0, 100.0 - pv_pct - byd_pct), 1)
        else:
            pv_pct = 0.0
            byd_pct = 0.0
            grid_pct = 0.0
        cost = round(max(0.0, float(grid_cost_eur or 0.0)), 2)
        sav = round(max(0.0, float(savings_eur or 0.0)), 2)
        eff = round(cost / tot, 4) if tot > 0.001 else 0.0
        out: dict[str, Any] = {
            "pv_kwh": round(pv, 3),
            "byd_kwh": round(byd, 3),
            "grid_kwh": round(grid, 3),
            "total_kwh": round(tot, 3),
            "pv_pct": pv_pct,
            "byd_pct": byd_pct,
            "grid_pct": grid_pct,
            "grid_cost_eur": cost,
            "savings_eur": sav,
            "effective_eur_kwh": eff,
        }
        if meta:
            out["label"] = meta.get("label", "")
            out["icon"] = meta.get("icon", "")
            if meta.get("note"):
                out["note"] = meta["note"]
        return out

    def add_consumer_source_deltas(
        self,
        date_local: str,
        deltas: dict[str, dict[str, float]],
    ) -> int:
        """Atomically increment daily PV/BYD/Grid kWh counters per consumer."""
        d = str(date_local or "").strip()[:10]
        if len(d) != 10 or not deltas:
            return 0
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows: list[tuple[str, str, float, float, float, float, str]] = []
        for consumer, vals in deltas.items():
            if consumer not in self.CONSUMER_KEYS or not isinstance(vals, dict):
                continue
            pv = max(0.0, float(vals.get("pv_kwh") or 0.0))
            byd = max(0.0, float(vals.get("byd_kwh") or 0.0))
            grid = max(0.0, float(vals.get("grid_kwh") or 0.0))
            tot = pv + byd + grid
            if tot <= 1e-9:
                continue
            rows.append((d, consumer, pv, byd, grid, tot, now_iso))
        if not rows:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO consumer_source_daily (
                        date, consumer, pv_kwh, byd_kwh, grid_kwh, total_kwh, updated_at, estimated
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                    ON CONFLICT(date, consumer) DO UPDATE SET
                        pv_kwh = CASE WHEN consumer_source_daily.estimated = 1 THEN excluded.pv_kwh ELSE consumer_source_daily.pv_kwh + excluded.pv_kwh END,
                        byd_kwh = CASE WHEN consumer_source_daily.estimated = 1 THEN excluded.byd_kwh ELSE consumer_source_daily.byd_kwh + excluded.byd_kwh END,
                        grid_kwh = CASE WHEN consumer_source_daily.estimated = 1 THEN excluded.grid_kwh ELSE consumer_source_daily.grid_kwh + excluded.grid_kwh END,
                        total_kwh = CASE WHEN consumer_source_daily.estimated = 1 THEN excluded.total_kwh ELSE consumer_source_daily.total_kwh + excluded.total_kwh END,
                        estimated = 0,
                        updated_at = excluded.updated_at
                    """,
                    rows,
                )
                conn.commit()
                return len(rows)
            finally:
                conn.close()

    def query_consumer_source(
        self,
        range_kind: str = "day",
        ref_date: str | None = None,
        tariffs: list[dict[str, Any]] | None = None,
        pending_today: dict[str, dict[str, float]] | None = None,
        today_str: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate PV/BYD/Grid kWh, % shares, grid costs and PV/BYD savings per consumer."""
        t_str = (today_str or datetime.now(BERLIN_TZ).strftime("%Y-%m-%d"))[:10]
        rk = (range_kind or "day").strip().lower()
        if rk not in ("day", "month", "year", "total"):
            rk = "day"
        ref = str(ref_date or t_str).strip()
        t_list = tariffs if tariffs is not None else self.list_tariffs()

        with self._lock:
            conn = self._connect()
            try:
                if rk == "day":
                    key = ref[:10]
                    rows = conn.execute(
                        "SELECT date, consumer, pv_kwh, byd_kwh, grid_kwh, estimated FROM consumer_source_daily WHERE date = ?",
                        (key,),
                    ).fetchall()
                    include_today = key == t_str
                elif rk == "month":
                    key = ref[:7]
                    rows = conn.execute(
                        "SELECT date, consumer, pv_kwh, byd_kwh, grid_kwh, estimated FROM consumer_source_daily WHERE date LIKE ?",
                        (f"{key}%",),
                    ).fetchall()
                    include_today = key == t_str[:7]
                elif rk == "year":
                    key = ref[:4]
                    rows = conn.execute(
                        "SELECT date, consumer, pv_kwh, byd_kwh, grid_kwh, estimated FROM consumer_source_daily WHERE date LIKE ?",
                        (f"{key}%",),
                    ).fetchall()
                    include_today = key == t_str[:4]
                else:
                    key = "total"
                    rows = conn.execute(
                        "SELECT date, consumer, pv_kwh, byd_kwh, grid_kwh, estimated FROM consumer_source_daily"
                    ).fetchall()
                    include_today = True
                first_row = conn.execute(
                    "SELECT MIN(date) AS first_date FROM consumer_source_daily"
                ).fetchone()
                first_date = first_row["first_date"] if first_row else None
            finally:
                conn.close()

        acc: dict[str, dict[str, float]] = {
            c: {"pv": 0.0, "byd": 0.0, "grid": 0.0, "cost": 0.0, "sav": 0.0}
            for c in self.CONSUMER_KEYS
        }
        tariff_cache: dict[str, float] = {}
        has_estimated = False

        def _imp_rate(d_iso: str) -> float:
            if d_iso not in tariff_cache:
                imp_p, _ = lookup_tariff_for_date(d_iso, t_list)
                tariff_cache[d_iso] = imp_p
            return tariff_cache[d_iso]

        for r in rows:
            c = str(r["consumer"] or "")
            if c not in acc:
                continue
            if int(r["estimated"] or 0) == 1:
                has_estimated = True
            d_iso = str(r["date"] or t_str)[:10]
            pv = max(0.0, float(r["pv_kwh"] or 0.0))
            byd = max(0.0, float(r["byd_kwh"] or 0.0))
            grid = max(0.0, float(r["grid_kwh"] or 0.0))
            rate = _imp_rate(d_iso)
            acc[c]["pv"] += pv
            acc[c]["byd"] += byd
            acc[c]["grid"] += grid
            acc[c]["cost"] += grid * rate
            acc[c]["sav"] += (pv + byd) * rate

        if include_today and pending_today:
            rate_today = _imp_rate(t_str)
            for c, vals in pending_today.items():
                if c not in acc or not isinstance(vals, dict):
                    continue
                pv = max(0.0, float(vals.get("pv_kwh") or 0.0))
                byd = max(0.0, float(vals.get("byd_kwh") or 0.0))
                grid = max(0.0, float(vals.get("grid_kwh") or 0.0))
                if pv + byd + grid <= 1e-9:
                    continue
                acc[c]["pv"] += pv
                acc[c]["byd"] += byd
                acc[c]["grid"] += grid
                acc[c]["cost"] += grid * rate_today
                acc[c]["sav"] += (pv + byd) * rate_today
                if first_date is None:
                    first_date = t_str

        consumers: dict[str, dict[str, Any]] = {}
        tot_pv = tot_byd = tot_grid = tot_cost = tot_sav = 0.0
        for c in self.CONSUMER_KEYS:
            a = acc[c]
            tot_pv += a["pv"]
            tot_byd += a["byd"]
            tot_grid += a["grid"]
            tot_cost += a["cost"]
            tot_sav += a["sav"]
            consumers[c] = self._format_mix_entry(
                pv_kwh=a["pv"],
                byd_kwh=a["byd"],
                grid_kwh=a["grid"],
                grid_cost_eur=a["cost"],
                savings_eur=a["sav"],
                meta=self.CONSUMER_META.get(c),
            )

        total_entry = self._format_mix_entry(
            pv_kwh=tot_pv,
            byd_kwh=tot_byd,
            grid_kwh=tot_grid,
            grid_cost_eur=tot_cost,
            savings_eur=tot_sav,
            meta={"label": "Gesamt", "icon": "⚡"},
        )
        return {
            "range": rk,
            "ref_date": key,
            "model": "proportional",
            "first_date": first_date,
            "has_data": total_entry["total_kwh"] > 0.0,
            "has_estimated": has_estimated,
            "consumers": consumers,
            "total": total_entry,
        }

    # ── Wattpilot CSV Import & Session History (v1.43.0) ──────────────────────

    @staticmethod
    def _parse_de_float(val: Any) -> float | None:
        if val is None:
            return None
        s = str(val).strip().replace(" ", "")
        if not s:
            return None
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        try:
            n = float(s)
            return n if n == n else None
        except ValueError:
            return None

    @staticmethod
    def _parse_wp_dt(raw: str) -> datetime | None:
        s = str(raw or "").strip()
        if not s:
            return None
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(s[:19], fmt)
            except ValueError:
                continue
        return None

    @classmethod
    def parse_wattpilot_csv(
        cls,
        csv_text: str,
        *,
        consumer: str | None = None,
        filename: str = "",
    ) -> tuple[str, list[dict[str, Any]]]:
        """Parse an official Fronius Wattpilot CSV export into normalized session dicts."""
        fn_l = str(filename or "").lower()
        c_key = str(consumer or "").strip().lower()
        if c_key not in ("wattpilot_1", "wattpilot_2"):
            if "91011720" in fn_l or "wattpilot_2" in fn_l or "wattpilot-2" in fn_l or "wp2" in fn_l:
                c_key = "wattpilot_2"
            else:
                c_key = "wattpilot_1"

        clean_text = (csv_text or "").lstrip("\ufeff")
        if not clean_text.strip():
            return c_key, []
        sample = clean_text[:2048]
        delim = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.DictReader(io.StringIO(clean_text), delimiter=delim)
        sessions: list[dict[str, Any]] = []
        for idx, row in enumerate(reader, start=1):
            if not isinstance(row, dict):
                continue
            no_raw = (row.get("Ladevorgang") or row.get("Session") or "").strip()
            try:
                sess_no = int(float(no_raw)) if no_raw else idx
            except ValueError:
                sess_no = idx
            start_raw = (row.get("Start") or "").strip()
            end_raw = (row.get("Ende") or row.get("End") or "").strip()
            dt_start = cls._parse_wp_dt(start_raw)
            dt_end = cls._parse_wp_dt(end_raw)
            dt_ref = dt_start or dt_end
            if dt_ref is None:
                continue
            energy_kwh = cls._parse_de_float(row.get("Energie [kWh]") or row.get("Energy [kWh]")) or 0.0
            eco_pct = cls._parse_de_float(row.get("Eco-Modus [%]") or row.get("Eco Mode [%]")) or 0.0
            nt_pct = cls._parse_de_float(row.get("Next-Trip-Modus [%]") or row.get("Next Trip Mode [%]")) or 0.0
            max_kw = cls._parse_de_float(row.get("Max. Leistung [kW]") or row.get("Max. Power [kW]"))
            max_a = cls._parse_de_float(row.get("Max. Strom [A]") or row.get("Max. Current [A]"))
            m_start = cls._parse_de_float(row.get("Zählerstand Anfang [kWh]"))
            m_end = cls._parse_de_float(row.get("Zählerstand Ende [kWh]"))
            sessions.append(
                {
                    "consumer": c_key,
                    "session_no": sess_no,
                    "date_local": dt_ref.strftime("%Y-%m-%d"),
                    "started_at": dt_start.strftime("%Y-%m-%dT%H:%M:%S") if dt_start else dt_ref.strftime("%Y-%m-%dT%H:%M:%S"),
                    "ended_at": dt_end.strftime("%Y-%m-%dT%H:%M:%S") if dt_end else "",
                    "total_duration": str(row.get("Gesamtzeit") or "").strip(),
                    "charge_duration": str(row.get("Ladezeit") or "").strip(),
                    "energy_kwh": round(max(0.0, energy_kwh), 3),
                    "eco_pct": round(max(0.0, min(100.0, eco_pct)), 1),
                    "next_trip_pct": round(max(0.0, min(100.0, nt_pct)), 1),
                    "max_kw": round(max_kw, 2) if max_kw is not None else None,
                    "max_a": round(max_a, 1) if max_a is not None else None,
                    "meter_start_kwh": round(m_start, 3) if m_start is not None else None,
                    "meter_end_kwh": round(m_end, 3) if m_end is not None else None,
                    "chip_name": str(row.get("ID Chip Name") or "").strip(),
                }
            )
        return c_key, sessions

    def import_wattpilot_csv(
        self,
        csv_text: str,
        *,
        consumer: str | None = None,
        filename: str = "",
    ) -> dict[str, Any]:
        """Import Wattpilot CSV sessions, update solar_daily/monthly ev_kwh, and backfill estimated historical source mix."""
        c_key, sessions = self.parse_wattpilot_csv(csv_text, consumer=consumer, filename=filename)
        if not sessions:
            raise ValueError("Keine gültigen Wattpilot-Ladevorgänge in der CSV gefunden.")

        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            conn = self._connect()
            try:
                # Load daily & monthly solar balances for PV/BYD/Grid estimation
                sd_map = {
                    str(r["date"]): dict(r)
                    for r in conn.execute(
                        "SELECT date, pv_kwh, load_kwh, grid_export_kwh, grid_import_kwh, batt_charge_kwh, batt_discharge_kwh FROM solar_daily"
                    ).fetchall()
                }
                sm_map = {
                    str(r["ym"]): dict(r)
                    for r in conn.execute(
                        "SELECT ym, pv_kwh, load_kwh, grid_export_kwh, grid_import_kwh, batt_charge_kwh, batt_discharge_kwh FROM solar_monthly"
                    ).fetchall()
                }
                vd_map = {
                    str(r["date"]): max(0.0, float(r["elec_total_kwh"] or 0.0))
                    for r in conn.execute("SELECT date, elec_total_kwh FROM vitocal_daily WHERE elec_total_kwh IS NOT NULL").fetchall()
                }

                def _day_shares(d_iso: str, eco_pct: float = 0.0) -> tuple[float, float, float]:
                    src = sd_map.get(d_iso) or sm_map.get(d_iso[:7])
                    if not src:
                        return (0.0, 0.0, 1.0)
                    pv = max(0.0, float(src.get("pv_kwh") or 0.0))
                    exp = max(0.0, float(src.get("grid_export_kwh") or 0.0))
                    b_ch = max(0.0, float(src.get("batt_charge_kwh") or 0.0))
                    b_dis = max(0.0, float(src.get("batt_discharge_kwh") or 0.0))
                    imp = max(0.0, float(src.get("grid_import_kwh") or 0.0))
                    dir_pv = max(0.0, pv - exp - b_ch)
                    tot = dir_pv + b_dis + imp
                    if tot <= 1e-6:
                        return (0.0, 0.0, 1.0)
                    f_pv = dir_pv / tot
                    f_byd = b_dis / tot
                    f_grid = imp / tot
                    # If Eco-Mode (PV surplus charging) was active on a day with PV, boost PV share realistically
                    if eco_pct > 5.0 and dir_pv > 0.2:
                        eco_frac = min(0.95, eco_pct / 100.0)
                        boosted_pv = max(f_pv, min(0.92, f_pv * 0.4 + eco_frac * 0.6))
                        rem = max(0.0, 1.0 - boosted_pv)
                        non_pv = f_byd + f_grid
                        if non_pv > 1e-6:
                            f_byd = rem * (f_byd / non_pv)
                            f_grid = rem * (f_grid / non_pv)
                        else:
                            f_byd = 0.0
                            f_grid = rem
                        f_pv = boosted_pv
                    return (f_pv, f_byd, f_grid)

                # 1) Upsert all parsed sessions into wallbox_session_history
                hist_rows = []
                for s in sessions:
                    f_pv, f_byd, f_grid = _day_shares(s["date_local"], s["eco_pct"])
                    en = s["energy_kwh"]
                    hist_rows.append(
                        (
                            s["consumer"],
                            s["session_no"],
                            s["date_local"],
                            s["started_at"],
                            s["ended_at"],
                            s["total_duration"],
                            s["charge_duration"],
                            en,
                            s["eco_pct"],
                            s["next_trip_pct"],
                            s["max_kw"],
                            s["max_a"],
                            s["meter_start_kwh"],
                            s["meter_end_kwh"],
                            s["chip_name"],
                            round(en * f_pv, 3),
                            round(en * f_byd, 3),
                            round(en * f_grid, 3),
                            1,
                            "wattpilot_csv",
                        )
                    )

                conn.executemany(
                    """
                    INSERT INTO wallbox_session_history (
                        consumer, session_no, date_local, started_at, ended_at,
                        total_duration, charge_duration, energy_kwh, eco_pct, next_trip_pct,
                        max_kw, max_a, meter_start_kwh, meter_end_kwh, chip_name,
                        pv_kwh, byd_kwh, grid_kwh, estimated, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(consumer, session_no) DO UPDATE SET
                        date_local = excluded.date_local,
                        started_at = excluded.started_at,
                        ended_at = excluded.ended_at,
                        total_duration = excluded.total_duration,
                        charge_duration = excluded.charge_duration,
                        energy_kwh = excluded.energy_kwh,
                        eco_pct = excluded.eco_pct,
                        next_trip_pct = excluded.next_trip_pct,
                        max_kw = excluded.max_kw,
                        max_a = excluded.max_a,
                        meter_start_kwh = excluded.meter_start_kwh,
                        meter_end_kwh = excluded.meter_end_kwh,
                        chip_name = excluded.chip_name,
                        pv_kwh = CASE WHEN wallbox_session_history.estimated = 0 THEN wallbox_session_history.pv_kwh ELSE excluded.pv_kwh END,
                        byd_kwh = CASE WHEN wallbox_session_history.estimated = 0 THEN wallbox_session_history.byd_kwh ELSE excluded.byd_kwh END,
                        grid_kwh = CASE WHEN wallbox_session_history.estimated = 0 THEN wallbox_session_history.grid_kwh ELSE excluded.grid_kwh END
                    """,
                    hist_rows,
                )

                # 2) Re-aggregate total ev_kwh per date & month from ALL wallbox_session_history rows
                ev_day_rows = conn.execute(
                    "SELECT date_local, SUM(energy_kwh) AS ev_kwh FROM wallbox_session_history GROUP BY date_local"
                ).fetchall()
                updated_days = 0
                for r in ev_day_rows:
                    d_iso = str(r["date_local"])
                    ev_k = round(float(r["ev_kwh"] or 0.0), 3)
                    cur = conn.execute(
                        "UPDATE solar_daily SET ev_kwh = ? WHERE date = ?",
                        (ev_k, d_iso),
                    )
                    if cur.rowcount > 0:
                        updated_days += 1

                ev_mon_rows = conn.execute(
                    "SELECT substr(date_local, 1, 7) AS ym, SUM(energy_kwh) AS ev_kwh FROM wallbox_session_history GROUP BY substr(date_local, 1, 7)"
                ).fetchall()
                updated_months = 0
                for r in ev_mon_rows:
                    ym = str(r["ym"])
                    ev_k = round(float(r["ev_kwh"] or 0.0), 3)
                    cur = conn.execute(
                        "UPDATE solar_monthly SET ev_kwh = ? WHERE ym = ?",
                        (ev_k, ym),
                    )
                    if cur.rowcount > 0:
                        updated_months += 1

                # 3) Backfill estimated consumer_source_daily for historical dates (NEVER overwriting estimated=0 live data!)
                measured_pairs = {
                    (str(r["date"]), str(r["consumer"]))
                    for r in conn.execute(
                        "SELECT date, consumer FROM consumer_source_daily WHERE estimated = 0"
                    ).fetchall()
                }
                wb_by_day_c = conn.execute(
                    """
                    SELECT date_local, consumer,
                           SUM(COALESCE(pv_kwh, 0)) AS pv_kwh,
                           SUM(COALESCE(byd_kwh, 0)) AS byd_kwh,
                           SUM(COALESCE(grid_kwh, 0)) AS grid_kwh,
                           SUM(energy_kwh) AS total_kwh
                    FROM wallbox_session_history
                    GROUP BY date_local, consumer
                    """
                ).fetchall()
                wb_day_totals: dict[str, float] = {}
                est_rows: list[tuple[str, str, float, float, float, float, str, int]] = []
                for r in wb_by_day_c:
                    d_iso = str(r["date_local"])
                    cons = str(r["consumer"])
                    tot = max(0.0, float(r["total_kwh"] or 0.0))
                    wb_day_totals[d_iso] = wb_day_totals.get(d_iso, 0.0) + tot
                    if (d_iso, cons) in measured_pairs or tot <= 1e-6:
                        continue
                    est_rows.append(
                        (
                            d_iso,
                            cons,
                            round(float(r["pv_kwh"] or 0.0), 3),
                            round(float(r["byd_kwh"] or 0.0), 3),
                            round(float(r["grid_kwh"] or 0.0), 3),
                            round(tot, 3),
                            now_iso,
                            1,
                        )
                    )

                # Also backfill estimated vitocal & rest_house for historical solar_daily days without measured rows
                for d_iso, sd in sd_map.items():
                    f_pv, f_byd, f_grid = _day_shares(d_iso, 0.0)
                    load_kwh = max(0.0, float(sd.get("load_kwh") or 0.0))
                    vit_kwh = vd_map.get(d_iso, 0.0)
                    wb_kwh = wb_day_totals.get(d_iso, 0.0)
                    if load_kwh > 0 and (vit_kwh + wb_kwh) > load_kwh:
                        vit_kwh = max(0.0, load_kwh - wb_kwh)
                    rest_kwh = max(0.0, load_kwh - vit_kwh - wb_kwh)
                    if vit_kwh > 0.001 and (d_iso, "vitocal") not in measured_pairs:
                        est_rows.append(
                            (
                                d_iso,
                                "vitocal",
                                round(vit_kwh * f_pv, 3),
                                round(vit_kwh * f_byd, 3),
                                round(vit_kwh * f_grid, 3),
                                round(vit_kwh, 3),
                                now_iso,
                                1,
                            )
                        )
                    if rest_kwh > 0.001 and (d_iso, "rest_house") not in measured_pairs:
                        est_rows.append(
                            (
                                d_iso,
                                "rest_house",
                                round(rest_kwh * f_pv, 3),
                                round(rest_kwh * f_byd, 3),
                                round(rest_kwh * f_grid, 3),
                                round(rest_kwh, 3),
                                now_iso,
                                1,
                            )
                        )

                if est_rows:
                    conn.executemany(
                        """
                        INSERT INTO consumer_source_daily (
                            date, consumer, pv_kwh, byd_kwh, grid_kwh, total_kwh, updated_at, estimated
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(date, consumer) DO UPDATE SET
                            pv_kwh = excluded.pv_kwh,
                            byd_kwh = excluded.byd_kwh,
                            grid_kwh = excluded.grid_kwh,
                            total_kwh = excluded.total_kwh,
                            updated_at = excluded.updated_at,
                            estimated = 1
                        WHERE consumer_source_daily.estimated = 1
                        """,
                        est_rows,
                    )

                conn.execute(
                    "INSERT INTO migration_log (ts_utc, source, status, details_json) VALUES (?, ?, ?, ?)",
                    (
                        now_iso,
                        f"wattpilot_csv:{c_key}",
                        "ok",
                        json.dumps(
                            {
                                "consumer": c_key,
                                "filename": filename,
                                "sessions": len(sessions),
                                "total_kwh": round(sum(s["energy_kwh"] for s in sessions), 2),
                                "updated_days": updated_days,
                                "updated_months": updated_months,
                                "estimated_rows": len(est_rows),
                            }
                        ),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        dates = [s["date_local"] for s in sessions]
        return {
            "status": "ok",
            "consumer": c_key,
            "sessions_imported": len(sessions),
            "total_kwh": round(sum(s["energy_kwh"] for s in sessions), 2),
            "first_date": min(dates),
            "last_date": max(dates),
            "updated_solar_days": updated_days,
            "updated_solar_months": updated_months,
        }

    def record_live_wallbox_session(self, consumer: str, session: dict[str, Any]) -> None:
        """Append a completed live-measured wallbox session into wallbox_session_history."""
        if consumer not in ("wattpilot_1", "wattpilot_2") or not isinstance(session, dict):
            return
        pv = max(0.0, float(session.get("pv_kwh") or 0.0))
        byd = max(0.0, float(session.get("byd_kwh") or 0.0))
        grid = max(0.0, float(session.get("grid_kwh") or 0.0))
        tot = pv + byd + grid
        if tot < 0.05:
            return
        started = str(session.get("started_at") or "")
        ended = str(session.get("ended_at") or "")
        d_local = (started or ended or datetime.now(BERLIN_TZ).strftime("%Y-%m-%d"))[:10]
        with self._lock:
            conn = self._connect()
            try:
                r = conn.execute(
                    "SELECT COALESCE(MAX(session_no), 0) AS mx FROM wallbox_session_history WHERE consumer = ?",
                    (consumer,),
                ).fetchone()
                next_no = int(r["mx"] or 0) + 1
                conn.execute(
                    """
                    INSERT INTO wallbox_session_history (
                        consumer, session_no, date_local, started_at, ended_at,
                        energy_kwh, pv_kwh, byd_kwh, grid_kwh, estimated, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'local')
                    """,
                    (
                        consumer,
                        next_no,
                        d_local,
                        started[:19],
                        ended[:19],
                        round(tot, 3),
                        round(pv, 3),
                        round(byd, 3),
                        round(grid, 3),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def query_wallbox_history(
        self,
        *,
        consumer: str = "all",
        range_kind: str = "total",
        ref_date: str | None = None,
        limit: int = 30,
        offset: int = 0,
        tariffs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return paginated Wattpilot charging history + summary stats."""
        t_list = tariffs if tariffs is not None else self.list_tariffs()
        c_filt = str(consumer or "all").strip().lower()
        rk = str(range_kind or "total").strip().lower()
        today_str = datetime.now(BERLIN_TZ).strftime("%Y-%m-%d")
        ref = str(ref_date or today_str).strip()

        where: list[str] = []
        params: list[Any] = []
        if c_filt in ("wattpilot_1", "wattpilot_2"):
            where.append("consumer = ?")
            params.append(c_filt)
        if rk == "day":
            where.append("date_local = ?")
            params.append(ref[:10])
        elif rk == "month":
            where.append("date_local LIKE ?")
            params.append(f"{ref[:7]}%")
        elif rk == "year":
            where.append("date_local LIKE ?")
            params.append(f"{ref[:4]}%")

        w_sql = f"WHERE {' AND '.join(where)}" if where else ""
        lim = max(1, min(200, int(limit or 30)))
        off = max(0, int(offset or 0))

        with self._lock:
            conn = self._connect()
            try:
                agg = conn.execute(
                    f"""
                    SELECT COUNT(*) AS cnt,
                           COALESCE(SUM(energy_kwh), 0) AS tot_kwh,
                           COALESCE(AVG(eco_pct), 0) AS avg_eco,
                           COALESCE(SUM(CASE WHEN consumer='wattpilot_1' THEN energy_kwh ELSE 0 END), 0) AS wp1_kwh,
                           COALESCE(SUM(CASE WHEN consumer='wattpilot_2' THEN energy_kwh ELSE 0 END), 0) AS wp2_kwh,
                           MIN(date_local) AS first_date,
                           MAX(date_local) AS last_date
                    FROM wallbox_session_history
                    {w_sql}
                    """,
                    params,
                ).fetchone()
                rows = conn.execute(
                    f"""
                    SELECT * FROM wallbox_session_history
                    {w_sql}
                    ORDER BY started_at DESC, session_no DESC
                    LIMIT ? OFFSET ?
                    """,
                    [*params, lim, off],
                ).fetchall()
            finally:
                conn.close()

        items: list[dict[str, Any]] = []
        for r in rows:
            d_iso = str(r["date_local"] or today_str)[:10]
            imp_p, _ = lookup_tariff_for_date(d_iso, t_list)
            pv = max(0.0, float(r["pv_kwh"] or 0.0))
            byd = max(0.0, float(r["byd_kwh"] or 0.0))
            grid = max(0.0, float(r["grid_kwh"] or 0.0))
            en = max(0.0, float(r["energy_kwh"] or 0.0))
            mix = self._format_mix_entry(
                pv_kwh=pv,
                byd_kwh=byd,
                grid_kwh=grid if (pv + byd + grid) > 1e-6 else en,
                grid_cost_eur=(grid if (pv + byd + grid) > 1e-6 else en) * imp_p,
                savings_eur=(pv + byd) * imp_p,
            )
            items.append(
                {
                    "consumer": r["consumer"],
                    "session_no": int(r["session_no"]),
                    "date_local": d_iso,
                    "started_at": str(r["started_at"] or ""),
                    "ended_at": str(r["ended_at"] or ""),
                    "total_duration": str(r["total_duration"] or ""),
                    "charge_duration": str(r["charge_duration"] or ""),
                    "energy_kwh": round(en, 2),
                    "eco_pct": round(float(r["eco_pct"] or 0.0), 0),
                    "max_kw": _f(r["max_kw"], 1),
                    "max_a": _f(r["max_a"], 1),
                    "chip_name": str(r["chip_name"] or ""),
                    "estimated": bool(r["estimated"]),
                    "pv_pct": mix["pv_pct"],
                    "byd_pct": mix["byd_pct"],
                    "grid_pct": mix["grid_pct"],
                    "grid_cost_eur": mix["grid_cost_eur"],
                    "savings_eur": mix["savings_eur"],
                }
            )

        return {
            "consumer": c_filt,
            "range": rk,
            "ref_date": ref,
            "total_count": int(agg["cnt"] or 0),
            "total_kwh": round(float(agg["tot_kwh"] or 0.0), 1),
            "avg_eco_pct": round(float(agg["avg_eco"] or 0.0), 0),
            "wp1_kwh": round(float(agg["wp1_kwh"] or 0.0), 1),
            "wp2_kwh": round(float(agg["wp2_kwh"] or 0.0), 1),
            "first_date": agg["first_date"],
            "last_date": agg["last_date"],
            "limit": lim,
            "offset": off,
            "items": items,
        }

    def upsert_solarweb_5min_bulk(
        self,
        *,
        solar_5min: list[list[Any]] | None = None,
        solar_daily: list[dict[str, Any]] | None = None,
        consumer_source_daily: list[list[Any]] | None = None,
        label: str = "solarweb_5min",
    ) -> dict[str, int]:
        """Fast single-transaction bulk import for 5-minute Solar.web archive batches."""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        today_str = datetime.now(BERLIN_TZ).strftime("%Y-%m-%d")
        n_5m = 0
        n_day = 0
        n_csd = 0

        with self._lock:
            conn = self._connect()
            try:
                if solar_5min:
                    rows_5m = [
                        (
                            str(r[0]),
                            str(r[1]),
                            _f(r[2], 1),
                            _f(r[3], 1),
                            _f(r[4], 1),
                            _f(r[5], 1),
                            _f(r[6], 1),
                            _f(r[7], 1),
                            _f(r[8], 1),
                            _f(r[9], 1),
                            _f(r[10], 1),
                            _f(r[11], 1),
                            "solarweb_5min",
                        )
                        for r in solar_5min
                        if isinstance(r, (list, tuple)) and len(r) >= 12 and r[0] and r[1]
                    ]
                    if rows_5m:
                        conn.executemany(
                            """
                            INSERT INTO solar_5min (
                                ts_utc, date_local, pv_w, load_w, grid_import_w, grid_export_w,
                                batt_charge_w, batt_discharge_w, batt_soc_pct, self_consumption_w,
                                ev_w, vitocal_w, source
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(ts_utc) DO UPDATE SET
                                pv_w = COALESCE(excluded.pv_w, solar_5min.pv_w),
                                load_w = COALESCE(excluded.load_w, solar_5min.load_w),
                                grid_import_w = COALESCE(excluded.grid_import_w, solar_5min.grid_import_w),
                                grid_export_w = COALESCE(excluded.grid_export_w, solar_5min.grid_export_w),
                                batt_charge_w = COALESCE(excluded.batt_charge_w, solar_5min.batt_charge_w),
                                batt_discharge_w = COALESCE(excluded.batt_discharge_w, solar_5min.batt_discharge_w),
                                batt_soc_pct = COALESCE(excluded.batt_soc_pct, solar_5min.batt_soc_pct),
                                self_consumption_w = COALESCE(excluded.self_consumption_w, solar_5min.self_consumption_w),
                                ev_w = COALESCE(excluded.ev_w, solar_5min.ev_w),
                                vitocal_w = COALESCE(excluded.vitocal_w, solar_5min.vitocal_w),
                                source = excluded.source
                            """,
                            rows_5m,
                        )
                        n_5m = len(rows_5m)

                if solar_daily:
                    rows_d = []
                    for raw in solar_daily:
                        d = str(raw.get("date") or "").strip()[:10]
                        if len(d) != 10:
                            continue
                        r = self._finalize_solar_row(raw)
                        rows_d.append(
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
                                "solarweb_5min",
                            )
                        )
                    if rows_d:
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
                                source = excluded.source
                            """,
                            rows_d,
                        )
                        n_day = len(rows_d)

                if consumer_source_daily:
                    rows_c = []
                    for r in consumer_source_daily:
                        if not isinstance(r, (list, tuple)) or len(r) < 6:
                            continue
                        d = str(r[0])[:10]
                        c = str(r[1])
                        if len(d) != 10 or c not in self.CONSUMER_KEYS or d == today_str:
                            continue
                        pv = max(0.0, float(r[2] or 0.0))
                        byd = max(0.0, float(r[3] or 0.0))
                        grid = max(0.0, float(r[4] or 0.0))
                        tot = max(0.0, float(r[5] or (pv + byd + grid)))
                        est = int(r[6]) if len(r) > 6 else 0
                        if tot <= 1e-6:
                            continue
                        rows_c.append((d, c, round(pv, 3), round(byd, 3), round(grid, 3), round(tot, 3), now_iso, est))
                    if rows_c:
                        conn.executemany(
                            """
                            INSERT INTO consumer_source_daily (
                                date, consumer, pv_kwh, byd_kwh, grid_kwh, total_kwh, updated_at, estimated
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(date, consumer) DO UPDATE SET
                                pv_kwh = excluded.pv_kwh,
                                byd_kwh = excluded.byd_kwh,
                                grid_kwh = excluded.grid_kwh,
                                total_kwh = excluded.total_kwh,
                                updated_at = excluded.updated_at,
                                estimated = excluded.estimated
                            """,
                            rows_c,
                        )
                        n_csd = len(rows_c)

                conn.execute(
                    "INSERT INTO migration_log (ts_utc, source, status, details_json) VALUES (?, ?, ?, ?)",
                    (
                        now_iso,
                        label,
                        "ok",
                        json.dumps({"solar_5min": n_5m, "solar_daily": n_day, "consumer_source_daily": n_csd}),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        return {"solar_5min": n_5m, "solar_daily": n_day, "consumer_source_daily": n_csd}

    def add_solar_thermal_delta(
        self,
        date_local: str,
        *,
        dkwh: float,
        peak_w: float = 0.0,
        dsun_min: float = 0.0,
        buffer_delta_k: float = 0.0,
    ) -> None:
        d = str(date_local or "").strip()[:10]
        if len(d) != 10:
            return
        inc_kwh = max(0.0, float(dkwh or 0.0))
        inc_min = max(0.0, float(dsun_min or 0.0))
        pk = max(0.0, float(peak_w or 0.0))
        bdk = max(0.0, float(buffer_delta_k or 0.0))
        if inc_kwh <= 1e-9 and pk <= 1.0 and bdk <= 0.01:
            return
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO solar_thermal_daily (
                        date, heat_kwh, peak_w, sun_minutes, buffer_delta_k, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(date) DO UPDATE SET
                        heat_kwh = solar_thermal_daily.heat_kwh + excluded.heat_kwh,
                        peak_w = MAX(solar_thermal_daily.peak_w, excluded.peak_w),
                        sun_minutes = solar_thermal_daily.sun_minutes + excluded.sun_minutes,
                        buffer_delta_k = MAX(solar_thermal_daily.buffer_delta_k, excluded.buffer_delta_k),
                        updated_at = excluded.updated_at
                    """,
                    (d, inc_kwh, pk, inc_min, bdk, now_iso),
                )
                conn.commit()
            finally:
                conn.close()

    def query_solar_thermal(
        self,
        ref_date: str | None = None,
        *,
        pending_today_kwh: float = 0.0,
        today_str: str | None = None,
    ) -> dict[str, Any]:
        """Return solar thermal yield totals for day, month, year, and total."""
        t_str = (today_str or datetime.now(BERLIN_TZ).strftime("%Y-%m-%d"))[:10]
        ref = (ref_date or t_str)[:10]
        d_key = ref[:10]
        m_key = ref[:7]
        y_key = ref[:4]
        pend = max(0.0, float(pending_today_kwh or 0.0))

        with self._lock:
            conn = self._connect()
            try:
                def _agg(where_sql: str, params: tuple[Any, ...]) -> tuple[float, float, float]:
                    r = conn.execute(
                        f"SELECT COALESCE(SUM(heat_kwh), 0) AS h, COALESCE(MAX(peak_w), 0) AS p, COALESCE(SUM(sun_minutes), 0) AS m FROM solar_thermal_daily {where_sql}",
                        params,
                    ).fetchone()
                    return (float(r["h"] or 0.0), float(r["p"] or 0.0), float(r["m"] or 0.0))

                dh, dp, dm = _agg("WHERE date = ?", (d_key,))
                mh, mp, mm = _agg("WHERE date LIKE ?", (f"{m_key}%",))
                yh, yp, ym_ = _agg("WHERE date LIKE ?", (f"{y_key}%",))
                th, tp, tm = _agg("", ())
                first_row = conn.execute("SELECT MIN(date) AS fd FROM solar_thermal_daily").fetchone()
                first_date = first_row["fd"] if first_row else None
            finally:
                conn.close()

        if d_key == t_str:
            dh += pend
        if m_key == t_str[:7]:
            mh += pend
        if y_key == t_str[:4]:
            yh += pend
        th += pend

        return {
            "first_date": first_date,
            "day": {"heat_kwh": round(dh, 2), "peak_w": round(dp, 0), "sun_hours": round(dm / 60.0, 1)},
            "month": {"heat_kwh": round(mh, 1), "peak_w": round(mp, 0), "sun_hours": round(mm / 60.0, 1)},
            "year": {"heat_kwh": round(yh, 1), "peak_w": round(yp, 0), "sun_hours": round(ym_ / 60.0, 1)},
            "total": {"heat_kwh": round(th, 1), "peak_w": round(tp, 0), "sun_hours": round(tm / 60.0, 1)},
        }

    def upsert_wallbox_session(self, consumer: str, session: dict[str, Any]) -> None:
        if consumer not in ("wattpilot_1", "wattpilot_2") or not isinstance(session, dict):
            return
        pv = max(0.0, float(session.get("pv_kwh") or 0.0))
        byd = max(0.0, float(session.get("byd_kwh") or 0.0))
        grid = max(0.0, float(session.get("grid_kwh") or 0.0))
        tot = pv + byd + grid
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO wallbox_sessions (
                        consumer, active, started_at, ended_at,
                        pv_kwh, byd_kwh, grid_kwh, total_kwh, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(consumer) DO UPDATE SET
                        active = excluded.active,
                        started_at = excluded.started_at,
                        ended_at = excluded.ended_at,
                        pv_kwh = excluded.pv_kwh,
                        byd_kwh = excluded.byd_kwh,
                        grid_kwh = excluded.grid_kwh,
                        total_kwh = excluded.total_kwh,
                        updated_at = excluded.updated_at
                    """,
                    (
                        consumer,
                        1 if session.get("active") else 0,
                        str(session.get("started_at") or ""),
                        str(session.get("ended_at") or ""),
                        pv,
                        byd,
                        grid,
                        tot,
                        now_iso,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_wallbox_sessions(
        self,
        tariffs: list[dict[str, Any]] | None = None,
        pending_sessions: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        t_list = tariffs if tariffs is not None else self.list_tariffs()
        today_str = datetime.now(BERLIN_TZ).strftime("%Y-%m-%d")
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT consumer, active, started_at, ended_at, pv_kwh, byd_kwh, grid_kwh, total_kwh, updated_at "
                    "FROM wallbox_sessions"
                ).fetchall()
            finally:
                conn.close()
        raw_map: dict[str, dict[str, Any]] = {str(r["consumer"]): dict(r) for r in rows}
        if pending_sessions:
            for c, s in pending_sessions.items():
                if c in ("wattpilot_1", "wattpilot_2") and isinstance(s, dict):
                    raw_map[c] = dict(s)

        out: dict[str, dict[str, Any]] = {}
        for c in ("wattpilot_1", "wattpilot_2"):
            s = raw_map.get(c)
            if not s:
                out[c] = {
                    "consumer": c,
                    "active": False,
                    "started_at": "",
                    "ended_at": "",
                    **self._format_mix_entry(
                        pv_kwh=0.0, byd_kwh=0.0, grid_kwh=0.0, grid_cost_eur=0.0, savings_eur=0.0
                    ),
                }
                continue
            d_ref = str(s.get("started_at") or today_str)[:10]
            if len(d_ref) != 10:
                d_ref = today_str
            imp_p, _ = lookup_tariff_for_date(d_ref, t_list)
            pv = max(0.0, float(s.get("pv_kwh") or 0.0))
            byd = max(0.0, float(s.get("byd_kwh") or 0.0))
            grid = max(0.0, float(s.get("grid_kwh") or 0.0))
            entry = self._format_mix_entry(
                pv_kwh=pv,
                byd_kwh=byd,
                grid_kwh=grid,
                grid_cost_eur=grid * imp_p,
                savings_eur=(pv + byd) * imp_p,
            )
            out[c] = {
                "consumer": c,
                "active": bool(s.get("active")),
                "started_at": str(s.get("started_at") or ""),
                "ended_at": str(s.get("ended_at") or ""),
                **entry,
            }
        return out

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
                    ("outdoor_hourly", "date_local"),
                    ("consumer_source_daily", "date"),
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
