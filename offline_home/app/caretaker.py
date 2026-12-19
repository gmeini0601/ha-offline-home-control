"""Offline Home 'Smartphone-Hausmeister' — deterministic 7-domain watchdog, actions & daily briefing."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import inspect
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import aiohttp

from .baseline import (
    BASELINE_DAYS,
    BASELINE_REFRESH_S,
    BASELINE_RETRY_S,
    ELEC_DAY_STAT_ID,
    HEAT_DAY_STAT_ID,
    OUTDOOR_STAT_ID,
    WW_STAT_ID,
    build_cop_model,
    build_ww_hour_profile,
    cop_expected,
    ww_baseline_verdict,
    ww_floor_for_hour,
)
from .ai_judge import (
    AI_JUDGE_DEFAULT_DAILY_LIMIT,
    AI_JUDGE_DEFAULT_MODEL,
    AI_JUDGE_LOG_MAX,
    AI_JUDGE_MODELS,
    AI_JUDGE_TIMEOUT_S,
    AI_JUDGE_VERDICT_LABELS,
    build_ai_judge_facts,
    build_ai_judge_payload,
    bump_calls,
    cached_verdict,
    calls_today,
    finding_fingerprint,
    finding_is_ai_eligible,
    parse_ai_verdict,
    prune_ai_judgments,
)
from .notstrom import (
    HA_VITOCAL_CLIMATE_ENTITY,
    HA_VITOCAL_MODE_ENTITY,
    HA_VITOCAL_WW_CANCEL_BUTTON,
    HA_VITOCAL_WW_MODE_ENTITY,
    OVERRIDE_LABELS,
    OVERRIDE_MODES,
    STATE_NORMAL,
    default_notstrom_config,
    default_notstrom_runtime,
    extract_notstrom_snapshot,
    sanitize_notstrom_config,
    simulate_notstrom_scenario,
    step_notstrom_state_machine,
)
from .shelly_blu import is_blu_gateway_device, is_blu_trv_device
from .storage import Device, DeviceControlRequest, DeviceStore, utc_now_iso
from .voice import _gemini_generate_content

logger = logging.getLogger(__name__)

DEFAULT_TZ = "Europe/Berlin"
CARETAKER_DEVICE_ID = "caretaker_main"
HA_PV_DAY_ENTITY = "sensor.solarnet_pv_erzeugung_heute"
HA_BYD_DISCHARGE_DAY_ENTITY = "sensor.byd_battery_p030t020z2202170549_batterie_entladung_tag"
HA_BYD_CHARGE_DAY_ENTITY = "sensor.byd_battery_p030t020z2202170549_batterie_ladung_tag"

DOMAIN_LABELS: dict[str, str] = {
    "presence": "🏠 Anwesenheit & Schutz",
    "security": "🛡️ Garagen & Sicherheit",
    "heating": "🔥 Heizung & Klima",
    "pv": "☀️ PV & BYD-Speicher",
    "appliances": "❄️ Gefriertruhe & Geräte",
    "infra": "🌐 Updates & Infrastruktur",
    "energy": "⚡ Energie-Spürhund",
}

_FORBIDDEN_LIGHT_KEYWORDS = (
    "gefrier",
    "truhe",
    "garagentor",
    "haustür",
    "haustur",
    "räucher",
    "raucher",
    "schuhtrockner",
    "gateway",
    "lichtschalter",
)
_LIGHT_NAME_KEYWORDS = (
    "licht",
    "led",
    "lampe",
    "bar",
    "gu10",
    "bulb",
    "beleuchtung",
    "rgb",
    "decken",
    "wand",
)


def _local_now(now_utc: datetime | None = None) -> datetime:
    tz_name = (os.environ.get("TZ") or DEFAULT_TZ).strip() or DEFAULT_TZ
    base = now_utc or datetime.now(timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    try:
        return base.astimezone(ZoneInfo(tz_name))
    except Exception:  # noqa: BLE001
        return base.astimezone()


def _parse_iso_ts(val: Any) -> float | None:
    if not val or val in ("unknown", "unavailable", "none", ""):
        return None
    try:
        s = str(val).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s).timestamp()
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or val in ("unknown", "unavailable", "none", ""):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    f = _safe_float(val)
    return int(round(f)) if f is not None else None


def _parse_hhmm(raw: Any, default: tuple[int, int]) -> tuple[int, int]:
    try:
        text = str(raw or "").strip()
        m = re.match(r"^(\d{1,2}):(\d{2})$", text)
        if not m:
            return default
        h = max(0, min(23, int(m.group(1))))
        mi = max(0, min(59, int(m.group(2))))
        return (h, mi)
    except Exception:  # noqa: BLE001
        return default


def is_in_quiet_hours(now_local: datetime, start_hhmm: str, end_hhmm: str) -> bool:
    """Return True if local time falls inside [start_hhmm, end_hhmm), handling overnight wrap."""
    sh, sm = _parse_hhmm(start_hhmm, (22, 0))
    eh, em = _parse_hhmm(end_hhmm, (7, 0))
    cur = now_local.hour * 60 + now_local.minute
    start = sh * 60 + sm
    end = eh * 60 + em
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


def is_caretaker_light_device(
    device: Device, excluded_ids: set[str] | list[str] | None = None
) -> bool:
    """Strictly determine whether Caretaker may switch off `device` as a light."""
    excl = set(excluded_ids or ())
    if device.id in excl:
        return False
    if (device.safety_mode or "normal") == "readonly":
        return False
    if device.type not in ("shelly_gen1", "shelly_gen2", "govee_lan"):
        return False
    if is_blu_gateway_device(device):
        return False
    name_low = (device.name or "").strip().lower()
    if any(bad in name_low for bad in _FORBIDDEN_LIGHT_KEYWORDS):
        return False
    if (device.extra or {}).get("door_sensor_present"):
        return False
    if device.type == "govee_lan" or device.category == "light":
        return True
    caps = set(device.capabilities or ())
    if caps & {"rgb", "brightness", "color_temp", "white_channel"}:
        return True
    return any(kw in name_low for kw in _LIGHT_NAME_KEYWORDS)


def compute_door_open(raw_val: bool, *, invert: bool = False) -> bool:
    """Convert Shelly Add-on raw digital input boolean to door_open boolean."""
    # Live Garagentor 1 (Gen1 ext_switch) & Garagentor 2 (Gen2 input:100) report False when closed, True when open.
    open_state = bool(raw_val)
    return (not open_state) if invert else open_state


WATCHER_CATALOG: dict[str, dict[str, Any]] = {
    "presence_lights": {
        "domain": "presence",
        "title": "Vergessene Lichter (Abwesenheit)",
        "description": "Erkennt eingeschaltete Lichter, wenn niemand daheim ist, und schaltet sie optional nach Karenzzeit aus.",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 30,
        "params": {},
    },
    "presence_heating": {
        "domain": "presence",
        "title": "Heizungs-Absenkung (Abwesenheit)",
        "description": "Schaltet Vitocal 16 auf Reduzierten Betrieb (aktuell 18 °C) und senkt BLU TRVs bei langer Abwesenheit ab; stellt beim Heimkommen automatisch wieder her.",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 60,
        "params": {},
    },
    "garage_doors": {
        "domain": "security",
        "title": "Garagentor 1 & 2",
        "description": "Prüft Add-on-Magnetsensoren inkl. Garagen-Kamera-Inaktivität & Abend-Check (mit optionaler TTS-Vorwarnung & 60s-Prüfung).",
        "enabled": True,
        "notify": "push",
        "emergency": True,
        "cooldown_min": 20,
        "params": {"inactivity_minutes": 20, "evening_check_time": "21:00"},
    },
    "window_wc_open": {
        "domain": "security",
        "title": "Fenster WC EG",
        "description": "Warnt, wenn das WC-Fenster bei kühler Außentemperatur zu lange offen steht.",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 30,
        "params": {"max_open_min": 30, "below_outdoor_c": 15.0},
    },
    "smoke_detectors": {
        "domain": "security",
        "title": "6× Shelly Plus Smoke Rauchmelder",
        "description": "Sofort-Notfall bei Rauchalarm sowie Warnung bei Offline-Meldern.",
        "enabled": True,
        "notify": "push",
        "emergency": True,
        "cooldown_min": 60,
        "params": {"min_battery_pct": 20},
    },
    "vitocal_health": {
        "domain": "heating",
        "title": "Vitocal 16 Betrieb & Warmwasser",
        "description": (
            "Überwacht Frostschutz, Heizkreis-Umwälzpumpe bei Kompressorlauf sowie Warmwasser-Temperatur "
            "(berücksichtigt HA-Sollwert, Hysterese + Puffer sowie aktives Nachladen)."
        ),
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 60,
        "params": {
            "ww_hyst_buffer_k": 2.0,
            "ww_cold_delay_min": 45,
            "min_ww_temp_c": 40.0,
            "use_baseline": True,
            "ww_baseline_margin_k": 1.0,
            "ww_abs_floor_c": 25.0,
        },
    },
    "vitocal_cop": {
        "domain": "heating",
        "title": "Vitocal Tages-COP",
        "description": "Prüft die Effizienz der Wärmepumpe ab ausreichender Tages-Wärmemenge.",
        "enabled": True,
        "notify": "digest",
        "emergency": False,
        "cooldown_min": 360,
        "params": {"min_daily_cop": 2.3, "min_heat_kwh": 5.0, "min_outdoor_c": 0.0, "use_baseline": True},
    },
    "blu_trv_health": {
        "domain": "heating",
        "title": "Shelly BLU TRVs",
        "description": "Überwacht Ventil-Kalibrierung, Montagefehler, Erreichbarkeit und Batteriestand.",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 240,
        "params": {"min_battery_pct": 20},
    },
    "pv_inverter_health": {
        "domain": "pv",
        "title": "Fronius GEN24 & Symo",
        "description": "Meldet Wechselrichter-Fehlercodes sowie anhaltenden PV-Nullertrag trotz hoher Tagesprognose.",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 120,
        "params": {"zero_hours": 3, "min_forecast_kwh": 5.0},
    },
    "byd_health": {
        "domain": "pv",
        "title": "BYD HVS Speicher & Zelldrift",
        "description": "Prüft BYD-Fehlercodes und Modul-Zellspannungs-Drift (Standard > 120 mV über 5 Min.).",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 60,
        "params": {"max_cell_delta_mv": 120},
    },
    "freezer_guard": {
        "domain": "appliances",
        "title": "Gefriertruhe-Wächter",
        "description": "Notfall-Alarm bei ausgeschalteter Steckdose, Kompressor-Ausfall (< 2 W) oder verdächtigem Dauerlauf.",
        "enabled": True,
        "notify": "push",
        "emergency": True,
        "cooldown_min": 30,
        "params": {
            "low_w_threshold": 2.0,
            "low_w_minutes": 90,
            "high_w_threshold": 120.0,
            "high_w_minutes": 180,
        },
    },
    "shelly_safety": {
        "domain": "appliances",
        "title": "Shelly Überhitzung & Überlast",
        "description": "Notfall-Alarm, sobald ein Shelly Überhitzung, Überlast, Überstrom oder Überspannung meldet.",
        "enabled": True,
        "notify": "push",
        "emergency": True,
        "cooldown_min": 30,
        "params": {},
    },
    "low_batteries": {
        "domain": "appliances",
        "title": "Batterie-Wächter",
        "description": "Meldet schwache Batterien (< X %) bei Shelly Buttons, BLU-Sensoren, Rauchmeldern & TRVs.",
        "enabled": True,
        "notify": "digest",
        "emergency": False,
        "cooldown_min": 720,
        "params": {"min_battery_pct": 20},
    },
    "updates_available": {
        "domain": "infra",
        "title": "Firmware- & System-Updates",
        "description": "Fasst verfügbare Updates aus dem Shelly-Update-Center und Home Assistant (Core/OS/Add-ons/FRITZ!OS) zusammen.",
        "enabled": True,
        "notify": "digest",
        "emergency": False,
        "cooldown_min": 720,
        "params": {},
    },
    "network_infra": {
        "domain": "infra",
        "title": "FRITZ!Box, Mesh & Raspberry Pi",
        "description": "Prüft Internet-Verbindung (WAN), Mesh-Repeater/Powerline sowie Raspberry-Pi-Temperatur & Stromversorgung.",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 60,
        "params": {"max_pi_temp_c": 75.0},
    },
    "printer_ink": {
        "domain": "infra",
        "title": "EPSON ET-3750 Tinte",
        "description": "Meldet rechtzeitig niedrige Tintenstände im Tagesbericht.",
        "enabled": True,
        "notify": "digest",
        "emergency": False,
        "cooldown_min": 1440,
        "params": {"min_ink_pct": 15},
    },
    "wattpilot_idle": {
        "domain": "energy",
        "title": "Wattpilot PV-Leerlauf",
        "description": "Hinweis, wenn ein E-Auto angesteckt ist, aber bei starkem PV-Überschuss nicht lädt.",
        "enabled": True,
        "notify": "digest",
        "emergency": False,
        "cooldown_min": 180,
        "params": {"idle_minutes": 60, "min_surplus_w": 2000},
    },
    "forgotten_loads": {
        "domain": "energy",
        "title": "Vergessene Verbraucher",
        "description": "Meldet, wenn Schuhtrockner oder Räucherkammer außergewöhnlich lange eingeschaltet bleiben.",
        "enabled": True,
        "notify": "push",
        "emergency": False,
        "cooldown_min": 60,
        "params": {
            "max_on_minutes": 180,
            "watch_schuhtrockner": True,
            "watch_raeucherkammer": True,
        },
    },
    "notstrom_guard": {
        "domain": "energy",
        "title": "Notstrom-Prozedur (GEN24 & Vitocal)",
        "description": (
            "Erkennt Fronius GEN24 Full-Backup (LAN + Smart Meter), schont den 20 kWh BYD-Speicher "
            "wetter- & SoC-abhängig über 3 Stufen (inkl. Heizstab-Schutz & Smart-Meter-Fallback) "
            "und stellt die Vitocal nach 5 Min. stabilem Netz sauber wieder her."
        ),
        "enabled": True,
        "notify": "push",
        "emergency": True,
        "cooldown_min": 15,
        "params": {},
    },
}

KNOWN_TRACKER_MACS: dict[str, str] = {
    "device_tracker.galaxy_z_fold8": "26:5B:49:34:C4:EF",
    "device_tracker.s23_von_ivonne": "8A:94:E3:10:00:A3",
    "device_tracker.galaxy_s24": "E6:E2:52:6A:1F:29",
    "device_tracker.a56_von_simon_2": "E6:50:97:94:40:C9",
}
WATCH_ULTRA_ENTITY = "device_tracker.sm_l705f"
WATCH_ULTRA_MAC = "7E:D4:FB:41:47:5D"
RALF_GPS_ENTITY = "device_tracker.z_fold_8_ralf"
MARCUS_PC_ENTITY = "device_tracker.mgpc"
WAIPU_WZ_TRACKER = "device_tracker.waipu_tv_stick_g2_2"
BUGELZIMMER_CAST_ENTITY = "media_player.bugelzimmer_tv"

HOME_LIKE_STATES = frozenset({"home", "dahoam"})
AWAY_LIKE_STATES = frozenset({"not_home", "away"})
ACTIVE_MEDIA_STATES = frozenset({"on", "playing", "paused", "buffering", "idle"})
TRANSITION_OFFLINE_STATES = frozenset({"not_home", "away", "unavailable"})

_SYSTEM_HA_MARKERS = (
    "_internetzugang",
    "_eingangssperre",
    "call_deflection",
    "port_forward",
    "gaste_wlan",
    "_leds_aktivieren",
)
_IMPULSE_DOOR_ENTITIES = frozenset(
    {
        "switch.hausture",
        "switch.garagentor_1",
        "switch.shellyplus1_cc7b5c0bde44",
        "cover.haustuer",
    }
)
_HEX12_EXTRACT_RE = re.compile(r"([0-9a-f]{12})")

PRESENCE_SIGNAL_CATALOG: dict[str, dict[str, Any]] = {
    "ivonne_tv_wohnzimmer": {
        "owner_tracker": "device_tracker.s23_von_ivonne",
        "owner_label": "Ivonne",
        "group": "media",
        "assignable": True,
        "label": "📺 Wohnzimmer-TV (waipu.tv Stick)",
        "short_label": "📺 Wohnzimmer-TV",
        "description": "Zählt als zuhause, solange der Wohnzimmer-TV bzw. waipu.tv Stick aktiv ist (+ Haltezeit). Blockiert eigene Updates/Hinweise.",
        "default_enabled": True,
        "kind": "hold",
    },
    "ivonne_tv_gaestezimmer": {
        "owner_tracker": "device_tracker.s23_von_ivonne",
        "owner_label": "Ivonne",
        "group": "media",
        "assignable": True,
        "label": "📺 TV Gästezimmer / Bügelzimmer",
        "short_label": "📺 TV Gästezimmer",
        "description": "Zählt als zuhause, sobald der waipu.tv Stick im Gästezimmer eingeschaltet / aktiv ist (+ Haltezeit).",
        "default_enabled": True,
        "kind": "hold",
    },
    "marcus_lights": {
        "owner_tracker": "device_tracker.galaxy_s24",
        "owner_label": "Marcus",
        "group": "lights",
        "assignable": True,
        "label": "💡 Zimmerlicht Marcus (3× GU10)",
        "short_label": "💡 Zimmerlicht",
        "description": "Einschalt-Impuls zählt als Daheim für die Haltezeit (60 Min.); diese Lampen werden bei Abwesenheit nie gemeldet oder ausgeschaltet und zeigen keine Update-Hinweise.",
        "default_enabled": True,
        "kind": "pulse",
    },
    "marcus_capsule": {
        "owner_tracker": "device_tracker.galaxy_s24",
        "owner_label": "Marcus",
        "group": "media",
        "assignable": True,
        "label": "📽️ Capsule 3 Laser (Google TV)",
        "short_label": "📽️ Capsule 3",
        "description": "Zählt als zuhause, solange Marcus' Capsule-Beamer aktiv ist (spielt, pausiert oder im Menü).",
        "default_enabled": True,
        "kind": "hold",
    },
    "marcus_pc": {
        "owner_tracker": "device_tracker.galaxy_s24",
        "owner_label": "Marcus",
        "group": "personal",
        "assignable": True,
        "label": "🖥️ PC Marcus (DESKTOP-Marcus)",
        "short_label": "🖥️ PC eingeschaltet",
        "description": "Nur der Einschalt-Moment (Wechsel von weg zu online) zählt für die Haltezeit – Dauer-Online zählt nicht.",
        "default_enabled": True,
        "kind": "pulse",
    },
    "ralf_gps": {
        "owner_tracker": "device_tracker.galaxy_z_fold8",
        "owner_label": "Ralf",
        "group": "personal",
        "assignable": True,
        "label": "📍 Fold 8 Standort (HA-App GPS)",
        "short_label": "📍 Fold 8 GPS",
        "description": "Zählt direkt als zuhause, solange die Home-Assistant-App auf dem Fold 8 ‚Dahoam‘ meldet.",
        "default_enabled": True,
        "kind": "direct",
    },
    "ralf_watch": {
        "owner_tracker": "device_tracker.galaxy_z_fold8",
        "owner_label": "Ralf",
        "group": "personal",
        "assignable": True,
        "label": "⌚ Samsung Watch Ultra",
        "short_label": "⌚ Watch Ultra",
        "description": "Zählt über FRITZ!Box & devolo-WLAN und überbrückt kurze Wear-OS-Schlafpausen per Haltezeit.",
        "default_enabled": True,
        "kind": "hold",
    },
    "house_google_assistant": {
        "owner_tracker": None,
        "owner_label": "Hausweit",
        "group": "house",
        "assignable": False,
        "label": "🎙️ Google-Sprachbefehl",
        "short_label": "🎙️ Google-Befehl",
        "description": "Jeder Google-Assistant-Befehl (z. B. Licht, Haustür, Tor) hält das Haus für die Haltezeit bewohnt.",
        "default_enabled": True,
        "kind": "pulse",
    },
    "house_manual_control": {
        "owner_tracker": None,
        "owner_label": "Hausweit",
        "group": "house",
        "assignable": False,
        "label": "👆 Manuelles Schalten (Schalter / App)",
        "short_label": "👆 Manuell geschaltet",
        "description": "Schalten über Wandschalter, Offline Home oder HA-App (ohne Automationen/Hausmeister) hält das Haus bewohnt.",
        "default_enabled": True,
        "kind": "pulse",
    },
}

DEFAULT_PERSON_SIGNALS: dict[str, list[str]] = {
    "device_tracker.galaxy_z_fold8": ["ralf_watch", "ralf_gps"],
    "device_tracker.s23_von_ivonne": ["ivonne_tv_wohnzimmer", "ivonne_tv_gaestezimmer"],
    "device_tracker.galaxy_s24": ["marcus_lights", "marcus_capsule", "marcus_pc"],
    "device_tracker.a56_von_simon_2": [],
}

_FORBIDDEN_INDICATOR_KEYWORDS = (
    "gefrier",
    "truhe",
    "räucher",
    "raucher",
    "schuhtrockner",
    "haustür",
    "haustur",
    "garagentor",
    "rauchmelder",
    "smoke",
    "kamera",
    "camera",
    "doorbell",
    "kiosk",
    "wattpilot",
    "vitocal",
    "fronius",
    "symo",
    "gen24",
    "bluetti",
    "elite_200",
    "fritz",
    "repeater",
    "devolo",
    "dlan",
    "gateway",
    "lichtschalter",
    "wasser",
    "watermeter",
    "rasenmäh",
    "terramow",
    "tineco",
    "epson",
    "toilette",
)
_STRICT_MEDIA_STATES = frozenset({"playing", "paused", "buffering"})


def _norm_mac(mac: Any) -> str:
    txt = str(mac or "").strip().upper()
    return txt if len(txt) >= 12 else ""


def _is_system_ha_entity(entity_id: str) -> bool:
    low = entity_id.lower()
    return any(m in low for m in _SYSTEM_HA_MARKERS)


def _is_wohnzimmer_tv_entity(entity_id: str, friendly_name: str = "") -> bool:
    if entity_id in (
        "media_player.fernseher_im_wohnzimmer",
        "media_player.fernseher_im_wohnzimmer_2",
        "media_player.fernseher_im_wohnzimmer_3",
        "remote.fernseher_im_wohnzimmer",
    ):
        return True
    if not entity_id.startswith(("media_player.", "remote.")):
        return False
    hay = f"{entity_id} {friendly_name}".lower()
    if any(ex in hay for ex in ("bugel", "bügel", "buegel", "gaest", "gäst", "partykeller", "capsule", "marcus")):
        return False
    return "wohnzimmer" in hay or "waipu" in hay


def _is_gaestezimmer_tv_entity(entity_id: str, friendly_name: str = "") -> bool:
    if not entity_id.startswith(("media_player.", "remote.")):
        return False
    hay = f"{entity_id} {friendly_name}".lower()
    return any(k in hay for k in ("bugel", "bügel", "buegel", "gaestezimmer", "gästezimmer"))


def _is_gaestezimmer_waipu_entity(entity_id: str, friendly_name: str = "") -> bool:
    if entity_id == BUGELZIMMER_CAST_ENTITY:
        return True
    if not entity_id.startswith(("media_player.", "remote.")):
        return False
    hay = f"{entity_id} {friendly_name}".lower()
    return "waipu" in hay and any(k in hay for k in ("bugel", "bügel", "buegel", "gaest", "gäst"))


def _is_marcus_capsule_entity(entity_id: str, friendly_name: str = "") -> bool:
    if entity_id == "media_player.marcus_zimmer":
        return True
    if not entity_id.startswith(("media_player.", "remote.")):
        return False
    hay = f"{entity_id} {friendly_name}".lower()
    return "marcus" in hay and any(k in hay for k in ("capsule", "zimmer", "projector"))


def _is_marcus_light_device(dev: Device) -> bool:
    if not is_caretaker_light_device(dev, set()):
        return False
    room = (dev.room or "").strip().lower()
    name = (dev.name or "").strip().lower()
    return "marcus" in room or "marcus" in name


def _is_watch_ultra_entity(entity_id: str, attrs: dict[str, Any] | None = None) -> bool:
    if entity_id == WATCH_ULTRA_ENTITY or entity_id.startswith("device_tracker.7e_d4_fb_41_47_5d"):
        return True
    return _norm_mac((attrs or {}).get("mac")) == WATCH_ULTRA_MAC


def _norm_slug(text: Any) -> str:
    s = str(text or "").strip().lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    s = re.sub(r"\b(?:firmware|update|licht|lampe)\b", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _dev_hex12(dev: Device) -> str:
    raw = re.sub(r"[^0-9a-f]", "", str(dev.id or "").lower())
    return raw if len(raw) == 12 else ""


def _resolve_device_ha_entities(dev: Device, state_map: dict[str, dict[str, Any]]) -> list[str]:
    out: list[str] = []
    if dev.ha_entity_id and dev.ha_entity_id in state_map:
        out.append(dev.ha_entity_id)
    h12 = _dev_hex12(dev)
    dev_slug = _norm_slug(dev.name)
    for eid, st_obj in state_map.items():
        if _is_system_ha_entity(eid):
            continue
        dom = eid.split(".", 1)[0]
        if dom not in ("light", "switch", "device_tracker", "media_player", "remote"):
            continue
        el = eid.lower()
        if h12 and h12 in re.sub(r"[^0-9a-f]", "", el):
            if eid not in out:
                out.append(eid)
            continue
        if dom in ("light", "switch") and dev_slug and len(dev_slug) >= 6:
            e_slug = _norm_slug(eid.split(".", 1)[1])
            fn_slug = _norm_slug((st_obj.get("attributes") or {}).get("friendly_name"))
            if e_slug == dev_slug or fn_slug == dev_slug:
                if eid not in out:
                    out.append(eid)
    return out


def _is_forbidden_indicator_text(*parts: Any) -> bool:
    hay = " ".join(str(p or "") for p in parts).lower()
    return any(bad in hay for bad in _FORBIDDEN_INDICATOR_KEYWORDS)


def build_presence_indicator_catalog(
    devices: list[Device] | None = None,
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build curated selectable presence indicators (core + live personal/media/light candidates)."""
    devs = list(devices or ())
    state_map = _state_map_from(ha_states)
    catalog: dict[str, dict[str, Any]] = {}

    used_device_ids: set[str] = set()
    used_entity_ids: set[str] = set()

    # 1. Core canonical entries (preserve all existing keys & defaults)
    for sid, meta in PRESENCE_SIGNAL_CATALOG.items():
        entry = deepcopy(meta)
        entry["id"] = sid
        entry.setdefault("group", "house" if meta.get("owner_tracker") is None else "personal")
        entry.setdefault("assignable", meta.get("owner_tracker") is not None)
        entry["media_strict"] = False
        eids: list[str] = []
        dids: list[str] = []
        macs: list[str] = []
        names: list[str] = []
        if sid == "ralf_watch":
            eids = [WATCH_ULTRA_ENTITY]
            macs = [re.sub(r"[^0-9a-f]", "", WATCH_ULTRA_MAC.lower())]
            names = ["samsung watch ultra", "sm-l705f"]
            for eid, st_obj in state_map.items():
                if eid.startswith("device_tracker.") and _is_watch_ultra_entity(eid, st_obj.get("attributes")):
                    if eid not in eids:
                        eids.append(eid)
        elif sid == "ralf_gps":
            eids = [RALF_GPS_ENTITY]
        elif sid == "marcus_pc":
            eids = [MARCUS_PC_ENTITY]
            macs = ["345a6001e376"]
            names = ["desktop-marcus", "mgpc"]
        elif sid == "ivonne_tv_wohnzimmer":
            eids = [WAIPU_WZ_TRACKER]
            macs = ["8842d039e242"]
            names = ["fernseher im wohnzimmer", "waipu.tv stick"]
            for eid, st_obj in state_map.items():
                fn = str((st_obj.get("attributes") or {}).get("friendly_name") or eid)
                if _is_wohnzimmer_tv_entity(eid, fn) and eid not in eids:
                    eids.append(eid)
        elif sid == "ivonne_tv_gaestezimmer":
            eids = ["device_tracker.tvbuegelzimmer_gigatv"]
            names = ["tv buegelzimmer", "tv bügelzimmer", "tv gästezimmer", "bügelzimmer tv"]
            for eid, st_obj in state_map.items():
                fn = str((st_obj.get("attributes") or {}).get("friendly_name") or eid)
                if _is_gaestezimmer_tv_entity(eid, fn) and eid not in eids:
                    eids.append(eid)
        elif sid == "marcus_capsule":
            eids = ["media_player.capsule_3_laser", "media_player.marcus_zimmer"]
            names = ["capsule 3 laser", "marcus zimmer"]
            for eid, st_obj in state_map.items():
                fn = str((st_obj.get("attributes") or {}).get("friendly_name") or eid)
                if _is_marcus_capsule_entity(eid, fn) and eid not in eids:
                    eids.append(eid)
        elif sid == "marcus_lights":
            for d in devs:
                if d.visible and _is_marcus_light_device(d):
                    dids.append(d.id)
                    h12 = _dev_hex12(d)
                    if h12:
                        macs.append(h12)
                    if d.name:
                        names.append(d.name.strip().lower())
                    for reid in _resolve_device_ha_entities(d, state_map):
                        if reid not in eids:
                            eids.append(reid)
            for eid in state_map:
                if eid.startswith("light.marcus_zimmer_") and eid not in eids:
                    eids.append(eid)

        entry["device_ids"] = dids
        entry["entity_ids"] = eids
        entry["macs"] = macs
        entry["names"] = names
        used_device_ids.update(dids)
        used_entity_ids.update(e.lower() for e in eids)
        catalog[sid] = entry

    # 2. Curated personal trackers & Offline Home PCs
    family_phone_macs = {re.sub(r"[^0-9a-f]", "", m.lower()) for m in KNOWN_TRACKER_MACS.values()}
    family_phone_macs.add(re.sub(r"[^0-9a-f]", "", WATCH_ULTRA_MAC.lower()))
    personal_tracker_kws = ("yoga", "laptop", "desktop", "tablet", "tab_", "ipad", "steamdeck")

    for d in sorted(devs, key=lambda x: ((x.room or "").lower(), (x.name or "").lower())):
        if not d.visible or d.type != "ha_pc" or d.id in used_device_ids:
            continue
        if _is_forbidden_indicator_text(d.id, d.name, d.room):
            continue
        sid = f"sig:dev:{d.id}"
        eids = _resolve_device_ha_entities(d, state_map)
        room_txt = f" ({d.room})" if d.room else ""
        catalog[sid] = {
            "id": sid,
            "owner_tracker": None,
            "owner_label": "Variabel",
            "group": "personal",
            "assignable": True,
            "label": f"🖥️ {d.name}{room_txt}",
            "short_label": f"🖥️ {d.name}",
            "description": "Einschalt-Impuls zählt als Daheim (Haltezeit); dieses Gerät erzeugt danach keine Betriebs-/Update-Hinweise.",
            "default_enabled": False,
            "kind": "pulse",
            "media_strict": False,
            "device_ids": [d.id],
            "entity_ids": eids,
            "macs": [m for m in [_dev_hex12(d)] if m],
            "names": [d.name.strip().lower()],
        }
        used_device_ids.add(d.id)
        used_entity_ids.update(e.lower() for e in eids)

    for eid in sorted(state_map):
        if not eid.startswith("device_tracker.") or eid.lower() in used_entity_ids:
            continue
        if eid in KNOWN_TRACKER_MACS or eid == RALF_GPS_ENTITY or eid == WATCH_ULTRA_ENTITY:
            continue
        st_obj = state_map[eid]
        rst = str(st_obj.get("state") or "").strip().lower()
        attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
        fn = str(attrs.get("friendly_name") or eid.split(".", 1)[1]).strip()
        mac_raw = _norm_mac(attrs.get("mac"))
        mac_h12 = re.sub(r"[^0-9a-f]", "", mac_raw.lower())
        if mac_h12 and mac_h12 in family_phone_macs:
            continue
        if _is_forbidden_indicator_text(eid, fn):
            continue
        hay = f"{eid} {fn}".lower()
        if not any(kw in hay for kw in personal_tracker_kws):
            continue
        if rst == "unavailable" and not mac_raw:
            continue
        is_pc_like = any(kw in hay for kw in ("yoga", "laptop", "desktop", "pc", "steamdeck"))
        ico = "💻" if is_pc_like else "📱"
        kind = "pulse" if is_pc_like else "hold"
        clean_fn = fn.replace("Lenovo-Yoga-X1-Ralf", "Lenovo Yoga X1 (Ralf)")
        sid = f"sig:tracker:{eid}"
        catalog[sid] = {
            "id": sid,
            "owner_tracker": None,
            "owner_label": "Variabel",
            "group": "personal",
            "assignable": True,
            "label": f"{ico} {clean_fn}",
            "short_label": f"{ico} {clean_fn}",
            "description": (
                "Einschalt-Impuls (Offline -> Online) zählt für die Haltezeit."
                if is_pc_like
                else "Zählt als Daheim, solange das Gerät im WLAN/HA aktiv gemeldet ist (+ Haltezeit)."
            ),
            "default_enabled": False,
            "kind": kind,
            "media_strict": False,
            "device_ids": [],
            "entity_ids": [eid],
            "macs": [mac_h12] if mac_h12 else [],
            "names": [fn.lower()],
        }
        used_entity_ids.add(eid.lower())

    # 3. Curated extra media players (deduplicated by normalized friendly_name, preferring non-unavailable)
    media_candidates: dict[str, tuple[str, dict[str, Any], str]] = {}
    for eid in sorted(state_map):
        if not eid.startswith("media_player.") or eid.lower() in used_entity_ids:
            continue
        st_obj = state_map[eid]
        attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
        fn = str(attrs.get("friendly_name") or eid.split(".", 1)[1]).strip()
        if _is_wohnzimmer_tv_entity(eid, fn) or _is_gaestezimmer_tv_entity(eid, fn) or _is_marcus_capsule_entity(eid, fn):
            continue
        if _is_forbidden_indicator_text(eid, fn):
            continue
        rst = str(st_obj.get("state") or "").strip().lower()
        norm_fn = _norm_slug(fn) or eid
        prev = media_candidates.get(norm_fn)
        if prev is None or (prev[2] == "unavailable" and rst != "unavailable"):
            media_candidates[norm_fn] = (eid, st_obj, rst)

    for _norm_fn, (eid, st_obj, _rst) in sorted(media_candidates.items(), key=lambda x: x[1][0]):
        attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
        fn = str(attrs.get("friendly_name") or eid.split(".", 1)[1]).strip()
        low = f"{eid} {fn}".lower()
        is_hub = any(k in low for k in ("hub", "mini", "speaker", "alexa"))
        ico = "🔊" if is_hub else "📺"
        suffix = " (Wiedergabe)" if is_hub else ""
        sid = f"sig:media:{eid}"
        catalog[sid] = {
            "id": sid,
            "owner_tracker": None,
            "owner_label": "Variabel",
            "group": "media",
            "assignable": True,
            "label": f"{ico} {fn}{suffix}",
            "short_label": f"{ico} {fn}",
            "description": (
                "Zählt bei aktiver Medienwiedergabe (playing/paused) + Haltezeit."
                if is_hub
                else "Zählt solange der Fernseher / Mediaplayer eingeschaltet ist (+ Haltezeit)."
            ),
            "default_enabled": False,
            "kind": "hold",
            "media_strict": is_hub,
            "device_ids": [],
            "entity_ids": [eid],
            "macs": [],
            "names": [fn.lower()],
        }
        used_entity_ids.add(eid.lower())

    # 4. Curated controllable room lights & safe switches (pulse 60m + complete device silencing)
    for d in sorted(devs, key=lambda x: ((x.room or "").lower(), (x.name or "").lower())):
        if not d.visible or d.id in used_device_ids:
            continue
        if not is_caretaker_light_device(d, set()) or _is_marcus_light_device(d):
            continue
        if _is_forbidden_indicator_text(d.id, d.name):
            continue
        sid = f"sig:dev:{d.id}"
        eids = _resolve_device_ha_entities(d, state_map)
        room_txt = f" ({d.room})" if d.room else ""
        catalog[sid] = {
            "id": sid,
            "owner_tracker": None,
            "owner_label": "Variabel",
            "group": "lights",
            "assignable": True,
            "label": f"💡 {d.name}{room_txt}",
            "short_label": f"💡 {d.name}",
            "description": "Einschalt-Impuls (60 Min. Daheim); dieses Licht wird bei Abwesenheit nie gemeldet/ausgeschaltet und zeigt keine Update-Hinweise.",
            "default_enabled": False,
            "kind": "pulse",
            "media_strict": False,
            "device_ids": [d.id],
            "entity_ids": eids,
            "macs": [m for m in [_dev_hex12(d)] if m],
            "names": [d.name.strip().lower()],
        }
        used_device_ids.add(d.id)
        used_entity_ids.update(e.lower() for e in eids)

    return catalog


def _resolve_person_signal_assignments(pr_cfg: dict[str, Any]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Return `(person_signals_by_tracker, owners_for_sig_id)` respecting enabled trackers & legacy fallback."""
    trackers = pr_cfg.get("trackers") or []
    enabled_trackers = {
        str(tr.get("entity_id") or "").strip()
        for tr in trackers
        if isinstance(tr, dict) and tr.get("entity_id") and tr.get("enabled", True)
    }
    raw_sigs_cfg = pr_cfg.get("signals") if isinstance(pr_cfg.get("signals"), dict) else {}
    raw_ps = pr_cfg.get("person_signals")

    person_signals: dict[str, list[str]] = {}
    if isinstance(raw_ps, dict):
        for t_eid, raw_list in raw_ps.items():
            tid = str(t_eid or "").strip()
            if not tid or not isinstance(raw_list, list):
                continue
            cleaned: list[str] = []
            for item in raw_list:
                sid = str(item or "").strip()
                meta = PRESENCE_SIGNAL_CATALOG.get(sid)
                if meta and meta.get("owner_tracker") is None:
                    continue
                if sid and sid not in cleaned:
                    cleaned.append(sid)
            person_signals[tid] = cleaned
    else:
        for sid, meta in PRESENCE_SIGNAL_CATALOG.items():
            owner = meta.get("owner_tracker")
            if not owner:
                continue
            enabled_val = bool(raw_sigs_cfg.get(sid, meta.get("default_enabled", True)))
            lst = person_signals.setdefault(owner, [])
            if enabled_val and sid not in lst:
                lst.append(sid)

    owners_for_sig: dict[str, list[str]] = {}
    for tid, sig_ids in person_signals.items():
        if tid not in enabled_trackers:
            continue
        for sid in sig_ids:
            owners_for_sig.setdefault(sid, []).append(tid)
    return person_signals, owners_for_sig


def _collect_silenced_indicator_targets(
    *,
    pr_cfg: dict[str, Any],
    devices: list[Device],
    state_map: dict[str, dict[str, Any]],
    catalog: dict[str, dict[str, Any]] | None = None,
) -> dict[str, set[str]]:
    """Collect device IDs, entity IDs, MAC hex12s & slugs silenced because they serve as presence indicators."""
    cat = catalog if catalog is not None else build_presence_indicator_catalog(devices, state_map)
    _ps, owners_for_sig = _resolve_person_signal_assignments(pr_cfg)
    assigned_ids = {sid for sid, owners in owners_for_sig.items() if owners}

    dev_by_id = {d.id: d for d in devices}
    dev_ids: set[str] = set()
    ent_ids: set[str] = set()
    macs: set[str] = set()
    names_low: set[str] = set()
    slugs: set[str] = set()

    for sid in assigned_ids:
        meta = cat.get(sid) or PRESENCE_SIGNAL_CATALOG.get(sid) or {}
        if sid.startswith("sig:dev:"):
            raw_did = sid.removeprefix("sig:dev:")
            if raw_did:
                dev_ids.add(raw_did)
        elif sid.startswith("sig:media:"):
            ent_ids.add(sid.removeprefix("sig:media:").lower())
        elif sid.startswith("sig:tracker:"):
            ent_ids.add(sid.removeprefix("sig:tracker:").lower())

        for did in meta.get("device_ids") or ():
            if did:
                dev_ids.add(str(did))
        for eid in meta.get("entity_ids") or ():
            if eid:
                ent_ids.add(str(eid).lower())
        for m in meta.get("macs") or ():
            mh = re.sub(r"[^0-9a-f]", "", str(m or "").lower())
            if len(mh) == 12:
                macs.add(mh)
        for nm in meta.get("names") or ():
            nml = str(nm or "").strip().lower()
            if nml:
                names_low.add(nml)
                ns = _norm_slug(nml)
                if len(ns) >= 5:
                    slugs.add(ns)

    for did in list(dev_ids):
        dev = dev_by_id.get(did)
        if dev is None:
            continue
        h12 = _dev_hex12(dev)
        if h12:
            macs.add(h12)
        if dev.ha_entity_id:
            ent_ids.add(dev.ha_entity_id.lower())
        if dev.name:
            names_low.add(dev.name.strip().lower())
            ns = _norm_slug(dev.name)
            if len(ns) >= 5:
                slugs.add(ns)

    return {
        "indicator_ids": assigned_ids,
        "device_ids": dev_ids,
        "entity_ids": ent_ids,
        "macs_hex12": macs,
        "names_low": names_low,
        "slugs": slugs,
    }


def _is_update_silenced(
    *,
    silenced: dict[str, set[str]],
    device_id: str | None = None,
    entity_id: str | None = None,
    name: str | None = None,
) -> bool:
    if not silenced or not silenced.get("indicator_ids"):
        return False
    if device_id and device_id in silenced["device_ids"]:
        return True
    if device_id:
        h = re.sub(r"[^0-9a-f]", "", device_id.lower())
        if len(h) == 12 and h in silenced["macs_hex12"]:
            return True
    if entity_id:
        el = entity_id.lower()
        if el in silenced["entity_ids"]:
            return True
        for h in _HEX12_EXTRACT_RE.findall(el):
            if h in silenced["macs_hex12"]:
                return True
        slug = _norm_slug(el.split(".", 1)[-1])
        if len(slug) >= 5 and slug in silenced["slugs"]:
            return True
    if name:
        nl = name.strip().lower()
        if nl in silenced["names_low"]:
            return True
        ns = _norm_slug(nl)
        if len(ns) >= 5 and ns in silenced["slugs"]:
            return True
    return False


def default_caretaker_config() -> dict[str, Any]:
    """Return a clean deep copy of the default Hausmeister configuration."""
    return {
        "enabled": True,
        "check_interval_s": 60,
        "notify_services": ["mobile_app_z_fold_8_ralf"],
        "daily_report_enabled": True,
        "daily_report_time": "20:00",
        "quiet_hours_enabled": True,
        "quiet_start": "22:00",
        "quiet_end": "07:00",
        "gemini_briefing_enabled": True,
        # Stufe 3: KI-Kontextrichter – startet im Schattenmodus (nur protokollieren, nie stummschalten)
        "ai_judge_enabled": True,
        "ai_judge_mode": "shadow",
        "ai_judge_model": AI_JUDGE_DEFAULT_MODEL,
        "ai_judge_daily_limit": AI_JUDGE_DEFAULT_DAILY_LIMIT,
        "presence": {
            "trackers": [
                {"entity_id": "device_tracker.galaxy_z_fold8", "label": "Ralf · Fold 8", "enabled": True},
                {"entity_id": "device_tracker.s23_von_ivonne", "label": "Ivonne · S23", "enabled": True},
                {"entity_id": "device_tracker.galaxy_s24", "label": "Marcus · S24", "enabled": True},
                {"entity_id": "device_tracker.a56_von_simon_2", "label": "Simon · A56", "enabled": False},
            ],
            "merge_mac_trackers": True,
            "signal_hold_minutes": 60,
            "signals": {
                sid: bool(meta.get("default_enabled", True))
                for sid, meta in PRESENCE_SIGNAL_CATALOG.items()
            },
            "person_signals": deepcopy(DEFAULT_PERSON_SIGNALS),
            "lights_away_minutes": 15,
            "lights_action_mode": "push_and_act",
            "lights_excluded_ids": [],
            "heating_away_minutes": 60,
            "heating_action_mode": "push_and_act",
            "heating_include_trvs": True,
            "trv_away_temp_c": 16.0,
            "heating_restore_on_return": True,
        },
        "garage": {
            "action_mode": "push",
            "inactivity_minutes": 20,
            "evening_check_time": "21:00",
            "motion_entity_id": "binary_sensor.bthome_sensor_2019_bewegung",
            "door_invert": {},
            "tts_enabled": True,
            "tts_players": [],
            "tts_delay_s": 8,
            "tts_message": "Achtung! {door} schließt in wenigen Sekunden. Bitte Torbereich freihalten.",
            "verify_delay_s": 60,
        },
        "notstrom": default_notstrom_config(),
        "watchers": {wid: deepcopy(meta) for wid, meta in WATCHER_CATALOG.items()},
    }


def sanitize_caretaker_config(
    raw: dict[str, Any] | None, *, base: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Merge and clamp incoming config updates onto `base` (or defaults)."""
    cfg = deepcopy(base) if isinstance(base, dict) else default_caretaker_config()
    cfg_pr = cfg.setdefault("presence", default_caretaker_config()["presence"])
    if not isinstance(cfg_pr.get("person_signals"), dict):
        # Migrate legacy `signals` on old persisted caretaker.json cleanly
        migrated_ps: dict[str, list[str]] = {
            str(tr.get("entity_id") or ""): []
            for tr in cfg_pr.get("trackers") or []
            if isinstance(tr, dict) and tr.get("entity_id")
        }
        old_sigs = cfg_pr.get("signals") if isinstance(cfg_pr.get("signals"), dict) else {}
        for sid, meta in PRESENCE_SIGNAL_CATALOG.items():
            owner = meta.get("owner_tracker")
            if not owner:
                continue
            if bool(old_sigs.get(sid, meta.get("default_enabled", True))):
                migrated_ps.setdefault(owner, [])
                if sid not in migrated_ps[owner]:
                    migrated_ps[owner].append(sid)
        cfg_pr["person_signals"] = migrated_ps
    if not isinstance(raw, dict):
        cfg["notstrom"] = sanitize_notstrom_config(None, base=cfg.get("notstrom"))
        return cfg

    if "enabled" in raw:
        cfg["enabled"] = bool(raw["enabled"])
    if "check_interval_s" in raw:
        v = _safe_int(raw["check_interval_s"])
        if v is not None:
            cfg["check_interval_s"] = max(15, min(600, v))
    if "notify_services" in raw and isinstance(raw["notify_services"], list):
        cleaned_svc = []
        for s in raw["notify_services"]:
            txt = str(s or "").strip()
            if txt.startswith("notify."):
                txt = txt.split(".", 1)[1]
            if txt and txt not in cleaned_svc:
                cleaned_svc.append(txt)
        cfg["notify_services"] = cleaned_svc
    if "daily_report_enabled" in raw:
        cfg["daily_report_enabled"] = bool(raw["daily_report_enabled"])
    if "daily_report_time" in raw:
        h, m = _parse_hhmm(raw["daily_report_time"], (20, 0))
        cfg["daily_report_time"] = f"{h:02d}:{m:02d}"
    if "quiet_hours_enabled" in raw:
        cfg["quiet_hours_enabled"] = bool(raw["quiet_hours_enabled"])
    if "quiet_start" in raw:
        h, m = _parse_hhmm(raw["quiet_start"], (22, 0))
        cfg["quiet_start"] = f"{h:02d}:{m:02d}"
    if "quiet_end" in raw:
        h, m = _parse_hhmm(raw["quiet_end"], (7, 0))
        cfg["quiet_end"] = f"{h:02d}:{m:02d}"
    if "gemini_briefing_enabled" in raw:
        cfg["gemini_briefing_enabled"] = bool(raw["gemini_briefing_enabled"])
    if "ai_judge_enabled" in raw:
        cfg["ai_judge_enabled"] = bool(raw["ai_judge_enabled"])
    if "ai_judge_model" in raw:
        mdl = str(raw["ai_judge_model"] or "").strip()
        cfg["ai_judge_model"] = mdl if mdl in AI_JUDGE_MODELS else AI_JUDGE_DEFAULT_MODEL
    if "ai_judge_daily_limit" in raw:
        v = _safe_int(raw["ai_judge_daily_limit"])
        if v is not None:
            cfg["ai_judge_daily_limit"] = max(0, min(200, v))
    # Only shadow mode exists for now – the AI never mutes anything.
    cfg["ai_judge_mode"] = "shadow"

    if isinstance(raw.get("presence"), dict):
        pr_in = raw["presence"]
        pr = cfg["presence"]
        if isinstance(pr_in.get("trackers"), list):
            new_trackers = []
            seen_eids: set[str] = set()
            for t in pr_in["trackers"]:
                if not isinstance(t, dict):
                    continue
                eid = str(t.get("entity_id") or "").strip()
                if not eid or eid in seen_eids:
                    continue
                seen_eids.add(eid)
                new_trackers.append(
                    {
                        "entity_id": eid,
                        "label": str(t.get("label") or eid).strip()[:60],
                        "enabled": bool(t.get("enabled", True)),
                    }
                )
            if new_trackers:
                pr["trackers"] = new_trackers
        if "merge_mac_trackers" in pr_in:
            pr["merge_mac_trackers"] = bool(pr_in["merge_mac_trackers"])
        if "signal_hold_minutes" in pr_in:
            v = _safe_int(pr_in["signal_hold_minutes"])
            if v is not None:
                pr["signal_hold_minutes"] = max(5, min(240, v))

        sigs = pr.setdefault(
            "signals",
            {
                sid: bool(meta.get("default_enabled", True))
                for sid, meta in PRESENCE_SIGNAL_CATALOG.items()
            },
        )
        ps_in = pr_in.get("person_signals")
        if isinstance(ps_in, dict):
            clean_ps: dict[str, list[str]] = {}
            for raw_tid, raw_lst in ps_in.items():
                tid = str(raw_tid or "").strip()
                if not tid or not isinstance(raw_lst, list):
                    continue
                dedup: list[str] = []
                for item in raw_lst:
                    sid = str(item or "").strip()
                    meta = PRESENCE_SIGNAL_CATALOG.get(sid)
                    if meta and meta.get("owner_tracker") is None:
                        continue
                    if sid and sid not in dedup:
                        dedup.append(sid)
                clean_ps[tid] = dedup
            pr["person_signals"] = clean_ps
            # Sync global flags from signals if supplied, and assignable flags from person_signals
            in_sigs = pr_in.get("signals") if isinstance(pr_in.get("signals"), dict) else {}
            assigned_all = {sid for lst in clean_ps.values() for sid in lst}
            for sid, meta in PRESENCE_SIGNAL_CATALOG.items():
                if meta.get("owner_tracker") is None:
                    if sid in in_sigs:
                        sigs[sid] = bool(in_sigs[sid])
                else:
                    sigs[sid] = sid in assigned_all
        elif isinstance(pr_in.get("signals"), dict):
            ps_cur = pr.setdefault("person_signals", deepcopy(DEFAULT_PERSON_SIGNALS))
            for sid, meta in PRESENCE_SIGNAL_CATALOG.items():
                if sid in pr_in["signals"]:
                    val = bool(pr_in["signals"][sid])
                    sigs[sid] = val
                    owner = meta.get("owner_tracker")
                    if owner:
                        lst = ps_cur.setdefault(owner, [])
                        if val and sid not in lst:
                            lst.append(sid)
                        elif not val:
                            for p_lst in ps_cur.values():
                                while sid in p_lst:
                                    p_lst.remove(sid)
        if "lights_away_minutes" in pr_in:
            v = _safe_int(pr_in["lights_away_minutes"])
            if v is not None:
                pr["lights_away_minutes"] = max(1, min(240, v))
        if pr_in.get("lights_action_mode") in ("off", "push", "push_and_act"):
            pr["lights_action_mode"] = pr_in["lights_action_mode"]
        if isinstance(pr_in.get("lights_excluded_ids"), list):
            pr["lights_excluded_ids"] = [
                str(x).strip() for x in pr_in["lights_excluded_ids"] if str(x).strip()
            ]
        if "heating_away_minutes" in pr_in:
            v = _safe_int(pr_in["heating_away_minutes"])
            if v is not None:
                pr["heating_away_minutes"] = max(5, min(720, v))
        if pr_in.get("heating_action_mode") in ("off", "push", "push_and_act"):
            pr["heating_action_mode"] = pr_in["heating_action_mode"]
        if "heating_include_trvs" in pr_in:
            pr["heating_include_trvs"] = bool(pr_in["heating_include_trvs"])
        if "trv_away_temp_c" in pr_in:
            fv = _safe_float(pr_in["trv_away_temp_c"])
            if fv is not None:
                pr["trv_away_temp_c"] = round(max(8.0, min(22.0, fv)), 1)
        if "heating_restore_on_return" in pr_in:
            pr["heating_restore_on_return"] = bool(pr_in["heating_restore_on_return"])

    cfg["garage"].setdefault("motion_entity_id", "binary_sensor.bthome_sensor_2019_bewegung")
    prev_ga_inact = int(cfg["garage"].get("inactivity_minutes") or 20)
    prev_ga_eve = str(cfg["garage"].get("evening_check_time") or "21:00")
    ga_inact_override: int | None = None
    ga_eve_override: str | None = None

    if isinstance(raw.get("garage"), dict):
        ga_in = raw["garage"]
        ga = cfg["garage"]
        if ga_in.get("action_mode") in ("off", "push", "push_and_close"):
            ga["action_mode"] = ga_in["action_mode"]
        if "inactivity_minutes" in ga_in:
            v = _safe_int(ga_in["inactivity_minutes"])
            if v is not None:
                clamped_v = max(1, min(240, v))
                ga["inactivity_minutes"] = clamped_v
                cfg["watchers"]["garage_doors"]["params"]["inactivity_minutes"] = clamped_v
                if clamped_v != prev_ga_inact:
                    ga_inact_override = clamped_v
        if "evening_check_time" in ga_in:
            h, m = _parse_hhmm(ga_in["evening_check_time"], (21, 0))
            formatted_eve = f"{h:02d}:{m:02d}"
            ga["evening_check_time"] = formatted_eve
            cfg["watchers"]["garage_doors"]["params"]["evening_check_time"] = formatted_eve
            if formatted_eve != prev_ga_eve:
                ga_eve_override = formatted_eve
        if "motion_entity_id" in ga_in:
            raw_meid = str(ga_in.get("motion_entity_id") or "").strip()
            ga["motion_entity_id"] = raw_meid or "binary_sensor.bthome_sensor_2019_bewegung"
        if isinstance(ga_in.get("door_invert"), dict):
            ga["door_invert"] = {
                str(k): bool(v) for k, v in ga_in["door_invert"].items() if str(k).strip()
            }
        if "tts_enabled" in ga_in:
            ga["tts_enabled"] = bool(ga_in["tts_enabled"])
        if isinstance(ga_in.get("tts_players"), list):
            ga["tts_players"] = [
                str(x).strip()
                for x in ga_in["tts_players"]
                if str(x).strip().startswith("media_player.")
            ]
        if "tts_delay_s" in ga_in:
            v = _safe_int(ga_in["tts_delay_s"])
            if v is not None:
                ga["tts_delay_s"] = max(2, min(30, v))
        if "tts_message" in ga_in:
            txt = str(ga_in["tts_message"] or "").strip()
            if txt:
                ga["tts_message"] = txt[:240]
        if "verify_delay_s" in ga_in:
            v = _safe_int(ga_in["verify_delay_s"])
            if v is not None:
                ga["verify_delay_s"] = max(15, min(180, v))

    if isinstance(raw.get("watchers"), dict):
        for wid, meta in WATCHER_CATALOG.items():
            cur_w = cfg["watchers"].setdefault(wid, deepcopy(meta))
            # Always keep canonical metadata fresh
            cur_w["domain"] = meta["domain"]
            cur_w["title"] = meta["title"]
            cur_w["description"] = meta["description"]
            in_w = raw["watchers"].get(wid)
            if not isinstance(in_w, dict):
                continue
            if "enabled" in in_w:
                cur_w["enabled"] = bool(in_w["enabled"])
            if in_w.get("notify") in ("off", "digest", "push"):
                cur_w["notify"] = in_w["notify"]
            if "emergency" in in_w:
                cur_w["emergency"] = bool(in_w["emergency"])
            if "cooldown_min" in in_w:
                v = _safe_int(in_w["cooldown_min"])
                if v is not None:
                    cur_w["cooldown_min"] = max(5, min(2880, v))
            if isinstance(in_w.get("params"), dict):
                base_params = deepcopy(meta.get("params") or {})
                existing_params = cur_w.get("params") if isinstance(cur_w.get("params"), dict) else {}
                base_params.update(existing_params)
                for pk, pv in in_w["params"].items():
                    if pk not in base_params:
                        continue
                    default_pv = meta["params"][pk]
                    if isinstance(default_pv, bool):
                        base_params[pk] = bool(pv)
                    elif isinstance(default_pv, int):
                        iv = _safe_int(pv)
                        if iv is not None:
                            base_params[pk] = max(1, min(2000, iv))
                    elif isinstance(default_pv, float):
                        fv = _safe_float(pv)
                        if fv is not None:
                            base_params[pk] = round(max(-30.0, min(5000.0, fv)), 2)
                    else:
                        base_params[pk] = str(pv or "").strip()
                if wid == "vitocal_health":
                    if "ww_hyst_buffer_k" in base_params:
                        base_params["ww_hyst_buffer_k"] = round(
                            max(0.0, min(15.0, float(base_params["ww_hyst_buffer_k"]))), 1
                        )
                    if "ww_cold_delay_min" in base_params:
                        base_params["ww_cold_delay_min"] = max(
                            5, min(240, int(base_params["ww_cold_delay_min"]))
                        )
                    if "min_ww_temp_c" in base_params:
                        base_params["min_ww_temp_c"] = round(
                            max(20.0, min(65.0, float(base_params["min_ww_temp_c"]))), 1
                        )
                    if "ww_baseline_margin_k" in base_params:
                        base_params["ww_baseline_margin_k"] = round(
                            max(0.0, min(10.0, float(base_params["ww_baseline_margin_k"]))), 1
                        )
                    if "ww_abs_floor_c" in base_params:
                        base_params["ww_abs_floor_c"] = round(
                            max(15.0, min(45.0, float(base_params["ww_abs_floor_c"]))), 1
                        )
                cur_w["params"] = base_params

        # Keep garage shortcuts synchronized with garage_doors watcher params without
        # letting a stale watcher param clobber a freshly edited garage field.
        gd_p = cfg["watchers"]["garage_doors"]["params"]
        if "inactivity_minutes" in gd_p:
            wp_inact = max(1, min(240, int(gd_p["inactivity_minutes"])))
            if ga_inact_override is not None and wp_inact == prev_ga_inact:
                final_inact = ga_inact_override
            else:
                final_inact = wp_inact
            cfg["garage"]["inactivity_minutes"] = final_inact
            gd_p["inactivity_minutes"] = final_inact
        if "evening_check_time" in gd_p:
            h, m = _parse_hhmm(gd_p["evening_check_time"], (21, 0))
            wp_eve = f"{h:02d}:{m:02d}"
            if ga_eve_override is not None and wp_eve == prev_ga_eve:
                final_eve = ga_eve_override
            else:
                final_eve = wp_eve
            cfg["garage"]["evening_check_time"] = final_eve
            gd_p["evening_check_time"] = final_eve

    cfg["notstrom"] = sanitize_notstrom_config(
        raw.get("notstrom") if isinstance(raw.get("notstrom"), dict) else None,
        base=cfg.get("notstrom"),
    )
    return cfg


PUSH_LOG_MAX = 60
EVENT_LOG_MAX = 150
LOG_RETENTION_DAYS = 14
TEST_LOG_RETENTION_HOURS = 24
_PANEL_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_]{1,63}$")


def is_test_push_entry(entry: dict[str, Any]) -> bool:
    return (
        isinstance(entry, dict)
        and (
            str(entry.get("watcher_id") or "") == "test_push"
            or str(entry.get("finding_id") or "") == "test_push"
        )
    )


def is_test_event_entry(entry: dict[str, Any]) -> bool:
    if not isinstance(entry, dict):
        return False
    title = str(entry.get("title") or "")
    msg = str(entry.get("message") or "")
    return (
        bool(entry.get("is_test"))
        or title == "Test-Push gesendet"
        or msg.startswith("Testmeldung:")
    )


def prune_push_log(
    items: list[Any] | None,
    *,
    now_ts: float | None = None,
    retention_days: int = LOG_RETENTION_DAYS,
    test_retention_hours: int = TEST_LOG_RETENTION_HOURS,
) -> list[dict[str, Any]]:
    """Drop expired push_log entries (14 d normal, 24 h test pushes) and cap to PUSH_LOG_MAX."""
    if not isinstance(items, list):
        return []
    now = datetime.now(timezone.utc).timestamp() if now_ts is None else float(now_ts)
    normal_cut = now - retention_days * 86400
    test_cut = now - test_retention_hours * 3600
    kept: list[dict[str, Any]] = []
    for p in items:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        ts = _parse_iso_ts(p.get("ts"))
        if ts is not None:
            cutoff = test_cut if is_test_push_entry(p) else normal_cut
            if ts < cutoff:
                continue
        kept.append(p)
        if len(kept) >= PUSH_LOG_MAX:
            break
    return kept


def prune_event_log(
    items: list[Any] | None,
    *,
    now_ts: float | None = None,
    retention_days: int = LOG_RETENTION_DAYS,
    test_retention_hours: int = TEST_LOG_RETENTION_HOURS,
) -> list[dict[str, Any]]:
    """Drop expired event_log entries (14 d normal, 24 h test events) and cap to EVENT_LOG_MAX."""
    if not isinstance(items, list):
        return []
    now = datetime.now(timezone.utc).timestamp() if now_ts is None else float(now_ts)
    normal_cut = now - retention_days * 86400
    test_cut = now - test_retention_hours * 3600
    kept: list[dict[str, Any]] = []
    for e in items:
        if not isinstance(e, dict):
            continue
        ts = _parse_iso_ts(e.get("ts"))
        if ts is not None:
            cutoff = test_cut if is_test_event_entry(e) else normal_cut
            if ts < cutoff:
                continue
        kept.append(e)
        if len(kept) >= EVENT_LOG_MAX:
            break
    return kept


def panel_slug_from_hostname(hostname: str | None) -> str | None:
    """Derive the HA add-on panel slug ("<repo>_<slug>") from the container hostname.

    Supervisor names add-on containers ``<repo>-<slug-with-dashes>`` (e.g. ``302d3751-offline-home``).
    """
    raw = str(hostname or "").strip().lower()
    if "-" not in raw:
        return None
    repo, rest = raw.split("-", 1)
    if not repo or not rest:
        return None
    slug = f"{repo}_{rest.replace('-', '_')}"
    return slug if _PANEL_SLUG_RE.match(slug) else None


def build_push_deep_link(panel_slug: str | None, push_id: str) -> str | None:
    """Relative HA frontend path the Companion App opens when the push is tapped.

    The dedicated add-on panel forwards the route tail (``/ct/<push_id>``) to the ingress
    iframe via the ``home-assistant/properties`` postMessage protocol.
    """
    slug = str(panel_slug or "").strip().strip("/")
    pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(push_id or ""))
    if not slug or not pid or not _PANEL_SLUG_RE.match(slug):
        return None
    return f"/{slug}/ct/{pid}"


def default_caretaker_runtime() -> dict[str, Any]:
    return {
        "all_away_since": None,
        "lights_away_acted": False,
        "heating_away_acted": False,
        "saved_vitocal_preset": None,
        "saved_trv_targets": {},
        "condition_since": {},
        "vitocal_ww_track": {},
        "last_notified": {},
        "last_report_date": "",
        "garage_close_attempted": {},
        "presence_signals": {},
        "prev_signal_states": {},
        "suppressed_findings": {},
        "push_log": [],
        "baselines": {},
        "outdoor_day_avg": {},
        "ai_judgments": [],
        "ai_judge_usage": {},
        "notstrom": default_notstrom_runtime(),
        "last_check_at": None,
    }


class CaretakerStore:
    """Atomic JSON persistence for /data/caretaker.json."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.config: dict[str, Any] = default_caretaker_config()
        self.runtime: dict[str, Any] = default_caretaker_runtime()
        self.event_log: list[dict[str, Any]] = []
        self.daily_reports: list[dict[str, Any]] = []
        self._load_sync()

    def _load_sync(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            self.config = sanitize_caretaker_config(raw.get("config"))
            rt_in = raw.get("runtime")
            if isinstance(rt_in, dict):
                rt = default_caretaker_runtime()
                for k in rt:
                    if k in rt_in:
                        rt[k] = rt_in[k]
                if not isinstance(rt["saved_trv_targets"], dict):
                    rt["saved_trv_targets"] = {}
                if not isinstance(rt["condition_since"], dict):
                    rt["condition_since"] = {}
                if not isinstance(rt["vitocal_ww_track"], dict):
                    rt["vitocal_ww_track"] = {}
                if not isinstance(rt["last_notified"], dict):
                    rt["last_notified"] = {}
                if not isinstance(rt["garage_close_attempted"], dict):
                    rt["garage_close_attempted"] = {}
                if not isinstance(rt["presence_signals"], dict):
                    rt["presence_signals"] = {}
                if not isinstance(rt["prev_signal_states"], dict):
                    rt["prev_signal_states"] = {}
                if not isinstance(rt["suppressed_findings"], dict):
                    rt["suppressed_findings"] = {}
                if not isinstance(rt["baselines"], dict):
                    rt["baselines"] = {}
                if not isinstance(rt["outdoor_day_avg"], dict):
                    rt["outdoor_day_avg"] = {}
                if not isinstance(rt["push_log"], list):
                    rt["push_log"] = []
                rt["push_log"] = prune_push_log(rt["push_log"])
                if not isinstance(rt["ai_judgments"], list):
                    rt["ai_judgments"] = []
                rt["ai_judgments"] = prune_ai_judgments(rt["ai_judgments"])
                if not isinstance(rt["ai_judge_usage"], dict):
                    rt["ai_judge_usage"] = {}
                if not isinstance(rt.get("notstrom"), dict):
                    rt["notstrom"] = default_notstrom_runtime()
                self.runtime = rt
            if isinstance(raw.get("event_log"), list):
                self.event_log = prune_event_log(raw["event_log"])
            if isinstance(raw.get("daily_reports"), list):
                self.daily_reports = [r for r in raw["daily_reports"] if isinstance(r, dict)][:14]
        except Exception as exc:  # noqa: BLE001
            logger.debug("Konnte caretaker.json nicht laden: %s", exc)

    def save_sync(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(self.runtime, dict):
                self.runtime["push_log"] = prune_push_log(self.runtime.get("push_log"))
                self.runtime["ai_judgments"] = prune_ai_judgments(self.runtime.get("ai_judgments"))
            self.event_log = prune_event_log(self.event_log)
            tmp = self.path.with_suffix(".json.tmp")
            payload = {
                "config": self.config,
                "runtime": self.runtime,
                "event_log": self.event_log[:EVENT_LOG_MAX],
                "daily_reports": self.daily_reports[:14],
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Konnte caretaker.json nicht speichern: %s", exc)


def state_map_from(
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    if isinstance(ha_states, dict):
        return {str(k): v for k, v in ha_states.items() if isinstance(v, dict)}
    if isinstance(ha_states, list):
        return {
            str(s.get("entity_id") or ""): s
            for s in ha_states
            if isinstance(s, dict) and s.get("entity_id")
        }
    return {}


_state_map_from = state_map_from


def is_before_today_sunrise(
    now_local: datetime,
    state_map: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
) -> bool:
    """Return True if HA sun.sun indicates it is currently pre-dawn before today's sunrise.

    Returns False when sun.sun is absent (preserving unit tests and offline fallbacks)
    and returns False in the evening after sunset (when next_rising is tomorrow).
    """
    smap = state_map_from(state_map)
    sun_st = smap.get("sun.sun")
    if not isinstance(sun_st, dict):
        return False
    if str(sun_st.get("state") or "").strip().lower() != "below_horizon":
        return False
    attrs = sun_st.get("attributes") if isinstance(sun_st.get("attributes"), dict) else {}
    raw_nr = attrs.get("next_rising")
    if raw_nr:
        try:
            s = str(raw_nr).strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            nr_dt = datetime.fromisoformat(s)
            if nr_dt.tzinfo is None:
                nr_dt = nr_dt.replace(tzinfo=timezone.utc)
            nr_local = nr_dt.astimezone(now_local.tzinfo) if now_local.tzinfo else nr_dt
            return nr_local.date() == now_local.date() and nr_local > now_local
        except (TypeError, ValueError):
            pass
    elev = _safe_float(attrs.get("elevation"))
    return bool(elev is not None and elev < -0.5 and now_local.hour < 12)


def is_timestamp_before_today(raw_ts: Any, now_local: datetime) -> bool:
    """Return True if ISO timestamp `raw_ts` falls on a local calendar date earlier than `now_local`."""
    if not raw_ts:
        return False
    try:
        s = str(raw_ts).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone(now_local.tzinfo) if now_local.tzinfo else dt
        return local_dt.date() < now_local.date()
    except (TypeError, ValueError):
        return False


def resolve_pv_day_kwh(
    fronius_devs: list[Device],
    state_map: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
    now_local: datetime,
) -> float:
    """Determine accurate daily PV yield in kWh, avoiding Symo stale E_Day overnight."""
    smap = state_map_from(state_map)
    pv_st = smap.get(HA_PV_DAY_ENTITY)
    if isinstance(pv_st, dict):
        val = _safe_float(pv_st.get("state"))
        if val is not None and val >= 0.0:
            attrs = pv_st.get("attributes") if isinstance(pv_st.get("attributes"), dict) else {}
            unit = str(attrs.get("unit_of_measurement") or "").strip().lower()
            if unit == "wh":
                val /= 1000.0
            return round(val, 1)

    if is_before_today_sunrise(now_local, smap):
        total_pv_w = sum(
            max(
                0.0,
                _safe_float((d.extra or {}).get("pv_w") if (d.extra or {}).get("pv_w") is not None else d.power_w)
                or 0.0,
            )
            for d in fronius_devs
        )
        if total_pv_w <= 15.0:
            return 0.0

    return round(
        sum(
            float((d.extra or {}).get("day_kwh") or 0.0)
            for d in fronius_devs
            if not is_timestamp_before_today(d.last_seen, now_local)
        ),
        1,
    )


def _find_outdoor_temp(
    state_map: dict[str, dict[str, Any]], energy: dict[str, Any] | None
) -> float | None:
    if isinstance(energy, dict) and _safe_float(energy.get("outdoor_temp_c")) is not None:
        return round(float(energy["outdoor_temp_c"]), 1)
    for eid, st in state_map.items():
        low = eid.lower()
        if "vitocal" in low and ("aussentemp" in low or "außentemp" in low or "ausentemp" in low):
            v = _safe_float(st.get("state"))
            if v is not None:
                return round(v, 1)
    for eid in ("sensor.bthome_sensor_3458_temperatur",):
        if eid in state_map:
            v = _safe_float(state_map[eid].get("state"))
            if v is not None:
                return round(v, 1)
    return None


def vitocal_reduced_temp_c(state_map: dict[str, dict[str, Any]]) -> float:
    """Read live Vitocal 16 reduced heating temperature from HA (fallback 18.0 °C)."""
    v = _safe_float((state_map.get("number.e3_vitocal_reduzierte_heiztemperatur") or {}).get("state"))
    return round(v, 1) if v is not None else 18.0


def vitocal_ww_status(
    state_map: dict[str, dict[str, Any]] | list[dict[str, Any]] | None,
    *,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute live Vitocal 16 DHW temp, HA target/hysteresis, switch-on temp, and warning threshold."""
    smap = state_map if isinstance(state_map, dict) else state_map_from(state_map)
    p = params if isinstance(params, dict) else {}
    ww_st = smap.get("water_heater.e3_vitocal_warmwasser") or {}
    ww_attrs = ww_st.get("attributes") or {}
    ww_status_st = smap.get("sensor.warmwasser_temperatur_status") or {}
    ww_status_attrs = ww_status_st.get("attributes") or {}

    # Prefer dedicated tank sensor (often 1-2 min fresher than water_heater attribute)
    ww_temp = _safe_float((smap.get("sensor.e3_vitocal_ww_speichertemperatur") or {}).get("state"))
    if ww_temp is None:
        ww_temp = _safe_float(ww_attrs.get("current_temperature"))
    if ww_temp is None:
        ww_temp = _safe_float(ww_status_st.get("state"))

    ww_target = _safe_float((smap.get("number.e3_vitocal_ww_temperatur") or {}).get("state"))
    if ww_target is None:
        ww_target = _safe_float(ww_attrs.get("temperature"))
    if ww_target is None:
        ww_target = _safe_float(ww_status_attrs.get("zieltemperatur_c"))

    ww_hyst_raw = _safe_float((smap.get("number.e3_vitocal_ww_hystereseschalter_ein") or {}).get("state"))
    ww_hyst = ww_hyst_raw if ww_hyst_raw is not None else (5.0 if ww_target is not None else None)

    hyst_buf_k = max(0.0, min(15.0, float(p.get("ww_hyst_buffer_k", 2.0))))
    delay_min = max(5, min(240, int(p.get("ww_cold_delay_min", 45))))
    fallback_min_ww = max(20.0, min(65.0, float(p.get("min_ww_temp_c", 40.0))))

    if ww_target is not None and ww_hyst is not None:
        switch_on_c = round(ww_target - ww_hyst, 1)
        eff_min = round(max(20.0, switch_on_c - hyst_buf_k), 1)
        source = "ha"
    else:
        switch_on_c = None
        eff_min = round(fallback_min_ww, 1)
        source = "fallback"

    ww_mode = str(ww_st.get("state") or "").lower()
    ww_op_mode = str((smap.get("select.e3_vitocal_16_warmwasser_betriebsart") or {}).get("state") or "").lower()
    ww_enabled = ww_mode not in ("off", "unavailable", "unknown") and ww_op_mode != "off"

    return {
        "current_c": round(ww_temp, 1) if ww_temp is not None else None,
        "target_c": round(ww_target, 1) if ww_target is not None else None,
        "hysteresis_ein_k": round(ww_hyst, 1) if ww_hyst is not None else None,
        "hysteresis_from_ha": ww_hyst_raw is not None,
        "switch_on_c": switch_on_c,
        "buffer_k": round(hyst_buf_k, 1),
        "delay_min": delay_min,
        "fallback_min_c": round(fallback_min_ww, 1),
        "effective_min_c": eff_min,
        "threshold_source": source,
        "ww_enabled": ww_enabled,
        "op_mode": ww_op_mode or ww_mode or None,
    }


def _vitocal_preset_label(preset: str, state_map: dict[str, dict[str, Any]]) -> str:
    p = str(preset or "").strip().lower()
    red_t = vitocal_reduced_temp_c(state_map)
    norm_t = _safe_float((state_map.get("number.e3_vitocal_normale_heiztemperatur") or {}).get("state"))
    comf_t = _safe_float((state_map.get("number.e3_vitocal_komfort_heiztemperatur") or {}).get("state"))
    fmt = lambda x: f"{int(round(x))}" if abs(x - round(x)) < 0.05 else f"{x:.1f}".replace(".", ",")
    if p == "comfort":
        return f"Komfort ({fmt(comf_t if comf_t is not None else 22.0)} °C)"
    if p == "home":
        return f"Normal ({fmt(norm_t if norm_t is not None else 20.0)} °C)"
    if p == "sleep":
        return f"Reduzierter Betrieb ({fmt(red_t)} °C)"
    return preset or "Aktiv"


def _minutes_since(iso_str: str | None, now_ts: float) -> float:
    ts = _parse_iso_ts(iso_str)
    if ts is None:
        return 0.0
    return max(0.0, (now_ts - ts) / 60.0)


def _track_condition(
    condition_since: dict[str, str], key: str, active: bool, now_iso: str, now_ts: float
) -> float:
    """Record first-seen timestamp while `active` is True, clearing when False. Returns elapsed minutes."""
    if not active:
        condition_since.pop(key, None)
        return 0.0
    if key not in condition_since or _parse_iso_ts(condition_since[key]) is None:
        condition_since[key] = now_iso
        return 0.0
    return _minutes_since(condition_since[key], now_ts)


def _evaluate_presence_state(
    *,
    pr_cfg: dict[str, Any],
    rt: dict[str, Any],
    devices: list[Device],
    state_map: dict[str, dict[str, Any]],
    now_iso: str,
    now_ts: float,
    catalog: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], bool, bool, float]:
    """Evaluate per-person WiFi/devolo/GPS + variable Lebenszeichen indicators and house-wide veto."""
    cat = catalog if catalog is not None else build_presence_indicator_catalog(devices, state_map)
    merge_mac = bool(pr_cfg.get("merge_mac_trackers", True))
    hold_min = max(5, min(240, int(pr_cfg.get("signal_hold_minutes") or 60)))
    raw_sigs_cfg = pr_cfg.get("signals") if isinstance(pr_cfg.get("signals"), dict) else {}

    person_signals, owners_for_sig = _resolve_person_signal_assignments(pr_cfg)
    sig_enabled: dict[str, bool] = {}
    for sid, meta in cat.items():
        if not meta.get("assignable", True):
            sig_enabled[sid] = bool(raw_sigs_cfg.get(sid, meta.get("default_enabled", True)))
        else:
            sig_enabled[sid] = bool(owners_for_sig.get(sid))

    raw_store = rt.get("presence_signals")
    sig_store: dict[str, dict[str, Any]] = {}
    if isinstance(raw_store, dict):
        for sid, val in raw_store.items():
            if not isinstance(val, dict):
                continue
            ts_v = _parse_iso_ts(val.get("last_seen"))
            if ts_v is None:
                continue
            if (now_ts - ts_v) > (7 * 24 * 3600):
                continue
            sig_store[str(sid)] = {
                "last_seen": str(val.get("last_seen")),
                "detail": str(val.get("detail") or ""),
                "active_now": False,
            }
    rt["presence_signals"] = sig_store

    raw_prev = rt.get("prev_signal_states")
    prev_states: dict[str, str] = (
        {str(k): str(v) for k, v in raw_prev.items()}
        if isinstance(raw_prev, dict)
        else {}
    )
    rt["prev_signal_states"] = prev_states

    def _stamp(
        sid: str,
        detail: str,
        *,
        active_now: bool,
        ts_iso: str | None = None,
        ts_val: float | None = None,
    ) -> None:
        t_iso = ts_iso or now_iso
        t_val = ts_val if ts_val is not None else now_ts
        cur = sig_store.get(sid)
        cur_ts = _parse_iso_ts((cur or {}).get("last_seen"))
        if cur is None or cur_ts is None or t_val >= cur_ts:
            sig_store[sid] = {
                "last_seen": t_iso,
                "detail": detail,
                "active_now": bool(active_now),
            }
        elif active_now:
            cur["active_now"] = True
            if detail:
                cur["detail"] = detail

    # 1. Build MAC -> home trackers index across FRITZ!Box, devolo & other device_trackers
    mac_home_sources: dict[str, list[str]] = {}
    for eid, st_obj in state_map.items():
        if not eid.startswith("device_tracker.") or not isinstance(st_obj, dict):
            continue
        rst = str(st_obj.get("state") or "").strip().lower()
        if rst not in HOME_LIKE_STATES:
            continue
        attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
        mac = _norm_mac(attrs.get("mac") or KNOWN_TRACKER_MACS.get(eid))
        if mac:
            mac_home_sources.setdefault(mac, []).append(eid)

    # 2. Evaluate continuous and edge-transition signals from live state_map + Offline Home devices
    if sig_enabled.get("ivonne_tv_wohnzimmer"):
        for eid, st_obj in state_map.items():
            attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
            fn = str(attrs.get("friendly_name") or eid)
            if not _is_wohnzimmer_tv_entity(eid, fn):
                continue
            rst = str(st_obj.get("state") or "").strip().lower()
            if (eid.startswith("media_player.") and rst in ACTIVE_MEDIA_STATES) or (
                eid.startswith("remote.") and rst == "on"
            ):
                _stamp("ivonne_tv_wohnzimmer", fn or "Wohnzimmer-TV", active_now=True)
                break
        if WAIPU_WZ_TRACKER in state_map:
            cur_w = str((state_map[WAIPU_WZ_TRACKER] or {}).get("state") or "").strip().lower()
            prev_w = prev_states.get(WAIPU_WZ_TRACKER)
            if prev_w in TRANSITION_OFFLINE_STATES and cur_w in HOME_LIKE_STATES:
                _stamp("ivonne_tv_wohnzimmer", "waipu.tv Stick WLAN", active_now=False)
            prev_states[WAIPU_WZ_TRACKER] = cur_w

    if sig_enabled.get("ivonne_tv_gaestezimmer"):
        for eid, st_obj in state_map.items():
            attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
            fn = str(attrs.get("friendly_name") or eid)
            if not _is_gaestezimmer_tv_entity(eid, fn):
                continue
            rst = str(st_obj.get("state") or "").strip().lower()
            if (eid.startswith("media_player.") and rst in ACTIVE_MEDIA_STATES) or (
                eid.startswith("remote.") and rst == "on"
            ):
                _stamp("ivonne_tv_gaestezimmer", fn or "TV Gästezimmer", active_now=True)
            elif _is_gaestezimmer_waipu_entity(eid, fn):
                prev_g = prev_states.get(eid)
                if prev_g in ("unavailable", "unknown") and rst not in ("unavailable", "unknown", ""):
                    _stamp("ivonne_tv_gaestezimmer", f"{fn} eingeschaltet", active_now=False)
                prev_states[eid] = rst

    if sig_enabled.get("marcus_lights"):
        # A1: pulse mode (off -> on gives hold_min presence; never stays home forever if left on)
        for d in devices:
            if not _is_marcus_light_device(d):
                continue
            cur_st = "on" if (d.online is not False and d.is_on is True) else "off"
            pk = f"pulse_ml:{d.id}"
            if prev_states.get(pk) == "off" and cur_st == "on":
                _stamp("marcus_lights", f"{d.name} eingeschaltet", active_now=False)
            prev_states[pk] = cur_st
        for eid, st_obj in state_map.items():
            if not eid.startswith("light.marcus_zimmer_"):
                continue
            rst = str((st_obj or {}).get("state") or "").strip().lower()
            cur_st = "on" if rst == "on" else ("off" if rst == "off" else rst)
            pk = f"pulse_ha:{eid}"
            if prev_states.get(pk) == "off" and cur_st == "on":
                attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
                _stamp("marcus_lights", str(attrs.get("friendly_name") or "Zimmerlicht"), active_now=False)
            if cur_st in ("on", "off"):
                prev_states[pk] = cur_st

    if sig_enabled.get("marcus_capsule"):
        for eid, st_obj in state_map.items():
            attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
            fn = str(attrs.get("friendly_name") or eid)
            if not _is_marcus_capsule_entity(eid, fn):
                continue
            rst = str(st_obj.get("state") or "").strip().lower()
            if (eid.startswith("media_player.") and rst in ACTIVE_MEDIA_STATES) or (
                eid.startswith("remote.") and rst == "on"
            ):
                _stamp("marcus_capsule", "Capsule 3 Laser", active_now=True)
                break

    if sig_enabled.get("marcus_pc") and MARCUS_PC_ENTITY in state_map:
        cur_pc = str((state_map[MARCUS_PC_ENTITY] or {}).get("state") or "").strip().lower()
        prev_pc = prev_states.get(MARCUS_PC_ENTITY)
        if prev_pc in TRANSITION_OFFLINE_STATES and cur_pc in HOME_LIKE_STATES:
            _stamp("marcus_pc", "DESKTOP-Marcus eingeschaltet", active_now=False)
        prev_states[MARCUS_PC_ENTITY] = cur_pc

    if sig_enabled.get("ralf_watch"):
        for eid, st_obj in state_map.items():
            if not eid.startswith("device_tracker.") or not isinstance(st_obj, dict):
                continue
            attrs = st_obj.get("attributes") if isinstance(st_obj.get("attributes"), dict) else {}
            if not _is_watch_ultra_entity(eid, attrs):
                continue
            rst = str(st_obj.get("state") or "").strip().lower()
            if rst in HOME_LIKE_STATES:
                _stamp("ralf_watch", "Samsung Watch Ultra", active_now=True)
            else:
                ltr = attrs.get("last_time_reachable")
                ltr_ts = _parse_iso_ts(ltr)
                if ltr_ts is not None and -5.0 <= ((now_ts - ltr_ts) / 60.0) < hold_min:
                    _stamp(
                        "ralf_watch",
                        "Samsung Watch Ultra",
                        active_now=False,
                        ts_iso=str(ltr),
                        ts_val=ltr_ts,
                    )

    gps_raw = str((state_map.get(RALF_GPS_ENTITY) or {}).get("state") or "unknown").strip().lower()
    ralf_gps_home = bool(sig_enabled.get("ralf_gps") and gps_raw in HOME_LIKE_STATES)
    if ralf_gps_home:
        sig_store["ralf_gps"] = {"last_seen": now_iso, "detail": "Fold 8 GPS (Dahoam)", "active_now": True}

    # Dynamic curated indicators (sig:dev:*, sig:media:*, sig:tracker:*)
    dev_by_id = {d.id: d for d in devices}
    for sid, meta in cat.items():
        if not sig_enabled.get(sid):
            continue
        if sid.startswith("sig:dev:"):
            did = sid.removeprefix("sig:dev:")
            dev = dev_by_id.get(did)
            cur_on: bool | None = None
            if dev is not None and dev.online is not False:
                cur_on = bool(dev.is_on is True)
            if not cur_on:
                for eid in meta.get("entity_ids") or ():
                    if eid.startswith(("light.", "switch.")) and eid in state_map:
                        rst = str((state_map[eid] or {}).get("state") or "").strip().lower()
                        if rst == "on":
                            cur_on = True
                            break
                        elif rst == "off" and cur_on is None:
                            cur_on = False
            if cur_on is not None:
                cur_st = "on" if cur_on else "off"
                pk = f"pulse_ind:{sid}"
                if prev_states.get(pk) == "off" and cur_st == "on":
                    _stamp(sid, str(meta.get("short_label") or sid), active_now=False)
                prev_states[pk] = cur_st
        elif sid.startswith("sig:media:"):
            eid = sid.removeprefix("sig:media:")
            st_obj = state_map.get(eid)
            if isinstance(st_obj, dict):
                rst = str(st_obj.get("state") or "").strip().lower()
                valid_set = _STRICT_MEDIA_STATES if meta.get("media_strict") else ACTIVE_MEDIA_STATES
                if rst in valid_set:
                    _stamp(sid, str(meta.get("short_label") or eid), active_now=True)
        elif sid.startswith("sig:tracker:"):
            eid = sid.removeprefix("sig:tracker:")
            st_obj = state_map.get(eid)
            if isinstance(st_obj, dict):
                rst = str(st_obj.get("state") or "").strip().lower()
                if meta.get("kind") == "pulse":
                    if prev_states.get(eid) in TRANSITION_OFFLINE_STATES and rst in HOME_LIKE_STATES:
                        _stamp(sid, str(meta.get("short_label") or eid), active_now=False)
                    prev_states[eid] = rst
                else:
                    if rst in HOME_LIKE_STATES:
                        _stamp(sid, str(meta.get("short_label") or eid), active_now=True)

    # 3. Compute validity & remaining hold minutes for every cataloged signal
    sig_views: dict[str, dict[str, Any]] = {}
    for sid, meta in cat.items():
        enabled = bool(sig_enabled.get(sid))
        rec = sig_store.get(sid) or {}
        if sid == "ralf_gps":
            valid = ralf_gps_home
            active_now = ralf_gps_home
            age_min: float | None = 0.0 if valid else None
            rem_min: float | None = None
            last_seen = rec.get("last_seen") if valid else None
        else:
            ts_s = rec.get("last_seen")
            ts_v = _parse_iso_ts(ts_s)
            diff_min = ((now_ts - ts_v) / 60.0) if ts_v is not None else None
            within = bool(enabled and diff_min is not None and -5.0 <= diff_min < hold_min)
            active_now = bool(within and rec.get("active_now"))
            valid = within
            age_min = round(max(0.0, diff_min), 1) if diff_min is not None and within else None
            rem_min = round(max(0.0, hold_min - max(0.0, diff_min)), 1) if diff_min is not None and within else None
            last_seen = str(ts_s) if ts_s else None

        sig_views[sid] = {
            "id": sid,
            "owner_tracker": meta.get("owner_tracker"),
            "owner_label": meta.get("owner_label"),
            "owners": owners_for_sig.get(sid, []),
            "category": meta.get("group", "personal"),
            "assignable": bool(meta.get("assignable", True)),
            "label": meta.get("label") or sid,
            "short_label": meta.get("short_label") or meta.get("label") or sid,
            "description": meta.get("description") or "",
            "enabled": enabled,
            "kind": meta.get("kind") or "hold",
            "active_now": active_now,
            "valid": valid,
            "age_min": age_min,
            "remaining_min": rem_min,
            "last_seen": last_seen,
            "detail": str(rec.get("detail") or ""),
        }

    # 4. Evaluate each family member using assigned indicators
    tracker_entries: list[dict[str, Any]] = []
    home_count = 0
    away_count = 0
    unknown_count = 0
    for tr in pr_cfg.get("trackers") or []:
        if not isinstance(tr, dict):
            continue
        eid = str(tr.get("entity_id") or "").strip()
        if not eid:
            continue
        enabled = bool(tr.get("enabled", True))
        st_obj = state_map.get(eid)
        attrs = (st_obj or {}).get("attributes") if isinstance((st_obj or {}).get("attributes"), dict) else {}
        raw_st = str((st_obj or {}).get("state") or "unknown").strip().lower()
        primary_home = raw_st in HOME_LIKE_STATES
        primary_away = raw_st in AWAY_LIKE_STATES

        devolo_home = False
        if merge_mac and not primary_home:
            mac = _norm_mac(attrs.get("mac") or KNOWN_TRACKER_MACS.get(eid))
            if mac and any(src != eid for src in mac_home_sources.get(mac, [])):
                devolo_home = True

        assigned_ids = person_signals.get(eid) or []
        gps_assigned = "ralf_gps" in assigned_ids
        gps_home = bool(gps_assigned and ralf_gps_home)
        person_all_sigs = [sig_views[s] for s in assigned_ids if s in sig_views]
        person_sigs = [sv for sv in person_all_sigs if sv["id"] != "ralf_gps"]
        valid_sigs = sorted(
            (sv for sv in person_sigs if sv["valid"]),
            key=lambda sv: (0 if sv["active_now"] else 1, sv["age_min"] or 0.0),
        )

        if primary_home:
            person_home = True
            via = "wifi"
            reason = "FRITZ!Box WLAN"
        elif devolo_home:
            person_home = True
            via = "devolo"
            reason = "devolo-WLAN"
        elif gps_home:
            person_home = True
            via = "gps"
            reason = "📍 Fold 8 GPS"
        elif valid_sigs:
            person_home = True
            via = "signal"
            top = valid_sigs[0]
            if top["active_now"]:
                reason = f"{top['short_label']} aktiv"
            else:
                reason = f"{top['short_label']} (vor {int(round(top['age_min'] or 0))} Min.)"
        elif primary_away or (gps_assigned and sig_enabled.get("ralf_gps") and gps_raw in AWAY_LIKE_STATES):
            person_home = False
            via = "away"
            reason = "Nicht im WLAN"
        else:
            person_home = False
            via = "unknown"
            reason = "Unbekannt"

        if enabled:
            if person_home:
                home_count += 1
            elif via == "unknown":
                unknown_count += 1
            else:
                away_count += 1

        tracker_entries.append(
            {
                "entity_id": eid,
                "label": str(tr.get("label") or eid),
                "enabled": enabled,
                "state": "home" if person_home else ("away" if via == "away" else "unknown"),
                "raw_state": raw_st,
                "via": via,
                "reason": reason,
                "signals": [
                    {
                        "id": sv["id"],
                        "short_label": sv["short_label"],
                        "active_now": sv["active_now"],
                        "valid": sv["valid"],
                        "age_min": sv["age_min"],
                        "remaining_min": sv["remaining_min"],
                    }
                    for sv in person_sigs
                ],
            }
        )

    # 5. Evaluate house-wide Lebenszeichen and final all_away / any_home
    house_signals = [sv for sv in sig_views.values() if not sv.get("assignable", True)]
    valid_house = sorted((s for s in house_signals if s["valid"]), key=lambda s: s["age_min"] or 0.0)
    house_veto = bool(valid_house)
    raw_all_away = bool(away_count > 0 and home_count == 0 and unknown_count == 0)
    all_away = bool(raw_all_away and not house_veto)
    any_home = bool(home_count > 0 or house_veto)

    if all_away:
        if not rt.get("all_away_since") or _parse_iso_ts(rt.get("all_away_since")) is None:
            rt["all_away_since"] = now_iso
        away_minutes = _minutes_since(rt["all_away_since"], now_ts)
    else:
        rt["all_away_since"] = None
        rt["lights_away_acted"] = False
        away_minutes = 0.0

    active_total = home_count + away_count + unknown_count
    house_veto_reason = ""
    if valid_house:
        top_h = valid_house[0]
        age_i = int(round(top_h["age_min"] or 0))
        det = f" ({top_h['detail']})" if top_h["detail"] else ""
        house_veto_reason = (
            f"{top_h['short_label']} vor {age_i} Min.{det}"
            if age_i > 0
            else f"{top_h['short_label']} gerade aktiv{det}"
        )

    summary = {
        "trackers": tracker_entries,
        "home_count": home_count,
        "away_count": away_count,
        "unknown_count": unknown_count,
        "total_enabled": active_total,
        "all_away": all_away,
        "raw_all_away": raw_all_away,
        "house_veto": house_veto,
        "house_veto_reason": house_veto_reason,
        "house_signals": house_signals,
        "signals": list(sig_views.values()),
        "signal_hold_minutes": hold_min,
        "away_minutes": round(away_minutes, 1),
        "all_away_since": rt.get("all_away_since"),
        "heating_setback_active": bool(rt.get("heating_away_acted")),
    }
    return summary, all_away, any_home, away_minutes


SUPPRESSION_MODES: tuple[str, ...] = ("mute_24h", "until_resolved", "archive")

_DUR_PHRASE_RE = re.compile(
    r"\b(?:seit|vor|noch|in|ca\.?|nach)\s+\d+(?:[.,]\d+)?\s*"
    r"(?:Min(?:uten?)?\.?|Std\.?|Stunden?|Sek(?:unden?)?\.?|Tagen?|m|h)(?!\w)",
    re.IGNORECASE,
)
_DUR_PAREN_RE = re.compile(
    r"\(\s*\d+(?:[.,]\d+)?\s*(?:Min(?:uten?)?\.?|Std\.?|Stunden?|Sek(?:unden?)?\.?)\s*\)",
    re.IGNORECASE,
)
_LIVE_UNIT_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:mV|kWh?|MWh?|Wh|°C|mA|VA|W)(?!\w)",
    re.IGNORECASE,
)


def _finding_fingerprint(finding: dict[str, Any]) -> str:
    """Build a stable short SHA-1 fingerprint ignoring ticking minute counters & live sensor jitter."""
    msg = str(finding.get("message") or "")
    norm = _DUR_PHRASE_RE.sub("<DUR>", msg)
    norm = _DUR_PAREN_RE.sub("(<DUR>)", norm)
    norm = _LIVE_UNIT_RE.sub("<VAL>", norm)
    norm = re.sub(r"\s+", " ", norm).strip().lower()
    wid = str(finding.get("watcher_id") or "")
    fid = str(finding.get("id") or wid)
    sev = str(finding.get("severity") or "")
    raw = f"{wid}|{fid}|{sev}|{norm}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _suppression_block_reason(finding: dict[str, Any], mode: str) -> str | None:
    """Return an error reason if suppressing `finding` under `mode` violates safety guardrails."""
    m = str(mode or "").strip()
    if m not in SUPPRESSION_MODES:
        return "Ungültiger Stummschaltungs-Modus"
    sev = str(finding.get("severity") or "ok")
    wid = str(finding.get("watcher_id") or finding.get("id") or "")
    if sev == "ok":
        return "Unauffällige Checks können nicht stummgeschaltet werden"
    if wid == "smoke_detectors" and sev == "critical":
        return "Laufender Rauchalarm (Kritisch) kann aus Sicherheitsgründen nicht stummgeschaltet werden"
    if sev == "critical" and m != "mute_24h":
        return "Kritische Hinweise können maximal 24 Stunden stummgeschaltet, aber nicht dauerhaft ignoriert oder archiviert werden"
    return None


def _apply_finding_suppressions(
    *,
    findings: list[dict[str, Any]],
    suppressed_map: dict[str, Any] | None,
    now_ts: float,
    now_iso: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Filter suppressed findings, expire elapsed/resolved rules, and enforce escalation break-throughs."""
    if not isinstance(suppressed_map, dict) or not suppressed_map:
        return list(findings), [], {}

    ok_watchers = {str(f.get("watcher_id") or "") for f in findings if f.get("severity") == "ok"}
    active_by_id = {
        str(f.get("id") or f.get("watcher_id") or ""): f
        for f in findings
        if f.get("severity") != "ok"
    }

    kept_rules: dict[str, dict[str, Any]] = {}
    suppressed_ids: set[str] = set()
    suppressed_views: list[dict[str, Any]] = []

    for raw_fid, raw_rule in suppressed_map.items():
        if not isinstance(raw_rule, dict):
            continue
        fid = str(raw_rule.get("finding_id") or raw_fid or "").strip()
        if not fid:
            continue
        mode = str(raw_rule.get("mode") or "").strip()
        if mode not in SUPPRESSION_MODES:
            continue
        wid = str(raw_rule.get("watcher_id") or fid).strip() or fid
        cur = active_by_id.get(fid)

        if cur is not None:
            if _suppression_block_reason(cur, mode) is not None:
                continue
            cur_sev = str(cur.get("severity") or "ok")
            prev_sev = str(raw_rule.get("severity") or "")
            if cur_sev == "critical" and prev_sev != "critical":
                continue

        expires_ts: float | None = None
        if mode == "mute_24h":
            expires_ts = _parse_iso_ts(raw_rule.get("expires_at"))
            if expires_ts is None or now_ts >= expires_ts:
                continue
        elif mode == "until_resolved":
            if wid in ok_watchers or (fid != wid and fid not in active_by_id):
                continue
        elif mode == "archive":
            if cur is not None:
                saved_fp = str(raw_rule.get("fingerprint") or "")
                if saved_fp and _finding_fingerprint(cur) != saved_fp:
                    continue

        rule_copy = dict(raw_rule)
        rule_copy["finding_id"] = fid
        rule_copy["watcher_id"] = wid
        if cur is not None:
            rule_copy["last_seen_at"] = now_iso
            suppressed_ids.add(fid)

        rem_min = (
            max(0, int((expires_ts - now_ts + 59) // 60))
            if (mode == "mute_24h" and expires_ts is not None)
            else None
        )
        dom = str((cur or {}).get("domain") or rule_copy.get("domain") or "infra")
        kept_rules[fid] = rule_copy
        suppressed_views.append(
            {
                "finding_id": fid,
                "watcher_id": wid,
                "title": str((cur or {}).get("title") or rule_copy.get("title") or wid),
                "domain": dom,
                "domain_label": str(
                    (cur or {}).get("domain_label")
                    or rule_copy.get("domain_label")
                    or DOMAIN_LABELS.get(dom, "Hausmeister")
                ),
                "severity": str((cur or {}).get("severity") or rule_copy.get("severity") or "warning"),
                "message": str((cur or {}).get("message") or rule_copy.get("message") or ""),
                "device_id": (cur or {}).get("device_id") if cur is not None else rule_copy.get("device_id"),
                "mode": mode,
                "created_at": rule_copy.get("created_at"),
                "expires_at": rule_copy.get("expires_at"),
                "remaining_minutes": rem_min,
                "active_now": cur is not None,
            }
        )

    suppressed_views.sort(
        key=lambda item: (0 if item["active_now"] else 1, str(item.get("created_at") or ""))
    )
    filtered_findings = [
        f
        for f in findings
        if not (f.get("severity") != "ok" and str(f.get("id") or f.get("watcher_id") or "") in suppressed_ids)
    ]
    return filtered_findings, suppressed_views, kept_rules


def evaluate_caretaker_snapshot(
    *,
    config: dict[str, Any],
    runtime_state: dict[str, Any],
    devices: list[Device],
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
    shelly_firmware: dict[str, Any] | None = None,
    energy: dict[str, Any] | None = None,
    last_garage_recording_ts: float | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate all 18 watchers, presence state & pending actions."""
    now_dt = now_utc or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    now_ts = now_dt.timestamp()
    now_iso = now_dt.isoformat(timespec="seconds")
    now_local = _local_now(now_dt)

    state_map = _state_map_from(ha_states)
    rt = deepcopy(runtime_state)
    cond_since: dict[str, str] = rt.setdefault("condition_since", {})
    watchers_cfg = config.get("watchers") or {}
    pr_cfg = config.get("presence") or {}
    ga_cfg = config.get("garage") or {}

    findings: list[dict[str, Any]] = []
    pending_actions: dict[str, Any] = {
        "turn_off_lights": [],
        "setback_heating": False,
        "restore_heating": False,
        "close_garage_doors": [],
        "notstrom_commands": [],
        "notstrom_pushes": [],
    }

    def _add(
        wid: str,
        *,
        severity: str,
        message: str,
        detail: str = "",
        device_id: str | None = None,
        cond_key: str | None = None,
    ) -> None:
        w = watchers_cfg.get(wid) or WATCHER_CATALOG.get(wid) or {}
        findings.append(
            {
                "id": cond_key or wid,
                "watcher_id": wid,
                "domain": w.get("domain") or "infra",
                "domain_label": DOMAIN_LABELS.get(w.get("domain") or "infra", "Hausmeister"),
                "title": w.get("title") or wid,
                "severity": severity,
                "message": message,
                "detail": detail,
                "device_id": device_id,
                "emergency": bool(w.get("emergency", False)),
                "notify_mode": str(w.get("notify") or "push"),
                "cooldown_min": int(w.get("cooldown_min") or 60),
            }
        )

    def _is_enabled(wid: str) -> bool:
        return bool((watchers_cfg.get(wid) or {}).get("enabled", True))

    def _params(wid: str) -> dict[str, Any]:
        base = dict((WATCHER_CATALOG.get(wid) or {}).get("params") or {})
        base.update((watchers_cfg.get(wid) or {}).get("params") or {})
        return base

    # ------------------------------------------------------------------
    # 0. notstrom_guard — GEN24 Full-Backup & Vitocal 250-A Notstrom-Prozedur
    # (Evaluated FIRST because Notstrom has strict priority over presence_heating)
    # ------------------------------------------------------------------
    ns_cfg = sanitize_notstrom_config(
        config.get("notstrom") if isinstance(config.get("notstrom"), dict) else None
    )
    ns_snapshot = extract_notstrom_snapshot(
        state_map=state_map,
        energy=energy,
        devices=devices,
        now_local=now_local,
    )
    ns_res = step_notstrom_state_machine(
        cfg=ns_cfg,
        rt_in=rt.get("notstrom") if isinstance(rt.get("notstrom"), dict) else None,
        snapshot=ns_snapshot,
        now_ts=now_ts,
        now_iso=now_iso,
    )
    rt["notstrom"] = ns_res["next_runtime"]
    notstrom_status = ns_res["status"]
    notstrom_blocks_heating = bool(ns_res["block_presence_heating"])
    pending_actions["notstrom_commands"] = ns_res["commands"]
    pending_actions["notstrom_pushes"] = ns_res["push_events"]
    if _is_enabled("notstrom_guard"):
        ns_f = ns_res["finding"]
        _add(
            "notstrom_guard",
            severity=str(ns_f.get("severity") or "ok"),
            message=str(ns_f.get("message") or "Netzbetrieb normal"),
            detail=str(ns_f.get("detail") or ""),
        )

    # ------------------------------------------------------------------
    # Presence Evaluation (WLAN + devolo + GPS + variable Lebenszeichen)
    # ------------------------------------------------------------------
    indicator_catalog = build_presence_indicator_catalog(devices, state_map)
    silenced_targets = _collect_silenced_indicator_targets(
        pr_cfg=pr_cfg,
        devices=devices,
        state_map=state_map,
        catalog=indicator_catalog,
    )
    presence_summary, all_away, any_home, away_minutes = _evaluate_presence_state(
        pr_cfg=pr_cfg,
        rt=rt,
        devices=devices,
        state_map=state_map,
        now_iso=now_iso,
        now_ts=now_ts,
        catalog=indicator_catalog,
    )
    presence_summary["silenced_device_ids"] = sorted(silenced_targets["device_ids"])

    # ------------------------------------------------------------------
    # 1. presence_lights — Vergessene Lichter bei Abwesenheit
    # ------------------------------------------------------------------
    excluded_lights = set(pr_cfg.get("lights_excluded_ids") or []) | silenced_targets["device_ids"]
    eligible_lights = [d for d in devices if is_caretaker_light_device(d, excluded_lights)]
    active_lights = [d for d in eligible_lights if d.online is not False and d.is_on is True]
    lights_grace = int(pr_cfg.get("lights_away_minutes", 15))
    lights_mode = str(pr_cfg.get("lights_action_mode") or "push_and_act")

    if _is_enabled("presence_lights"):
        if all_away and active_lights:
            names = ", ".join(d.name for d in active_lights[:5])
            if away_minutes >= lights_grace:
                if lights_mode == "push_and_act":
                    pending_actions["turn_off_lights"] = active_lights
                    _add(
                        "presence_lights",
                        severity="warning",
                        message=f"{len(active_lights)} Licht(er) trotz Abwesenheit ({int(away_minutes)} Min.) an: {names} → werden ausgeschaltet",
                        device_id=active_lights[0].id,
                    )
                elif lights_mode == "push":
                    _add(
                        "presence_lights",
                        severity="warning",
                        message=f"{len(active_lights)} Licht(er) seit {int(away_minutes)} Min. Abwesenheit an: {names}",
                        detail="Modus steht auf ‚Nur Push‘ – manuell in Offline Home ausschalten.",
                        device_id=active_lights[0].id,
                    )
                else:
                    _add(
                        "presence_lights",
                        severity="info",
                        message=f"{len(active_lights)} Licht(er) an (Abwesenheits-Aktion deaktiviert): {names}",
                        device_id=active_lights[0].id,
                    )
            else:
                rem = max(1, int(round(lights_grace - away_minutes)))
                _add(
                    "presence_lights",
                    severity="info",
                    message=f"Niemand daheim · {len(active_lights)} Licht(er) noch {rem} Min. in Karenz ({names})",
                    device_id=active_lights[0].id,
                )
        elif active_lights:
            home_lbl = (
                f"Haus bewohnt: {presence_summary['house_veto_reason']}"
                if presence_summary.get("house_veto") and presence_summary.get("home_count", 0) == 0
                else "Familie daheim"
            )
            _add(
                "presence_lights",
                severity="ok",
                message=f"{len(active_lights)} Licht(er) an ({home_lbl})",
                device_id=active_lights[0].id,
            )
        else:
            _add("presence_lights", severity="ok", message="Alle überwachten Lichter sind aus")

    # ------------------------------------------------------------------
    # 2. presence_heating — Vitocal 16 & BLU TRV Absenkung / Wiederherstellung
    # ------------------------------------------------------------------
    vitocal_dev = next(
        (d for d in devices if d.type == "ha_climate" and "vitocal" in (d.name + d.id).lower()),
        None,
    )
    vitocal_st = state_map.get("climate.e3_vitocal_heizung") or {}
    vitocal_attrs = vitocal_st.get("attributes") or {}
    cur_preset = str(vitocal_attrs.get("preset_mode") or "").lower()
    heat_grace = int(pr_cfg.get("heating_away_minutes", 60))
    heat_mode = str(pr_cfg.get("heating_action_mode") or "push_and_act")

    if any_home and rt.get("heating_away_acted") and not notstrom_blocks_heating:
        if pr_cfg.get("heating_restore_on_return", True) and heat_mode == "push_and_act":
            pending_actions["restore_heating"] = True
        else:
            rt["heating_away_acted"] = False

    if _is_enabled("presence_heating"):
        red_lbl = _vitocal_preset_label("sleep", state_map)
        cur_lbl = _vitocal_preset_label(cur_preset, state_map)
        if notstrom_blocks_heating:
            _add(
                "presence_heating",
                severity="info",
                message=f"Pausiert – Notstrom-Prozedur hat Vorrang ({notstrom_status.get('state_label')})",
                device_id=vitocal_dev.id if vitocal_dev else None,
            )
        elif all_away:
            if away_minutes >= heat_grace:
                if not rt.get("heating_away_acted"):
                    if heat_mode == "push_and_act":
                        pending_actions["setback_heating"] = True
                        _add(
                            "presence_heating",
                            severity="info",
                            message=f"Niemand seit {int(away_minutes)} Min. daheim → Vitocal 16 auf {red_lbl}",
                            device_id=vitocal_dev.id if vitocal_dev else None,
                        )
                    elif heat_mode == "push":
                        _add(
                            "presence_heating",
                            severity="warning",
                            message=f"Niemand seit {int(away_minutes)} Min. daheim – Heizung läuft noch im Modus ‚{cur_lbl}‘",
                            detail="Absenkung steht auf ‚Nur Push‘.",
                            device_id=vitocal_dev.id if vitocal_dev else None,
                        )
                    else:
                        _add(
                            "presence_heating",
                            severity="ok",
                            message="Abwesenheit erkannt (Heizungs-Absenkung deaktiviert)",
                            device_id=vitocal_dev.id if vitocal_dev else None,
                        )
                else:
                    _add(
                        "presence_heating",
                        severity="info",
                        message=f"Abwesenheits-Absenkung aktiv (Vitocal: {red_lbl} · stellt sich bei Rückkehr automatisch zurück)",
                        device_id=vitocal_dev.id if vitocal_dev else None,
                    )
            else:
                rem = max(1, int(round(heat_grace - away_minutes)))
                _add(
                    "presence_heating",
                    severity="ok",
                    message=f"Abwesend ({int(away_minutes)} Min.) · Heizungs-Absenkung auf {red_lbl} in {rem} Min.",
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )
        else:
            _add(
                "presence_heating",
                severity="ok",
                message=f"Zuhause-Modus aktiv (Vitocal: {cur_lbl})",
                device_id=vitocal_dev.id if vitocal_dev else None,
            )

    # ------------------------------------------------------------------
    # 3. garage_doors — Garagentor 1 & 2 (Magnetsensor + Kamera-Inaktivität + Abend-Check)
    # ------------------------------------------------------------------
    garage_devs = [
        d
        for d in devices
        if d.type in ("shelly_gen1", "shelly_gen2")
        and ("garagentor" in (d.name or "").lower() or (d.extra or {}).get("door_sensor_present"))
    ]
    if _is_enabled("garage_doors"):
        ga_p = _params("garage_doors")
        inact_min = int(ga_cfg.get("inactivity_minutes") or ga_p.get("inactivity_minutes") or 20)
        eh, em = _parse_hhmm(
            ga_cfg.get("evening_check_time") or ga_p.get("evening_check_time") or "21:00",
            (21, 0),
        )
        cur_min_of_day = now_local.hour * 60 + now_local.minute
        ev_min_of_day = eh * 60 + em
        is_evening_window = cur_min_of_day >= ev_min_of_day or cur_min_of_day < 360

        # Combined activity timer ("most recent motion wins"):
        # 1) Local Shelly BLU Garage (< 1s latency, active "on" = 0 min quiet)
        blu_entity_id = str(
            ga_cfg.get("motion_entity_id") or "binary_sensor.bthome_sensor_2019_bewegung"
        ).strip()
        blu_st = state_map.get(blu_entity_id) if blu_entity_id else None
        blu_state_val = str((blu_st or {}).get("state") or "").strip().lower()
        blu_active = blu_state_val == "on"
        blu_available = blu_state_val in ("on", "off")
        blu_quiet_min: float | None = None
        if blu_active:
            blu_quiet_min = 0.0
        elif blu_state_val == "off" and isinstance(blu_st, dict):
            blu_ts = _parse_iso_ts(blu_st.get("last_changed") or blu_st.get("last_updated"))
            if blu_ts is not None:
                blu_quiet_min = max(0.0, (now_ts - blu_ts) / 60.0)

        # 2) Nest Garage camera event + latest local garage recording
        cam_motion_ts = _parse_iso_ts((state_map.get("event.garage_garage_camera_bewegung") or {}).get("state"))
        if last_garage_recording_ts and (cam_motion_ts is None or last_garage_recording_ts > cam_motion_ts):
            cam_motion_ts = last_garage_recording_ts
        cam_quiet_min = max(0.0, (now_ts - cam_motion_ts) / 60.0) if cam_motion_ts is not None else None

        # 3) Merge: active BLU Motion immediately resets quiet time to 0; otherwise take minimum (newest motion)
        quiet_candidates = [q for q in (blu_quiet_min, cam_quiet_min) if q is not None]
        effective_quiet_min: float | None = min(quiet_candidates) if quiet_candidates else None

        invert_map = ga_cfg.get("door_invert") or {}
        ga_mode = str(ga_cfg.get("action_mode") or "push")

        if not garage_devs:
            _add("garage_doors", severity="info", message="Keine Garagentor-Shellys gefunden")
        else:
            any_open_alert = False
            any_missing_sensor = False
            closed_names: list[str] = []
            open_info_names: list[str] = []
            for gd in garage_devs:
                ex = gd.extra or {}
                has_sensor = bool(ex.get("door_sensor_present"))
                if not has_sensor:
                    any_missing_sensor = True
                    continue
                if "door_sensor_raw" in ex:
                    is_open = compute_door_open(
                        bool(ex.get("door_sensor_raw", False)),
                        invert=bool(invert_map.get(gd.id, False)),
                    )
                else:
                    is_open = bool(ex.get("door_open", False))
                cond_key = f"garage_open:{gd.id}"
                if (
                    is_open
                    and cond_key not in cond_since
                    and isinstance(ex.get("door_state_changed_at"), str)
                    and _parse_iso_ts(ex["door_state_changed_at"]) is not None
                ):
                    cond_since[cond_key] = ex["door_state_changed_at"]
                open_min = _track_condition(
                    cond_since, cond_key, is_open, now_iso, now_ts
                )
                if not is_open:
                    closed_names.append(gd.name)
                    continue

                evening_min = min(float(inact_min), 5.0)
                quiet_ok = (
                    (not blu_active)
                    and (
                        (effective_quiet_min >= inact_min)
                        if effective_quiet_min is not None
                        else (open_min >= inact_min)
                    )
                )
                evening_quiet_ok = (
                    (not blu_active)
                    and (
                        (effective_quiet_min >= evening_min)
                        if effective_quiet_min is not None
                        else (open_min >= evening_min)
                    )
                )
                should_trigger = (open_min >= inact_min and quiet_ok) or (
                    is_evening_window and open_min >= evening_min and evening_quiet_ok
                )
                if should_trigger:
                    any_open_alert = True
                    if effective_quiet_min is not None:
                        if blu_available and cam_quiet_min is not None:
                            cam_hint = f" · BLU Garage & Kamera seit {int(effective_quiet_min)} Min. ohne Bewegung"
                        elif blu_available:
                            cam_hint = f" · BLU Garage seit {int(effective_quiet_min)} Min. ohne Bewegung"
                        else:
                            cam_hint = f" · Kamera seit {int(effective_quiet_min)} Min. ohne Bewegung (BLU offline)"
                    else:
                        cam_hint = ""
                    evening_hint = " · Abend-Check" if is_evening_window else ""
                    if ga_mode == "push_and_close":
                        last_try_ts = _parse_iso_ts((rt.get("garage_close_attempted") or {}).get(gd.id))
                        if last_try_ts is None or (now_ts - last_try_ts) >= 900.0:
                            pending_actions["close_garage_doors"].append(gd)
                            msg = f"{gd.name} OFFEN ({int(open_min)} Min.{cam_hint}{evening_hint}) → Auto-Schließen mit Vorwarnung"
                        else:
                            msg = f"{gd.name} weiterhin OFFEN nach Schließversuch ({int(open_min)} Min.)"
                        _add(
                            "garage_doors",
                            severity="critical",
                            message=msg,
                            detail="Magnetsensor meldet OFFEN.",
                            device_id=gd.id,
                            cond_key=f"garage:{gd.id}",
                        )
                    else:
                        _add(
                            "garage_doors",
                            severity="critical",
                            message=f"{gd.name} steht OFFEN ({int(open_min)} Min.{cam_hint}{evening_hint})!",
                            detail="Bitte prüfen oder in Offline Home schließen.",
                            device_id=gd.id,
                            cond_key=f"garage:{gd.id}",
                        )
                else:
                    req_q = evening_min if is_evening_window else float(inact_min)
                    if blu_active:
                        open_info_names.append(f"{gd.name} ({int(open_min)} Min. · BLU Garage aktiv)")
                    elif effective_quiet_min is not None and effective_quiet_min < req_q:
                        src_lbl = "BLU" if (blu_quiet_min is not None and (cam_quiet_min is None or blu_quiet_min <= cam_quiet_min)) else "Kamera"
                        open_info_names.append(f"{gd.name} ({int(open_min)} Min. · {src_lbl}-Bewegung vor {int(effective_quiet_min)} Min.)")
                    else:
                        open_info_names.append(f"{gd.name} ({int(open_min)} Min.)")

            if not any_open_alert:
                if open_info_names:
                    _add(
                        "garage_doors",
                        severity="info",
                        message=f"Offen in Karenz: {', '.join(open_info_names)}",
                        device_id=garage_devs[0].id,
                    )
                elif any_missing_sensor and not closed_names:
                    _add(
                        "garage_doors",
                        severity="info",
                        message="Warte auf Add-on-Magnetsensor-Daten der Garagentore",
                        device_id=garage_devs[0].id,
                    )
                else:
                    _add(
                        "garage_doors",
                        severity="ok",
                        message=f"Alle geschlossenen Tore verifiziert ({', '.join(closed_names)})",
                        device_id=garage_devs[0].id,
                    )

    # ------------------------------------------------------------------
    # 4. window_wc_open — Fenster WC EG
    # ------------------------------------------------------------------
    if _is_enabled("window_wc_open"):
        p = _params("window_wc_open")
        max_open = int(p.get("max_open_min", 30))
        below_c = float(p.get("below_outdoor_c", 15.0))
        wc_st = state_map.get("binary_sensor.bthome_sensor_260f_fenster") or {}
        is_wc_open = str(wc_st.get("state") or "").lower() == "on"
        open_min = _track_condition(cond_since, "window_wc_open", is_wc_open, now_iso, now_ts)
        outdoor_c = _find_outdoor_temp(state_map, energy)
        if is_wc_open:
            cool_out = outdoor_c is None or outdoor_c < below_c
            out_lbl = f" bei {outdoor_c:.1f} °C außen" if outdoor_c is not None else ""
            if open_min >= max_open and cool_out:
                _add(
                    "window_wc_open",
                    severity="warning",
                    message=f"Fenster WC EG seit {int(open_min)} Min. offen{out_lbl}!",
                )
            else:
                _add(
                    "window_wc_open",
                    severity="info",
                    message=f"Fenster WC EG geöffnet ({int(open_min)} Min.{out_lbl})",
                )
        else:
            _add("window_wc_open", severity="ok", message="Fenster WC EG ist geschlossen")

    # ------------------------------------------------------------------
    # 5. smoke_detectors — 6× Shelly Plus Smoke
    # ------------------------------------------------------------------
    smoke_dev = next((d for d in devices if d.type == "ha_smoke"), None)
    if _is_enabled("smoke_detectors"):
        if smoke_dev is None:
            _add("smoke_detectors", severity="ok", message="Keine Rauchmelder-Kachel aktiv")
        else:
            ex = smoke_dev.extra or {}
            alarms = int(ex.get("alarm_count") or 0)
            offline = int(ex.get("offline_count") or 0)
            total = int(ex.get("total_count") or len(ex.get("detectors") or []))
            if alarms > 0:
                _add(
                    "smoke_detectors",
                    severity="critical",
                    message=f"🔥 RAUCHALARM ausgelöst ({alarms} Melder)!",
                    device_id=smoke_dev.id,
                )
            elif offline > 0:
                off_names = [
                    str(det.get("name") or det.get("id"))
                    for det in (ex.get("detectors") or [])
                    if isinstance(det, dict) and det.get("status") == "offline"
                ]
                _add(
                    "smoke_detectors",
                    severity="warning",
                    message=f"{offline}/{total} Rauchmelder ohne Rückmeldung: {', '.join(off_names)}",
                    device_id=smoke_dev.id,
                )
            else:
                _add(
                    "smoke_detectors",
                    severity="ok",
                    message=f"Alle {total} Rauchmelder OK (Alarm: Nein)",
                    device_id=smoke_dev.id,
                )

    # ------------------------------------------------------------------
    # 6. vitocal_health — Frostschutz, Pumpe & Warmwasser
    # ------------------------------------------------------------------
    if _is_enabled("vitocal_health"):
        p = _params("vitocal_health")
        ww_stat = vitocal_ww_status(state_map, params=p)
        eff_min = float(ww_stat["effective_min_c"])
        delay_min = int(ww_stat["delay_min"])
        ww_temp = ww_stat["current_c"]
        ww_target = ww_stat["target_c"]
        ww_hyst = ww_stat["hysteresis_ein_k"]
        hyst_buf_k = float(ww_stat["buffer_k"])
        ww_enabled = bool(ww_stat["ww_enabled"])

        frost = str((state_map.get("binary_sensor.e3_vitocal_frostschutz") or {}).get("state") or "").lower() == "on"
        comp = str((state_map.get("binary_sensor.e3_vitocal_kompressor") or {}).get("state") or "").lower() == "on"
        pump = str((state_map.get("binary_sensor.e3_vitocal_heizkreisumwalzpumpe") or {}).get("state") or "").lower() == "on"

        ww_cold = bool(ww_temp is not None and ww_temp < eff_min and ww_enabled)
        ww_cold_min = _track_condition(cond_since, "vitocal_ww_cold", ww_cold, now_iso, now_ts)

        ww_rising = False
        no_prog_min = 0.0
        if ww_cold and ww_temp is not None:
            trk_in = rt.get("vitocal_ww_track")
            if not isinstance(trk_in, dict) or trk_in.get("min_c") is None:
                min_c = ww_temp
                ref_c = ww_temp
                last_rise_at = now_iso
            else:
                prev_min = _safe_float(trk_in.get("min_c"))
                prev_ref = _safe_float(trk_in.get("ref_c"))
                min_c = min(prev_min if prev_min is not None else ww_temp, ww_temp)
                ref_c = prev_ref if prev_ref is not None else ww_temp
                last_rise_at = str(trk_in.get("last_rise_at") or now_iso)
                if _parse_iso_ts(last_rise_at) is None:
                    last_rise_at = now_iso
                if ww_temp >= ref_c + 0.8:
                    ref_c = ww_temp
                    last_rise_at = now_iso
                elif ww_temp < ref_c - 0.5:
                    ref_c = ww_temp
            rt["vitocal_ww_track"] = {
                "min_c": round(min_c, 2),
                "ref_c": round(ref_c, 2),
                "last_rise_at": last_rise_at,
            }
            no_prog_min = _minutes_since(last_rise_at, now_ts)
            ww_rising = (ww_temp - min_c) >= 0.8 and no_prog_min < delay_min
        else:
            rt["vitocal_ww_track"] = {}

        if frost:
            _add(
                "vitocal_health",
                severity="warning",
                message="Vitocal 16 meldet aktiven Frostschutz!",
                device_id=vitocal_dev.id if vitocal_dev else None,
            )
        elif comp and "binary_sensor.e3_vitocal_heizkreisumwalzpumpe" in state_map and not pump:
            pump_off_min = _track_condition(cond_since, "vitocal_pump_off", True, now_iso, now_ts)
            if pump_off_min >= 10:
                _add(
                    "vitocal_health",
                    severity="warning",
                    message=f"Vitocal Kompressor läuft, Heizkreispumpe seit {int(pump_off_min)} Min. AUS!",
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )
            else:
                _add("vitocal_health", severity="ok", message="Vitocal Betrieb unauffällig", device_id=vitocal_dev.id if vitocal_dev else None)
        else:
            _track_condition(cond_since, "vitocal_pump_off", False, now_iso, now_ts)
            should_warn_ww = (
                ww_cold
                and ww_cold_min >= delay_min
                and no_prog_min >= delay_min
                and not ww_rising
            )
            # Stufe 2: gelerntes Stundenprofil – im üblichen Bereich dieser Uhrzeit keine Warnung
            ww_bl = None
            if ww_cold and bool(p.get("use_baseline", True)):
                ww_bl = ww_baseline_verdict(
                    (rt.get("baselines") or {}).get("ww_profile"),
                    hour=now_local.hour,
                    temp_c=ww_temp,
                    margin_k=float(p.get("ww_baseline_margin_k", 1.0)),
                    abs_floor_c=float(p.get("ww_abs_floor_c", 25.0)),
                )
            if should_warn_ww and ww_bl and ww_bl.get("usual"):
                _add(
                    "vitocal_health",
                    severity="ok",
                    message=(
                        f"Warmwasser {ww_temp:.1f} °C – um {now_local.hour:02d} Uhr üblich "
                        f"({ww_bl['days']}-Tage-Untergrenze {ww_bl['floor_c']:.1f} °C)"
                    ),
                    detail=(
                        f"Unter fester Schwelle {eff_min:.1f} °C, aber im gelernten Normalbereich "
                        f"(Grenze {ww_bl['limit_c']:.1f} °C) → keine Meldung"
                    ),
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )
            elif should_warn_ww:
                if ww_target is not None and ww_hyst is not None:
                    det = (
                        f"Schwelle {eff_min:.1f} °C = Soll {ww_target:.0f} °C − "
                        f"Hysterese {ww_hyst:.1f} K − Puffer {hyst_buf_k:.1f} K"
                    )
                else:
                    det = f"Fallback-Schwelle {eff_min:.1f} °C (ohne HA-Soll/Hysterese)"
                if ww_bl:
                    det += (
                        f" · auch unter üblicher Untergrenze {ww_bl['floor_c']:.1f} °C für "
                        f"{now_local.hour:02d} Uhr ({ww_bl['days']} Tage)"
                    )
                _add(
                    "vitocal_health",
                    severity="warning",
                    message=f"Warmwasser seit {int(ww_cold_min)} Min. unter {eff_min:.1f} °C ({ww_temp:.1f} °C · keine Nachladung)",
                    detail=det,
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )
            elif ww_cold and ww_rising:
                target_txt = f" → {ww_target:.0f} °C" if ww_target is not None else ""
                _add(
                    "vitocal_health",
                    severity="ok",
                    message=f"Vitocal 16 lädt Warmwasser nach ({ww_temp:.1f}{target_txt})",
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )
            else:
                ww_info = f" · WW {ww_temp:.1f} °C" if ww_temp is not None else ""
                _add(
                    "vitocal_health",
                    severity="ok",
                    message=f"Vitocal 16 arbeitet normal{ww_info}",
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )

    # ------------------------------------------------------------------
    # 7. vitocal_cop — Tages-COP Überwachung
    # ------------------------------------------------------------------
    if _is_enabled("vitocal_cop"):
        p = _params("vitocal_cop")
        min_cop = float(p.get("min_daily_cop", 2.3))
        min_heat = float(p.get("min_heat_kwh", 5.0))
        min_out = float(p.get("min_outdoor_c", 0.0))
        heat_today = _safe_float(
            (state_map.get("sensor.heizungskeller_e3_vitocal_16_vitocal_waerme_tag_lokal") or {}).get("state")
        )
        elec_today = _safe_float(
            (state_map.get("sensor.heizungskeller_e3_vitocal_16_vitocal_strom_tag_lokal") or {}).get("state")
        )
        # Same definition as the learned model (Wärme/Strom des Tages); fallback: COP-Sensor
        if heat_today is not None and elec_today is not None and elec_today >= 0.5:
            daily_cop = round(heat_today / elec_today, 2)
        else:
            daily_cop = _safe_float((state_map.get("sensor.vitocal_tages_cop") or {}).get("state"))
        outdoor_c = _find_outdoor_temp(state_map, energy)

        # Running mean of today's outdoor temperature (matches daily-mean training data)
        today_key = now_local.strftime("%Y-%m-%d")
        oda = rt.get("outdoor_day_avg") if isinstance(rt.get("outdoor_day_avg"), dict) else {}
        if oda.get("date") != today_key:
            oda = {"date": today_key, "sum": 0.0, "n": 0}
        if outdoor_c is not None:
            oda["sum"] = round(float(oda.get("sum") or 0.0) + float(outdoor_c), 2)
            oda["n"] = int(oda.get("n") or 0) + 1
        rt["outdoor_day_avg"] = oda
        outdoor_avg = round(oda["sum"] / oda["n"], 1) if oda.get("n") else outdoor_c

        cop_exp = None
        if bool(p.get("use_baseline", True)):
            cop_exp = cop_expected((rt.get("baselines") or {}).get("cop_model"), outdoor_avg)

        if daily_cop is not None and (heat_today is None or heat_today >= min_heat):
            static_low = (outdoor_c is None or outdoor_c >= min_out) and daily_cop < min_cop
            heat_txt = f" bei {heat_today or 0:.1f} kWh Wärme"
            if cop_exp is not None:
                exp_txt = (
                    f"erwartet ≈ {cop_exp['expected']:.2f} bei Ø {cop_exp['outdoor_c']:.1f} °C außen "
                    f"(gelernt aus {cop_exp['n']} Tagen, Toleranz ±{cop_exp['band']:.2f})"
                )
                if daily_cop < cop_exp["low_limit"]:
                    _add(
                        "vitocal_cop",
                        severity="warning",
                        message=f"Vitocal Tages-COP auffällig niedrig: {daily_cop:.2f} – {exp_txt}",
                        detail=f"Feste Schwelle {min_cop:.2f}{heat_txt}",
                        device_id=vitocal_dev.id if vitocal_dev else None,
                    )
                else:
                    note = " · für dieses Wetter normal" if static_low else ""
                    _add(
                        "vitocal_cop",
                        severity="ok",
                        message=f"Vitocal Tages-COP: {daily_cop:.2f} ({exp_txt}){note}",
                        detail=(f"Unter fester Schwelle {min_cop:.2f}, aber im gelernten Normalbereich" if static_low else ""),
                        device_id=vitocal_dev.id if vitocal_dev else None,
                    )
            elif static_low:
                _add(
                    "vitocal_cop",
                    severity="warning",
                    message=f"Vitocal Tages-COP niedrig: {daily_cop:.2f} (Schwelle {min_cop:.2f}{heat_txt})",
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )
            else:
                _add(
                    "vitocal_cop",
                    severity="ok",
                    message=f"Vitocal Tages-COP: {daily_cop:.2f}" + (f" ({heat_today:.1f} kWh Wärme)" if heat_today is not None else ""),
                    device_id=vitocal_dev.id if vitocal_dev else None,
                )
        else:
            _add(
                "vitocal_cop",
                severity="ok",
                message="Vitocal COP noch in Tages-Anlaufphase" + (f" (COP {daily_cop:.2f})" if daily_cop is not None else ""),
                device_id=vitocal_dev.id if vitocal_dev else None,
            )

    # ------------------------------------------------------------------
    # 8. blu_trv_health — Shelly BLU TRVs
    # ------------------------------------------------------------------
    trv_devs = [d for d in devices if is_blu_trv_device(d)]
    if _is_enabled("blu_trv_health"):
        p = _params("blu_trv_health")
        min_bat = int(p.get("min_battery_pct", 20))
        trv_issues: list[str] = []
        first_bad_trv: str | None = None
        for td in trv_devs:
            ex = td.extra or {}
            errs = list(ex.get("trv_errors") or [])
            if ex.get("calibration_problem") and "not_calibrated" not in errs:
                errs.append("not_calibrated")
            batt = _safe_int(ex.get("battery_pct"))
            if td.online is False:
                trv_issues.append(f"{td.name}: offline")
                first_bad_trv = first_bad_trv or td.id
            elif errs:
                trv_issues.append(f"{td.name}: {', '.join(errs)}")
                first_bad_trv = first_bad_trv or td.id
            elif batt is not None and batt < min_bat:
                trv_issues.append(f"{td.name}: Batterie {batt} %")
                first_bad_trv = first_bad_trv or td.id
        if trv_issues:
            _add(
                "blu_trv_health",
                severity="warning",
                message="; ".join(trv_issues),
                device_id=first_bad_trv,
            )
        else:
            _add(
                "blu_trv_health",
                severity="ok",
                message=f"Alle {len(trv_devs)} BLU-Heizkörperthermostate OK",
                device_id=trv_devs[0].id if trv_devs else None,
            )

    # ------------------------------------------------------------------
    # 9. pv_inverter_health — Fronius GEN24 & Symo
    # ------------------------------------------------------------------
    fronius_devs = [d for d in devices if d.type == "fronius" and d.visible]
    if _is_enabled("pv_inverter_health"):
        p = _params("pv_inverter_health")
        zero_h = float(p.get("zero_hours", 3))
        min_fc = float(p.get("min_forecast_kwh", 5.0))
        inv_errors: list[str] = []
        err_dev_id: str | None = None
        total_pv_w = 0.0
        forecast_today: float | None = None
        _harmless_fronius_codes = {306, 307}
        _harmless_fronius_msgs = {
            "no_error",
            "none",
            "unknown",
            "unavailable",
            "",
            "too_little_dc_power_for_feed_in_operation",
            "low_pv_voltage",
            "dc_low",
            "insufficient_dc_power",
            "standby",
            "sleeping",
        }
        for fd in fronius_devs:
            ex = fd.extra or {}
            pv_w = _safe_float(ex.get("pv_w") if ex.get("pv_w") is not None else fd.power_w) or 0.0
            total_pv_w += max(0.0, pv_w)
            err_code = _safe_int(ex.get("inverter_error_code"))
            if err_code and err_code > 0 and err_code not in _harmless_fronius_codes:
                inv_errors.append(f"{fd.name}: Fehler {err_code}")
                err_dev_id = err_dev_id or fd.id
            sa = ex.get("soc_auto") if isinstance(ex.get("soc_auto"), dict) else {}
            if forecast_today is None and _safe_float(sa.get("forecast_today_kwh")) is not None:
                forecast_today = float(sa["forecast_today_kwh"])

        ha_err = str((state_map.get("sensor.gemeinholzer_fehlermeldung") or {}).get("state") or "").strip().lower()
        if (
            ha_err
            and ha_err not in _harmless_fronius_msgs
            and not ha_err.startswith("too_little_dc_power")
        ):
            inv_errors.append(f"GEN24 Meldung: {ha_err}")

        is_midday = 10 <= now_local.hour < 15
        pv_zero_active = bool(
            is_midday
            and forecast_today is not None
            and forecast_today >= min_fc
            and total_pv_w <= 5.0
        )
        zero_min = _track_condition(cond_since, "pv_zero", pv_zero_active, now_iso, now_ts)

        if inv_errors:
            _add(
                "pv_inverter_health",
                severity="warning",
                message="; ".join(inv_errors),
                device_id=err_dev_id or (fronius_devs[0].id if fronius_devs else None),
            )
        elif pv_zero_active and zero_min >= zero_h * 60.0:
            _add(
                "pv_inverter_health",
                severity="warning",
                message=f"PV-Erzeugung seit {int(zero_min)} Min. bei 0 W trotz Tagesprognose {forecast_today:.1f} kWh!",
                device_id=fronius_devs[0].id if fronius_devs else None,
            )
        else:
            day_kwh = resolve_pv_day_kwh(fronius_devs, state_map, now_local)
            if total_pv_w > 15:
                msg = f"PV-Anlage OK · aktuell {int(round(total_pv_w))} W"
            elif day_kwh == 0.0 and is_before_today_sunrise(now_local, state_map):
                msg = "PV-Anlage OK · Nacht/Standby (heute 0,0 kWh)"
            else:
                msg = f"PV-Anlage OK (Tagesertrag {day_kwh:.1f} kWh)"
            _add(
                "pv_inverter_health",
                severity="ok",
                message=msg,
                device_id=fronius_devs[0].id if fronius_devs else None,
            )

    # ------------------------------------------------------------------
    # 10. byd_health — BYD HVS Fehlercode & Modul-Zelldrift (Standard > 120 mV!)
    # ------------------------------------------------------------------
    gen24_dev = next(
        (d for d in fronius_devs if isinstance((d.extra or {}).get("byd"), dict) or "gen24" in d.name.lower()),
        fronius_devs[0] if fronius_devs else None,
    )
    if _is_enabled("byd_health"):
        p = _params("byd_health")
        max_delta_cfg = int(p.get("max_cell_delta_mv", 120))
        byd = (gen24_dev.extra or {}).get("byd") if (gen24_dev and isinstance(gen24_dev.extra, dict)) else None
        if not isinstance(byd, dict):
            _add("byd_health", severity="ok", message="Keine BYD-Telemetrie geladen")
        else:
            err_num = _safe_int(byd.get("error_number")) or 0
            err_str = str(byd.get("error_string") or "").strip()
            towers = byd.get("towers") if isinstance(byd.get("towers"), list) else []
            worst_mv = 0
            worst_label = ""
            for tw in towers:
                if not isinstance(tw, dict):
                    continue
                tnum = tw.get("tower")
                tdelta = _safe_int(tw.get("cell_delta_mv")) or 0
                if tdelta > worst_mv:
                    worst_mv = tdelta
                    worst_label = f"Turm {tnum}"
                mods = tw.get("module_deltas_mv") if isinstance(tw.get("module_deltas_mv"), dict) else {}
                for mk, mv in mods.items():
                    iv = _safe_int(mv) or 0
                    if iv > worst_mv:
                        worst_mv = iv
                        worst_label = f"T{tnum} {mk.upper()}"

            drift_high = worst_mv > max_delta_cfg
            drift_min = _track_condition(cond_since, "byd_drift", drift_high, now_iso, now_ts)
            if err_num > 0:
                _add(
                    "byd_health",
                    severity="critical",
                    message=f"BYD Speicher Fehler {err_num}: {err_str or 'Unbekannter Fehler'}",
                    device_id=gen24_dev.id if gen24_dev else None,
                )
            elif drift_high and drift_min >= 5.0:
                _add(
                    "byd_health",
                    severity="warning",
                    message=f"BYD Zell-Drift hoch: {worst_label} = {worst_mv} mV (Schwelle {max_delta_cfg} mV)",
                    device_id=gen24_dev.id if gen24_dev else None,
                )
            else:
                soc = _safe_float((gen24_dev.extra or {}).get("battery_soc")) if gen24_dev else None
                soc_txt = f" · SoC {int(round(soc))} %" if soc is not None else ""
                _add(
                    "byd_health",
                    severity="ok",
                    message=f"BYD HVS OK{soc_txt} · Max-Drift {worst_mv} mV (< {max_delta_cfg} mV)",
                    device_id=gen24_dev.id if gen24_dev else None,
                )

    # ------------------------------------------------------------------
    # 11. freezer_guard — Gefriertruhe-Wächter
    # ------------------------------------------------------------------
    freezer_dev = next((d for d in devices if "gefrier" in (d.name + d.id).lower()), None)
    if _is_enabled("freezer_guard"):
        p = _params("freezer_guard")
        low_w_thr = float(p.get("low_w_threshold", 2.0))
        low_w_min = int(p.get("low_w_minutes", 90))
        high_w_thr = float(p.get("high_w_threshold", 120.0))
        high_w_min = int(p.get("high_w_minutes", 180))

        if freezer_dev is None:
            _add("freezer_guard", severity="info", message="Keine Gefriertruhe-Steckdose zugeordnet")
        else:
            fw_w = _safe_float(freezer_dev.power_w)
            if fw_w is None:
                fw_w = _safe_float((state_map.get("sensor.shellyplusplugs_d4d4daec9a30_gefrierschrank_power") or {}).get("state"))
            off_or_down = freezer_dev.online is False or freezer_dev.is_on is False
            down_min = _track_condition(cond_since, "freezer_down", off_or_down, now_iso, now_ts)
            is_low_w = bool(not off_or_down and fw_w is not None and fw_w < low_w_thr)
            low_el = _track_condition(cond_since, "freezer_low_w", is_low_w, now_iso, now_ts)
            is_high_w = bool(not off_or_down and fw_w is not None and fw_w > high_w_thr)
            high_el = _track_condition(cond_since, "freezer_high_w", is_high_w, now_iso, now_ts)

            if freezer_dev.is_on is False:
                _add(
                    "freezer_guard",
                    severity="critical",
                    message=f"⚠️ {freezer_dev.name} Steckdose ist AUSGESCHALTET!",
                    device_id=freezer_dev.id,
                )
            elif freezer_dev.online is False and down_min >= 15.0:
                _add(
                    "freezer_guard",
                    severity="critical",
                    message=f"⚠️ {freezer_dev.name} seit {int(down_min)} Min. nicht erreichbar!",
                    device_id=freezer_dev.id,
                )
            elif is_low_w and low_el >= low_w_min:
                _add(
                    "freezer_guard",
                    severity="warning",
                    message=f"{freezer_dev.name}: seit {int(low_el)} Min. nur {fw_w:.1f} W (< {low_w_thr:.1f} W) – Kompressor/Kühlung prüfen!",
                    device_id=freezer_dev.id,
                )
            elif is_high_w and high_el >= high_w_min:
                _add(
                    "freezer_guard",
                    severity="warning",
                    message=f"{freezer_dev.name}: seit {int(high_el)} Min. Dauerlauf ({fw_w:.0f} W > {high_w_thr:.0f} W) – Türspalt/Dichtung prüfen!",
                    device_id=freezer_dev.id,
                )
            else:
                w_lbl = f"{fw_w:.1f} W" if fw_w is not None else "Ein"
                _add(
                    "freezer_guard",
                    severity="ok",
                    message=f"Gefriertruhe OK ({w_lbl})",
                    device_id=freezer_dev.id,
                )

    # ------------------------------------------------------------------
    # 12. shelly_safety — Überhitzung / Überlast / Überstrom / Überspannung
    # ------------------------------------------------------------------
    if _is_enabled("shelly_safety"):
        safety_hits: list[str] = []
        for eid, st in state_map.items():
            if not eid.startswith("binary_sensor."):
                continue
            low = eid.lower()
            if not any(
                k in low
                for k in (
                    "overheating",
                    "overpowering",
                    "overcurrent",
                    "overvoltage",
                    "uberhitzung",
                    "uberlast",
                    "uberstrom",
                    "uberspannung",
                )
            ):
                continue
            if str(st.get("state") or "").lower() == "on":
                fn = str((st.get("attributes") or {}).get("friendly_name") or eid)
                safety_hits.append(fn)
        if safety_hits:
            _add(
                "shelly_safety",
                severity="critical",
                message=f"⚠️ Shelly Schutz-Alarm: {', '.join(safety_hits)}",
            )
        else:
            _add("shelly_safety", severity="ok", message="Keine Überlast-/Überhitzungs-Alarme")

    # ------------------------------------------------------------------
    # 13. low_batteries — Alle Batteriegeräte (< X %)
    # ------------------------------------------------------------------
    if _is_enabled("low_batteries"):
        p = _params("low_batteries")
        min_bat = int(p.get("min_battery_pct", 20))
        low_list: list[tuple[str, int, str | None]] = []
        seen_names: set[str] = set()

        for dev in devices:
            if dev.id in silenced_targets["device_ids"]:
                continue
            ex = dev.extra or {}
            if dev.type == "shelly_button":
                bp = _safe_int(ex.get("battery_pct"))
                if bp is not None and bp < min_bat:
                    low_list.append((dev.name, bp, dev.id))
                    seen_names.add(dev.name.lower())
            elif is_blu_trv_device(dev):
                bp = _safe_int(ex.get("battery_pct"))
                if bp is not None and bp < min_bat:
                    low_list.append((dev.name, bp, dev.id))
                    seen_names.add(dev.name.lower())
            elif dev.type == "ha_smoke":
                for det in (ex.get("detectors") or []):
                    if isinstance(det, dict):
                        bp = _safe_int(det.get("battery_pct"))
                        nm = str(det.get("name") or det.get("id") or "Rauchmelder")
                        if bp is not None and bp < min_bat and nm.lower() not in seen_names:
                            low_list.append((nm, bp, dev.id))
                            seen_names.add(nm.lower())
            elif is_blu_gateway_device(dev):
                blu_sens = (ex.get("blu_gateway") or {}).get("sensors") or []
                for sens in blu_sens:
                    if isinstance(sens, dict):
                        bp = _safe_int(sens.get("battery_pct"))
                        nm = str(sens.get("name") or sens.get("id") or "BLU Sensor")
                        if bp is not None and bp < min_bat and nm.lower() not in seen_names:
                            low_list.append((nm, bp, dev.id))
                            seen_names.add(nm.lower())

        if low_list:
            low_list.sort(key=lambda x: x[1])
            summary = ", ".join(f"{nm} ({bp} %)" for nm, bp, _ in low_list)
            _add(
                "low_batteries",
                severity="warning",
                message=f"Batterie unter {min_bat} %: {summary}",
                device_id=low_list[0][2],
            )
        else:
            _add(
                "low_batteries",
                severity="ok",
                message=f"Alle geprüften Batterien ≥ {min_bat} %",
            )

    # ------------------------------------------------------------------
    # 14. updates_available — Shelly Update-Center + HA Core/OS/Add-ons/FRITZ!OS
    # ------------------------------------------------------------------
    if _is_enabled("updates_available"):
        fw_items = (shelly_firmware or {}).get("items") or []
        shelly_upds = [
            str(i.get("name") or i.get("device_id"))
            for i in fw_items
            if isinstance(i, dict)
            and i.get("has_update")
            and not _is_update_silenced(
                silenced=silenced_targets,
                device_id=str(i.get("device_id") or i.get("id") or ""),
                name=str(i.get("name") or ""),
            )
        ]
        ha_upds: list[str] = []
        for eid, st in state_map.items():
            eid_low = eid.lower()
            if not eid_low.startswith("update.") or "beta" in eid_low:
                continue
            if str(st.get("state") or "").lower() == "on":
                attrs = st.get("attributes") or {}
                fn = str(attrs.get("friendly_name") or eid.split(".", 1)[1])
                if _is_update_silenced(silenced=silenced_targets, entity_id=eid, name=fn):
                    continue
                lat = str(attrs.get("latest_version") or "").strip()
                ha_upds.append(f"{fn} ({lat})" if lat else fn)

        all_upds = [*shelly_upds, *ha_upds]
        if all_upds:
            _add(
                "updates_available",
                severity="info",
                message=f"{len(all_upds)} Update(s) verfügbar: {', '.join(all_upds[:6])}{' …' if len(all_upds) > 6 else ''}",
            )
        else:
            _add("updates_available", severity="ok", message="Alle Shellys & HA-Systeme aktuell")

    # ------------------------------------------------------------------
    # 15. network_infra — FRITZ!Box WAN, Mesh/Repeater, Raspberry Pi
    # ------------------------------------------------------------------
    router_dev = next(
        (d for d in devices if "fritz!box" in (d.name or "").lower() and d.visible),
        None,
    )
    if _is_enabled("network_infra"):
        p = _params("network_infra")
        max_pi_temp = float(p.get("max_pi_temp_c", 75.0))
        infra_probs: list[str] = []
        infra_sev = "ok"
        infra_dev: str | None = router_dev.id if router_dev else None

        if router_dev is not None and (router_dev.extra or {}).get("wan_connected") is False:
            infra_probs.append("FRITZ!Box Internet (WAN) getrennt")
            infra_sev = "critical"

        for d in devices:
            if not d.visible or d.type != "http_web":
                continue
            nl = (d.name or "").lower()
            if ("repeater" in nl or "dlan" in nl or "powerline" in nl) and d.online is False:
                infra_probs.append(f"{d.name} offline")
                if infra_sev == "ok":
                    infra_sev = "warning"
                    infra_dev = d.id

        pi_temp = _safe_float((state_map.get("sensor.system_monitor_prozessortemperatur") or {}).get("state"))
        if pi_temp is not None and pi_temp > max_pi_temp:
            infra_probs.append(f"Raspberry Pi Temp {pi_temp:.1f} °C (> {max_pi_temp:.0f} °C)")
            if infra_sev == "ok":
                infra_sev = "warning"

        pi_pwr = str((state_map.get("binary_sensor.rpi_power_status") or {}).get("state") or "").lower() == "on"
        if pi_pwr:
            infra_probs.append("Raspberry Pi Stromversorgungs-Warnung")
            if infra_sev == "ok":
                infra_sev = "warning"

        if infra_probs:
            _add("network_infra", severity=infra_sev, message="; ".join(infra_probs), device_id=infra_dev)
        else:
            pi_txt = f" · Pi {pi_temp:.1f} °C" if pi_temp is not None else ""
            _add(
                "network_infra",
                severity="ok",
                message=f"FRITZ!Box, Mesh & Raspberry Pi OK{pi_txt}",
                device_id=infra_dev,
            )

    # ------------------------------------------------------------------
    # 16. printer_ink — EPSON ET-3750 Tinte
    # ------------------------------------------------------------------
    printer_dev = next((d for d in devices if "printer_ink" in (d.capabilities or []) or "epson" in (d.name or "").lower()), None)
    if _is_enabled("printer_ink"):
        p = _params("printer_ink")
        min_ink = int(p.get("min_ink_pct", 15))
        if printer_dev is None:
            _add("printer_ink", severity="ok", message="Kein Drucker mit Tintenstand")
        elif printer_dev.id in silenced_targets["device_ids"]:
            _add(
                "printer_ink",
                severity="ok",
                message=f"{printer_dev.name} als Anwesenheits-Indikator aktiv (Hinweise deaktiviert)",
                device_id=printer_dev.id,
            )
        else:
            ex = printer_dev.extra or {}
            low_inks: list[str] = []
            for key, lbl in (
                ("ink_black", "Schwarz"),
                ("ink_cyan", "Cyan"),
                ("ink_magenta", "Magenta"),
                ("ink_yellow", "Gelb"),
            ):
                val = _safe_int(ex.get(key))
                if val is not None and val < min_ink:
                    low_inks.append(f"{lbl} {val} %")
            if low_inks:
                _add(
                    "printer_ink",
                    severity="info",
                    message=f"{printer_dev.name} Tinte niedrig: {', '.join(low_inks)}",
                    device_id=printer_dev.id,
                )
            else:
                _add(
                    "printer_ink",
                    severity="ok",
                    message=f"{printer_dev.name} Tintenstände ≥ {min_ink} %",
                    device_id=printer_dev.id,
                )

    # ------------------------------------------------------------------
    # 17. wattpilot_idle — Auto angesteckt ohne Ladung bei PV-Überschuss
    # ------------------------------------------------------------------
    wp_devs = [d for d in devices if d.type == "ha_wallbox" and d.visible]
    if _is_enabled("wattpilot_idle"):
        p = _params("wattpilot_idle")
        idle_min_cfg = int(p.get("idle_minutes", 60))
        min_surplus = float(p.get("min_surplus_w", 2000))
        grid_w = _safe_float((gen24_dev.extra or {}).get("grid_w")) if gen24_dev else None
        surplus_w = max(0.0, -grid_w) if grid_w is not None else 0.0
        wp_notes: list[str] = []
        wp_dev_id: str | None = wp_devs[0].id if wp_devs else None
        for wd in wp_devs:
            ex = wd.extra or {}
            connected = bool(ex.get("car_connected"))
            wp_w = _safe_float(wd.power_w) or 0.0
            idle_cond = connected and wp_w <= 50.0 and surplus_w >= min_surplus
            el = _track_condition(cond_since, f"wp_idle:{wd.id}", idle_cond, now_iso, now_ts)
            if idle_cond and el >= idle_min_cfg:
                wp_notes.append(f"{wd.name} angesteckt ({int(el)} Min. bei {int(surplus_w)} W Überschuss)")
                wp_dev_id = wd.id
        if wp_notes:
            _add("wattpilot_idle", severity="info", message="; ".join(wp_notes), device_id=wp_dev_id)
        else:
            _add("wattpilot_idle", severity="ok", message="Wattpilot unauffällig", device_id=wp_dev_id)

    # ------------------------------------------------------------------
    # 18. forgotten_loads — Schuhtrockner & Heizung Räucherkammer
    # ------------------------------------------------------------------
    if _is_enabled("forgotten_loads"):
        p = _params("forgotten_loads")
        max_on = int(p.get("max_on_minutes", 180))
        watch_shoe = bool(p.get("watch_schuhtrockner", True))
        watch_smoke = bool(p.get("watch_raeucherkammer", True))
        long_loads: list[str] = []
        load_dev_id: str | None = None
        for d in devices:
            if not d.visible or d.type not in ("shelly_gen1", "shelly_gen2"):
                continue
            if d.id in silenced_targets["device_ids"]:
                continue
            nl = (d.name or "").lower()
            matched = (watch_shoe and "schuhtrockner" in nl) or (
                watch_smoke and ("räucherkammer" in nl or "raucherkammer" in nl)
            )
            if not matched:
                continue
            active_on = d.online is not False and d.is_on is True
            el = _track_condition(cond_since, f"load_on:{d.id}", active_on, now_iso, now_ts)
            if active_on and el >= max_on:
                long_loads.append(f"{d.name} seit {int(el)} Min. AN")
                load_dev_id = load_dev_id or d.id
        if long_loads:
            _add(
                "forgotten_loads",
                severity="warning",
                message=f"Laufzeit-Hinweis: {', '.join(long_loads)}",
                device_id=load_dev_id,
            )
        else:
            _add("forgotten_loads", severity="ok", message="Keine vergessenen Sonderverbraucher aktiv")

    findings, suppressed_views, kept_suppressed = _apply_finding_suppressions(
        findings=findings,
        suppressed_map=rt.get("suppressed_findings"),
        now_ts=now_ts,
        now_iso=now_iso,
    )
    rt["suppressed_findings"] = kept_suppressed

    # Sort findings cleanly: critical -> warning -> info -> ok
    sev_rank = {"critical": 0, "warning": 1, "info": 2, "ok": 3}
    findings.sort(key=lambda f: (sev_rank.get(f["severity"], 9), f["domain"], f["title"].lower()))

    crit_cnt = sum(1 for f in findings if f["severity"] == "critical")
    warn_cnt = sum(1 for f in findings if f["severity"] == "warning")
    info_cnt = sum(1 for f in findings if f["severity"] == "info")
    overall = "critical" if crit_cnt > 0 else ("warning" if warn_cnt > 0 else ("info" if info_cnt > 0 else "ok"))

    rt["last_check_at"] = now_iso
    return {
        "checked_at": now_iso,
        "local_time": now_local.isoformat(timespec="seconds"),
        "presence": presence_summary,
        "notstrom": notstrom_status,
        "findings": findings,
        "suppressed_findings": suppressed_views,
        "summary": {
            "total": len(findings),
            "critical": crit_cnt,
            "warning": warn_cnt,
            "info": info_cnt,
            "ok": sum(1 for f in findings if f["severity"] == "ok"),
            "suppressed": len(suppressed_views),
            "overall_severity": overall,
            "headline": (
                f"🚨 {crit_cnt} Kritisch"
                if crit_cnt > 0
                else (
                    f"⚠ {warn_cnt} Warnung{'en' if warn_cnt != 1 else ''}"
                    if warn_cnt > 0
                    else (
                        f"ℹ️ {info_cnt} Hinweis{'e' if info_cnt != 1 else ''}"
                        if info_cnt > 0
                        else f"Alle {len(findings)} Checks OK"
                    )
                )
            ),
        },
        "pending_actions": pending_actions,
        "next_runtime": rt,
        "in_quiet_hours": bool(
            config.get("quiet_hours_enabled", True)
            and is_in_quiet_hours(now_local, config.get("quiet_start", "22:00"), config.get("quiet_end", "07:00"))
        ),
    }


def _build_deterministic_report(
    *,
    now_local: datetime,
    eval_res: dict[str, Any],
    devices: list[Device],
    ha_states: dict[str, dict[str, Any]],
    recordings_today: int,
    events_today: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble structured daily report KPIs and clean offline summary text."""
    fronius_devs = [d for d in devices if d.type == "fronius" and d.visible]
    gen24 = next(
        (d for d in fronius_devs if isinstance((d.extra or {}).get("byd"), dict) or "gen24" in d.name.lower()),
        fronius_devs[0] if fronius_devs else None,
    )
    smap = state_map_from(ha_states)
    pv_day_kwh = resolve_pv_day_kwh(fronius_devs, smap, now_local)
    byd_soc = _safe_float((gen24.extra or {}).get("battery_soc")) if gen24 else None
    byd_discharge_kwh = _safe_float((smap.get(HA_BYD_DISCHARGE_DAY_ENTITY) or {}).get("state"))
    byd_charge_kwh = _safe_float((smap.get(HA_BYD_CHARGE_DAY_ENTITY) or {}).get("state"))

    heat_kwh = _safe_float((smap.get("sensor.heizungskeller_e3_vitocal_16_vitocal_waerme_tag_lokal") or {}).get("state"))
    elec_kwh = _safe_float((smap.get("sensor.heizungskeller_e3_vitocal_16_vitocal_strom_tag_lokal") or {}).get("state"))
    cop = _safe_float((smap.get("sensor.vitocal_tages_cop") or {}).get("state"))

    findings = eval_res.get("findings") or []
    alerts = [f for f in findings if f["severity"] in ("critical", "warning", "info")]
    pres = eval_res.get("presence") or {}

    kpis = {
        "pv_day_kwh": pv_day_kwh,
        "byd_soc_pct": int(round(byd_soc)) if byd_soc is not None else None,
        "byd_discharge_day_kwh": round(byd_discharge_kwh, 1) if byd_discharge_kwh is not None else None,
        "byd_charge_day_kwh": round(byd_charge_kwh, 1) if byd_charge_kwh is not None else None,
        "vitocal_heat_kwh": round(heat_kwh, 1) if heat_kwh is not None else None,
        "vitocal_elec_kwh": round(elec_kwh, 1) if elec_kwh is not None else None,
        "vitocal_cop": round(cop, 2) if cop is not None else None,
        "recordings_today": recordings_today,
        "presence_text": f"{pres.get('home_count', 0)}/{pres.get('total_enabled', 0)} daheim",
        "alerts_count": len(alerts),
        "events_count": len(events_today),
    }

    pv_line = f"PV-Ertrag heute: {pv_day_kwh:.1f} kWh"
    if kpis["byd_soc_pct"] is not None:
        pv_line += f" · BYD Speicher: {kpis['byd_soc_pct']} %"
        byd_parts = []
        if kpis["byd_charge_day_kwh"] is not None and kpis["byd_charge_day_kwh"] > 0:
            byd_parts.append(f"{kpis['byd_charge_day_kwh']:.1f} kWh geladen")
        if kpis["byd_discharge_day_kwh"] is not None and kpis["byd_discharge_day_kwh"] > 0:
            byd_parts.append(f"{kpis['byd_discharge_day_kwh']:.1f} kWh entladen")
        if byd_parts:
            pv_line += f" (heute {' / '.join(byd_parts)})"
    lines = [pv_line]
    if heat_kwh is not None or cop is not None:
        v_parts = []
        if heat_kwh is not None:
            v_parts.append(f"{heat_kwh:.1f} kWh Wärme")
        if elec_kwh is not None:
            v_parts.append(f"{elec_kwh:.1f} kWh Strom")
        if cop is not None:
            v_parts.append(f"COP {cop:.2f}")
        lines.append("Vitocal 16: " + " · ".join(v_parts))
    lines.append(
        f"Anwesenheit: {kpis['presence_text']} · Kamera-Clips heute: {recordings_today}"
    )
    ha_sys = next((d for d in devices if d.type == "ha_system"), None)
    if ha_sys and isinstance(ha_sys.extra, dict):
        ex = ha_sys.extra
        real_logins = int(ex.get("real_login_attempts_count") or 0)
        scanners = int(ex.get("scanner_attempts_count") or 0)
        banned_cnt = int(ex.get("banned_ips_count") or 0)
        if real_logins > 0 or banned_cnt > 0:
            sec_parts = []
            if real_logins > 0:
                sec_parts.append(f"{real_logins} echte Login-Versuche")
            if scanners > 0:
                sec_parts.append(f"{scanners} Bot/Scanner")
            if banned_cnt > 0:
                sec_parts.append(f"{banned_cnt} gesperrte IPs")
            lines.append("HA-Sicherheit: " + " · ".join(sec_parts))
    if alerts:
        lines.append(
            "Hinweise: " + " | ".join(f"{a['title']}: {a['message']}" for a in alerts[:5])
        )
    else:
        lines.append("Haus-Status: Alle überwachten Bereiche unauffällig ✅")

    return {
        "date": now_local.strftime("%Y-%m-%d"),
        "created_at": utc_now_iso(),
        "label": now_local.strftime("%d.%m.%Y · %H:%M Uhr"),
        "source": "offline",
        "overall_severity": (eval_res.get("summary") or {}).get("overall_severity", "ok"),
        "kpis": kpis,
        "alerts": [
            {"severity": a["severity"], "title": a["title"], "message": a["message"]}
            for a in alerts[:10]
        ],
        "text": "\n".join(lines),
    }


def build_caretaker_device(
    config: dict[str, Any], eval_res: dict[str, Any], latest_report: dict[str, Any] | None
) -> Device:
    """Build or update the virtual Favorite tile for Smartphone-Hausmeister."""
    summary = eval_res.get("summary") or {}
    pres = eval_res.get("presence") or {}
    ns = eval_res.get("notstrom") or {}
    ns_cfg = sanitize_notstrom_config(config.get("notstrom"))
    ns_override = str(ns.get("override_mode") or ns_cfg.get("override_mode") or "auto")
    if ns_override not in OVERRIDE_MODES:
        ns_override = "auto"
    ns_override_label = OVERRIDE_LABELS.get(ns_override, "Automatik")
    enabled = bool(config.get("enabled", True))
    overall = summary.get("overall_severity", "ok") if enabled else "paused"
    headline = summary.get("headline", "Bereit") if enabled else "Pausiert"

    return Device(
        id=CARETAKER_DEVICE_ID,
        ip="",
        vendor="Offline Home",
        type="ha_caretaker",
        name="Hausmeister",
        room="Haus",
        category="safety",
        visible=True,
        favorite=True,
        online=True,
        capabilities=["caretaker"],
        extra={
            "enabled": enabled,
            "overall_severity": overall,
            "summary": headline,
            "critical_count": int(summary.get("critical") or 0),
            "warning_count": int(summary.get("warning") or 0),
            "info_count": int(summary.get("info") or 0),
            "total_checks": int(summary.get("total") or 0),
            "presence_home_count": int(pres.get("home_count") or 0),
            "presence_total_count": int(pres.get("total_enabled") or 0),
            "all_away": bool(pres.get("all_away")),
            "heating_setback_active": bool(pres.get("heating_setback_active")),
            "notstrom_enabled": bool(ns_cfg.get("enabled", True)),
            "notstrom_state": str(ns.get("state") or STATE_NORMAL),
            "notstrom_stage": ns.get("stage"),
            "notstrom_stage_label": ns.get("stage_label"),
            "notstrom_override_mode": ns_override,
            "notstrom_override_label": ns_override_label,
            "last_check_at": eval_res.get("checked_at"),
            "last_report_at": (latest_report or {}).get("created_at"),
        },
    )


class CaretakerEngine:
    """Stateful orchestrator running periodic checks, safe actions, TTS pre-warnings & daily reports."""

    def __init__(
        self,
        *,
        store_path: Path,
        device_store: DeviceStore,
        ha_client: Any,
        control_device_fn: Callable[[Device, DeviceControlRequest], Awaitable[Device]],
        control_blu_trv_fn: Callable[..., Awaitable[Device | None]] | None = None,
        gemini_api_key: str = "",
        gemini_model: str = "gemini-3.5-flash-lite",
        broadcast_fn: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.persistence = CaretakerStore(store_path)
        self.device_store = device_store
        self.ha_client = ha_client
        self.control_device_fn = control_device_fn
        self.control_blu_trv_fn = control_blu_trv_fn
        self.gemini_api_key = (gemini_api_key or "").strip()
        self.gemini_model = (gemini_model or "gemini-3.5-flash-lite").strip()
        self.broadcast_fn = broadcast_fn
        self.recorder: Any = None

        self.latest_eval: dict[str, Any] = {
            "checked_at": None,
            "presence": {"trackers": [], "home_count": 0, "total_enabled": 0, "all_away": False},
            "findings": [],
            "suppressed_findings": [],
            "summary": {
                "total": 0,
                "critical": 0,
                "warning": 0,
                "info": 0,
                "ok": 0,
                "suppressed": 0,
                "overall_severity": "ok",
                "headline": "Bereit",
            },
        }
        self._verify_tasks: set[asyncio.Task[Any]] = set()
        self._ai_tasks: set[asyncio.Task[Any]] = set()
        self._lock = asyncio.Lock()
        self._automated_targets: dict[str, float] = {}
        self._recent_ga_ctx: dict[str, float] = {}
        self._last_signal_save: dict[str, float] = {}
        self._last_shelly_firmware: dict[str, Any] | None = None
        self._last_energy: dict[str, Any] | None = None
        self._last_indicator_catalog: dict[str, dict[str, Any]] = {}
        self._panel_slug: str | None = None
        self._panel_slug_lookup_done = False

    def is_door_inverted(self, device_id: str) -> bool:
        return bool(((self.persistence.config.get("garage") or {}).get("door_invert") or {}).get(device_id, False))

    def is_notstrom_fast_poll(self) -> bool:
        """Return True while Notstrom state machine is active/transitioning -> 20 s fast loop."""
        ns_rt = self.persistence.runtime.get("notstrom")
        if not isinstance(ns_rt, dict):
            return False
        return str(ns_rt.get("state") or STATE_NORMAL) != STATE_NORMAL

    async def set_notstrom_override(
        self,
        mode: str,
        *,
        ha_states: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
        shelly_firmware: dict[str, Any] | None = None,
        energy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Set Notstrom manual override ('auto' | 'force_normal' | 'force_standby') and re-evaluate immediately."""
        m = str(mode or "").strip()
        if m not in OVERRIDE_MODES:
            raise ValueError(f"Ungültiger Override-Modus (erlaubt: {', '.join(OVERRIDE_MODES)})")
        async with self._lock:
            ns_cfg = sanitize_notstrom_config(
                {"override_mode": m},
                base=self.persistence.config.get("notstrom"),
            )
            self.persistence.config["notstrom"] = ns_cfg
            self.append_event(
                "notstrom",
                "Notstrom-Override geändert",
                f"Modus auf ‚{m}‘ gestellt.",
                severity="warning" if m != "auto" else "info",
            )
            self.persistence.save_sync()
            # Trigger actions immediately only when a real outage/transition is active
            active_now = self.is_notstrom_fast_poll()
            return await self._run_check_locked(
                allow_actions=active_now,
                ha_states=ha_states,
                shelly_firmware=shelly_firmware,
                energy=energy,
            )

    def simulate_notstrom(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run a pure dry-run Notstrom simulation without touching any hardware or runtime state."""
        p = params if isinstance(params, dict) else {}
        ns_cfg = sanitize_notstrom_config(self.persistence.config.get("notstrom"))
        return simulate_notstrom_scenario(
            cfg=ns_cfg,
            soc_pct=float(p.get("soc_pct", 45.0)),
            outdoor_c=float(p.get("outdoor_c", -2.0)),
            pv_w=float(p.get("pv_w", 0.0)),
            forecast_kwh=float(p.get("forecast_kwh", 3.0)),
            load_w=_safe_float(p.get("load_w")),
            vitocal_live_w=float(p.get("vitocal_live_w", 2400.0)),
            vicare_online=bool(p.get("vicare_online", True)),
            ww_betriebsart=str(p.get("ww_betriebsart") or "efficient"),
            override_mode=str(p["override_mode"]) if p.get("override_mode") in OVERRIDE_MODES else None,
        )

    def mark_automated_target(self, target_id: str | None, ttl_s: float = 60.0) -> None:
        raw = str(target_id or "").strip().lower()
        if not raw:
            return
        now_m = time.monotonic()
        exp = now_m + max(5.0, float(ttl_s))
        self._automated_targets[raw] = exp
        hex_only = re.sub(r"[^0-9a-f]", "", raw)
        if len(hex_only) == 12:
            self._automated_targets[f"mac:{hex_only}"] = exp

    def mark_automated_device(self, dev: Device | None, ttl_s: float = 60.0) -> None:
        if dev is None:
            return
        self.mark_automated_target(dev.id, ttl_s=ttl_s)
        if dev.ha_entity_id:
            self.mark_automated_target(dev.ha_entity_id, ttl_s=ttl_s)

    def is_automated_target(self, target_id: str | None) -> bool:
        raw = str(target_id or "").strip().lower()
        if not raw or not self._automated_targets:
            return False
        now_m = time.monotonic()
        for k in [k for k, v in self._automated_targets.items() if v < now_m]:
            self._automated_targets.pop(k, None)
        if self._automated_targets.get(raw, 0.0) >= now_m:
            return True
        for h in _HEX12_EXTRACT_RE.findall(raw):
            if self._automated_targets.get(f"mac:{h}", 0.0) >= now_m:
                return True
        return False

    def is_presence_signal_enabled(self, sig_id: str) -> bool:
        pr_cfg = self.persistence.config.get("presence") or {}
        meta = PRESENCE_SIGNAL_CATALOG.get(sig_id)
        if meta and meta.get("owner_tracker") is None:
            sigs = pr_cfg.get("signals")
            if isinstance(sigs, dict) and sig_id in sigs:
                return bool(sigs[sig_id])
            return bool(meta.get("default_enabled", True))
        if isinstance(pr_cfg.get("person_signals"), dict):
            _ps, owners_for_sig = _resolve_person_signal_assignments(pr_cfg)
            return bool(owners_for_sig.get(sig_id))
        if meta:
            sigs = pr_cfg.get("signals")
            if isinstance(sigs, dict) and sig_id in sigs:
                return bool(sigs[sig_id])
            return bool(meta.get("default_enabled", True))
        return False

    def record_presence_signal(
        self,
        sig_id: str,
        *,
        detail: str = "",
        active_now: bool = False,
        now_utc: datetime | None = None,
    ) -> bool:
        """Record a Lebenszeichen timestamp into caretaker runtime storage if enabled."""
        if not self.is_presence_signal_enabled(sig_id):
            return False
        dt = now_utc or datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now_iso = dt.isoformat(timespec="seconds")
        sig_store = self.persistence.runtime.setdefault("presence_signals", {})
        if not isinstance(sig_store, dict):
            sig_store = {}
            self.persistence.runtime["presence_signals"] = sig_store
        sig_store[sig_id] = {
            "last_seen": now_iso,
            "detail": str(detail or "").strip()[:80],
            "active_now": bool(active_now),
        }
        now_m = time.monotonic()
        if (now_m - self._last_signal_save.get(sig_id, 0.0)) >= 20.0:
            self._last_signal_save[sig_id] = now_m
            self.persistence.save_sync()
        return True

    def on_local_switch_toggle(
        self,
        device: Device,
        *,
        new_is_on: bool | None = None,
        source: str = "Schalter",
    ) -> bool:
        """Record external/manual switch activity on a local Shelly or Govee device."""
        if self.is_automated_target(device.id) or (
            device.ha_entity_id and self.is_automated_target(device.ha_entity_id)
        ):
            return False
        if (device.extra or {}).get("door_sensor_present") and new_is_on is False:
            return False
        if "haust" in (device.name or "").lower() and new_is_on is False:
            return False
        if _is_marcus_light_device(device) and new_is_on is True:
            self.record_presence_signal("marcus_lights", detail=device.name, active_now=False)
        dev_sig = f"sig:dev:{device.id}"
        if new_is_on is True and self.is_presence_signal_enabled(dev_sig):
            self.record_presence_signal(dev_sig, detail=device.name, active_now=False)
        return self.record_presence_signal(
            "house_manual_control", detail=f"{source}: {device.name}", active_now=False
        )

    def process_ha_event(
        self,
        event_type: str,
        event_data: dict[str, Any],
        *,
        context: dict[str, Any] | None = None,
    ) -> bool:
        """Inspect Home Assistant WebSocket events for real-time Lebenszeichen indicators."""
        if not isinstance(event_data, dict):
            return False
        ctx = context if isinstance(context, dict) else (
            event_data.get("context") if isinstance(event_data.get("context"), dict) else {}
        )
        now_m = time.monotonic()

        if event_type == "google_assistant_command":
            ctx_id = str(ctx.get("id") or "").strip()
            if ctx_id:
                for k in [k for k, v in self._recent_ga_ctx.items() if v < now_m]:
                    self._recent_ga_ctx.pop(k, None)
                self._recent_ga_ctx[ctx_id] = now_m + 6.0
            eids = event_data.get("entity_id")
            if isinstance(eids, list):
                label = ", ".join(str(x).split(".", 1)[-1] for x in eids[:2])
            elif eids:
                label = str(eids).split(".", 1)[-1]
            else:
                label = "Sprachbefehl"
            return self.record_presence_signal("house_google_assistant", detail=label)

        if event_type != "state_changed":
            return False

        eid = str(event_data.get("entity_id") or "").strip()
        if not eid:
            return False
        new_obj = event_data.get("new_state") or {}
        old_obj = event_data.get("old_state") or {}
        if not isinstance(new_obj, dict) or not new_obj:
            return False
        new_st = str(new_obj.get("state") or "").strip().lower()
        old_st = str(old_obj.get("state") or "").strip().lower() if isinstance(old_obj, dict) else ""
        if not new_st or new_st == old_st:
            return False
        attrs = new_obj.get("attributes") if isinstance(new_obj.get("attributes"), dict) else {}
        fn = str(attrs.get("friendly_name") or eid)

        # Edge & active signals (core)
        if eid == MARCUS_PC_ENTITY and old_st in TRANSITION_OFFLINE_STATES and new_st in HOME_LIKE_STATES:
            return self.record_presence_signal("marcus_pc", detail="DESKTOP-Marcus eingeschaltet")

        if _is_wohnzimmer_tv_entity(eid, fn):
            if (eid.startswith("media_player.") and new_st in ACTIVE_MEDIA_STATES) or (
                eid.startswith("remote.") and new_st == "on"
            ):
                return self.record_presence_signal("ivonne_tv_wohnzimmer", detail=fn, active_now=True)
        elif eid == WAIPU_WZ_TRACKER and old_st in TRANSITION_OFFLINE_STATES and new_st in HOME_LIKE_STATES:
            return self.record_presence_signal("ivonne_tv_wohnzimmer", detail="waipu.tv Stick WLAN")

        if _is_gaestezimmer_tv_entity(eid, fn):
            if (eid.startswith("media_player.") and new_st in ACTIVE_MEDIA_STATES) or (
                eid.startswith("remote.") and new_st == "on"
            ):
                return self.record_presence_signal("ivonne_tv_gaestezimmer", detail=fn, active_now=True)
            if _is_gaestezimmer_waipu_entity(eid, fn) and old_st in ("unavailable", "unknown") and new_st not in ("unavailable", "unknown"):
                return self.record_presence_signal("ivonne_tv_gaestezimmer", detail=f"{fn} eingeschaltet")

        if _is_marcus_capsule_entity(eid, fn):
            if (eid.startswith("media_player.") and new_st in ACTIVE_MEDIA_STATES) or (
                eid.startswith("remote.") and new_st == "on"
            ):
                return self.record_presence_signal("marcus_capsule", detail="Capsule 3 Laser", active_now=True)

        if eid.startswith("light.marcus_zimmer_") and new_st == "on":
            self.record_presence_signal("marcus_lights", detail=fn, active_now=False)

        if eid.startswith("device_tracker.") and _is_watch_ultra_entity(eid, attrs) and new_st in HOME_LIKE_STATES:
            return self.record_presence_signal("ralf_watch", detail="Samsung Watch Ultra", active_now=True)

        # Dynamic curated per-person signals (sig:media:*, sig:tracker:*, sig:dev:*)
        media_sid = f"sig:media:{eid}"
        if eid.startswith("media_player.") and self.is_presence_signal_enabled(media_sid):
            meta = self._last_indicator_catalog.get(media_sid) or {}
            valid_set = _STRICT_MEDIA_STATES if meta.get("media_strict") else ACTIVE_MEDIA_STATES
            if new_st in valid_set:
                return self.record_presence_signal(media_sid, detail=fn, active_now=True)

        trk_sid = f"sig:tracker:{eid}"
        if eid.startswith("device_tracker.") and self.is_presence_signal_enabled(trk_sid):
            meta = self._last_indicator_catalog.get(trk_sid) or {}
            is_pc_like = (meta.get("kind") == "pulse") or any(
                k in eid.lower() for k in ("yoga", "laptop", "desktop", "steamdeck")
            )
            if is_pc_like:
                if old_st in TRANSITION_OFFLINE_STATES and new_st in HOME_LIKE_STATES:
                    return self.record_presence_signal(trk_sid, detail=fn, active_now=False)
            elif new_st in HOME_LIKE_STATES:
                return self.record_presence_signal(trk_sid, detail=fn, active_now=True)

        # Dynamic dev signal matched via cached catalog or MAC hex12/slug
        _ps, owners_for_sig = _resolve_person_signal_assignments(self.persistence.config.get("presence") or {})
        eid_hexes = set(_HEX12_EXTRACT_RE.findall(eid.lower()))
        eid_slug = _norm_slug(eid.split(".", 1)[-1])
        dev_matched_any = False
        if eid.startswith(("light.", "switch.")) and new_st == "on" and old_st != "on":
            for sid, owners in owners_for_sig.items():
                if not owners or not sid.startswith("sig:dev:"):
                    continue
                meta = self._last_indicator_catalog.get(sid) or {}
                meta_eids = {str(x).lower() for x in (meta.get("entity_ids") or ())}
                did_hex = re.sub(r"[^0-9a-f]", "", sid.removeprefix("sig:dev:").lower())
                hit = (eid.lower() in meta_eids) or (len(did_hex) == 12 and did_hex in eid_hexes)
                if not hit and meta.get("names") and len(eid_slug) >= 6:
                    hit = any(_norm_slug(nm) == eid_slug for nm in meta["names"])
                if hit:
                    self.record_presence_signal(sid, detail=fn, active_now=False)
                    dev_matched_any = True

        # Manual controls (exclude automations, GA command context, Caretaker own actions, system switches)
        domain = eid.split(".", 1)[0]
        if domain in ("light", "switch", "cover", "lock", "fan"):
            if _is_system_ha_entity(eid):
                return dev_matched_any
            if old_st in ("", "unavailable", "unknown") or new_st in ("", "unavailable", "unknown"):
                return dev_matched_any
            if eid in _IMPULSE_DOOR_ENTITIES and new_st in ("off", "closed"):
                return dev_matched_any
            if ctx.get("parent_id"):
                return dev_matched_any
            ctx_id = str(ctx.get("id") or "").strip()
            if ctx_id and self._recent_ga_ctx.get(ctx_id, 0.0) >= now_m:
                return dev_matched_any
            if self.is_automated_target(eid):
                return dev_matched_any
            return self.record_presence_signal("house_manual_control", detail=fn) or dev_matched_any

        return dev_matched_any

    def append_event(self, kind: str, title: str, message: str, *, severity: str = "info") -> None:
        entry = {
            "ts": utc_now_iso(),
            "local": _local_now().strftime("%d.%m. %H:%M"),
            "kind": kind,
            "severity": severity,
            "title": title,
            "message": message,
        }
        self.persistence.event_log.insert(0, entry)
        self.persistence.event_log = prune_event_log(self.persistence.event_log)

    async def resolve_panel_slug(self, session: aiohttp.ClientSession | None = None) -> str | None:
        """HA panel slug of this add-on (e.g. ``302d3751_offline_home``) for push deep links."""
        if self._panel_slug:
            return self._panel_slug
        override = str(os.environ.get("OFFLINE_HOME_PANEL_SLUG") or "").strip()
        if override and _PANEL_SLUG_RE.match(override):
            self._panel_slug = override
            return override
        token = getattr(self.ha_client, "token", None)
        if token and session is not None and not self._panel_slug_lookup_done:
            self._panel_slug_lookup_done = True
            api_base = str(getattr(self.ha_client, "api_base", "") or "")
            sup_base = api_base[: -len("/core/api")] if api_base.endswith("/core/api") else "http://supervisor"
            try:
                async with session.get(
                    f"{sup_base}/addons/self/info",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=aiohttp.ClientTimeout(total=4.0),
                ) as resp:
                    if resp.status == 200:
                        body = await resp.json(content_type=None)
                        slug = str(((body or {}).get("data") or {}).get("slug") or "").strip()
                        if _PANEL_SLUG_RE.match(slug):
                            self._panel_slug = slug
                            return slug
            except Exception as exc:  # noqa: BLE001
                logger.debug("Add-on-Slug über Supervisor nicht ermittelbar: %s", exc)
        fallback = panel_slug_from_hostname(os.environ.get("HOSTNAME"))
        if fallback:
            self._panel_slug = fallback
        return fallback

    def record_push(
        self,
        *,
        title: str,
        message: str,
        severity: str = "info",
        watcher_id: str | None = None,
        finding_id: str | None = None,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        now_l = _local_now()
        seed = f"{time.time_ns()}|{title}|{finding_id or watcher_id or ''}"
        entry = {
            "id": hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10],
            "ts": utc_now_iso(),
            "local": now_l.strftime("%d.%m. %H:%M"),
            "title": title,
            "message": message,
            "severity": severity,
            "watcher_id": watcher_id or "",
            "finding_id": finding_id or "",
            "device_id": device_id or "",
        }
        log = self.persistence.runtime.setdefault("push_log", [])
        if not isinstance(log, list):
            log = self.persistence.runtime["push_log"] = []
        log.insert(0, entry)
        self.persistence.runtime["push_log"] = prune_push_log(log)
        return entry

    async def send_push(
        self,
        session: aiohttp.ClientSession,
        *,
        title: str,
        message: str,
        emergency: bool = False,
        tag: str = "offline_home_caretaker",
        severity: str | None = None,
        watcher_id: str | None = None,
        finding_id: str | None = None,
        device_id: str | None = None,
    ) -> int:
        if not getattr(self.ha_client, "enabled", False):
            return 0
        services = list(self.persistence.config.get("notify_services") or [])
        if not services:
            return 0
        sent_cnt = 0
        push_rec = self.record_push(
            title=title,
            message=message,
            severity=severity or ("critical" if emergency else "info"),
            watcher_id=watcher_id,
            finding_id=finding_id,
            device_id=device_id,
        )
        payload: dict[str, Any] = {
            "title": title,
            "message": message,
            "data": {
                "tag": tag,
                "group": "offline-home-hausmeister",
                "channel": "Hausmeister Notfall" if emergency else "Hausmeister",
            },
        }
        deep_link = build_push_deep_link(await self.resolve_panel_slug(session), push_rec["id"])
        if deep_link:
            # Android: clickAction · iOS: url → opens Offline Home directly at the cause of the push
            payload["data"]["clickAction"] = deep_link
            payload["data"]["url"] = deep_link
            push_rec["link"] = deep_link
        if emergency:
            payload["data"]["importance"] = "high"
            payload["data"]["ttl"] = 0
            payload["data"]["priority"] = "high"
        for svc in services:
            svc_name = str(svc).strip()
            if svc_name.startswith("notify."):
                svc_name = svc_name.split(".", 1)[1]
            if not svc_name:
                continue
            try:
                ok = await self.ha_client.call_service(
                    session, "notify", svc_name, payload, timeout=8.0
                )
                if ok:
                    sent_cnt += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Hausmeister Push an notify.%s fehlgeschlagen: %s", svc_name, exc)
        push_rec["sent"] = sent_cnt
        return sent_cnt

    async def speak_tts_warning(
        self,
        session: aiohttp.ClientSession,
        ha_states: dict[str, dict[str, Any]],
        *,
        message: str,
        players: list[str] | None = None,
    ) -> int:
        """Speak German pre-warning on selected HA media_players (e.g. Nest Mini in Garage)."""
        if not getattr(self.ha_client, "enabled", False):
            return 0
        targets = [
            p
            for p in (players if players is not None else (self.persistence.config.get("garage") or {}).get("tts_players") or [])
            if str(p).startswith("media_player.")
        ]
        if not targets:
            return 0

        tts_entities = sorted(eid for eid in ha_states if eid.startswith("tts."))
        tts_eid = next((e for e in tts_entities if "de" in e.lower()), tts_entities[0] if tts_entities else None)
        spoken = 0
        for player in targets:
            try:
                ok = False
                if tts_eid:
                    ok = await self.ha_client.call_service(
                        session,
                        "tts",
                        "speak",
                        {
                            "entity_id": tts_eid,
                            "media_player_entity_id": player,
                            "message": message,
                            "language": "de",
                        },
                        timeout=8.0,
                    )
                if not ok:
                    ok = await self.ha_client.call_service(
                        session,
                        "tts",
                        "cloud_say",
                        {"entity_id": player, "message": message, "language": "de"},
                        timeout=8.0,
                    )
                if ok:
                    spoken += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("TTS-Vorwarnung auf %s fehlgeschlagen: %s", player, exc)
        return spoken

    async def _upsert_virtual_tile(self, eval_res: dict[str, Any]) -> None:
        latest_rep = self.persistence.daily_reports[0] if self.persistence.daily_reports else None
        dev = build_caretaker_device(self.persistence.config, eval_res, latest_rep)
        existing = await self.device_store.get_device(dev.id)
        if existing is None:
            all_devs, _, new_cnt = await self.device_store.merge_scan_results([dev], mark_new=False)
            if self.broadcast_fn:
                rooms = await self.device_store.list_rooms()
                await self.broadcast_fn(
                    {
                        "type": "devices_sync",
                        "devices": [d.model_dump(mode="json") for d in all_devs],
                        "rooms": rooms,
                        "new_count": new_cnt,
                    }
                )
        else:
            updated, changed = await self.device_store.update_runtime_state(
                dev.id,
                online=True,
                capabilities=dev.capabilities,
                extra=dev.extra,
                persist=True,
            )
            if updated and changed and self.broadcast_fn:
                await self.broadcast_fn(
                    {"type": "device_update", "device": updated.model_dump(mode="json")}
                )

    async def _get_last_garage_recording_ts(self) -> float | None:
        if self.recorder is None:
            return None
        try:
            recs = self.recorder.list_recordings()
            if inspect.isawaitable(recs):
                recs = await recs
            best: float | None = None
            for rec in recs or ():
                cam_id = str(rec.get("camera_id") or "").lower()
                if "garage" not in cam_id:
                    continue
                # Pure garage_door opening-proof clips contain no confirmed motion inside the garage;
                # only real motion clips (blu_motion, garage_door_motion, motion, person, preroll_*) count.
                trig = str(rec.get("trigger") or "").strip().lower()
                if trig == "garage_door":
                    continue
                ts = _parse_iso_ts(rec.get("created_at"))
                if ts is None and rec.get("mtime"):
                    try:
                        ts = float(rec["mtime"])
                    except (TypeError, ValueError):
                        ts = None
                if ts is not None and (best is None or ts > best):
                    best = ts
            return best
        except Exception:  # noqa: BLE001
            return None

    async def _execute_actions(
        self,
        session: aiohttp.ClientSession,
        eval_res: dict[str, Any],
        ha_states: dict[str, dict[str, Any]],
    ) -> None:
        pending = eval_res.get("pending_actions") or {}
        rt = self.persistence.runtime
        pr_cfg = self.persistence.config.get("presence") or {}
        ga_cfg = self.persistence.config.get("garage") or {}

        # 0. Notstrom Enforcement & Transition Pushes (highest priority!)
        await self._execute_notstrom_actions(session, eval_res)

        # 1. Turn off forgotten lights when all away
        lights_to_off: list[Device] = pending.get("turn_off_lights") or []
        if lights_to_off and not rt.get("lights_away_acted"):
            turned_off: list[str] = []
            for ld in lights_to_off:
                try:
                    self.mark_automated_device(ld)
                    await self.control_device_fn(ld, DeviceControlRequest(action="turn", on=False))
                    turned_off.append(ld.name)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Hausmeister konnte Licht '%s' nicht ausschalten: %s", ld.name, exc)
            if turned_off:
                rt["lights_away_acted"] = True
                msg = f"Lichter automatisch ausgeschaltet (niemand daheim): {', '.join(turned_off)}"
                self.append_event("action", "Lichter aus", msg, severity="info")
                w_lights = (self.persistence.config.get("watchers") or {}).get("presence_lights") or {}
                if w_lights.get("notify") == "push" and not eval_res.get("in_quiet_hours"):
                    await self.send_push(
                        session,
                        title="💡 Hausmeister: Lichter ausgeschaltet",
                        message=msg,
                        tag="hausmeister_lights",
                        watcher_id="presence_lights",
                    )

        # 2. Heating setback on extended absence
        if pending.get("setback_heating") and not rt.get("heating_away_acted"):
            vit_st = ha_states.get("climate.e3_vitocal_heizung") or {}
            prev_preset = str((vit_st.get("attributes") or {}).get("preset_mode") or "comfort")
            ok_vit = True
            if getattr(self.ha_client, "enabled", False) and prev_preset != "sleep":
                self.mark_automated_target("climate.e3_vitocal_heizung")
                ok_vit = await self.ha_client.call_service(
                    session,
                    "climate",
                    "set_preset_mode",
                    {"entity_id": "climate.e3_vitocal_heizung", "preset_mode": "sleep"},
                    timeout=8.0,
                )
            if ok_vit:
                rt["saved_vitocal_preset"] = prev_preset
                saved_trvs: dict[str, float] = {}
                if pr_cfg.get("heating_include_trvs", True):
                    away_t = float(pr_cfg.get("trv_away_temp_c", 16.0))
                    devices = await self.device_store.list_devices()
                    for td in devices:
                        if not is_blu_trv_device(td):
                            continue
                        cur_t = _safe_float((td.extra or {}).get("target_temp"))
                        if cur_t is not None and cur_t > away_t:
                            saved_trvs[td.id] = cur_t
                            try:
                                if self.control_blu_trv_fn:
                                    self.mark_automated_device(td)
                                    await self.control_blu_trv_fn(td, target_temp=away_t)
                            except Exception as exc:  # noqa: BLE001
                                logger.debug("TRV Absenkung %s fehlgeschlagen: %s", td.name, exc)
                rt["saved_trv_targets"] = saved_trvs
                rt["heating_away_acted"] = True
                red_lbl = _vitocal_preset_label("sleep", ha_states)
                prev_lbl = _vitocal_preset_label(prev_preset, ha_states)
                msg = (
                    f"Vitocal 16 auf {red_lbl} statt {prev_lbl}"
                    + (f" + {len(saved_trvs)} BLU TRV(s) auf {pr_cfg.get('trv_away_temp_c', 16.0):.1f} °C" if saved_trvs else "")
                )
                self.append_event("action", "Heizung abgesenkt", msg, severity="info")
                w_heat = (self.persistence.config.get("watchers") or {}).get("presence_heating") or {}
                if w_heat.get("notify") == "push" and not eval_res.get("in_quiet_hours"):
                    await self.send_push(
                        session,
                        title="🌡️ Hausmeister: Heizung abgesenkt",
                        message=msg,
                        tag="hausmeister_heating",
                        watcher_id="presence_heating",
                    )

        # 3. Restore heating immediately when anyone arrives home
        if pending.get("restore_heating") and rt.get("heating_away_acted"):
            restore_preset = str(rt.get("saved_vitocal_preset") or "comfort")
            if getattr(self.ha_client, "enabled", False):
                self.mark_automated_target("climate.e3_vitocal_heizung")
                await self.ha_client.call_service(
                    session,
                    "climate",
                    "set_preset_mode",
                    {"entity_id": "climate.e3_vitocal_heizung", "preset_mode": restore_preset},
                    timeout=8.0,
                )
            saved_trvs = rt.get("saved_trv_targets") or {}
            if saved_trvs and self.control_blu_trv_fn:
                devices = await self.device_store.list_devices()
                by_id = {d.id: d for d in devices}
                for tid, old_t in saved_trvs.items():
                    tdev = by_id.get(tid)
                    if tdev:
                        try:
                            self.mark_automated_device(tdev)
                            await self.control_blu_trv_fn(tdev, target_temp=float(old_t))
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("TRV Wiederherstellung %s fehlgeschlagen: %s", tdev.name, exc)
            rt["heating_away_acted"] = False
            rt["saved_vitocal_preset"] = None
            rt["saved_trv_targets"] = {}
            restore_lbl = _vitocal_preset_label(restore_preset, ha_states)
            msg = f"Familie wieder daheim → Vitocal 16 auf {restore_lbl} wiederhergestellt"
            self.append_event("action", "Heizung wiederhergestellt", msg, severity="info")
            w_heat = (self.persistence.config.get("watchers") or {}).get("presence_heating") or {}
            if w_heat.get("notify") == "push" and not eval_res.get("in_quiet_hours"):
                await self.send_push(
                    session,
                    title="🏡 Hausmeister: Heizung zurückgesetzt",
                    message=msg,
                    tag="hausmeister_heating",
                    watcher_id="presence_heating",
                )

        # 4. Safe Garage auto-close (only when open + TTS warning + camera motion recheck + 60s verification)
        doors_to_close: list[Device] = pending.get("close_garage_doors") or []
        for gdev in doors_to_close:
            await self._safe_close_garage_door(session, gdev, ha_states, ga_cfg)

    async def _execute_notstrom_actions(
        self,
        session: aiohttp.ClientSession,
        eval_res: dict[str, Any],
    ) -> None:
        """Persistently enforce Notstrom target state on Vitocal (ViCare) & optional local Shelly EVU."""
        pending = eval_res.get("pending_actions") or {}
        ns_pushes: list[dict[str, Any]] = pending.get("notstrom_pushes") or []
        ns_cmds: list[dict[str, Any]] = pending.get("notstrom_commands") or []
        ns_cfg = sanitize_notstrom_config(self.persistence.config.get("notstrom"))
        ns_rt = self.persistence.runtime.setdefault("notstrom", default_notstrom_runtime())
        now_ts = datetime.now(timezone.utc).timestamp()

        # 1. Dispatch immediate Notstrom state/stage/fallback transition pushes
        for ev in ns_pushes:
            title = str(ev.get("title") or "Notstrom-Hinweis")
            msg = str(ev.get("message") or "")
            sev = str(ev.get("severity") or "warning")
            emerg = bool(ev.get("emergency", True))
            ev_id = str(ev.get("event_id") or "notstrom")
            self.append_event("notstrom", title, msg, severity=sev)
            await self.send_push(
                session,
                title=title,
                message=msg,
                emergency=emerg,
                tag=f"hausmeister_{ev_id}",
                severity=sev,
                watcher_id="notstrom_guard",
                finding_id=ev_id,
            )

        if not ns_cmds:
            ns_rt["last_enforce_error"] = None
            return

        # 2. Throttle retries per enforce_retry_s unless a transition just occurred
        retry_s = float(ns_cfg.get("enforce_retry_s", 30))
        last_try = _safe_float(ns_rt.get("last_enforce_ts"))
        if not ns_pushes and last_try is not None and (now_ts - last_try) < max(10.0, retry_s - 2.0):
            return

        ns_rt["last_enforce_ts"] = now_ts
        errors: list[str] = []
        executed_labels: list[str] = []
        ha_ok = bool(getattr(self.ha_client, "enabled", False))
        cur_stage = ns_rt.get("stage")

        for cmd in ns_cmds:
            kind = str(cmd.get("kind") or "")
            label = str(cmd.get("label") or kind)
            try:
                if kind == "vitocal_button":
                    if not ha_ok:
                        errors.append("HA nicht verbunden")
                        continue
                    eid = str(cmd.get("entity_id") or HA_VITOCAL_WW_CANCEL_BUTTON)
                    self.mark_automated_target(eid)
                    ok = await self.ha_client.call_service(
                        session, "button", "press", {"entity_id": eid}, timeout=8.0
                    )
                    if ok:
                        ns_rt["ww_cancel_sent_for_stage"] = cur_stage
                        executed_labels.append(label)
                    else:
                        errors.append(f"{label} fehlgeschlagen")
                elif kind == "vitocal_select":
                    if not ha_ok:
                        errors.append("HA nicht verbunden")
                        continue
                    eid = str(cmd.get("entity_id") or HA_VITOCAL_MODE_ENTITY)
                    opt = str(cmd.get("option") or "")
                    self.mark_automated_target(eid)
                    ok = await self.ha_client.call_service(
                        session,
                        "select",
                        "select_option",
                        {"entity_id": eid, "option": opt},
                        timeout=8.0,
                    )
                    if ok:
                        executed_labels.append(label)
                    else:
                        errors.append(f"{label} fehlgeschlagen")
                elif kind == "vitocal_preset":
                    if not ha_ok:
                        errors.append("HA nicht verbunden")
                        continue
                    eid = str(cmd.get("entity_id") or HA_VITOCAL_CLIMATE_ENTITY)
                    preset = str(cmd.get("preset_mode") or "sleep")
                    self.mark_automated_target(eid)
                    ok = await self.ha_client.call_service(
                        session,
                        "climate",
                        "set_preset_mode",
                        {"entity_id": eid, "preset_mode": preset},
                        timeout=8.0,
                    )
                    if ok:
                        executed_labels.append(label)
                    else:
                        errors.append(f"{label} fehlgeschlagen")
                elif kind == "evu_shelly":
                    dev_id = str(cmd.get("device_id") or "").strip()
                    want_lock = bool(cmd.get("lock", False))
                    evu_dev = await self.device_store.get_device(dev_id) if dev_id else None
                    if evu_dev is None:
                        errors.append(f"EVU-Shelly '{dev_id}' nicht gefunden")
                        continue
                    inv = bool(ns_cfg.get("evu_shelly_invert", False))
                    desired_on = (not want_lock) if inv else want_lock
                    self.mark_automated_device(evu_dev)
                    await self.control_device_fn(
                        evu_dev, DeviceControlRequest(action="turn", on=desired_on)
                    )
                    ns_rt["evu_active"] = want_lock
                    executed_labels.append(label)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Notstrom-Befehl '%s' fehlgeschlagen: %s", label, exc)
                errors.append(f"{label}: {exc}")

        if executed_labels:
            self.append_event(
                "notstrom",
                "Notstrom-Steuerung gesendet",
                " · ".join(executed_labels),
                severity="warning" if ns_rt.get("state") != STATE_NORMAL else "info",
            )
        ns_rt["last_enforce_error"] = "; ".join(errors)[:240] if errors else None

    async def _safe_close_garage_door(
        self,
        session: aiohttp.ClientSession,
        door_dev: Device,
        ha_states: dict[str, dict[str, Any]],
        ga_cfg: dict[str, Any],
    ) -> None:
        fresh = await self.device_store.get_device(door_dev.id) or door_dev
        ex = fresh.extra or {}
        if not ex.get("door_sensor_present") or not ex.get("door_open"):
            return

        rt = self.persistence.runtime
        rt.setdefault("garage_close_attempted", {})[fresh.id] = utc_now_iso()
        self.persistence.save_sync()

        motion_before = str((ha_states.get("event.garage_garage_camera_bewegung") or {}).get("state") or "")
        blu_entity_id = str(
            ga_cfg.get("motion_entity_id") or "binary_sensor.bthome_sensor_2019_bewegung"
        ).strip()
        blu_before_obj = ha_states.get(blu_entity_id) if blu_entity_id else None
        blu_before_changed = (
            str(blu_before_obj.get("last_changed") or "") if isinstance(blu_before_obj, dict) else ""
        )
        delay_s = int(ga_cfg.get("tts_delay_s", 8))

        if ga_cfg.get("tts_enabled", True) and (ga_cfg.get("tts_players") or []):
            tmpl = str(
                ga_cfg.get("tts_message")
                or "Achtung! {door} schließt in wenigen Sekunden. Bitte Torbereich freihalten."
            )
            spoken_msg = tmpl.replace("{door}", fresh.name)
            await self.speak_tts_warning(session, ha_states, message=spoken_msg)
            await asyncio.sleep(max(1, delay_s))

        # Re-check door sensor, local BLU Garage (< 1s), and Nest camera motion right before triggering impulse
        after_dev = await self.device_store.get_device(fresh.id) or fresh
        if not (after_dev.extra or {}).get("door_open"):
            self.append_event("info", fresh.name, "Tor wurde inzwischen manuell geschlossen.")
            return
        if getattr(self.ha_client, "enabled", False):
            # 1) Fast local BLU Garage PIR re-check (< 1s latency)
            if blu_entity_id:
                blu_res = await self.ha_client._request(
                    session, "GET", f"/states/{blu_entity_id}", timeout=4.0
                )
                if blu_res and blu_res[0] == 200:
                    blu_obj = blu_res[1]
                    if isinstance(blu_obj, str):
                        try:
                            blu_obj = json.loads(blu_obj)
                        except json.JSONDecodeError:
                            blu_obj = None
                    if isinstance(blu_obj, dict):
                        blu_state_after = str(blu_obj.get("state") or "").strip().lower()
                        blu_changed_after = str(blu_obj.get("last_changed") or "")
                        if blu_state_after == "on" or (
                            blu_changed_after and blu_before_changed and blu_changed_after != blu_before_changed
                        ):
                            msg = f"Schließen von {fresh.name} abgebrochen: Bewegung am Sensor BLU Garage erkannt!"
                            self.append_event("warning", fresh.name, msg, severity="warning")
                            await self.send_push(
                                session,
                                title=f"⚠️ {fresh.name}: Schließen abgebrochen",
                                message=msg,
                                emergency=True,
                                tag=f"hausmeister_garage_{fresh.id}",
                                watcher_id="garage_doors",
                                device_id=fresh.id,
                            )
                            return

            # 2) Nest Garage camera motion re-check (fallback)
            st_res = await self.ha_client._request(
                session, "GET", "/states/event.garage_garage_camera_bewegung", timeout=4.0
            )
            if st_res and st_res[0] == 200:
                body_obj = st_res[1]
                if isinstance(body_obj, str):
                    try:
                        body_obj = json.loads(body_obj)
                    except json.JSONDecodeError:
                        body_obj = None
                if isinstance(body_obj, dict):
                    motion_after = str(body_obj.get("state") or "")
                    if motion_after and motion_after != motion_before:
                        msg = f"Schließen von {fresh.name} abgebrochen: Bewegung in Garagen-Kamera erkannt!"
                        self.append_event("warning", fresh.name, msg, severity="warning")
                        await self.send_push(
                            session,
                            title=f"⚠️ {fresh.name}: Schließen abgebrochen",
                            message=msg,
                            emergency=True,
                            tag=f"hausmeister_garage_{fresh.id}",
                            watcher_id="garage_doors",
                            device_id=fresh.id,
                        )
                        return

        try:
            self.mark_automated_device(after_dev)
            await self.control_device_fn(after_dev, DeviceControlRequest(action="turn", on=True))
        except Exception as exc:  # noqa: BLE001
            self.append_event("error", fresh.name, f"Schließimpuls fehlgeschlagen: {exc}", severity="critical")
            return

        msg = f"Schließimpuls an {fresh.name} gesendet – prüfe Torstand in {ga_cfg.get('verify_delay_s', 60)} Sek."
        self.append_event("action", f"{fresh.name} schließt", msg, severity="warning")
        await self.send_push(
            session,
            title=f"🚪 Hausmeister: {fresh.name} wird geschlossen",
            message=msg,
            emergency=True,
            tag=f"hausmeister_garage_{fresh.id}",
            watcher_id="garage_doors",
            device_id=fresh.id,
        )

        verify_s = int(ga_cfg.get("verify_delay_s", 60))
        task = asyncio.create_task(
            self._verify_garage_closed_after(fresh.id, fresh.name, verify_s),
            name=f"caretaker-garage-verify-{fresh.id}",
        )
        self._verify_tasks.add(task)
        task.add_done_callback(self._verify_tasks.discard)

    async def _verify_garage_closed_after(self, device_id: str, name: str, delay_s: int) -> None:
        try:
            await asyncio.sleep(max(1, delay_s))
            dev = await self.device_store.get_device(device_id)
            if dev is None:
                return
            ex = dev.extra or {}
            still_open = bool(ex.get("door_open")) if ex.get("door_sensor_present") else False
            async with aiohttp.ClientSession() as sess:
                if still_open:
                    msg = f"⚠️ {name} konnte nicht geschlossen werden – möglicherweise Hindernis oder Reversierung! Kein 2. Impuls."
                    self.append_event("critical", name, msg, severity="critical")
                    await self.send_push(
                        sess,
                        title=f"🚨 {name} noch OFFEN!",
                        message=msg,
                        emergency=True,
                        tag=f"hausmeister_garage_{device_id}",
                        watcher_id="garage_doors",
                        device_id=device_id,
                    )
                else:
                    msg = f"✅ {name} nach Schließimpuls als ‚Geschlossen‘ bestätigt."
                    self.append_event("ok", name, msg, severity="info")
                self.persistence.save_sync()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.debug("Garagentor Nachprüfung %s fehlgeschlagen: %s", device_id, exc)

    async def _dispatch_notifications(
        self, session: aiohttp.ClientSession, eval_res: dict[str, Any]
    ) -> None:
        in_quiet = bool(eval_res.get("in_quiet_hours"))
        last_notified: dict[str, str] = self.persistence.runtime.setdefault("last_notified", {})
        now_ts = datetime.now(timezone.utc).timestamp()

        for f in eval_res.get("findings") or []:
            sev = f.get("severity")
            if sev not in ("critical", "warning"):
                continue
            if f.get("notify_mode") != "push":
                continue
            if in_quiet and not f.get("emergency"):
                continue
            key = str(f.get("id") or f.get("watcher_id"))
            cooldown_s = max(300, int(f.get("cooldown_min") or 60) * 60)
            prev_ts = _parse_iso_ts(last_notified.get(key))
            if prev_ts is not None and (now_ts - prev_ts) < cooldown_s:
                continue
            prefix = "🚨" if sev == "critical" else "⚠️"
            sent = await self.send_push(
                session,
                title=f"{prefix} Hausmeister: {f['title']}",
                message=str(f.get("message") or ""),
                emergency=bool(f.get("emergency")),
                tag=f"hausmeister_{f.get('watcher_id')}",
                severity=str(sev),
                watcher_id=str(f.get("watcher_id") or ""),
                finding_id=key,
                device_id=str(f.get("device_id") or ""),
            )
            if sent > 0:
                last_notified[key] = utc_now_iso()
                self.append_event("notify", f["title"], str(f.get("message") or ""), severity=sev)
                push_log = self.persistence.runtime.get("push_log") or []
                push_id = None
                if push_log and isinstance(push_log[0], dict) and push_log[0].get("finding_id") == key:
                    push_id = push_log[0].get("id")
                self._schedule_ai_shadow(f, push_id)

    # ── Stufe 3: KI-Kontextrichter (Schattenmodus) ─────────────────────────
    def ai_judge_active(self) -> bool:
        cfg = self.persistence.config
        return bool(cfg.get("ai_judge_enabled", True)) and bool(self.gemini_api_key)

    def _schedule_ai_shadow(self, finding: dict[str, Any], push_id: str | None) -> None:
        """Judge an already-sent push in the background. Never delays or blocks the push."""
        if not self.ai_judge_active() or not finding_is_ai_eligible(finding):
            return
        try:
            task = asyncio.get_running_loop().create_task(
                self.judge_finding_ai(dict(finding), push_id=push_id)
            )
        except RuntimeError:
            return
        self._ai_tasks.add(task)
        task.add_done_callback(self._ai_tasks.discard)

    def _ai_baseline_context(self, finding: dict[str, Any]) -> dict[str, Any] | None:
        rt = self.persistence.runtime
        bl = rt.get("baselines") if isinstance(rt.get("baselines"), dict) else {}
        wid = str(finding.get("watcher_id") or "")
        try:
            if wid == "vitocal_health" and bl.get("ww_profile"):
                hour = _local_now().hour
                fl = ww_floor_for_hour(bl.get("ww_profile"), hour)
                if fl:
                    return {
                        "warmwasser_stunde": hour,
                        "warmwasser_uebliche_untergrenze_c": fl.get("floor_c"),
                        "warmwasser_median_c": fl.get("median_c"),
                        "gelernte_tage": fl.get("days"),
                        "hysterese_k": 5,
                    }
            if wid == "vitocal_cop" and bl.get("cop_model"):
                oda = rt.get("outdoor_day_avg") if isinstance(rt.get("outdoor_day_avg"), dict) else {}
                avg = round(float(oda["sum"]) / int(oda["n"]), 1) if oda.get("n") else None
                exp = cop_expected(bl.get("cop_model"), avg)
                if exp:
                    return {
                        "cop_erwartet": exp.get("expected"),
                        "cop_untergrenze": exp.get("low_limit"),
                        "aussentemperatur_tagesmittel_c": exp.get("outdoor_c"),
                        "gelernte_tage": exp.get("n"),
                    }
        except Exception:  # noqa: BLE001
            return None
        return None

    async def judge_finding_ai(
        self, finding: dict[str, Any], *, push_id: str | None = None, force: bool = False
    ) -> dict[str, Any]:
        """Ask Gemini for a verdict on one warning. Shadow mode: result is only logged."""
        rt = self.persistence.runtime
        cfg = self.persistence.config
        now_l = _local_now()
        today = now_l.strftime("%Y-%m-%d")
        fp = finding_fingerprint(finding)
        model = str(cfg.get("ai_judge_model") or AI_JUDGE_DEFAULT_MODEL)
        rec: dict[str, Any] = {
            "id": hashlib.sha1(f"{time.time_ns()}|{fp}".encode("utf-8")).hexdigest()[:10],
            "ts": utc_now_iso(),
            "local": now_l.strftime("%d.%m. %H:%M"),
            "fingerprint": fp,
            "watcher_id": str(finding.get("watcher_id") or ""),
            "finding_id": str(finding.get("id") or finding.get("watcher_id") or ""),
            "title": str(finding.get("title") or ""),
            "severity": finding.get("severity"),
            "push_id": push_id,
            "mode": "shadow",
            "model": model,
            "verdict": None,
            "confidence": None,
            "reason": "",
            "cached": False,
            "error": None,
            "latency_ms": None,
        }
        if not finding_is_ai_eligible(finding):
            rec["error"] = "Nicht KI-geeignet (kritisch/Sicherheit) – nur feste Regel"
            return rec
        if not self.gemini_api_key:
            rec["error"] = "Kein Gemini-API-Key konfiguriert"
            return rec

        hit = None if force else cached_verdict(rt, fp, now_l.timestamp())
        if hit is not None:
            rec.update(
                {
                    "verdict": hit.get("verdict"),
                    "confidence": hit.get("confidence"),
                    "reason": hit.get("reason") or "",
                    "cached": True,
                    "model": hit.get("model") or model,
                }
            )
        else:
            limit = int(cfg.get("ai_judge_daily_limit", AI_JUDGE_DEFAULT_DAILY_LIMIT) or 0)
            if calls_today(rt, today) >= limit:
                rec["error"] = f"Tageslimit erreicht ({limit} KI-Abfragen) – Algorithmus entscheidet"
            else:
                facts = build_ai_judge_facts(
                    finding,
                    runtime=rt,
                    event_log=self.persistence.event_log,
                    now_local=now_l,
                    baseline_context=self._ai_baseline_context(finding),
                )
                rec["_called"] = True
                t0 = time.monotonic()
                try:
                    resp = await asyncio.wait_for(
                        _gemini_generate_content(
                            build_ai_judge_payload(facts),
                            api_key=self.gemini_api_key,
                            model=model,
                            timeout=AI_JUDGE_TIMEOUT_S,
                            purpose="Hausmeister KI-Richter",
                        ),
                        timeout=AI_JUDGE_TIMEOUT_S + 2,
                    )
                except Exception:  # noqa: BLE001 – incl. TimeoutError: fail-safe
                    resp = None
                rec["latency_ms"] = int((time.monotonic() - t0) * 1000)
                verdict = parse_ai_verdict(resp) if resp is not None else None
                if verdict is None:
                    rec["error"] = (
                        "KI nicht erreichbar – Algorithmus entscheidet"
                        if resp is None
                        else "KI-Antwort ungültig – Algorithmus entscheidet"
                    )
                else:
                    rec.update(verdict)

        # Write phase under the engine lock: run_check replaces runtime with a deep copy,
        # so mutating the old dict concurrently would silently lose the verdict.
        async with self._lock:
            rt = self.persistence.runtime
            if rec.pop("_called", False):
                bump_calls(rt, today)
            log = rt.setdefault("ai_judgments", [])
            if not isinstance(log, list):
                log = rt["ai_judgments"] = []
            log.insert(0, rec)
            rt["ai_judgments"] = prune_ai_judgments(log)
            if push_id:
                for p in rt.get("push_log") or []:
                    if isinstance(p, dict) and p.get("id") == push_id:
                        p["ai"] = {
                            "verdict": rec["verdict"],
                            "reason": rec["reason"],
                            "error": rec["error"],
                        }
                        break
            if not rec["cached"]:
                label = AI_JUDGE_VERDICT_LABELS.get(str(rec["verdict"]), "Kein Urteil")
                self.append_event(
                    "ai",
                    f"KI (Schatten): {label}",
                    f"{rec['title']} – {rec['reason'] or rec['error'] or ''}".strip(" –"),
                    severity="info",
                )
            try:
                self.persistence.save_sync()
            except Exception:  # noqa: BLE001
                pass
        return rec

    async def generate_daily_report(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        send_push: bool = False,
        ha_states: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Generate (optionally Gemini-polished) daily briefing report, save to 14-day history & push."""
        sess = session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            eval_res = self.latest_eval
            if not eval_res.get("checked_at"):
                eval_res = await self.run_check(session=sess, allow_actions=False, ha_states=ha_states)
            devices = await self.device_store.list_devices()
            states = state_map_from(ha_states)
            if not states and getattr(self.ha_client, "enabled", False):
                states = state_map_from(await self.ha_client.fetch_all_states(sess, timeout=6.0))
            now_local = _local_now()
            today_str = now_local.strftime("%Y-%m-%d")

            rec_today = 0
            if self.recorder is not None:
                try:
                    recs = self.recorder.list_recordings()
                    if inspect.isawaitable(recs):
                        recs = await recs
                    for r in recs or ():
                        if str(r.get("created_at") or "").startswith(today_str):
                            rec_today += 1
                except Exception:  # noqa: BLE001
                    pass
            events_today = [
                e for e in self.persistence.event_log if str(e.get("ts") or "").startswith(today_str)
            ]
            report = _build_deterministic_report(
                now_local=now_local,
                eval_res=eval_res,
                devices=devices,
                ha_states=states,
                recordings_today=rec_today,
                events_today=events_today,
            )

            # Optional Gemini briefing polish (strictly factual from report["kpis"] & alerts)
            if self.persistence.config.get("gemini_briefing_enabled", True) and self.gemini_api_key:
                facts = {
                    "datum": report["label"],
                    "kpis": report["kpis"],
                    "hinweise": report["alerts"],
                }
                prompt = (
                    "Du bist der präzise, freundliche Smartphone-Hausmeister für Offline Home Control.\n"
                    "Fasse ausschließlich die folgenden gemessenen Tages-Fakten in 3–4 kurzen, gut lesbaren Sätzen auf Deutsch zusammen.\n"
                    "Erfinde KEINE Zahlen oder Geräte dazu. Nenne direkt, ob alles in Ordnung ist oder worauf geachtet werden sollte (inkl. offener Hinweise zu Garagentoren, Rauchmeldern, Updates oder Home Assistant, falls vorhanden).\n"
                    "Wichtig: pv_day_kwh ist der reine PV-Solarertrag heute (0.0 nachts/vor Sonnenaufgang ist normal – behaupte bei 0.0 NICHT, dass die PV-Anlage etwas beigesteuert hat). byd_discharge_day_kwh/byd_charge_day_kwh sind Speicher-Entladung/-Ladung heute und getrennt vom PV-Ertrag zu behandeln.\n\n"
                    f"Fakten: {json.dumps(facts, ensure_ascii=False)}"
                )
                ai_resp = await _gemini_generate_content(
                    {
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.25, "maxOutputTokens": 260},
                    },
                    api_key=self.gemini_api_key,
                    model=self.gemini_model,
                    timeout=12.0,
                    purpose="Hausmeister Tagesbericht",
                )
                try:
                    if isinstance(ai_resp, dict):
                        ai_text = str(ai_resp["candidates"][0]["content"]["parts"][0]["text"]).strip()
                        if ai_text:
                            report["text"] = ai_text
                            report["source"] = "gemini"
                except Exception:  # noqa: BLE001
                    pass

            self.persistence.daily_reports.insert(0, report)
            del self.persistence.daily_reports[14:]
            self.persistence.runtime["last_report_date"] = today_str
            self.append_event("report", "Tagesbericht erstellt", f"Stand {report['label']} ({report['source']})", severity="info")
            self.persistence.save_sync()
            await self._upsert_virtual_tile(eval_res)

            if send_push:
                await self.send_push(
                    sess,
                    title=f"🧑‍🔧 Hausmeister-Bericht ({now_local.strftime('%d.%m.')})",
                    message=report["text"][:420],
                    tag="hausmeister_daily_report",
                    watcher_id="daily_report",
                )
            return report
        finally:
            if owns:
                await sess.close()

    async def _run_check_locked(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        allow_actions: bool = True,
        ha_states: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
        shelly_firmware: dict[str, Any] | None = None,
        energy: dict[str, Any] | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        sess = session
        owns = False
        if sess is None or sess.closed:
            sess = aiohttp.ClientSession()
            owns = True
        try:
            if shelly_firmware is not None:
                self._last_shelly_firmware = shelly_firmware
            if energy is not None:
                self._last_energy = energy
            fw_in = shelly_firmware if shelly_firmware is not None else self._last_shelly_firmware
            en_in = energy if energy is not None else self._last_energy

            states = ha_states
            if states is None and getattr(self.ha_client, "enabled", False):
                states = await self.ha_client.fetch_all_states(sess, timeout=6.0)
            states_map = _state_map_from(states)
            devices = await self.device_store.list_devices()
            self._last_indicator_catalog = build_presence_indicator_catalog(devices, states_map)
            await self.refresh_baselines()

            eval_res = evaluate_caretaker_snapshot(
                config=self.persistence.config,
                runtime_state=self.persistence.runtime,
                devices=devices,
                ha_states=states_map,
                shelly_firmware=fw_in,
                energy=en_in,
                last_garage_recording_ts=await self._get_last_garage_recording_ts(),
                now_utc=now_utc,
            )
            self.persistence.runtime = eval_res["next_runtime"]
            self.latest_eval = {
                k: v for k, v in eval_res.items() if k not in ("pending_actions", "next_runtime")
            }

            if allow_actions and self.persistence.config.get("enabled", True):
                await self._execute_actions(sess, eval_res, states_map)
                await self._dispatch_notifications(sess, eval_res)

            # Daily report schedule check (once per local day after daily_report_time)
            if (
                allow_actions
                and self.persistence.config.get("enabled", True)
                and self.persistence.config.get("daily_report_enabled", True)
            ):
                now_l = _local_now(now_utc)
                today = now_l.strftime("%Y-%m-%d")
                rh, rm = _parse_hhmm(self.persistence.config.get("daily_report_time"), (20, 0))
                if (now_l.hour * 60 + now_l.minute) >= (rh * 60 + rm) and self.persistence.runtime.get("last_report_date") != today:
                    await self.generate_daily_report(
                        session=sess, send_push=True, ha_states=states_map
                    )

            self.persistence.save_sync()
            await self._upsert_virtual_tile(self.latest_eval)
            return self.latest_eval
        finally:
            if owns:
                await sess.close()

    async def refresh_baselines(self, *, force: bool = False) -> dict[str, Any]:
        """Stufe 2: learn 30-day WW hour profile & COP-vs-outdoor model from HA recorder statistics.

        Cached in runtime (refreshed every 6 h, retry after 30 min on failure). Never raises.
        """
        rt = self.persistence.runtime
        bl = rt.get("baselines") if isinstance(rt.get("baselines"), dict) else {}
        fetch = getattr(self.ha_client, "fetch_statistics", None)
        if not getattr(self.ha_client, "enabled", False) or fetch is None:
            return bl
        now_ts = time.time()
        last_ok = _parse_iso_ts(bl.get("refreshed_at"))
        last_try = _parse_iso_ts(bl.get("attempted_at"))
        if not force:
            if last_ok is not None and (now_ts - last_ok) < BASELINE_REFRESH_S:
                return bl
            if last_try is not None and (now_ts - last_try) < BASELINE_RETRY_S:
                return bl
        new_bl = dict(bl)
        new_bl["attempted_at"] = utc_now_iso()
        try:
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=BASELINE_DAYS)
            hourly = await fetch([WW_STAT_ID], start=start, end=end, period="hour", types=["min", "mean"])
            daily = await fetch(
                [HEAT_DAY_STAT_ID, ELEC_DAY_STAT_ID, OUTDOOR_STAT_ID],
                start=start,
                end=end,
                period="day",
                types=["change", "mean"],
            )
            if hourly is None and daily is None:
                raise RuntimeError("HA-Recorder-Statistiken nicht erreichbar")
            ww_prof = build_ww_hour_profile((hourly or {}).get(WW_STAT_ID) or [], _local_now().tzinfo)
            cop_p = ((self.persistence.config.get("watchers") or {}).get("vitocal_cop") or {}).get("params") or {}
            cop_model = build_cop_model(
                (daily or {}).get(HEAT_DAY_STAT_ID) or [],
                (daily or {}).get(ELEC_DAY_STAT_ID) or [],
                (daily or {}).get(OUTDOOR_STAT_ID) or [],
                _local_now().tzinfo,
                today=_local_now().date(),
                min_heat_kwh=float(cop_p.get("min_heat_kwh", 5.0) or 5.0),
            )
            new_bl.update(
                {
                    "refreshed_at": utc_now_iso(),
                    "ww_profile": ww_prof,
                    "cop_model": cop_model,
                    "error": None,
                }
            )
            if not bl.get("refreshed_at"):
                self.append_event(
                    "info",
                    "Normalwerte gelernt",
                    (
                        f"WW-Stundenprofil: {ww_prof['days'] if ww_prof else 0} Tage · "
                        f"COP-Modell: {cop_model['n'] if cop_model else 0} Tage"
                    ),
                )
        except Exception as exc:  # noqa: BLE001
            logger.info("Hausmeister-Baselines konnten nicht aktualisiert werden: %s", exc)
            new_bl["error"] = str(exc)[:200]
        rt["baselines"] = new_bl
        return new_bl

    async def run_check(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        allow_actions: bool = True,
        ha_states: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
        shelly_firmware: dict[str, Any] | None = None,
        energy: dict[str, Any] | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Run a full Caretaker evaluation pass, apply safe actions/pushes & update tile."""
        async with self._lock:
            return await self._run_check_locked(
                session=session,
                allow_actions=allow_actions,
                ha_states=ha_states,
                shelly_firmware=shelly_firmware,
                energy=energy,
                now_utc=now_utc,
            )

    async def suppress_finding(
        self,
        finding_id: str,
        *,
        mode: str,
        hours: int = 24,
        ha_states: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
        shelly_firmware: dict[str, Any] | None = None,
        energy: dict[str, Any] | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Mute, ignore until resolved, or archive a currently active finding under safety guardrails."""
        fid = str(finding_id or "").strip()
        if not fid:
            raise ValueError("finding_id darf nicht leer sein")
        m = str(mode or "").strip()
        if m not in SUPPRESSION_MODES:
            raise ValueError("Ungültiger Modus (erlaubt: mute_24h, until_resolved, archive)")

        dt = now_utc or datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)

        async with self._lock:
            if not self.latest_eval.get("checked_at"):
                await self._run_check_locked(
                    allow_actions=False,
                    ha_states=ha_states,
                    shelly_firmware=shelly_firmware,
                    energy=energy,
                    now_utc=dt,
                )

            cur_findings = self.latest_eval.get("findings") or []
            target = next((f for f in cur_findings if str(f.get("id") or "") == fid), None)
            if target is None:
                target = next(
                    (
                        f
                        for f in cur_findings
                        if str(f.get("watcher_id") or "") == fid and f.get("severity") != "ok"
                    ),
                    None,
                )
            if target is None:
                raise ValueError(f"Aktiver Hinweis ‚{fid}‘ nicht gefunden")

            block_reason = _suppression_block_reason(target, m)
            if block_reason:
                raise ValueError(block_reason)

            target_id = str(target.get("id") or target.get("watcher_id") or fid)
            wid = str(target.get("watcher_id") or target_id)
            h = max(1, min(168, int(hours or 24)))
            expires_at = (dt + timedelta(hours=h)).isoformat(timespec="seconds") if m == "mute_24h" else None
            dom = str(target.get("domain") or "infra")

            sup_map = self.persistence.runtime.setdefault("suppressed_findings", {})
            if not isinstance(sup_map, dict):
                sup_map = {}
                self.persistence.runtime["suppressed_findings"] = sup_map

            sup_map[target_id] = {
                "finding_id": target_id,
                "watcher_id": wid,
                "title": str(target.get("title") or wid),
                "domain": dom,
                "domain_label": str(target.get("domain_label") or DOMAIN_LABELS.get(dom, "Hausmeister")),
                "severity": str(target.get("severity") or "warning"),
                "message": str(target.get("message") or ""),
                "device_id": target.get("device_id"),
                "mode": m,
                "fingerprint": _finding_fingerprint(target),
                "created_at": dt.isoformat(timespec="seconds"),
                "expires_at": expires_at,
            }
            mode_txt = {
                "mute_24h": f"für {h} Std. stummgeschaltet",
                "until_resolved": "ignoriert (bis behoben)",
                "archive": "archiviert",
            }[m]
            self.append_event(
                "suppress",
                str(target.get("title") or target_id),
                f"Hinweis {mode_txt}: {target.get('message') or ''}",
                severity="info",
            )
            return await self._run_check_locked(
                allow_actions=False,
                ha_states=ha_states,
                shelly_firmware=shelly_firmware,
                energy=energy,
                now_utc=dt,
            )

    async def unsuppress_finding(
        self,
        finding_id: str,
        *,
        ha_states: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
        shelly_firmware: dict[str, Any] | None = None,
        energy: dict[str, Any] | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Re-activate a muted/ignored/archived finding (or delete a stale archive entry)."""
        fid = str(finding_id or "").strip()
        if not fid:
            raise ValueError("finding_id darf nicht leer sein")
        async with self._lock:
            sup_map = self.persistence.runtime.setdefault("suppressed_findings", {})
            removed = sup_map.pop(fid, None) if isinstance(sup_map, dict) else None
            if isinstance(removed, dict):
                self.append_event(
                    "unsuppress",
                    str(removed.get("title") or fid),
                    f"Stummschaltung/Archivierung aufgehoben: {removed.get('message') or ''}",
                    severity="info",
                )
            return await self._run_check_locked(
                allow_actions=False,
                ha_states=ha_states,
                shelly_firmware=shelly_firmware,
                energy=energy,
                now_utc=now_utc,
            )

    async def stop_background_tasks(self) -> None:
        for t in list(self._verify_tasks):
            if not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
                except Exception:  # noqa: BLE001
                    pass
        self._verify_tasks.clear()
        for t in list(self._ai_tasks):
            if not t.done():
                t.cancel()
        self._ai_tasks.clear()
