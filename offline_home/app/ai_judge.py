"""Stufe 3 – KI-Kontextrichter für Hausmeister-Meldungen (Schattenmodus).

The AI never decides alone: hard rules (Stufe 1) and learned baselines (Stufe 2)
always produce the finding. The AI only *judges* an already raised, non-critical
warning against measured facts and returns one of three verdicts:

* ``push``          – really worth a push notification
* ``digest_only``   – fine to mention in the daily report only
* ``known_pattern`` – matches a known/recurring normal pattern

In shadow mode the verdict is only logged; nothing is muted. Critical /
emergency findings are never sent to the AI (fail-safe: the algorithm wins).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

AI_JUDGE_VERDICTS: tuple[str, ...] = ("push", "digest_only", "known_pattern")
AI_JUDGE_VERDICT_LABELS: dict[str, str] = {
    "push": "Push sinnvoll",
    "digest_only": "Nur Tagesbericht",
    "known_pattern": "Bekanntes Muster",
}
AI_JUDGE_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
)
AI_JUDGE_DEFAULT_MODEL = "gemini-3.5-flash-lite"
AI_JUDGE_LOG_MAX = 60
AI_JUDGE_RETENTION_DAYS = 14
AI_JUDGE_TEST_RETENTION_HOURS = 24
AI_JUDGE_CACHE_S = 6 * 3600
AI_JUDGE_DEFAULT_DAILY_LIMIT = 40
AI_JUDGE_TIMEOUT_S = 10.0
# Stufe 1 – hard safety rules: never sent to the AI, regardless of severity.
AI_JUDGE_NEVER_WATCHERS: frozenset[str] = frozenset(
    {"smoke_detectors", "shelly_safety", "freezer_guard", "garage_doors", "test_push", "daily_report"}
)

AI_JUDGE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "verdict": {"type": "STRING", "enum": list(AI_JUDGE_VERDICTS)},
        "confidence": {"type": "NUMBER"},
        "reason": {"type": "STRING"},
    },
    "required": ["verdict", "confidence", "reason"],
    "propertyOrdering": ["verdict", "confidence", "reason"],
}


def finding_is_ai_eligible(finding: dict[str, Any]) -> bool:
    """Only plain warnings go to the AI – never critical, emergency or safety findings."""
    if not isinstance(finding, dict):
        return False
    if finding.get("severity") != "warning":
        return False
    if finding.get("emergency"):
        return False
    wid = str(finding.get("watcher_id") or "")
    if wid in AI_JUDGE_NEVER_WATCHERS:
        return False
    return True


def is_ai_test_judgment(entry: dict[str, Any]) -> bool:
    """Return True for synthetic manual test runs (🧪 Jetzt testen)."""
    if not isinstance(entry, dict):
        return False
    return (
        str(entry.get("watcher_id") or "") == "ai_judge_test"
        or str(entry.get("finding_id") or "") == "ai_judge_test"
        or str(entry.get("title") or "").startswith("Testmeldung:")
    )


def finding_fingerprint(finding: dict[str, Any]) -> str:
    seed = "|".join(
        str(finding.get(k) or "") for k in ("watcher_id", "id", "severity", "title")
    )
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]


def _parse_ts(value: Any) -> float | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def prune_ai_judgments(
    items: list[Any] | None,
    *,
    now_ts: float | None = None,
    retention_days: int = AI_JUDGE_RETENTION_DAYS,
    test_retention_hours: int = AI_JUDGE_TEST_RETENTION_HOURS,
) -> list[dict[str, Any]]:
    """Drop expired AI judgments (14 d normal, 24 h for test runs) and cap to AI_JUDGE_LOG_MAX."""
    if not isinstance(items, list):
        return []
    now = datetime.now(timezone.utc).timestamp() if now_ts is None else float(now_ts)
    normal_cut = now - retention_days * 86400
    test_cut = now - test_retention_hours * 3600
    kept: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        ts = _parse_ts(entry.get("ts"))
        if ts is not None:
            cutoff = test_cut if is_ai_test_judgment(entry) else normal_cut
            if ts < cutoff:
                continue
        kept.append(entry)
        if len(kept) >= AI_JUDGE_LOG_MAX:
            break
    return kept


def build_ai_judge_facts(
    finding: dict[str, Any],
    *,
    runtime: dict[str, Any],
    event_log: list[dict[str, Any]] | None,
    now_local: datetime,
    baseline_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compact, purely measured facts for the AI (no free-form state dump)."""
    wid = str(finding.get("watcher_id") or "")
    fid = str(finding.get("id") or wid)
    now_ts = now_local.timestamp()
    week_ago = now_ts - 7 * 86400

    pushes = runtime.get("push_log") if isinstance(runtime.get("push_log"), list) else []
    same_pushes = []
    for p in pushes:
        if not isinstance(p, dict):
            continue
        if str(p.get("watcher_id") or "") != wid:
            continue
        ts = _parse_ts(p.get("ts"))
        if ts is None or ts < week_ago:
            continue
        same_pushes.append(p)

    judged = runtime.get("ai_judgments") if isinstance(runtime.get("ai_judgments"), list) else []
    prev_verdicts = [
        {"zeit": j.get("local"), "urteil": j.get("verdict")}
        for j in judged
        if isinstance(j, dict) and j.get("watcher_id") == wid and j.get("verdict")
    ][:5]

    suppressed = runtime.get("suppressed_findings") if isinstance(runtime.get("suppressed_findings"), dict) else {}
    recent_events = []
    for e in (event_log or [])[:80]:
        if not isinstance(e, dict):
            continue
        title = str(e.get("title") or "")
        if title and title == str(finding.get("title") or ""):
            recent_events.append({"zeit": str(e.get("ts") or "")[:16], "art": e.get("kind")})
        if len(recent_events) >= 6:
            break

    facts: dict[str, Any] = {
        "jetzt_lokal": now_local.strftime("%Y-%m-%d %H:%M"),
        "wochentag": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][now_local.weekday()],
        "meldung": {
            "waechter": wid,
            "titel": str(finding.get("title") or ""),
            "text": str(finding.get("message") or "")[:400],
            "detail": str(finding.get("detail") or "")[:400],
            "schwere": finding.get("severity"),
        },
        "verlauf_7_tage": {
            "pushes_gleicher_waechter": len(same_pushes),
            "letzte_pushes": [
                {"zeit": p.get("local"), "titel": str(p.get("title") or "")[:80]} for p in same_pushes[:5]
            ],
            "gleiche_meldung_im_log": recent_events,
            "fruehere_ki_urteile": prev_verdicts,
            "vom_nutzer_stummgeschaltet": fid in suppressed or wid in suppressed,
        },
    }
    if baseline_context:
        facts["normalwerte"] = baseline_context
    return facts


def build_ai_judge_payload(facts: dict[str, Any]) -> dict[str, Any]:
    prompt = (
        "Du bist ein nüchterner Prüfer für Hausautomations-Meldungen von Offline Home Control. "
        "Eine deterministische Regel hat bereits eine unkritische Warnung ausgelöst (Sicherheits-Wächter "
        "wie Rauchmelder, Gefriertruhe, Garagentore mit BLU Garage und Shelly-Hitze werden nie an dich "
        "geschickt). Beurteile NUR anhand der Fakten unten, ob ein Push aufs Handy gerechtfertigt ist.\n"
        "Regeln:\n"
        "- Verwende ausschließlich die gegebenen Zahlen und Texte. Erfinde nichts.\n"
        "- 'push': echte Abweichung vom Normalverhalten oder möglicher Schaden/Kosten.\n"
        "- 'digest_only': leichte Abweichung, reicht im Tagesbericht.\n"
        "- 'known_pattern': entspricht den gelernten Normalwerten oder einem wiederkehrenden, "
        "harmlosen Muster.\n"
        "- Wenn die Fakten nicht ausreichen: 'push' (im Zweifel melden).\n"
        "- confidence zwischen 0 und 1. reason: ein kurzer deutscher Satz (max. 160 Zeichen), "
        "der sich auf konkrete Fakten bezieht.\n\n"
        f"Fakten (JSON): {json.dumps(facts, ensure_ascii=False)}"
    )
    return {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 200,
            "responseMimeType": "application/json",
            "responseSchema": AI_JUDGE_RESPONSE_SCHEMA,
        },
    }


def parse_ai_verdict(resp: Any) -> dict[str, Any] | None:
    """Strictly validate the Gemini JSON answer. Returns None on anything unexpected."""
    try:
        text = str(resp["candidates"][0]["content"]["parts"][0]["text"]).strip()
    except (KeyError, IndexError, TypeError):
        return None
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict") or "").strip()
    if verdict not in AI_JUDGE_VERDICTS:
        return None
    try:
        conf = float(data.get("confidence"))
    except (TypeError, ValueError):
        conf = 0.0
    conf = max(0.0, min(1.0, conf))
    reason = " ".join(str(data.get("reason") or "").split())[:200]
    return {"verdict": verdict, "confidence": round(conf, 2), "reason": reason}


def cached_verdict(
    runtime: dict[str, Any], fingerprint: str, now_ts: float, max_age_s: int = AI_JUDGE_CACHE_S
) -> dict[str, Any] | None:
    for j in runtime.get("ai_judgments") or []:
        if not isinstance(j, dict) or j.get("fingerprint") != fingerprint or not j.get("verdict"):
            continue
        ts = _parse_ts(j.get("ts"))
        if ts is not None and (now_ts - ts) < max_age_s:
            return j
        return None
    return None


def calls_today(runtime: dict[str, Any], today: str) -> int:
    usage = runtime.get("ai_judge_usage") if isinstance(runtime.get("ai_judge_usage"), dict) else {}
    if usage.get("date") != today:
        return 0
    try:
        return int(usage.get("calls") or 0)
    except (TypeError, ValueError):
        return 0


def bump_calls(runtime: dict[str, Any], today: str) -> int:
    n = calls_today(runtime, today) + 1
    runtime["ai_judge_usage"] = {"date": today, "calls": n}
    return n


def summarize_ai_judgments(
    runtime: dict[str, Any], today: str, *, now_ts: float | None = None
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).timestamp() if now_ts is None else float(now_ts)
    items = prune_ai_judgments(runtime.get("ai_judgments"), now_ts=now)
    week_cut = now - 7 * 86400
    counts = {v: 0 for v in AI_JUDGE_VERDICTS}
    for j in items:
        if is_ai_test_judgment(j):
            continue
        ts = _parse_ts(j.get("ts"))
        if ts is not None and ts >= week_cut and j.get("verdict") in counts:
            counts[j["verdict"]] += 1
    return {
        "items": items[:AI_JUDGE_LOG_MAX],
        "week_counts": counts,
        "calls_today": calls_today(runtime, today),
        "labels": AI_JUDGE_VERDICT_LABELS,
        "models": list(AI_JUDGE_MODELS),
    }
