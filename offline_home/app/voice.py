"""Hybrid German voice/text command engine: 100% offline parser + optional Gemini Flash fallback."""

from __future__ import annotations

import base64
import difflib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Literal

import aiohttp

from .help_registry import build_ai_help_index, search_help_offline
from .storage import Device

logger = logging.getLogger(__name__)

VoiceIntent = Literal["switch", "query", "unknown"]
SwitchAction = Literal["on", "off", "toggle"]

_OFF_RE = re.compile(
    r"\b(aus|ausschalten|ausmachen|abschalten|abstellen|deaktivieren|stopp|stoppen|beenden|dunkel|"
    r"schlie(?:ß|ss)e\w*|zumachen|runter|runterfahren|"
    r"schalte\w*\s+.*\s+aus|mach\w*\s+.*\s+(?:aus|zu))\b",
    re.IGNORECASE,
)
_ON_RE = re.compile(
    r"\b(an|ein|einschalten|anmachen|anschalten|aktivieren|starten|hell|"
    r"(?:ö|oe)ffne\w*|aufmachen|hoch|hochfahren|"
    r"schalte\w*\s+.*\s+(?:an|ein)|mach\w*\s+.*\s+(?:an|auf))\b",
    re.IGNORECASE,
)
_TOGGLE_RE = re.compile(r"\b(umschalten|toggle|wechseln|umlegen)\b", re.IGNORECASE)

_LIGHT_QUERY_RE = re.compile(
    r"\b(licht|lichter|lampe|lampen|beleuchtung|spot|spots|leuchte|leuchten)\b",
    re.IGNORECASE,
)
_DEVICE_LIGHT_HINT_RE = re.compile(
    r"(licht|lampe|spot|decke|stehlampe|leuchte|led|streifen|beleuchtung|govee|flur|bar|theke|außenlicht|aussenlicht|wandlampe|nachttisch)",
    re.IGNORECASE,
)
_ENERGY_QUERY_RE = re.compile(
    r"\b(pv|solar|fronius|photovoltaik|einspeisung|netzbezug|akku|batterie|stromerzeugung|erzeugt|produziert|wattpilot|energie)\b",
    re.IGNORECASE,
)
_TEMP_QUERY_RE = re.compile(
    r"\b(wie\s+(?:warm|kalt)|temperatur|au(?:ß|ss)entemperatur|luftfeucht\w*|feuchtigkeit|grad\s+(?:ist|sind|hat|haben))\b",
    re.IGNORECASE,
)
_STATUS_QUERY_RE = re.compile(
    r"\b(was ist|welche|wieviel|wie viel|status|aktiv|eingeschaltet|laufen|verbrauch|leistung)\b",
    re.IGNORECASE,
)
_HELP_QUERY_RE = re.compile(
    r"\b(wie\s+funktioniert|wie\s+funktionieren|erkl(?:ä|ae)r\w*|hilfe\b|handbuch|anleitung|wozu\s+(?:ist|dient)|was\s+macht\s+(?:der|die|das)|was\s+bedeutet)\b",
    re.IGNORECASE,
)
_GARAGE_QUERY_RE = re.compile(r"\b(garagentor\w*|tore|tor\s*[12])\b", re.IGNORECASE)
_SMOKE_QUERY_RE = re.compile(r"\b(rauchmelder\w*|feuermelder\w*)\b", re.IGNORECASE)
_HA_SYSTEM_QUERY_RE = re.compile(
    r"\b(home\s*assistant|ha\s*server|cpu\s*temp\w*|datenbankgr(?:ö|oe)(?:ß|ss)e|systemstatus)\b",
    re.IGNORECASE,
)
_HA_SECURITY_QUERY_RE = re.compile(
    r"\b(login[\s-]?versuch\w*|ip[\s-]?ban\w*|gesperrte\s+ip\w*|ip[\s-]?sperre\w*|scanner[\s-]?meld\w*|login[\s-]?abwehr)\b",
    re.IGNORECASE,
)
_CARETAKER_QUERY_RE = re.compile(r"\b(hausmeister|anwesenheit|warnungen|befunde)\b", re.IGNORECASE)
_NOTSTROM_QUERY_RE = re.compile(
    r"\b(notstrom\w*|ersatzstrom\w*|stromausfall|blackout|backup[\s-]?mode)\b",
    re.IGNORECASE,
)
_SWITCH_IMPERATIVE_RE = re.compile(
    r"\b((?:ö|oe)ffne\w*|aufmachen|schlie(?:ß|ss)e\w*|zumachen|schalte\w*|mach\w*\s+.*\s+(?:an|aus|auf|zu)|einschalten|ausschalten|starte\w*|stopp\w*)\b",
    re.IGNORECASE,
)
_GLOBAL_RE = re.compile(
    r"\b(alles|alle geräte|alle geraete|alle lichter|alle lampen|überall|ueberall|ganzes haus|komplett)\b",
    re.IGNORECASE,
)
_FAVORITES_RE = re.compile(r"\b(favorit|favoriten)\b", re.IGNORECASE)
_EXCLUSION_RE = re.compile(r"\b(?:außer|ausser|ohne)\s+(.+)$", re.IGNORECASE)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "schalte",
        "schalt",
        "mach",
        "mache",
        "bitte",
        "mal",
        "die",
        "der",
        "das",
        "den",
        "dem",
        "des",
        "ein",
        "eine",
        "einen",
        "im",
        "in",
        "auf",
        "am",
        "an",
        "aus",
        "und",
        "oder",
        "alle",
        "alles",
        "bitte",
        "einschalten",
        "ausschalten",
        "anmachen",
        "ausmachen",
        "abschalten",
        "anschalten",
        "umschalten",
        "toggle",
        "licht",
        "lichter",
        "lampe",
        "lampen",
        "beleuchtung",
        "gerät",
        "geräte",
        "geraet",
        "geraete",
        "meine",
        "mein",
        "jetzt",
        "sofort",
        "wieder",
        "noch",
        "bitte",
    }
)


def _normalize(text: str) -> str:
    """Normalize German text for accent/umlaut-tolerant token matching."""
    low = (text or "").lower().strip()
    low = (
        low.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )
    low = re.sub(r"[^a-z0-9\s]", " ", low)
    return " ".join(low.split())


def _is_switchable(dev: Device) -> bool:
    return dev.type in ("shelly_gen1", "shelly_gen2", "govee_lan", "ha_entity")


def _format_watts_de(watts: float | None) -> str:
    if watts is None:
        return "0 W"
    if abs(watts) >= 1000:
        return f"{watts / 1000:.2f}".replace(".", ",") + " kW"
    if abs(watts) < 10 and watts != 0:
        return f"{watts:.1f}".replace(".", ",") + " W"
    return f"{round(watts)} W"


@dataclass
class PlannedAction:
    """Single switch or rich control action planned by the voice engine."""

    device_id: str
    device_name: str
    room: str
    on: bool | None  # True=ON, False=OFF, None=toggle
    safety_mode: str = "normal"
    control: dict[str, Any] | None = None


@dataclass
class VoicePlan:
    """Structured result of offline or Gemini command interpretation."""

    intent: VoiceIntent
    source: Literal["offline", "gemini"] = "offline"
    reply: str = ""
    actions: list[PlannedAction] = field(default_factory=list)
    skipped_readonly: list[str] = field(default_factory=list)
    require_confirm: bool = False


_COLOR_PRESETS_DE: dict[str, tuple[str, Any]] = {
    "rot": ("rgb", [255, 30, 30]),
    "gruen": ("rgb", [20, 230, 60]),
    "blau": ("rgb", [20, 100, 255]),
    "gelb": ("rgb", [255, 215, 0]),
    "orange": ("rgb", [255, 115, 0]),
    "lila": ("rgb", [165, 45, 255]),
    "violett": ("rgb", [150, 40, 255]),
    "pink": ("rgb", [255, 45, 150]),
    "rosa": ("rgb", [255, 105, 180]),
    "tuerkis": ("rgb", [0, 225, 225]),
    "cyan": ("rgb", [0, 225, 225]),
    "warmweiss": ("ct", 2700),
    "neutralweiss": ("ct", 4000),
    "kaltweiss": ("ct", 6000),
    "tageslicht": ("ct", 6000),
    "weiss": ("ct", 4000),
}
_BRIGHTNESS_RE = re.compile(r"\b(\d{1,3})\s*(?:%|prozent)\b", re.IGNORECASE)
_TIMER_RE = re.compile(
    r"\b(?:f[uü]r\s+)?(\d{1,3})\s*(minuten?|min\.?|stunden?|std\.?|sekunden?|sek\.?)\b",
    re.IGNORECASE,
)
_TEMP_RE = re.compile(r"\b(\d{1,2}(?:[.,]\d)?)\s*(?:grad|°\s*c?)\b", re.IGNORECASE)
_GUEST_WIFI_RE = re.compile(r"\b(gast[\s-]?wlan|gastzugang|guest[\s-]?wifi)\b", re.IGNORECASE)
_WW_BOOST_RE = re.compile(
    r"\b(warmwasser.*(?:boost|auflad|einmalig)|(?:boost|einmalig\w*\s+auflad\w*).*warmwasser)\b",
    re.IGNORECASE,
)
_WALLBOX_RE = re.compile(r"\b(wattpilot|wallbox|ladestation|e-?auto\s+laden)\b", re.IGNORECASE)


def _detect_action(text: str) -> SwitchAction | None:
    if _TOGGLE_RE.search(text):
        return "toggle"
    # Check "off" before "on" because German "aus" can coexist with "schalte ... an/aus"
    off_match = list(_OFF_RE.finditer(text))
    on_match = list(_ON_RE.finditer(text))
    if off_match and not on_match:
        return "off"
    if on_match and not off_match:
        return "on"
    if off_match and on_match:
        # Take whichever action keyword appears last in the sentence (e.g. "Mach das Licht im Flur aus")
        return "off" if off_match[-1].end() >= on_match[-1].end() else "on"
    return None


def _match_rooms(query_norm: str, query_tokens: set[str], devices: list[Device]) -> list[str]:
    """Find all rooms referenced by the utterance (supports partial stems like 'keller' -> Kellerbar, Partykeller)."""
    rooms = sorted({d.room.strip() for d in devices if d.visible and d.room and d.room.strip()})
    if not rooms:
        return []

    exact_matches: list[str] = []
    partial_matches: list[str] = []

    for room in rooms:
        r_norm = _normalize(room)
        if not r_norm:
            continue
        r_tokens = set(r_norm.split())
        # Full room name appears in utterance (e.g., "partykeller", "flur eg", "wohnzimmer")
        if re.search(rf"\b{re.escape(r_norm)}\b", query_norm):
            exact_matches.append(room)
            continue
        # Any significant query token is a substring/stem of a room name (e.g., "keller" -> "kellerbar", "partykeller")
        for tok in query_tokens:
            if len(tok) < 4:
                continue
            if tok in r_norm or any(rt.startswith(tok) or tok.startswith(rt) for rt in r_tokens if len(rt) >= 4):
                partial_matches.append(room)
                break

    if exact_matches:
        return exact_matches
    if partial_matches:
        return partial_matches

    # Fuzzy fallback against room names
    norm_to_room = {_normalize(r): r for r in rooms}
    for tok in query_tokens:
        if len(tok) < 4:
            continue
        close = difflib.get_close_matches(tok, list(norm_to_room.keys()), n=1, cutoff=0.82)
        if close:
            return [norm_to_room[close[0]]]
    return []


def _extract_digits(norm_text: str) -> set[str]:
    return set(re.findall(r"\d+", norm_text))


def _match_devices_by_name(
    query_norm: str,
    query_tokens: set[str],
    candidates: list[Device],
) -> list[Device]:
    """Match specific devices by exact/compact substring, digit-aware token overlap, or fuzzy similarity."""
    if not query_tokens and not query_norm:
        return []

    query_compact = query_norm.replace(" ", "")
    query_digits = _extract_digits(query_norm)
    scored: list[tuple[float, Device]] = []

    for dev in candidates:
        d_norm = _normalize(dev.name)
        if not d_norm:
            continue
        d_compact = d_norm.replace(" ", "")
        d_digits = _extract_digits(d_norm)
        d_tokens = [t for t in d_norm.split() if len(t) >= 3 or t.isdigit()]
        score = 0.0

        if d_norm in query_norm or (len(d_compact) >= 4 and d_compact in query_compact):
            score = 1.0
        else:
            matched_tokens = 0
            for qt in query_tokens:
                if len(qt) < 3 and not qt.isdigit():
                    continue
                if qt.isdigit():
                    if qt in d_digits:
                        matched_tokens += 1
                elif qt in d_norm or qt in d_compact:
                    matched_tokens += 1
                elif d_tokens and difflib.get_close_matches(qt, d_tokens, n=1, cutoff=0.82):
                    matched_tokens += 1
            if matched_tokens > 0:
                score = matched_tokens / max(len(d_tokens), 1)
                if matched_tokens == len(query_tokens):
                    score = max(score, 0.85)

        # Avoid confusing "Garagentor 2" with "Garagentor 1" when numbers explicitly differ
        if score > 0 and query_digits and d_digits and not (query_digits & d_digits):
            score *= 0.45

        if score >= 0.5:
            scored.append((score, dev))

    if not scored:
        return []
    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_score = scored[0][0]
    return [dev for sc, dev in scored if sc >= top_score - 0.15]


def _answer_temperature_query(text: str, devices: list[Device]) -> VoicePlan:
    norm = _normalize(text)
    parts: list[str] = []

    wants_outdoor = any(k in norm for k in ("draussen", "aussen", "draussen", "wetter"))
    wants_ww = "warmwasser" in norm
    tokens = {t for t in norm.split() if t not in _STOPWORDS and len(t) >= 3}

    if wants_outdoor:
        for d in devices:
            if d.visible and isinstance(d.extra.get("outdoor_temp"), (int, float)):
                val = f"{float(d.extra['outdoor_temp']):.1f}".replace(".", ",")
                parts.append(f"Außentemperatur: {val} °C")
                break

    if wants_ww:
        for d in devices:
            if d.visible and isinstance(d.extra.get("ww_current_temp"), (int, float)):
                val = f"{float(d.extra['ww_current_temp']):.0f}"
                tgt = d.extra.get("ww_target_temp")
                suffix = f" (Ziel {float(tgt):.0f} °C)" if isinstance(tgt, (int, float)) else ""
                parts.append(f"Warmwasser: {val} °C{suffix}")
                break

    # Room / device specific temperature & humidity sensors
    if not parts:
        matched_rooms = _match_rooms(norm, tokens, devices)
        room_set = set(matched_rooms)
        for d in devices:
            if not d.visible:
                continue
            if room_set and d.room.strip() not in room_set:
                continue
            ex = d.extra or {}
            if isinstance(ex.get("sensor_temp_c"), (int, float)):
                t_val = f"{float(ex['sensor_temp_c']):.1f}".replace(".", ",")
                hum = ex.get("sensor_humidity_pct")
                h_str = f" · {float(hum):.0f} % Luftfeuchte" if isinstance(hum, (int, float)) else ""
                label = d.room or d.name
                parts.append(f"{label} ({d.name}): {t_val} °C{h_str}")
            elif isinstance(ex.get("current_temp"), (int, float)):
                t_val = f"{float(ex['current_temp']):.1f}".replace(".", ",")
                label = d.room or d.name
                parts.append(f"{label}: {t_val} °C")

        if not parts and not room_set:
            for d in devices:
                if d.visible and isinstance((d.extra or {}).get("outdoor_temp"), (int, float)):
                    val = f"{float(d.extra['outdoor_temp']):.1f}".replace(".", ",")
                    parts.append(f"Außen: {val} °C")
                    break

    if parts:
        return VoicePlan(intent="query", source="offline", reply=" · ".join(parts[:5]))
    return VoicePlan(
        intent="unknown",
        source="offline",
        reply="Keine passenden Temperaturdaten gefunden.",
    )


def _answer_energy_query(energy: dict[str, Any] | None, devices: list[Device]) -> VoicePlan:
    if energy:
        parts = [f"PV-Erzeugung: {_format_watts_de(energy.get('pv_w'))}"]
        if energy.get("load_w") is not None:
            parts.append(f"Hausverbrauch: {_format_watts_de(energy.get('load_w'))}")
        grid_w = energy.get("grid_w")
        if grid_w is not None:
            if grid_w < -5:
                parts.append(f"Einspeisung: {_format_watts_de(abs(grid_w))}")
            elif grid_w > 5:
                parts.append(f"Netzbezug: {_format_watts_de(grid_w)}")
            else:
                parts.append("Netz: ausgeglichen")
        soc = energy.get("battery_soc")
        if soc is not None:
            parts.append(f"Akku: {int(round(soc))} %")
        return VoicePlan(intent="query", source="offline", reply=" · ".join(parts))

    fronius = next((d for d in devices if d.type == "fronius" and d.power_w is not None), None)
    if fronius:
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"{fronius.name} erzeugt aktuell {_format_watts_de(fronius.power_w)}.",
        )
    return VoicePlan(
        intent="query",
        source="offline",
        reply="Aktuell liegen noch keine Live-Daten vom Fronius Wechselrichter vor.",
    )


def _answer_help_query(text: str) -> VoicePlan | None:
    hit = search_help_offline(text)
    if not hit:
        return None
    return VoicePlan(intent="query", source="offline", reply=hit["reply"])


def _answer_garage_query(text: str, devices: list[Device]) -> VoicePlan | None:
    doors = [
        d
        for d in devices
        if d.visible
        and (
            (d.extra or {}).get("door_sensor_present")
            or "garagentor" in _normalize(d.name)
        )
    ]
    if not doors:
        return None
    norm = _normalize(text)
    specific = [
        d
        for d in doors
        if ("1" in norm and "1" in d.name) or ("2" in norm and "2" in d.name)
    ]
    targets = specific or doors
    parts: list[str] = []
    for d in targets:
        ex = d.extra or {}
        if ex.get("door_sensor_present"):
            st = "OFFEN" if ex.get("door_open") else "geschlossen"
        else:
            st = "Kontakt unbekannt"
        parts.append(f"{d.name}: {st}")
    return VoicePlan(intent="query", source="offline", reply=" · ".join(parts))


def _answer_smoke_query(devices: list[Device]) -> VoicePlan | None:
    smoke = next((d for d in devices if d.type == "ha_smoke"), None)
    if smoke is None:
        return None
    ex = smoke.extra or {}
    total = int(ex.get("total_count") or len(ex.get("detectors") or []))
    ok_cnt = int(ex.get("ok_count") if ex.get("ok_count") is not None else total)
    alarms = int(ex.get("alarm_count") or 0)
    offline = int(ex.get("offline_count") or 0)
    if alarms > 0:
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Achtung: {alarms} Rauchmelder melden aktuell RAUCHALARM!",
        )
    extra_note = f" ({offline} offline)" if offline > 0 else ""
    return VoicePlan(
        intent="query",
        source="offline",
        reply=f"Rauchmelder: {ok_cnt} von {total} OK{extra_note}, kein Alarm.",
    )


def _answer_ha_system_query(devices: list[Device]) -> VoicePlan | None:
    ha_dev = next((d for d in devices if d.type == "ha_system"), None)
    if ha_dev is None:
        return None
    ex = ha_dev.extra or {}
    parts: list[str] = []
    if ex.get("version"):
        parts.append(f"Home Assistant {ex['version']}")
    else:
        parts.append("Home Assistant")
    if isinstance(ex.get("cpu_percent"), (int, float)):
        parts.append(f"CPU {round(float(ex['cpu_percent']))} %")
    if isinstance(ex.get("memory_percent"), (int, float)):
        parts.append(f"RAM {round(float(ex['memory_percent']))} %")
    if isinstance(ex.get("cpu_temp_c"), (int, float)):
        parts.append(f"Temp {float(ex['cpu_temp_c']):.1f} °C".replace(".", ","))
    if isinstance(ex.get("updates_count"), int):
        parts.append(f"{ex['updates_count']} Updates")
    if isinstance(ex.get("unavailable_count"), int) and ex["unavailable_count"] > 0:
        parts.append(f"{ex['unavailable_count']} nicht verfügbar")
    return VoicePlan(intent="query", source="offline", reply=" · ".join(parts))


def _answer_ha_security_query(devices: list[Device]) -> VoicePlan | None:
    ha_dev = next((d for d in devices if d.type == "ha_system"), None)
    if ha_dev is None:
        return None
    ex = ha_dev.extra or {}
    real_cnt = int(ex.get("real_login_attempts_count") or 0)
    scan_cnt = int(ex.get("scanner_attempts_count") or 0)
    banned_cnt = int(ex.get("banned_ips_count") or 0)
    ip_ban = ex.get("ip_ban_enabled")
    thresh = ex.get("login_attempts_threshold")

    parts: list[str] = []
    if real_cnt > 0:
        parts.append(f"Achtung: {real_cnt} echte Login-Versuche")
    if scan_cnt > 0:
        parts.append(f"{scan_cnt} Bot/Scanner-Anfragen")
    if real_cnt == 0 and scan_cnt == 0:
        parts.append("Keine fehlgeschlagenen Login-Versuche im aktuellen Log")

    if ip_ban is False or (isinstance(thresh, int) and thresh < 1):
        parts.append("IP-Ban ist deaktiviert (Schwelle -1)")
    elif ip_ban is True and isinstance(thresh, int) and thresh >= 1:
        parts.append(f"IP-Ban aktiv (ab {thresh} Fehlversuchen)")
    elif ip_ban is True:
        parts.append("IP-Ban aktiv")

    parts.append(f"{banned_cnt} gesperrte IP{'s' if banned_cnt != 1 else ''}")
    return VoicePlan(intent="query", source="offline", reply="HA-Sicherheit: " + " · ".join(parts) + ".")


def _answer_notstrom_query(
    devices: list[Device],
    energy: dict[str, Any] | None = None,
) -> VoicePlan:
    ct = next((d for d in devices if d.type == "ha_caretaker"), None)
    ex = (ct.extra or {}) if ct else {}
    ns_state = str(ex.get("notstrom_state") or "NORMAL")
    ns_stage = ex.get("notstrom_stage")
    ns_label = str(ex.get("notstrom_stage_label") or "").strip()
    backup_flag = bool((energy or {}).get("backup_mode"))
    soc = (energy or {}).get("battery_soc")
    soc_part = f" · BYD-Akku {int(round(float(soc)))} %" if isinstance(soc, (int, float)) else ""

    if ns_state == "NOTSTROM_AKTIV" or backup_flag:
        stage_part = f" (Stufe {ns_stage}: {ns_label})" if ns_stage is not None and ns_label else ""
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Achtung: Notstrom ist AKTIV{stage_part}{soc_part}.",
        )
    if ns_state == "UMSCHALTUNG":
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Achtung: Netzausfall erkannt — GEN24 schaltet gerade auf Ersatzstrom um{soc_part}.",
        )
    if ns_state == "RUECKKEHR_HYSTERESE":
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Netz ist wieder da — Notstrom-Prozedur prüft 5 Min. Stabilität vor dem Rücksetzen{soc_part}.",
        )
    if ns_state == "WIEDERHERSTELLUNG":
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Netz wieder stabil — Vitocal wird gerade auf Normalbetrieb zurückgesetzt{soc_part}.",
        )
    return VoicePlan(
        intent="query",
        source="offline",
        reply=f"Kein Notstrom aktiv — normaler Netzbetrieb{soc_part}.",
    )


def _answer_caretaker_query(devices: list[Device]) -> VoicePlan | None:
    ct = next((d for d in devices if d.type == "ha_caretaker"), None)
    if ct is None:
        return None
    ex = ct.extra or {}
    if ex.get("enabled") is False:
        return VoicePlan(
            intent="query",
            source="offline",
            reply="Der Smartphone-Hausmeister ist aktuell pausiert.",
        )
    summary = str(ex.get("summary") or "").strip()
    sev = str(ex.get("overall_severity") or "ok")
    ns_state = str(ex.get("notstrom_state") or "NORMAL")
    ns_note = f" · Notstrom: {ns_state}" if ns_state != "NORMAL" else ""
    if summary:
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Hausmeister ({sev}): {summary}{ns_note}",
        )
    return VoicePlan(
        intent="query",
        source="offline",
        reply=f"Hausmeister ist aktiv, aktuell keine offenen Warnungen{ns_note}.",
    )


def _answer_status_query(text: str, devices: list[Device]) -> VoicePlan:
    visible_switchables = [d for d in devices if d.visible and _is_switchable(d)]
    active = [d for d in visible_switchables if d.online and d.is_on is True]

    if _LIGHT_QUERY_RE.search(text):
        active_lights = [d for d in active if _DEVICE_LIGHT_HINT_RE.search(d.name)]
        if active_lights:
            active = active_lights

    if not active:
        return VoicePlan(
            intent="query",
            source="offline",
            reply="Aktuell ist kein schaltbares Gerät eingeschaltet.",
        )

    total_w = sum(d.power_w or 0.0 for d in active)
    names = ", ".join(d.name for d in active[:6])
    extra = f" und {len(active) - 6} weitere" if len(active) > 6 else ""
    power_part = f" ({_format_watts_de(total_w)})" if total_w > 0.2 else ""
    return VoicePlan(
        intent="query",
        source="offline",
        reply=f"Aktiv ({len(active)}){power_part}: {names}{extra}.",
    )


def parse_voice_command_offline(
    text: str,
    devices: list[Device],
    *,
    energy: dict[str, Any] | None = None,
) -> VoicePlan:
    """Parse a German natural-language smart-home command 100% locally without internet."""
    raw = (text or "").strip()
    if not raw:
        return VoicePlan(intent="unknown", source="offline", reply="Bitte gib einen Befehl ein.")

    # 0) App help / explanation queries (directly from central help_registry.py)
    if _HELP_QUERY_RE.search(raw) and not _SWITCH_IMPERATIVE_RE.search(raw):
        help_plan = _answer_help_query(raw)
        if help_plan is not None:
            return help_plan

    # 0A) FRITZ!Box Guest Wi-Fi ("Gast-WLAN einschalten / ausschalten")
    if _GUEST_WIFI_RE.search(raw):
        act_wifi = _detect_action(raw)
        router = next(
            (d for d in devices if "router_guest_wifi" in d.capabilities), None
        )
        if router and act_wifi in ("on", "off"):
            want_on = act_wifi == "on"
            return VoicePlan(
                intent="switch",
                source="offline",
                reply=f"Gast-WLAN {'eingeschaltet' if want_on else 'ausgeschaltet'}.",
                actions=[
                    PlannedAction(
                        device_id=router.id,
                        device_name=router.name,
                        room=router.room,
                        on=want_on,
                        safety_mode=router.safety_mode,
                        control={"action": "router_guest_wifi", "on": want_on},
                    )
                ],
            )

    # 0B) Viessmann Warmwasser Boost ("Warmwasser Boost aktivieren")
    if _WW_BOOST_RE.search(raw):
        ww_dev = next(
            (d for d in devices if d.type == "ha_climate" and "water_heater" in d.capabilities),
            None,
        )
        if ww_dev:
            return VoicePlan(
                intent="switch",
                source="offline",
                reply=f"Einmalige Warmwasser-Aufladung für {ww_dev.name} gestartet.",
                actions=[
                    PlannedAction(
                        device_id=ww_dev.id,
                        device_name=ww_dev.name,
                        room=ww_dev.room,
                        on=True,
                        safety_mode=ww_dev.safety_mode,
                        control={"action": "water_heater_boost"},
                    )
                ],
            )

    # 0B2) Bluetti / Powerstation AC & DC commands ("Bluetti DC einschalten", "Bluetti AC aus")
    if re.search(r"\b(b?luetti|powerstation|elite\s*200)\b", raw, re.IGNORECASE):
        ps_dev = next((d for d in devices if d.visible and d.type == "ha_powerstation"), None)
        if ps_dev:
            want_dc = bool(re.search(r"\b(dc|12\s*v|usb)\b", raw, re.IGNORECASE))
            want_ac = bool(re.search(r"\b(ac|230\s*v|steckdose[n]?)\b", raw, re.IGNORECASE))
            act_ps = _detect_action(raw)
            if (want_dc or want_ac) and act_ps in ("on", "off"):
                want_on = act_ps == "on"
                ctrl_action = "powerstation_dc" if want_dc else "powerstation_ac"
                out_label = "DC-Ausgang" if want_dc else "AC-Ausgang"
                eff_safety = (
                    (ps_dev.dc_safety_mode if want_dc else ps_dev.ac_safety_mode)
                    or ps_dev.safety_mode
                )
                if eff_safety == "readonly":
                    return VoicePlan(
                        intent="switch",
                        source="offline",
                        reply=f"{ps_dev.name} ({out_label}) ist durch den Schaltschutz (Nur Messen) gesperrt.",
                        skipped_readonly=[ps_dev.name],
                    )
                return VoicePlan(
                    intent="switch",
                    source="offline",
                    reply=f"{ps_dev.name} {out_label} {'eingeschaltet' if want_on else 'ausgeschaltet'}.",
                    actions=[
                        PlannedAction(
                            device_id=ps_dev.id,
                            device_name=ps_dev.name,
                            room=ps_dev.room,
                            on=want_on,
                            safety_mode=eff_safety,
                            control={"action": ctrl_action, "on": want_on},
                        )
                    ],
                    require_confirm=eff_safety == "confirm",
                )

    # 0B3) Wake-on-LAN Computer / Keller PC ("Keller PC einschalten", "Keller PC Standby", "Keller PC herunterfahren")
    if re.search(r"\b(keller\s*-?\s*pc|computer|rechner)\b", raw, re.IGNORECASE):
        pc_dev = next((d for d in devices if d.visible and d.type == "ha_pc"), None)
        if pc_dev:
            low_raw = raw.lower()
            wants_shutdown = bool(
                re.search(r"\b(herunterfahr\w*|runterfahr\w*|shutdown|komplett\s+aus)\b", low_raw)
            )
            wants_standby = bool(
                re.search(r"\b(standby|schlaf\w*|ruhezustand|suspend|schlummer\w*)\b", low_raw)
            )
            wants_wake = bool(
                re.search(r"\b(aufweck\w*|wecken|starten|hochfahr\w*|einschalt\w*|anmach\w*|\ban\b|\bein\b|wol)\b", low_raw)
            )
            wants_off = bool(re.search(r"\b(ausschalt\w*|ausmach\w*|\baus\b)\b", low_raw))

            eff_safety = pc_dev.safety_mode
            if eff_safety == "readonly":
                return VoicePlan(
                    intent="switch",
                    source="offline",
                    reply=f"{pc_dev.name} ist durch den Schaltschutz (Nur Messen) gesperrt.",
                    skipped_readonly=[pc_dev.name],
                )

            if wants_shutdown:
                if not (pc_dev.extra or {}).get("has_shutdown"):
                    return VoicePlan(
                        intent="unknown",
                        source="offline",
                        reply=f"Für {pc_dev.name} ist Herunterfahren in Home Assistant noch nicht eingerichtet. Nutze stattdessen Standby.",
                    )
                return VoicePlan(
                    intent="switch",
                    source="offline",
                    reply=f"{pc_dev.name} wird heruntergefahren.",
                    actions=[
                        PlannedAction(
                            device_id=pc_dev.id,
                            device_name=pc_dev.name,
                            room=pc_dev.room,
                            on=False,
                            safety_mode="confirm",
                            control={"action": "pc_shutdown"},
                        )
                    ],
                    require_confirm=True,
                )
            if wants_standby or wants_off:
                return VoicePlan(
                    intent="switch",
                    source="offline",
                    reply=f"{pc_dev.name} wird in den Standby geschaltet.",
                    actions=[
                        PlannedAction(
                            device_id=pc_dev.id,
                            device_name=pc_dev.name,
                            room=pc_dev.room,
                            on=False,
                            safety_mode=eff_safety,
                            control={"action": "pc_standby"},
                        )
                    ],
                    require_confirm=eff_safety == "confirm",
                )
            if wants_wake:
                return VoicePlan(
                    intent="switch",
                    source="offline",
                    reply=f"{pc_dev.name} wird per Wake-on-LAN aufgeweckt.",
                    actions=[
                        PlannedAction(
                            device_id=pc_dev.id,
                            device_name=pc_dev.name,
                            room=pc_dev.room,
                            on=True,
                            safety_mode=eff_safety,
                            control={"action": "pc_wake"},
                        )
                    ],
                    require_confirm=eff_safety == "confirm",
                )

    # 0C) Wallbox commands ("Wattpilot auf Eco stellen", "Wattpilot laden starten/stoppen")
    if _WALLBOX_RE.search(raw):
        wallboxes = [d for d in devices if d.visible and d.type == "ha_wallbox"]
        if wallboxes:
            norm_raw = _normalize(raw)
            matched_wb = _match_devices_by_name(
                norm_raw, {t for t in norm_raw.split() if len(t) >= 2}, wallboxes
            ) or wallboxes[:1]
            wb_ctrl: dict[str, Any] | None = None
            wb_reply = ""
            if re.search(r"\b(eco|pv|ueberschuss|überschuss)\b", raw, re.IGNORECASE):
                wb_ctrl = {"action": "wallbox_mode", "mode": "Eco"}
                wb_reply = f"{matched_wb[0].name} auf Eco-Modus gestellt."
            elif re.search(r"\b(next\s*trip|nächste\s*fahrt|naechste\s*fahrt)\b", raw, re.IGNORECASE):
                wb_ctrl = {"action": "wallbox_mode", "mode": "Next Trip"}
                wb_reply = f"{matched_wb[0].name} auf Next-Trip-Modus gestellt."
            elif re.search(r"\b(default|standard|normal)\b", raw, re.IGNORECASE):
                wb_ctrl = {"action": "wallbox_mode", "mode": "Default"}
                wb_reply = f"{matched_wb[0].name} auf Standard-Modus gestellt."
            elif _detect_action(raw) == "off":
                wb_ctrl = {"action": "wallbox_stop"}
                wb_reply = f"Laden an {matched_wb[0].name} gestoppt."
            elif _detect_action(raw) == "on":
                wb_ctrl = {"action": "wallbox_start"}
                wb_reply = f"Laden an {matched_wb[0].name} gestartet."
            if wb_ctrl:
                return VoicePlan(
                    intent="switch",
                    source="offline",
                    reply=wb_reply,
                    actions=[
                        PlannedAction(
                            device_id=wb.id,
                            device_name=wb.name,
                            room=wb.room,
                            on=wb_ctrl["action"] != "wallbox_stop",
                            safety_mode=wb.safety_mode,
                            control=wb_ctrl,
                        )
                        for wb in matched_wb
                    ],
                )

    # 0D) Climate / TRV temperature ("Heizung im Partykeller auf 21 Grad stellen")
    temp_m = _TEMP_RE.search(raw)
    if temp_m:
        temp_val = round(float(temp_m.group(1).replace(",", ".")), 1)
        climates = [d for d in devices if d.visible and d.type == "ha_climate"]
        if climates and 5.0 <= temp_val <= 60.0:
            norm_raw = _normalize(raw)
            tokens = {t for t in norm_raw.split() if t not in _STOPWORDS and len(t) >= 3}
            is_ww = "warmwasser" in norm_raw
            if is_ww:
                ww_targets = [d for d in climates if "water_heater" in d.capabilities]
                if ww_targets:
                    return VoicePlan(
                        intent="switch",
                        source="offline",
                        reply=f"Warmwasser auf {temp_val:.0f} °C eingestellt.",
                        actions=[
                            PlannedAction(
                                device_id=ww_targets[0].id,
                                device_name=ww_targets[0].name,
                                room=ww_targets[0].room,
                                on=True,
                                safety_mode=ww_targets[0].safety_mode,
                                control={"action": "water_heater_temperature", "ww_temperature": temp_val},
                            )
                        ],
                    )
            matched_rooms = _match_rooms(norm_raw, tokens, climates)
            if matched_rooms:
                c_targets = [d for d in climates if d.room.strip() in set(matched_rooms)]
            else:
                c_targets = _match_devices_by_name(norm_raw, tokens, climates) or climates[:1]
            if c_targets and 5.0 <= temp_val <= 30.0:
                names = ", ".join(d.name for d in c_targets)
                return VoicePlan(
                    intent="switch",
                    source="offline",
                    reply=f"{names} auf {temp_val:g} °C eingestellt.",
                    actions=[
                        PlannedAction(
                            device_id=d.id,
                            device_name=d.name,
                            room=d.room,
                            on=True,
                            safety_mode=d.safety_mode,
                            control={"action": "climate_temperature", "temperature": temp_val},
                        )
                        for d in c_targets
                    ],
                )

    # 1A) Garage door status queries ("Sind die Garagentore zu?", "Ist Garagentor 2 offen?")
    if _GARAGE_QUERY_RE.search(raw) and not _SWITCH_IMPERATIVE_RE.search(raw) and _detect_action(raw) is None:
        garage_plan = _answer_garage_query(raw, devices)
        if garage_plan is not None:
            return garage_plan

    # 1B) Smoke detector status queries ("Wie geht es den Rauchmeldern?")
    if _SMOKE_QUERY_RE.search(raw) and _detect_action(raw) is None:
        smoke_plan = _answer_smoke_query(devices)
        if smoke_plan is not None:
            return smoke_plan

    # 1C-0) Home Assistant security / IP-Ban / Login attempts queries
    if _HA_SECURITY_QUERY_RE.search(raw) and not _SWITCH_IMPERATIVE_RE.search(raw) and _detect_action(raw) is None:
        sec_plan = _answer_ha_security_query(devices)
        if sec_plan is not None:
            return sec_plan

    # 1C) Home Assistant server status queries ("Wie ist der Status von Home Assistant?")
    if _HA_SYSTEM_QUERY_RE.search(raw) and not _SWITCH_IMPERATIVE_RE.search(raw) and _detect_action(raw) is None:
        ha_plan = _answer_ha_system_query(devices)
        if ha_plan is not None:
            return ha_plan

    # 1D-0) Notstrom status queries ("Ist Notstrom aktiv?", "Wie ist der Notstrom-Status?")
    if _NOTSTROM_QUERY_RE.search(raw) and not _SWITCH_IMPERATIVE_RE.search(raw) and _detect_action(raw) is None:
        return _answer_notstrom_query(devices, energy)

    # 1D) Caretaker status queries ("Was meldet der Hausmeister?")
    if _CARETAKER_QUERY_RE.search(raw) and not _SWITCH_IMPERATIVE_RE.search(raw) and _detect_action(raw) is None:
        ct_plan = _answer_caretaker_query(devices)
        if ct_plan is not None:
            return ct_plan

    # 1) Temperature / humidity queries ("Wie kalt ist es draußen?", "Wie warm in der Garage?")
    if _TEMP_QUERY_RE.search(raw) and _detect_action(raw) is None:
        return _answer_temperature_query(raw, devices)

    # 2) Energy / PV queries
    if _ENERGY_QUERY_RE.search(raw) and _detect_action(raw) is None:
        return _answer_energy_query(energy, devices)

    # 3) Active / status queries
    if _STATUS_QUERY_RE.search(raw) and _detect_action(raw) is None:
        return _answer_status_query(raw, devices)

    # Detect optional color / brightness / timer modifiers before normal switch parsing
    norm_full = _normalize(raw)
    color_choice: tuple[str, Any] | None = None
    color_word = ""
    for cname, cspec in _COLOR_PRESETS_DE.items():
        if re.search(rf"\b{cname}\b", norm_full):
            color_choice = cspec
            color_word = cname
            break
    bright_m = _BRIGHTNESS_RE.search(raw)
    brightness_val = max(1, min(100, int(bright_m.group(1)))) if bright_m else None
    timer_m = _TIMER_RE.search(raw)
    timer_secs: int | None = None
    if timer_m:
        qty = int(timer_m.group(1))
        unit_l = timer_m.group(2).lower()
        if unit_l.startswith(("std", "stunde")):
            timer_secs = qty * 3600
        elif unit_l.startswith(("sek",)):
            timer_secs = qty
        else:
            timer_secs = qty * 60

    action = _detect_action(raw)
    if action is None and (color_choice is not None or brightness_val is not None or timer_secs is not None):
        action = "on"
    if action is None:
        return VoicePlan(
            intent="unknown",
            source="offline",
            reply=f"Befehl nicht eindeutig verstanden: „{raw}“.",
        )

    desired_on: bool | None = True if action == "on" else (False if action == "off" else None)

    # Split optional exclusion ("außer Haustür" / "ohne Server")
    exclusion_text = ""
    main_text = raw
    excl_match = _EXCLUSION_RE.search(raw)
    if excl_match:
        exclusion_text = excl_match.group(1).strip()
        main_text = raw[: excl_match.start()].strip()

    # Strip consumed numeric modifiers (brightness/timer) before extracting device-name tokens
    cleaned_for_tokens = _BRIGHTNESS_RE.sub(" ", main_text)
    cleaned_for_tokens = _TIMER_RE.sub(" ", cleaned_for_tokens)
    main_norm = _normalize(cleaned_for_tokens)
    extra_skip = set(_COLOR_PRESETS_DE.keys()) | {
        "prozent", "minuten", "minute", "min", "stunden", "stunde", "std",
        "sekunden", "sek", "fuer", "auf", "zu", "dimmen", "stellen", "farbe",
        "oeffne", "oeffnen", "schliesse", "schliessen", "aufmachen", "zumachen",
    }
    meaningful_tokens = {
        t for t in main_norm.split()
        if t not in _STOPWORDS and t not in extra_skip and (len(t) >= 2 or t.isdigit())
    }
    wants_lights_only = bool(_LIGHT_QUERY_RE.search(main_text))

    visible_switchables = [d for d in devices if d.visible and _is_switchable(d)]
    targets: list[Device] = []
    is_global_mass = False

    # Priority A: Favorites scope
    if _FAVORITES_RE.search(main_text):
        targets = [d for d in visible_switchables if d.favorite]

    # Priority B: Room scope (e.g., "Lichter im Keller aus", "Partykeller an")
    if not targets:
        matched_rooms = _match_rooms(main_norm, meaningful_tokens, visible_switchables)
        if matched_rooms:
            room_set = set(matched_rooms)
            in_rooms = [d for d in visible_switchables if d.room.strip() in room_set]
            # Check if a specific device inside the room was also named
            non_room_tokens = {
                t
                for t in meaningful_tokens
                if not any(t in _normalize(r) for r in matched_rooms)
            }
            if non_room_tokens:
                specific = _match_devices_by_name(main_norm, non_room_tokens, in_rooms)
                if specific:
                    targets = specific
            if not targets:
                if wants_lights_only:
                    lights = [d for d in in_rooms if _DEVICE_LIGHT_HINT_RE.search(d.name)]
                    targets = lights if lights else in_rooms
                else:
                    targets = in_rooms

    # Priority C: Specific device name match across all rooms
    if not targets:
        targets = _match_devices_by_name(main_norm, meaningful_tokens, visible_switchables)

    # Priority D: Global scope ("alle Lichter aus", "schalte alles aus")
    if not targets and _GLOBAL_RE.search(main_text):
        is_global_mass = True
        if wants_lights_only:
            lights = [d for d in visible_switchables if _DEVICE_LIGHT_HINT_RE.search(d.name)]
            targets = lights if lights else visible_switchables
        else:
            targets = list(visible_switchables)

    # Apply exclusion clause if present ("außer ...")
    if exclusion_text and targets:
        excl_norm = _normalize(exclusion_text)
        excl_tokens = {t for t in excl_norm.split() if t not in _STOPWORDS and len(t) >= 3}
        excluded_ids = {
            d.id for d in _match_devices_by_name(excl_norm, excl_tokens, targets)
        }
        excluded_rooms = set(_match_rooms(excl_norm, excl_tokens, targets))
        targets = [
            d
            for d in targets
            if d.id not in excluded_ids and d.room.strip() not in excluded_rooms
        ]

    if not targets:
        return VoicePlan(
            intent="unknown",
            source="offline",
            reply=f"Kein passendes schaltbares Gerät für „{raw}“ gefunden.",
        )

    # Separate readonly devices (never switched!) and build PlannedActions
    skipped_readonly: list[str] = []
    actions: list[PlannedAction] = []
    has_confirm_device = False

    for dev in targets:
        if dev.safety_mode == "readonly":
            skipped_readonly.append(dev.name)
            continue
        if dev.safety_mode == "confirm":
            has_confirm_device = True
        ctrl_payload: dict[str, Any] | None = None
        if timer_secs is not None and desired_on is True:
            ctrl_payload = {"action": "set_timer", "timer_seconds": timer_secs}
        elif color_choice is not None:
            ctype, cval = color_choice
            if ctype == "rgb":
                ctrl_payload = {"action": "set_rgb", "rgb": cval}
                if brightness_val is not None:
                    ctrl_payload["brightness"] = brightness_val
            else:
                ctrl_payload = {"action": "set_color_temp", "color_temp": cval}
                if brightness_val is not None:
                    ctrl_payload["brightness"] = brightness_val
        elif brightness_val is not None:
            ctrl_payload = {"action": "set_brightness", "brightness": brightness_val}
        actions.append(
            PlannedAction(
                device_id=dev.id,
                device_name=dev.name,
                room=dev.room,
                on=desired_on,
                safety_mode=dev.safety_mode,
                control=ctrl_payload,
            )
        )

    if not actions:
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Alle passenden Geräte sind durch den Nur-Messen-Schaltschutz geschützt ({', '.join(skipped_readonly)}).",
            skipped_readonly=skipped_readonly,
        )

    custom_reply = ""
    if timer_secs is not None and desired_on is True:
        mins = max(1, round(timer_secs / 60))
        custom_reply = (
            f"{actions[0].device_name} für {mins} Min eingeschaltet."
            if len(actions) == 1
            else f"{len(actions)} Geräte für {mins} Min eingeschaltet."
        )
    elif color_choice is not None or brightness_val is not None:
        parts = []
        if color_word:
            parts.append(color_word.replace("ue", "ü").replace("weiss", "weiß"))
        if brightness_val is not None:
            parts.append(f"{brightness_val} %")
        desc = " · ".join(parts)
        custom_reply = (
            f"{actions[0].device_name} eingestellt ({desc})."
            if len(actions) == 1
            else f"{len(actions)} Lichter eingestellt ({desc})."
        )

    require_confirm = has_confirm_device or (is_global_mass and len(actions) > 4)
    return VoicePlan(
        intent="switch",
        source="offline",
        reply=custom_reply,
        actions=actions,
        skipped_readonly=skipped_readonly,
        require_confirm=require_confirm,
    )


_GEMINI_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash",
)
_DISCOVERED_GEMINI_MODEL: str | None = None

_GEMINI_ALLOWED_CONTROL_ACTIONS: frozenset[str] = frozenset(
    {
        "set_brightness",
        "set_rgb",
        "set_color_temp",
        "set_white",
        "set_timer",
        "wallbox_start",
        "wallbox_stop",
        "wallbox_mode",
        "wallbox_current",
        "wallbox_phases",
        "wallbox_boost",
        "wallbox_next_trip_time",
        "wallbox_next_trip_kwh",
        "climate_temperature",
        "climate_mode",
        "water_heater_temperature",
        "water_heater_boost",
        "powerstation_ac",
        "powerstation_dc",
        "pc_wake",
        "pc_standby",
        "pc_shutdown",
        "router_guest_wifi",
    }
)

_GEMINI_EXTRA_KEYS: tuple[str, ...] = (
    "sensor_temp_c",
    "sensor_humidity_pct",
    "outdoor_temp",
    "current_temp",
    "flow_temp",
    "return_temp",
    "target_temp",
    "ww_current_temp",
    "ww_target_temp",
    "ww_mode",
    "brightness",
    "soc_pct",
    "ac_on",
    "dc_on",
    "mode",
    "car_state",
    "session_kwh",
    "next_trip_time",
    "next_trip_kwh",
    "has_standby",
    "has_shutdown",
    "guest_wifi_on",
    "battery_soc",
    "door_open",
    "door_sensor_present",
    "overall_severity",
    "version",
    "cpu_percent",
    "memory_percent",
    "disk_percent",
    "cpu_temp_c",
    "uptime_label",
    "db_size_mb",
    "updates_count",
    "unavailable_count",
    "entities_total",
    "addons_running",
    "ip_ban_enabled",
    "login_attempts_threshold",
    "banned_ips_count",
    "login_attempts_count",
    "real_login_attempts_count",
    "scanner_attempts_count",
    "active_notifications_count",
    "http_login_notification_active",
    "auto_dismiss_scanners",
    "ok_count",
    "total_count",
    "alarm_count",
    "offline_count",
    "low_battery_count",
    "summary",
    "enabled",
    "active_findings_count",
    "valve_pct",
    "battery_pct",
    "child_lock",
    "printer_status",
    "discharge_blocked",
    "reserve_pct",
    "notstrom_state",
    "notstrom_stage",
    "notstrom_stage_label",
)


def _is_controllable_for_ai(dev: Device) -> bool:
    return (
        _is_switchable(dev)
        or dev.type in ("ha_wallbox", "ha_climate", "ha_powerstation", "ha_pc")
        or "router_guest_wifi" in (dev.capabilities or [])
    )


async def _discover_best_gemini_model(
    session: aiohttp.ClientSession,
    api_key: str,
    exclude: set[str],
) -> str | None:
    """Query Google's /v1beta/models endpoint to auto-discover an available Gemini Flash model."""
    url = "https://generativelanguage.googleapis.com/v1beta/models"
    try:
        async with session.get(
            url,
            headers={"x-goog-api-key": api_key},
        ) as resp:
            if resp.status >= 400:
                return None
            data = await resp.json(content_type=None)
    except Exception:  # noqa: BLE001
        return None

    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return None

    flash_candidates: list[str] = []
    other_candidates: list[str] = []
    for m in models:
        if not isinstance(m, dict):
            continue
        methods = m.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        raw_name = str(m.get("name") or "")
        short = raw_name.split("/", 1)[-1] if "/" in raw_name else raw_name
        if not short or short in exclude or not short.startswith("gemini-"):
            continue
        low = short.lower()
        if any(skip in low for skip in ("embedding", "imagen", "veo", "tts", "audio", "robotics", "thinking")):
            continue
        if "flash" in low:
            flash_candidates.append(short)
        else:
            other_candidates.append(short)

    # Prefer newest Flash model (sorted reverse lexicographically so 3.8 > 3.5 > 2.5)
    flash_candidates.sort(reverse=True)
    if flash_candidates:
        return flash_candidates[0]
    other_candidates.sort(reverse=True)
    return other_candidates[0] if other_candidates else None


async def _gemini_generate_content(
    payload: dict[str, Any],
    *,
    api_key: str,
    model: str = "gemini-3.5-flash-lite",
    timeout: float = 8.0,
    purpose: str = "Gemini",
) -> dict[str, Any] | None:
    """Call Gemini generateContent with automatic fallback & live /v1beta/models discovery on 400/404."""
    global _DISCOVERED_GEMINI_MODEL
    clean_key = (api_key or "").strip()
    if not clean_key:
        return None

    candidates: list[str] = []
    primary = (model or "").strip()
    if primary:
        candidates.append(primary)
    if _DISCOVERED_GEMINI_MODEL and _DISCOVERED_GEMINI_MODEL not in candidates:
        candidates.append(_DISCOVERED_GEMINI_MODEL)
    for fb in _GEMINI_FALLBACK_MODELS:
        if fb not in candidates:
            candidates.append(fb)

    tried: set[str] = set()

    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout)
        ) as session:
            idx = 0
            while idx < len(candidates):
                mdl = candidates[idx]
                idx += 1
                tried.add(mdl)
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{mdl}:generateContent"
                )
                async with session.post(
                    url,
                    json=payload,
                    headers={
                        "x-goog-api-key": clean_key,
                        "Content-Type": "application/json",
                    },
                ) as resp:
                    if resp.status < 400:
                        if mdl != primary:
                            _DISCOVERED_GEMINI_MODEL = mdl
                            logger.info(
                                "%s erfolgreich über Fallback-Modell '%s' (statt '%s').",
                                purpose,
                                mdl,
                                primary,
                            )
                        return await resp.json(content_type=None)

                    body = (await resp.text())[:180].replace("\n", " ")
                    logger.warning(
                        "%s HTTP %d (Modell '%s'): %s",
                        purpose,
                        resp.status,
                        mdl,
                        body,
                    )
                    if resp.status in (400, 404):
                        if idx >= len(candidates):
                            discovered = await _discover_best_gemini_model(session, clean_key, tried)
                            if discovered:
                                candidates.append(discovered)
                        continue
                    return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s nicht erreichbar: %s", purpose, exc)
        return None
    return None


async def parse_voice_command_gemini(
    text: str,
    devices: list[Device],
    *,
    api_key: str,
    model: str = "gemini-3.5-flash-lite",
    energy: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> VoicePlan | None:
    """Gemini Flash AI engine for natural German smart-home commands, sensors & rich controls."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return None

    device_catalog = []
    for d in devices:
        if not d.visible:
            continue
        item: dict[str, Any] = {
            "id": d.id,
            "name": d.name,
            "room": d.room,
            "type": d.type,
            "online": d.online,
            "is_on": d.is_on,
            "power_w": d.power_w,
            "favorite": d.favorite,
            "safety_mode": d.safety_mode,
        }
        if d.capabilities:
            item["capabilities"] = d.capabilities
        if d.extra:
            compact_extra = {
                k: d.extra[k]
                for k in _GEMINI_EXTRA_KEYS
                if k in d.extra and d.extra[k] is not None
            }
            if compact_extra:
                item["sensors"] = compact_extra
        device_catalog.append(item)

    by_id = {d.id: d for d in devices if d.visible}

    prompt = (
        "Du bist der intelligente deutsche Sprachassistent von 'Offline Home Control'. "
        "Verstehe auch umgangssprachliche oder leicht fehlerhaft erkannte deutsche Sprachbefehle "
        "(z. B. 'Garagentor 2' == 'Garagentor2', 'Mach Licht an', 'Öffne Tor', 'Wie kalt ist es draußen?').\n"
        "Antworte AUSSCHLIESSLICH als JSON-Objekt mit genau diesem Schema:\n"
        '{"intent": "switch"|"query"|"unknown", "reply": "Kurze freundliche deutsche Antwort", '
        '"actions": [{"id": "device_id", "on": true|false|null, "control": {...}|null}]}\n\n'
        "Erlaubte optionale 'control'-Objekte (nur wenn eine Sonderfunktion gewünscht ist, sonst weglassen/null):\n"
        '- Licht: {"action":"set_brightness","brightness":1..100}, {"action":"set_rgb","rgb":[R,G,B],"brightness":1..100}, {"action":"set_color_temp","color_temp":2700..6500}\n'
        '- Timer: {"action":"set_timer","timer_seconds":60..43200}\n'
        '- Heizung/TRV: {"action":"climate_temperature","temperature":5..30}\n'
        '- Warmwasser: {"action":"water_heater_temperature","ww_temperature":30..60} oder {"action":"water_heater_boost"}\n'
        '- Wallbox: {"action":"wallbox_start"}, {"action":"wallbox_stop"}, {"action":"wallbox_mode","mode":"Default"|"Eco"|"Next Trip"}, {"action":"wallbox_current","current_a":6..16}, {"action":"wallbox_next_trip_time","trigger_time":"07:00"}, {"action":"wallbox_next_trip_kwh","energy_kwh":30}\n'
        '- Powerstation: {"action":"powerstation_ac","on":true|false}, {"action":"powerstation_dc","on":true|false}\n'
        '- Computer/PC: {"action":"pc_wake"}, {"action":"pc_standby"}, {"action":"pc_shutdown"}\n'
        '- FRITZ!Box: {"action":"router_guest_wifi","on":true|false}\n\n'
        "Regeln:\n"
        "- Achte genau auf Nummern (Garagentor 1 vs. Garagentor2, Wattpilot 1 vs. 2, Licht 1 vs. 2)!\n"
        "- Schalte NIEMALS Geräte mit safety_mode='readonly' (erkläre das freundlich in 'reply').\n"
        "- Kritische Server-Aktionen (Home Assistant Neustart, Host-Reboot, Add-on-Stopp) werden NICHT per Sprache ausgeführt — verweise bei solchen Wünschen per intent='query' freundlich auf die Home-Assistant-Kachel (mit Admin-PIN).\n"
        "- Bei Fragen zu Temperaturen (outdoor_temp, sensor_temp_c, current_temp, ww_current_temp), Luftfeuchte, PV/Akku, Garagentor-Status (door_open), Rauchmeldern (ha_smoke), Home-Assistant-Server (ha_system), Hausmeister & Notstrom-Status (ha_caretaker, notstrom_state, notstrom_stage_label) oder 3D-Drucker nutze intent='query' und antworte knapp auf Deutsch mit den konkreten Live-Werten.\n"
        "- Bei Fragen zur App-Bedienung, Funktionen oder Abläufen (z. B. Notstrom-Prozedur, Heizstab-Schutz, Smarte Warmwasser-Automatik, Heizstab-Wächter, Energieportal-Diagramme inkl. Vollbild/Zoom/Zeit-Scrollen, Trockentest, Garagentor-Automatik, BLU Garage, Hausmeister, Schaltschutz, BYD-Kalibrierung, Google Home Freigaben) nutze intent='query' und erkläre es kurz und präzise auf Deutsch anhand des App-Handbuchs unten.\n"
        "- Bei 'öffne' / 'aufmachen' für Tor/Tür nutze on=true.\n"
        "- Wenn wirklich nichts passt, nutze intent='unknown'.\n\n"
        f"{build_ai_help_index()}\n\n"
        f"Energie-Daten: {json.dumps(energy or {}, ensure_ascii=False)}\n"
        f"Geräte: {json.dumps(device_catalog, ensure_ascii=False)}\n"
        f"Nutzerbefehl: {text}"
    )

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    data = await _gemini_generate_content(
        payload,
        api_key=clean_key,
        model=model,
        timeout=timeout,
        purpose="Gemini Sprach-KI",
    )
    if not data:
        return None

    try:
        raw_text = (
            data["candidates"][0]["content"]["parts"][0]["text"].strip()
        )
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE).strip()
        parsed = json.loads(raw_text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ungültige Gemini-Antwort: %s", exc)
        return None

    intent = parsed.get("intent")
    reply = str(parsed.get("reply") or "").strip()

    if intent == "query":
        return VoicePlan(intent="query", source="gemini", reply=reply or "Abfrage erledigt.")
    if intent != "switch":
        return VoicePlan(
            intent="unknown",
            source="gemini",
            reply=reply or f"Befehl nicht verstanden: „{text}“.",
        )

    actions: list[PlannedAction] = []
    skipped_readonly: list[str] = []
    has_confirm = False

    for item in parsed.get("actions") or []:
        if not isinstance(item, dict):
            continue
        dev_id = str(item.get("id") or "")
        dev = by_id.get(dev_id)
        if dev is None or not _is_controllable_for_ai(dev):
            continue

        raw_ctrl = item.get("control")
        clean_ctrl: dict[str, Any] | None = None
        act_name = ""
        if isinstance(raw_ctrl, dict):
            act_name = str(raw_ctrl.get("action") or "").strip()
            if act_name in _GEMINI_ALLOWED_CONTROL_ACTIONS:
                clean_ctrl = {k: v for k, v in raw_ctrl.items() if v is not None}

        if clean_ctrl is None and not _is_switchable(dev):
            continue

        if act_name == "powerstation_ac":
            eff_safety = dev.ac_safety_mode or dev.safety_mode
        elif act_name == "powerstation_dc":
            eff_safety = dev.dc_safety_mode or dev.safety_mode
        else:
            eff_safety = dev.safety_mode

        if eff_safety == "readonly":
            skipped_readonly.append(dev.name)
            continue
        if eff_safety == "confirm":
            has_confirm = True

        raw_on = item.get("on")
        desired_on = raw_on if isinstance(raw_on, bool) else None
        actions.append(
            PlannedAction(
                device_id=dev.id,
                device_name=dev.name,
                room=dev.room,
                on=desired_on,
                safety_mode=eff_safety,
                control=clean_ctrl,
            )
        )

    if not actions:
        return VoicePlan(
            intent="unknown",
            source="gemini",
            reply=reply or "Keine schaltbaren Geräte gefunden.",
            skipped_readonly=skipped_readonly,
        )

    return VoicePlan(
        intent="switch",
        source="gemini",
        reply=reply,
        actions=actions,
        skipped_readonly=skipped_readonly,
        require_confirm=has_confirm or len(actions) > 4,
    )


def _normalize_audio_mime_type(mime_type: str) -> str:
    """Strip codec parameters (e.g. 'audio/webm;codecs=opus' -> 'audio/webm') for Gemini."""
    base = (mime_type or "").split(";", 1)[0].strip().lower()
    if base in {
        "audio/webm",
        "audio/mp4",
        "audio/m4a",
        "audio/ogg",
        "audio/wav",
        "audio/mpeg",
        "audio/aac",
        "audio/flac",
    }:
        return "audio/mp4" if base == "audio/m4a" else base
    return "audio/webm"


async def transcribe_audio_with_gemini(
    audio_bytes: bytes,
    mime_type: str,
    devices: list[Device],
    *,
    api_key: str,
    model: str = "gemini-3.5-flash-lite",
    timeout: float = 12.0,
) -> str | None:
    """Transcribe a short German voice command audio clip using Gemini multimodal API."""
    clean_key = (api_key or "").strip()
    if not clean_key or not audio_bytes:
        return None

    clean_mime = _normalize_audio_mime_type(mime_type)
    rooms = sorted({d.room.strip() for d in devices if d.visible and d.room.strip()})
    names = sorted({d.name.strip() for d in devices if d.visible and d.name.strip()})[:60]

    prompt = (
        "Transkribiere den gesprochenen deutschen Smart-Home-Befehl aus dem Audio "
        "wortwörtlich als reinen Text (ohne Anführungszeichen, ohne Erklärung).\n"
        "Falls keine verständliche Sprache zu hören ist, antworte mit leerem Text.\n"
        f"Bekannte Räume: {', '.join(rooms) or 'keine'}\n"
        f"Bekannte Geräte: {', '.join(names) or 'keine'}"
    )

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": clean_mime,
                            "data": base64.b64encode(audio_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
        },
    }

    data = await _gemini_generate_content(
        payload,
        api_key=clean_key,
        model=model,
        timeout=timeout,
        purpose="Gemini Audio-Transkription",
    )
    if not data:
        return None

    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = " ".join(str(p.get("text") or "").strip() for p in parts).strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ungültige Gemini Audio-Antwort: %s", exc)
        return None

    # Strip accidental wrapping quotes/whitespace
    text = text.strip().strip('"\'„“‚‘').strip()
    if not text or text.lower() in {"(stille)", "stille", "leer", "keine sprache", "-"}:
        return None
    return text

