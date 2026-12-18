"""Virtual solar thermal estimator for 5 m² flat-plate collectors (45° SE, ~35° from South).

Uses the co-planar GEN24 PV strings (MPPT 1 = 6.0 kWp garage, MPPT 2 = 3.0 kWp SE)
as a real-time, shadow-compensated pyranometer, applies a standard EN 12975
flat-plate collector efficiency curve against the 600 L Vitocell buffer & outdoor
temperature, cross-checks real buffer temperature rises while the Vitocal compressor
is off, and estimates daily/tomorrow thermal yield from Forecast.Solar SE strings.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

BERLIN_TZ = ZoneInfo("Europe/Berlin")

# Physical plant parameters (MaStR-verified co-planar strings + 5 m² flat-plate collectors)
COLLECTOR_AREA_M2 = 5.0
ETA0_FLAT = 0.77          # Standard flat-plate optical efficiency
A1_FLAT = 3.8             # Linear heat loss coeff [W/(m²·K)]
A2_FLAT = 0.012           # Quadratic heat loss coeff [W/(m²·K²)]
ABSORBER_OFFSET_K = 4.0   # Mean absorber temp above buffer temp when pumping
MIN_PUMP_POWER_W = 120.0  # Threshold where solar controller runs pump (~6 K delta)
BUFFER_LITERS = 600.0
WH_PER_LITER_K = 1.163    # Water heat capacity

MPPT1_PEAK_W = 6000.0     # GEN24 MPPT 1 (6.0 kWp SE, garage, afternoon shade)
MPPT2_PEAK_W = 3000.0     # GEN24 MPPT 2 (3.0 kWp SE, light late-afternoon shade)


def _st_float(state_map: dict[str, dict[str, Any]], entity_id: str) -> float | None:
    obj = state_map.get(entity_id)
    if not isinstance(obj, dict):
        return None
    s = str(obj.get("state") or "").strip().lower()
    if s in ("", "unknown", "unavailable", "none", "nan"):
        return None
    try:
        v = float(s)
        return v if v == v else None
    except ValueError:
        return None


def compute_solar_thermal_snapshot(
    state_map: dict[str, dict[str, Any]],
    *,
    cal_factor: float = 1.0,
) -> dict[str, Any]:
    """Compute instantaneous irradiance G_SO [W/m²], thermal power [W], and today/tomorrow forecast [kWh]."""
    mppt1_w = _st_float(state_map, "sensor.heizungskeller_gemeinholzer_mppt_1_dc_leistung")
    if mppt1_w is None:
        mppt1_w = _st_float(state_map, "sensor.gemeinholzer_leistung_string_1_gen24") or 0.0
    mppt2_w = _st_float(state_map, "sensor.heizungskeller_gemeinholzer_mppt_2_dc_leistung")
    if mppt2_w is None:
        mppt2_w = _st_float(state_map, "sensor.gemeinholzer_leistung_string_2_gen24") or 0.0
    mppt1_w = max(0.0, float(mppt1_w))
    mppt2_w = max(0.0, float(mppt2_w))

    # Shadow-compensated irradiance on the 45° SE plane [W/m²]
    g1 = (mppt1_w / MPPT1_PEAK_W) * 1000.0
    g2 = (mppt2_w / MPPT2_PEAK_W) * 1000.0
    irradiance_wm2 = min(1150.0, max(g1, g2))

    buffer_c = _st_float(state_map, "sensor.e3_vitocal_puffertemperatur")
    if buffer_c is None:
        buffer_c = _st_float(state_map, "sensor.e3_vitocal_16_warmwassertemperatur")
    outdoor_c = _st_float(state_map, "sensor.e3_vitocal_16_aussentemperatur")
    if outdoor_c is None:
        outdoor_c = _st_float(state_map, "sensor.aussentemperatur")

    t_buf = float(buffer_c) if buffer_c is not None else 42.0
    t_out = float(outdoor_c) if outdoor_c is not None else 5.0
    delta_t = max(0.0, (t_buf + ABSORBER_OFFSET_K) - t_out)

    cf = max(0.6, min(1.35, float(cal_factor or 1.0)))
    if irradiance_wm2 > 40.0:
        q_spec = (ETA0_FLAT * irradiance_wm2) - (A1_FLAT * delta_t) - (A2_FLAT * (delta_t ** 2))
        raw_w = max(0.0, COLLECTOR_AREA_M2 * q_spec * cf)
        thermal_w = raw_w if raw_w >= MIN_PUMP_POWER_W else 0.0
    else:
        thermal_w = 0.0

    # Forecast thermal yield [kWh] from Forecast.Solar SE strings (_4 = 3 kWp, _5 = 5.145 kWp -> 8.145 kWp total)
    # 1 kWh/kWp PV ≈ 1.0 kWh/m² plane-of-array irradiation -> * 5 m² * effective thermal efficiency (seasonal ~0.35-0.55)
    eff_fc = max(0.22, min(0.58, 0.56 - 0.006 * max(0.0, delta_t - 15.0))) * cf

    def _fc_heat(suffix: str) -> float | None:
        f4 = _st_float(state_map, f"sensor.energy_production_{suffix}_4")
        f5 = _st_float(state_map, f"sensor.energy_production_{suffix}_5")
        if f4 is not None and f5 is not None:
            irr_kwh_m2 = (f4 + f5) / 8.145
            return round(max(0.0, irr_kwh_m2 * COLLECTOR_AREA_M2 * eff_fc), 1)
        if f4 is not None:
            irr_kwh_m2 = f4 / 3.0
            return round(max(0.0, irr_kwh_m2 * COLLECTOR_AREA_M2 * eff_fc), 1)
        return None

    return {
        "collector_type": "Flachkollektor",
        "area_m2": COLLECTOR_AREA_M2,
        "orientation": "45° Süd-Ost (~35° aus Süd)",
        "mppt1_w": round(mppt1_w, 0),
        "mppt2_w": round(mppt2_w, 0),
        "irradiance_wm2": round(irradiance_wm2, 0),
        "buffer_c": round(t_buf, 1) if buffer_c is not None else None,
        "outdoor_c": round(t_out, 1) if outdoor_c is not None else None,
        "delta_t_k": round(delta_t, 1),
        "thermal_w": round(thermal_w, 0),
        "active": thermal_w >= MIN_PUMP_POWER_W,
        "cal_factor": round(cf, 2),
        "forecast_today_kwh": _fc_heat("today"),
        "forecast_tomorrow_kwh": _fc_heat("tomorrow"),
    }


class SolarThermalTracker:
    """Tracks daily estimated thermal yield and buffer-temperature health verification."""

    def __init__(self) -> None:
        self._last_ts: float | None = None
        self._day_local: str | None = None
        self._sun_check_start_ts: float | None = None
        self._sun_check_start_buf_c: float | None = None
        self._max_buf_delta_k: float = 0.0
        self._buffer_verified: bool = False
        self._fault_hint: str | None = None
        self.latest: dict[str, Any] = {}

    def tick(
        self,
        state_map: dict[str, dict[str, Any]],
        *,
        compressor_on: bool = False,
        now_ts: float,
        now_local: datetime | None = None,
    ) -> dict[str, Any]:
        """Integrate thermal yield over dt and check 600 L buffer response during strong SE sun."""
        loc = now_local if now_local is not None else datetime.now(BERLIN_TZ)
        day_str = loc.strftime("%Y-%m-%d")
        snap = compute_solar_thermal_snapshot(state_map)

        if self._day_local != day_str:
            self._day_local = day_str
            self._sun_check_start_ts = None
            self._sun_check_start_buf_c = None
            self._max_buf_delta_k = 0.0
            self._buffer_verified = False
            self._fault_hint = None

        dt = 0.0
        if self._last_ts is not None:
            dt = max(0.0, min(120.0, now_ts - self._last_ts))
        self._last_ts = now_ts

        dkwh = (snap["thermal_w"] * dt) / 3_600_000.0 if dt >= 0.5 else 0.0
        dsun_min = (dt / 60.0) if (dt >= 0.5 and snap["active"]) else 0.0

        # Buffer health check when Vitocal compressor is OFF and strong SE sun hits collectors
        buf_c = snap.get("buffer_c")
        irr = snap.get("irradiance_wm2") or 0.0
        if not compressor_on and buf_c is not None and irr >= 450.0 and buf_c < 62.0:
            if self._sun_check_start_ts is None:
                self._sun_check_start_ts = now_ts
                self._sun_check_start_buf_c = buf_c
            else:
                delta_k = buf_c - (self._sun_check_start_buf_c or buf_c)
                if delta_k > self._max_buf_delta_k:
                    self._max_buf_delta_k = round(delta_k, 1)
                if delta_k >= 1.5:
                    self._buffer_verified = True
                    self._fault_hint = None
                elif (now_ts - self._sun_check_start_ts) >= 5400.0 and irr >= 550.0 and delta_k <= 0.2:
                    self._fault_hint = (
                        "Puffertemperatur steigt trotz starker Süd-Ost-Sonne (>90 Min.) nicht — "
                        "Solarpumpe, Luft im Kreis oder Anlagendruck prüfen."
                    )
        elif compressor_on:
            # Reset idle window while compressor heats buffer
            self._sun_check_start_ts = None
            self._sun_check_start_buf_c = None

        snap["buffer_verified"] = self._buffer_verified
        snap["buffer_delta_k"] = round(self._max_buf_delta_k, 1)
        snap["fault_hint"] = self._fault_hint
        self.latest = snap

        return {
            "date_local": day_str,
            "dkwh": dkwh,
            "peak_w": snap["thermal_w"],
            "dsun_min": dsun_min,
            "buffer_delta_k": self._max_buf_delta_k,
            "snapshot": snap,
        }
