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

from .storage import Device

logger = logging.getLogger(__name__)

VoiceIntent = Literal["switch", "query", "unknown"]
SwitchAction = Literal["on", "off", "toggle"]

_OFF_RE = re.compile(
    r"\b(aus|ausschalten|ausmachen|abschalten|abstellen|deaktivieren|stopp|stoppen|beenden|dunkel|schalte\w*\s+.*\s+aus|mach\w*\s+.*\s+aus)\b",
    re.IGNORECASE,
)
_ON_RE = re.compile(
    r"\b(an|ein|einschalten|anmachen|anschalten|aktivieren|starten|hell|schalte\w*\s+.*\s+an|schalte\w*\s+.*\s+ein|mach\w*\s+.*\s+an)\b",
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
_STATUS_QUERY_RE = re.compile(
    r"\b(was ist|welche|wieviel|wie viel|status|aktiv|eingeschaltet|laufen|verbrauch|leistung)\b",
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
    """Single switch action planned by the voice engine."""

    device_id: str
    device_name: str
    room: str
    on: bool | None  # True=ON, False=OFF, None=toggle
    safety_mode: str = "normal"


@dataclass
class VoicePlan:
    """Structured result of offline or Gemini command interpretation."""

    intent: VoiceIntent
    source: Literal["offline", "gemini"] = "offline"
    reply: str = ""
    actions: list[PlannedAction] = field(default_factory=list)
    skipped_readonly: list[str] = field(default_factory=list)
    require_confirm: bool = False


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


def _match_devices_by_name(
    query_norm: str,
    query_tokens: set[str],
    candidates: list[Device],
) -> list[Device]:
    """Match specific devices by exact substring, token overlap, or fuzzy similarity."""
    if not query_tokens:
        return []

    scored: list[tuple[float, Device]] = []
    for dev in candidates:
        d_norm = _normalize(dev.name)
        if not d_norm:
            continue
        d_tokens = [t for t in d_norm.split() if len(t) >= 3]
        score = 0.0

        if d_norm in query_norm:
            score = 1.0
        else:
            matched_tokens = 0
            for qt in query_tokens:
                if len(qt) < 3:
                    continue
                if qt in d_norm:
                    matched_tokens += 1
                elif d_tokens and difflib.get_close_matches(qt, d_tokens, n=1, cutoff=0.82):
                    matched_tokens += 1
            if matched_tokens > 0:
                score = matched_tokens / max(len(d_tokens), 1)
                if matched_tokens == len(query_tokens):
                    score = max(score, 0.85)

        if score >= 0.5:
            scored.append((score, dev))

    if not scored:
        return []
    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_score = scored[0][0]
    return [dev for sc, dev in scored if sc >= top_score - 0.15]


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

    # 1) Energy / PV queries
    if _ENERGY_QUERY_RE.search(raw) and _detect_action(raw) is None:
        return _answer_energy_query(energy, devices)

    # 2) Active / status queries
    if _STATUS_QUERY_RE.search(raw) and _detect_action(raw) is None:
        return _answer_status_query(raw, devices)

    action = _detect_action(raw)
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

    main_norm = _normalize(main_text)
    meaningful_tokens = {
        t for t in main_norm.split() if t not in _STOPWORDS and len(t) >= 2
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
        actions.append(
            PlannedAction(
                device_id=dev.id,
                device_name=dev.name,
                room=dev.room,
                on=desired_on,
                safety_mode=dev.safety_mode,
            )
        )

    if not actions:
        return VoicePlan(
            intent="query",
            source="offline",
            reply=f"Alle passenden Geräte sind durch den Nur-Messen-Schaltschutz geschützt ({', '.join(skipped_readonly)}).",
            skipped_readonly=skipped_readonly,
        )

    require_confirm = has_confirm_device or (is_global_mass and len(actions) > 4)
    return VoicePlan(
        intent="switch",
        source="offline",
        actions=actions,
        skipped_readonly=skipped_readonly,
        require_confirm=require_confirm,
    )


async def parse_voice_command_gemini(
    text: str,
    devices: list[Device],
    *,
    api_key: str,
    model: str = "gemini-2.5-flash",
    energy: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> VoicePlan | None:
    """Optional Gemini Flash AI fallback for complex natural-language German commands."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return None

    device_catalog = [
        {
            "id": d.id,
            "name": d.name,
            "room": d.room,
            "type": d.type,
            "is_on": d.is_on,
            "power_w": d.power_w,
            "favorite": d.favorite,
            "safety_mode": d.safety_mode,
        }
        for d in devices
        if d.visible
    ]
    by_id = {d.id: d for d in devices if d.visible}

    prompt = (
        "Du bist der Sprachassistent von 'Offline Home Control'. "
        "Interpretiere den deutschen Nutzerbefehl anhand der folgenden Geräteliste "
        "und antworte AUSSCHLIESSLICH als JSON-Objekt mit genau diesem Schema:\n"
        '{"intent": "switch"|"query"|"unknown", "reply": "Kurze deutsche Antwort", '
        '"actions": [{"id": "device_id", "on": true|false|null}]}\n'
        "Regeln:\n"
        "- Schalte NUR Geräte vom Typ shelly_gen1, shelly_gen2, govee_lan oder ha_entity.\n"
        "- Schalte NIEMALS Geräte mit safety_mode='readonly'.\n"
        "- Wenn der Nutzer nach Status/PV fragt, nutze intent='query' und antworte knapp auf Deutsch.\n"
        "- Wenn kein Gerät passt, nutze intent='unknown'.\n\n"
        f"Energie-Daten: {json.dumps(energy or {}, ensure_ascii=False)}\n"
        f"Geräte: {json.dumps(device_catalog, ensure_ascii=False)}\n"
        f"Nutzerbefehl: {text}"
    )

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model.strip() or 'gemini-2.5-flash'}:generateContent"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout)
        ) as session:
            async with session.post(
                url,
                json=payload,
                headers={
                    "x-goog-api-key": clean_key,
                    "Content-Type": "application/json",
                },
            ) as resp:
                if resp.status >= 400:
                    logger.warning("Gemini Sprach-Fallback HTTP %d", resp.status)
                    return None
                data = await resp.json(content_type=None)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Gemini Sprach-Fallback nicht erreichbar (Offline?): %s", exc)
        return None

    try:
        raw_text = (
            data["candidates"][0]["content"]["parts"][0]["text"].strip()
        )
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
        if dev is None or not _is_switchable(dev):
            continue
        if dev.safety_mode == "readonly":
            skipped_readonly.append(dev.name)
            continue
        if dev.safety_mode == "confirm":
            has_confirm = True
        raw_on = item.get("on")
        desired_on = raw_on if isinstance(raw_on, bool) else None
        actions.append(
            PlannedAction(
                device_id=dev.id,
                device_name=dev.name,
                room=dev.room,
                on=desired_on,
                safety_mode=dev.safety_mode,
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
    model: str = "gemini-2.5-flash",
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

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model.strip() or 'gemini-2.5-flash'}:generateContent"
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

    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout)
        ) as session:
            async with session.post(
                url,
                json=payload,
                headers={
                    "x-goog-api-key": clean_key,
                    "Content-Type": "application/json",
                },
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning(
                        "Gemini Audio-Transkription HTTP %d: %s",
                        resp.status,
                        body[:160],
                    )
                    return None
                data = await resp.json(content_type=None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gemini Audio-Transkription fehlgeschlagen: %s", exc)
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
