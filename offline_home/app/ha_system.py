"""Home Assistant System & Supervisor integration for the virtual Home Assistant tile."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import ipaddress
import json
import logging
from pathlib import Path
import re
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import yaml

from .storage import Device, DeviceStore, utc_now_iso

logger = logging.getLogger(__name__)

BERLIN_TZ = ZoneInfo("Europe/Berlin")
HA_SYSTEM_DEVICE_ID = "ha_system:home_assistant"
DEFAULT_HA_WEB_URL = "https://gmeini-ha.duckdns.org/"
DEFAULT_HA_ROOM = "Heizungskeller"

_LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+(ERROR|WARNING)\s+\([^)]*\)\s+\[([^\]]+)\]\s*(.*)$"
)
_HTTP_BAN_MSG_RE = re.compile(
    r"Login attempt or request with invalid authentication from\s+([^\s(]+)(?:\s*\(([^)]+)\))?\.?"
    r"(?:\s*Requested URL:\s*'([^']+)'\.?)?"
    r"(?:\s*\((.+)\))?\s*$",
    re.IGNORECASE,
)
_NOTIF_IP_RE = re.compile(
    r"from\s+([^\s(]+)(?:\s*\(([^)]+)\))?",
    re.IGNORECASE,
)
_REAL_LOGIN_PATH_PREFIXES = ("/auth/login_flow", "/auth/token", "/auth/authorize")

_RELOAD_TARGETS: dict[str, tuple[str, str, str]] = {
    "all": ("homeassistant", "reload_all", "Alle YAML-Konfigurationen neu geladen."),
    "core": ("homeassistant", "reload_core_config", "Core-Konfiguration neu geladen."),
    "automations": ("automation", "reload", "Automationen neu geladen."),
    "scripts": ("script", "reload", "Skripte neu geladen."),
    "scenes": ("scene", "reload", "Szenen neu geladen."),
    "templates": ("template", "reload", "Templates neu geladen."),
}


def _safe_float(val: Any, digits: int = 1) -> float | None:
    if val is None or val in ("", "unknown", "unavailable"):
        return None
    try:
        return round(float(val), digits)
    except (TypeError, ValueError):
        return None


def _format_uptime(seconds: float | None) -> str | None:
    if seconds is None or seconds < 0:
        return None
    total_min = int(seconds // 60)
    days, rem_min = divmod(total_min, 1440)
    hours, mins = divmod(rem_min, 60)
    if days > 0:
        return f"{days} T {hours} Std"
    if hours > 0:
        return f"{hours} Std {mins} Min"
    return f"{mins} Min"


def _derive_supervisor_root(api_base: str) -> str:
    base = (api_base or "http://supervisor/core/api").rstrip("/")
    if base.endswith("/core/api"):
        return base[: -len("/core/api")]
    if base.endswith("/api"):
        return base[: -len("/api")]
    return base


def _read_local_cpu_temp() -> float | None:
    """Read Linux host CPU temperature in °C from /sys/class/thermal if accessible."""
    thermal_root = Path("/sys/class/thermal")
    if not thermal_root.is_dir():
        return None
    preferred: list[float] = []
    fallback: list[float] = []
    try:
        for zone in sorted(thermal_root.glob("thermal_zone*")):
            temp_file = zone / "temp"
            if not temp_file.is_file():
                continue
            try:
                raw = temp_file.read_text(encoding="utf-8", errors="ignore").strip()
                val = float(raw)
                if val > 1000:
                    val /= 1000.0
                if not (10.0 <= val <= 115.0):
                    continue
                ztype = ""
                type_file = zone / "type"
                if type_file.is_file():
                    ztype = type_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
                if any(k in ztype for k in ("cpu", "x86_pkg", "soc", "core", "k10temp")):
                    preferred.append(val)
                else:
                    fallback.append(val)
            except (OSError, ValueError):
                continue
    except OSError:
        return None
    if preferred:
        return round(preferred[0], 1)
    if fallback:
        return round(fallback[0], 1)
    return None


def _read_db_info(ha_config_dir: Path | None) -> dict[str, Any]:
    """Read Home Assistant SQLite DB size from mounted config directory."""
    if ha_config_dir is None:
        return {"path": None, "size_bytes": None, "size_mb": None}
    db_path = ha_config_dir / "home-assistant_v2.db"
    try:
        if db_path.is_file():
            size_bytes = db_path.stat().st_size
            return {
                "path": str(db_path),
                "size_bytes": size_bytes,
                "size_mb": round(size_bytes / (1024 * 1024), 1),
            }
    except OSError:
        pass
    return {"path": str(db_path), "size_bytes": None, "size_mb": None}


def _fmt_epoch_local(ts: Any) -> str:
    try:
        v = float(ts)
        if v <= 0:
            return ""
        return datetime.fromtimestamp(v, tz=BERLIN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


def parse_error_log(raw_text: str, limit: int = 25) -> dict[str, Any]:
    """Extract the most recent ERROR and WARNING entries from Home Assistant's error_log."""
    entries: list[dict[str, str]] = []
    error_count = 0
    warning_count = 0
    if not raw_text:
        return {"error_count": 0, "warning_count": 0, "entries": []}

    for line in raw_text.splitlines():
        m = _LOG_LINE_RE.match(line.strip())
        if not m:
            continue
        ts, level, source, msg = m.groups()
        if level == "ERROR":
            error_count += 1
        elif level == "WARNING":
            warning_count += 1
        entries.append(
            {
                "timestamp": ts,
                "level": level,
                "source": source,
                "message": msg[:320],
            }
        )

    recent = entries[-limit:]
    recent.reverse()
    return {
        "error_count": error_count,
        "warning_count": warning_count,
        "entries": recent,
    }


def parse_system_log_entries(raw_entries: list[dict[str, Any]], limit: int = 25) -> dict[str, Any]:
    """Convert Home Assistant WS `system_log/list` items into the `error_log` summary shape."""
    if not isinstance(raw_entries, list) or not raw_entries:
        return {"error_count": 0, "warning_count": 0, "entries": []}

    error_count = 0
    warning_count = 0
    parsed: list[dict[str, Any]] = []

    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        lvl = str(item.get("level") or "").upper()
        cnt = int(item.get("count") or 1)
        if lvl in ("ERROR", "CRITICAL"):
            error_count += cnt
        elif lvl == "WARNING":
            warning_count += cnt
        else:
            continue
        msgs = item.get("message")
        if isinstance(msgs, list) and msgs:
            latest_msg = str(msgs[-1])
        elif isinstance(msgs, str):
            latest_msg = msgs
        else:
            latest_msg = ""
        parsed.append(
            {
                "timestamp": _fmt_epoch_local(item.get("timestamp")),
                "level": "ERROR" if lvl == "CRITICAL" else lvl,
                "source": str(item.get("name") or ""),
                "message": latest_msg[:320],
                "count": cnt,
                "_ts": float(item.get("timestamp") or 0.0),
            }
        )

    parsed.sort(key=lambda x: x["_ts"], reverse=True)
    out = [
        {
            "timestamp": e["timestamp"],
            "level": e["level"],
            "source": e["source"],
            "message": e["message"],
            "count": e["count"],
        }
        for e in parsed[:limit]
    ]
    return {
        "error_count": error_count,
        "warning_count": warning_count,
        "entries": out,
    }


def classify_http_ban_url(requested_url: str | None) -> str:
    """Classify a failed auth URL as `real_login` or `scanner`."""
    u = str(requested_url or "").strip().lower()
    if not u:
        return "unknown"
    if any(u.startswith(p) for p in _REAL_LOGIN_PATH_PREFIXES) or "login_flow" in u:
        return "real_login"
    return "scanner"


def _is_valid_ip(val: str) -> bool:
    try:
        ipaddress.ip_address(val.strip())
        return True
    except ValueError:
        return False


def parse_http_ban_entries(raw_entries: list[dict[str, Any]], limit: int = 25) -> list[dict[str, Any]]:
    """Extract and classify `homeassistant.components.http.ban` entries from `system_log/list`."""
    if not isinstance(raw_entries, list):
        return []

    out: list[dict[str, Any]] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if "http.ban" not in name:
            continue
        msgs = item.get("message")
        msg_list = [str(m) for m in msgs] if isinstance(msgs, list) else ([str(msgs)] if msgs else [])
        ts_str = _fmt_epoch_local(item.get("timestamp"))
        first_str = _fmt_epoch_local(item.get("first_occurred"))
        total_cnt = int(item.get("count") or len(msg_list) or 1)

        # HA stores oldest -> newest in the deque; reverse so newest is first
        for idx, raw_msg in enumerate(reversed(msg_list)):
            m = _HTTP_BAN_MSG_RE.search(raw_msg.strip())
            ip = ""
            hostname = ""
            req_url = ""
            user_agent = ""
            if m:
                part1 = (m.group(1) or "").strip()
                part2 = (m.group(2) or "").strip()
                req_url = (m.group(3) or "").strip()
                user_agent = (m.group(4) or "").strip()
                if part2 and _is_valid_ip(part2):
                    ip = part2
                    hostname = part1 if part1 != part2 else ""
                elif _is_valid_ip(part1):
                    ip = part1
                    hostname = ""
                else:
                    hostname = part1
                    ip = part2
            classification = classify_http_ban_url(req_url)
            out.append(
                {
                    "ip": ip,
                    "hostname": hostname,
                    "requested_url": req_url,
                    "user_agent": user_agent[:180],
                    "classification": classification,
                    "classification_label": (
                        "Echter Login-Versuch"
                        if classification == "real_login"
                        else ("Harmloser Bot/Scanner" if classification == "scanner" else "Unbekannt")
                    ),
                    "timestamp": ts_str if idx == 0 else (first_str or ts_str),
                    "first_occurred": first_str,
                    "group_count": total_cnt,
                    "raw_message": raw_msg[:300],
                }
            )
    return out[:limit]


def extract_ip_from_notification(message: str | None) -> str:
    """Extract IP address from a Home Assistant `http-login` persistent notification message."""
    txt = str(message or "")
    m = _NOTIF_IP_RE.search(txt)
    if not m:
        return ""
    p1 = (m.group(1) or "").strip().rstrip(".")
    p2 = (m.group(2) or "").strip().rstrip(".")
    if p2 and _is_valid_ip(p2):
        return p2
    if p1 and _is_valid_ip(p1):
        return p1
    return ""


def _read_http_ban_config(ha_config_dir: Path | None) -> dict[str, Any]:
    """Read HTTP ip_ban_enabled & login_attempts_threshold from `/config/.storage/http` (HA 2026.12) or `configuration.yaml`."""
    result: dict[str, Any] = {
        "ip_ban_enabled": None,
        "login_attempts_threshold": None,
        "source": "unknown",
        "ban_inactive_warning": False,
        "hint": None,
    }
    if ha_config_dir is None:
        return result

    # 1) Primary: /config/.storage/http (HA 2026.x migrated HTTP storage)
    storage_http = ha_config_dir / ".storage" / "http"
    if storage_http.is_file():
        try:
            raw = json.loads(storage_http.read_text(encoding="utf-8", errors="ignore"))
            data = raw.get("data") if isinstance(raw, dict) else None
            if isinstance(data, dict):
                # Support both flat {"ip_ban_enabled": ...} and nested {"http": {...}}
                inner = data.get("http") if isinstance(data.get("http"), dict) else data
                if "ip_ban_enabled" in inner:
                    result["ip_ban_enabled"] = bool(inner.get("ip_ban_enabled"))
                if "login_attempts_threshold" in inner and inner.get("login_attempts_threshold") is not None:
                    try:
                        result["login_attempts_threshold"] = int(inner["login_attempts_threshold"])
                    except (TypeError, ValueError):
                        pass
                result["source"] = "storage"
        except Exception as exc:  # noqa: BLE001
            logger.debug("Konnte .storage/http nicht lesen: %s", exc)

    # 2) Fallback: /config/configuration.yaml (`http:` section)
    if result["ip_ban_enabled"] is None and result["login_attempts_threshold"] is None:
        cfg_yaml = ha_config_dir / "configuration.yaml"
        if cfg_yaml.is_file():
            try:
                text = cfg_yaml.read_text(encoding="utf-8", errors="ignore")
                # Strip HA-specific !secret / !include tags so safe_load works reliably
                sanitized = re.sub(r"![a-zA-Z0-9_]+\s+", "", text)
                parsed = yaml.safe_load(sanitized)
                http_cfg = parsed.get("http") if isinstance(parsed, dict) else None
                if isinstance(http_cfg, dict):
                    if "ip_ban_enabled" in http_cfg:
                        result["ip_ban_enabled"] = bool(http_cfg.get("ip_ban_enabled"))
                    if "login_attempts_threshold" in http_cfg and http_cfg.get("login_attempts_threshold") is not None:
                        try:
                            result["login_attempts_threshold"] = int(http_cfg["login_attempts_threshold"])
                        except (TypeError, ValueError):
                            pass
                    result["source"] = "yaml"
            except Exception as exc:  # noqa: BLE001
                logger.debug("Konnte configuration.yaml (http:) nicht lesen: %s", exc)

    ip_ban = result["ip_ban_enabled"]
    thresh = result["login_attempts_threshold"]
    if ip_ban is False or (isinstance(thresh, int) and thresh < 1):
        result["ban_inactive_warning"] = True
        result["hint"] = (
            "IP-Sperre ist deaktiviert (login_attempts_threshold = -1 bzw. ip_ban_enabled = false). "
            "Zum Aktivieren in Home Assistant: Einstellungen → System → Netzwerk → HTTP-Server."
        )
    elif ip_ban is None and thresh is None:
        result["ban_inactive_warning"] = True
        result["hint"] = (
            "Kein Schwellenwert für IP-Sperren konfiguriert (HA Standard: deaktiviert). "
            "Prüfen unter: Einstellungen → System → Netzwerk → HTTP-Server."
        )
    return result


def _read_ip_bans(ha_config_dir: Path | None) -> list[dict[str, Any]]:
    """Read currently banned IPs from `/config/ip_bans.yaml`."""
    if ha_config_dir is None:
        return []
    bans_file = ha_config_dir / "ip_bans.yaml"
    if not bans_file.is_file():
        return []
    try:
        text = bans_file.read_text(encoding="utf-8", errors="ignore")
        if not text.strip():
            return []
        parsed = yaml.safe_load(text)
        if not isinstance(parsed, dict):
            return []
        items: list[dict[str, Any]] = []
        for ip_key, meta in parsed.items():
            ip_str = str(ip_key or "").strip()
            if not ip_str:
                continue
            banned_at = ""
            if isinstance(meta, dict):
                raw_dt = meta.get("banned_at")
                if isinstance(raw_dt, datetime):
                    banned_at = raw_dt.isoformat()
                elif raw_dt is not None:
                    banned_at = str(raw_dt)
            items.append({"ip": ip_str, "banned_at": banned_at})
        items.sort(key=lambda x: str(x.get("banned_at") or ""), reverse=True)
        return items
    except Exception as exc:  # noqa: BLE001
        logger.warning("Konnte ip_bans.yaml nicht lesen: %s", exc)
        return []


def _remove_ip_from_bans_file(ha_config_dir: Path | None, ip: str) -> bool:
    """Validate and atomically remove an IP entry from `/config/ip_bans.yaml`."""
    clean_ip = str(ip or "").strip()
    if not _is_valid_ip(clean_ip):
        raise ValueError(f"Ungültige IP-Adresse: {clean_ip}")
    if ha_config_dir is None:
        raise RuntimeError("Home-Assistant-Konfigurationsverzeichnis (/config) ist nicht gemountet.")
    bans_file = ha_config_dir / "ip_bans.yaml"
    if not bans_file.is_file():
        return False
    text = bans_file.read_text(encoding="utf-8", errors="ignore")
    parsed = yaml.safe_load(text) if text.strip() else {}
    if not isinstance(parsed, dict) or clean_ip not in parsed:
        return False
    del parsed[clean_ip]
    new_text = yaml.safe_dump(parsed, sort_keys=False, allow_unicode=True) if parsed else ""
    tmp_file = bans_file.with_suffix(".yaml.tmp")
    tmp_file.write_text(new_text, encoding="utf-8")
    tmp_file.replace(bans_file)
    return True


def _extract_state_metrics(
    states: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, float | None]]:
    """Extract unavailable entities, update.* items, recent automations, and system_monitor fallback sensors."""
    unavailable_items: list[dict[str, Any]] = []
    unknown_count = 0
    unavailable_count = 0
    updates: list[dict[str, Any]] = []
    automations: list[dict[str, Any]] = []
    auto_active = 0
    auto_disabled = 0

    fallback_host: dict[str, float | None] = {
        "cpu_percent": None,
        "memory_percent": None,
        "disk_percent": None,
        "cpu_temp_c": None,
    }

    for st in states:
        if not isinstance(st, dict):
            continue
        eid = str(st.get("entity_id") or "")
        if not eid or "." not in eid:
            continue
        domain = eid.split(".", 1)[0]
        state_val = str(st.get("state") or "")
        attrs = st.get("attributes") or {}
        fname = str(attrs.get("friendly_name") or eid)

        # Unavailable / unknown entities (skip event/scene/button/update/tts noise)
        if state_val == "unavailable":
            unavailable_count += 1
            if domain not in ("event", "tts", "stt", "conversation", "scene"):
                unavailable_items.append(
                    {
                        "entity_id": eid,
                        "name": fname,
                        "state": state_val,
                        "domain": domain,
                        "last_changed": st.get("last_changed"),
                    }
                )
        elif state_val == "unknown":
            unknown_count += 1

        # Pending updates via update.* entities
        if domain == "update" and state_val == "on":
            updates.append(
                {
                    "id": eid,
                    "title": str(attrs.get("title") or fname),
                    "category": "HA / Integration",
                    "installed_version": str(attrs.get("installed_version") or ""),
                    "latest_version": str(attrs.get("latest_version") or ""),
                    "entity_id": eid,
                    "release_url": attrs.get("release_url"),
                }
            )

        # Automations summary
        if domain == "automation":
            if state_val == "on":
                auto_active += 1
            else:
                auto_disabled += 1
            last_trig = attrs.get("last_triggered")
            if last_trig:
                automations.append(
                    {
                        "entity_id": eid,
                        "name": fname,
                        "state": state_val,
                        "last_triggered": str(last_trig),
                    }
                )

        # Fallback System Monitor sensors
        if domain == "sensor":
            low = eid.lower()
            num = _safe_float(state_val)
            if num is not None:
                if fallback_host["cpu_percent"] is None and any(
                    k in low for k in ("processor_use", "cpu_use", "cpu_percent")
                ):
                    fallback_host["cpu_percent"] = num
                elif fallback_host["memory_percent"] is None and any(
                    k in low for k in ("memory_use_percent", "ram_use_percent", "memory_percent")
                ):
                    fallback_host["memory_percent"] = num
                elif fallback_host["disk_percent"] is None and any(
                    k in low for k in ("disk_use_percent", "disk_usage_percent")
                ):
                    fallback_host["disk_percent"] = num
                elif fallback_host["cpu_temp_c"] is None and any(
                    k in low for k in ("processor_temperature", "cpu_temperature", "cpu_temp")
                ):
                    if 10.0 <= num <= 115.0:
                        fallback_host["cpu_temp_c"] = num

    unavailable_items.sort(key=lambda x: str(x.get("name") or "").lower())
    automations.sort(key=lambda x: str(x.get("last_triggered") or ""), reverse=True)

    entities_summary = {
        "total": len(states),
        "unavailable_count": unavailable_count,
        "unknown_count": unknown_count,
        "unavailable_items": unavailable_items[:60],
    }
    automations_summary = {
        "total": auto_active + auto_disabled,
        "active": auto_active,
        "disabled": auto_disabled,
        "recent": automations[:10],
    }
    return entities_summary, updates, automations_summary, fallback_host


def build_ha_system_device(
    status: dict[str, Any],
    existing: Device | None = None,
) -> Device:
    """Build or update the virtual Favorite tile for Home Assistant (Room: Heizungskeller)."""
    online = bool(status.get("online", False))
    core = status.get("core") or {}
    host = status.get("host") or {}
    db = status.get("database") or {}
    entities = status.get("entities") or {}
    updates = status.get("updates") or []
    addons = status.get("addons") or {}
    backups = status.get("backups") or {}
    error_log = status.get("error_log") or {}
    security = status.get("security") or {}
    http_ban = security.get("http_ban") or {}
    login_attempts = security.get("login_attempts") or []
    notifications = security.get("notifications") or []
    banned_ips = security.get("banned_ips") or []
    real_login_cnt = sum(1 for a in login_attempts if a.get("classification") == "real_login")
    scanner_cnt = sum(1 for a in login_attempts if a.get("classification") == "scanner")
    http_login_active = any(
        str(n.get("notification_id") or "") == "http-login"
        or "login attempt" in str(n.get("title") or "").lower()
        for n in notifications
    )

    version = str(core.get("version") or "").strip()
    cpu_pct = host.get("cpu_percent")
    ram_pct = host.get("memory_percent")
    disk_pct = host.get("disk_percent")
    cpu_temp = host.get("cpu_temp_c")
    updates_count = len(updates)
    unavail_count = int(entities.get("unavailable_count") or 0)

    if not online:
        overall_severity = "error"
    elif (
        updates_count > 0
        or unavail_count >= 5
        or real_login_cnt > 0
        or (isinstance(cpu_temp, (int, float)) and cpu_temp >= 75)
        or (isinstance(disk_pct, (int, float)) and disk_pct >= 85)
        or (isinstance(ram_pct, (int, float)) and ram_pct >= 85)
    ):
        overall_severity = "warn"
    else:
        overall_severity = "ok"

    web_url = DEFAULT_HA_WEB_URL
    if existing and existing.web_url and existing.web_url.strip():
        web_url = existing.web_url.strip()

    # Preserve user customizations if already stored
    user_cust = dict(existing.user_customized) if existing else {"name": False, "room": False, "visible": False}
    name = existing.name if (existing and user_cust.get("name")) else "Home Assistant"
    room = existing.room if (existing and user_cust.get("room")) else DEFAULT_HA_ROOM
    visible = existing.visible if (existing and user_cust.get("visible")) else True
    favorite = existing.favorite if existing is not None else True
    sort_order = existing.sort_order if existing is not None else None
    category = existing.category if (existing and existing.category) else "network"

    return Device(
        id=HA_SYSTEM_DEVICE_ID,
        ip=str(core.get("ip_address") or ""),
        vendor="Home Assistant",
        type="ha_system",
        name=name,
        room=room,
        category=category,
        visible=visible,
        favorite=favorite,
        online=online,
        web_url=web_url,
        firmware=version or None,
        model=str((status.get("os") or {}).get("board") or core.get("machine") or "Home Assistant OS"),
        capabilities=["ha_system"],
        sort_order=sort_order,
        last_seen=utc_now_iso() if online else (existing.last_seen if existing else None),
        user_customized=user_cust,
        extra={
            "overall_severity": overall_severity,
            "version": version,
            "cpu_percent": cpu_pct,
            "memory_percent": ram_pct,
            "disk_percent": disk_pct,
            "cpu_temp_c": cpu_temp,
            "uptime_label": host.get("uptime_label"),
            "db_size_mb": db.get("size_mb"),
            "updates_count": updates_count,
            "unavailable_count": unavail_count,
            "entities_total": int(entities.get("total") or 0),
            "addons_running": int(addons.get("running") or 0),
            "addons_total": int(addons.get("total") or 0),
            "backups_count": int(backups.get("count") or 0),
            "error_count": int(error_log.get("error_count") or 0),
            "warning_count": int(error_log.get("warning_count") or 0),
            "supervisor_available": bool((status.get("supervisor") or {}).get("available")),
            "ip_ban_enabled": http_ban.get("ip_ban_enabled"),
            "login_attempts_threshold": http_ban.get("login_attempts_threshold"),
            "banned_ips_count": len(banned_ips),
            "login_attempts_count": len(login_attempts),
            "real_login_attempts_count": real_login_cnt,
            "scanner_attempts_count": scanner_cnt,
            "active_notifications_count": len(notifications),
            "http_login_notification_active": http_login_active,
            "auto_dismiss_scanners": bool(security.get("auto_dismiss_scanners", False)),
            "checked_at": status.get("checked_at"),
        },
    )


class HASystemManager:
    """Polls Home Assistant Core & Supervisor APIs and executes system maintenance actions."""

    def __init__(
        self,
        *,
        store: DeviceStore,
        ha_client: Any,
        ws_bridge: Any,
        supervisor_token: str | None,
        supervisor_api_base: str = "http://supervisor/core/api",
        ha_config_dir: Path | None = None,
        data_dir: Path | None = None,
        poll_interval: int = 30,
    ) -> None:
        self.store = store
        self.ha_client = ha_client
        self.ws_bridge = ws_bridge
        self.supervisor_token = (supervisor_token or "").strip() or None
        self.supervisor_root = _derive_supervisor_root(supervisor_api_base)
        self.ha_config_dir = ha_config_dir
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self._security_file = (self.data_dir / "ha_security.json") if self.data_dir is not None else None
        self._security_state: dict[str, Any] = self._load_security_state()
        self.poll_interval = max(15, int(poll_interval))

        self.latest_status: dict[str, Any] = {
            "online": False,
            "web_url": DEFAULT_HA_WEB_URL,
            "checked_at": None,
            "core": {},
            "supervisor": {"available": False},
            "os": {},
            "host": {},
            "database": _read_db_info(ha_config_dir),
            "entities": {"total": 0, "unavailable_count": 0, "unknown_count": 0, "unavailable_items": []},
            "updates": [],
            "updates_count": 0,
            "backups": {"count": 0, "latest": None, "items": []},
            "addons": {"total": 0, "running": 0, "stopped": 0, "items": []},
            "error_log": {"error_count": 0, "warning_count": 0, "entries": []},
            "automations": {"total": 0, "active": 0, "disabled": 0, "recent": []},
            "security": {
                "http_ban": _read_http_ban_config(ha_config_dir),
                "banned_ips": _read_ip_bans(ha_config_dir),
                "notifications": [],
                "login_attempts": [],
                "auto_dismiss_scanners": bool(self._security_state.get("auto_dismiss_scanners", False)),
                "activity_log": list(self._security_state.get("activity_log") or []),
            },
        }
        self._task: asyncio.Task | None = None
        self._refresh_lock = asyncio.Lock()

    def _load_security_state(self) -> dict[str, Any]:
        default = {"auto_dismiss_scanners": False, "activity_log": []}
        if self._security_file is None or not self._security_file.is_file():
            return default
        try:
            raw = json.loads(self._security_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    "auto_dismiss_scanners": bool(raw.get("auto_dismiss_scanners", False)),
                    "activity_log": list(raw.get("activity_log") or [])[:50],
                }
        except Exception as exc:  # noqa: BLE001
            logger.debug("Konnte ha_security.json nicht laden: %s", exc)
        return default

    def _save_security_state(self) -> None:
        if self._security_file is None:
            return
        try:
            self._security_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "auto_dismiss_scanners": bool(self._security_state.get("auto_dismiss_scanners", False)),
                "activity_log": list(self._security_state.get("activity_log") or [])[:50],
            }
            tmp = self._security_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._security_file)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Konnte ha_security.json nicht speichern: %s", exc)

    def _append_security_activity(self, action: str, message: str, *, ip: str = "", url: str = "") -> None:
        log = list(self._security_state.get("activity_log") or [])
        log.insert(
            0,
            {
                "timestamp": datetime.now(BERLIN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "action": action,
                "message": message,
                "ip": ip,
                "url": url,
            },
        )
        self._security_state["activity_log"] = log[:50]
        self._save_security_state()

    async def start(self) -> None:
        """Ensure the virtual tile exists immediately and start background polling."""
        await self._sync_tile()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._poll_loop(), name="ha_system_poller")

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _poll_loop(self) -> None:
        # Initial refresh right after startup
        try:
            await self.refresh(include_logs=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Initial HA system refresh failed: %s", exc)

        while True:
            await asyncio.sleep(self.poll_interval)
            try:
                await self.refresh(include_logs=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Periodic HA system refresh failed: %s", exc)

    async def _supervisor_request(
        self,
        session: aiohttp.ClientSession,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 12.0,
    ) -> tuple[bool, Any, str | None]:
        """Call Home Assistant Supervisor REST API (http://supervisor/...)."""
        if not self.supervisor_token:
            return False, None, "Kein Supervisor-Token vorhanden."
        url = f"{self.supervisor_root}{path}"
        headers = {
            "Authorization": f"Bearer {self.supervisor_token}",
            "Content-Type": "application/json",
        }
        try:
            async with session.request(
                method,
                url,
                headers=headers,
                json=json_body,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    msg = f"HTTP {resp.status}"
                    try:
                        parsed = await resp.json(content_type=None)
                        if isinstance(parsed, dict) and parsed.get("message"):
                            msg = str(parsed["message"])
                    except Exception:  # noqa: BLE001
                        if text.strip():
                            msg = f"HTTP {resp.status}: {text.strip()[:160]}"
                    return False, None, msg
                if not text.strip():
                    return True, {}, None
                try:
                    payload = await resp.json(content_type=None)
                except Exception:  # noqa: BLE001
                    return True, text, None
                if isinstance(payload, dict) and "data" in payload:
                    return True, payload["data"], None
                return True, payload, None
        except Exception as exc:  # noqa: BLE001
            return False, None, str(exc)

    async def _sync_tile(self) -> Device:
        existing = await self.store.get_device(HA_SYSTEM_DEVICE_ID)
        dev = build_ha_system_device(self.latest_status, existing=existing)
        if existing is None:
            all_devs, _, new_cnt = await self.store.merge_scan_results([dev], mark_new=False)
            if self.ws_bridge is not None:
                try:
                    rooms = await self.store.list_rooms()
                    await self.ws_bridge.broadcast(
                        {
                            "type": "devices_sync",
                            "devices": [d.model_dump(mode="json") for d in all_devs],
                            "rooms": rooms,
                            "new_count": new_cnt,
                        }
                    )
                except Exception:  # noqa: BLE001
                    pass
            return dev

        updated, changed = await self.store.update_runtime_state(
            dev.id,
            online=dev.online,
            capabilities=dev.capabilities,
            extra=dev.extra,
            persist=True,
        )
        final_dev = updated or dev
        if changed and self.ws_bridge is not None:
            try:
                await self.ws_bridge.broadcast(
                    {
                        "type": "device_update",
                        "device": final_dev.model_dump(mode="json"),
                    }
                )
            except Exception:  # noqa: BLE001
                pass
        return final_dev

    async def refresh(self, *, include_logs: bool = True) -> dict[str, Any]:
        """Fetch live Core + Supervisor metrics, updates, add-ons, backups, and optional error logs."""
        async with self._refresh_lock:
            checked_at = utc_now_iso()
            core_cfg: dict[str, Any] = {}
            states: list[dict[str, Any]] = []
            core_info: dict[str, Any] = {}
            core_stats: dict[str, Any] = {}
            host_info: dict[str, Any] = {}
            sup_info: dict[str, Any] = {}
            os_info: dict[str, Any] = {}
            addons_raw: list[dict[str, Any]] = []
            backups_raw: list[dict[str, Any]] = []
            ws_sys_logs: list[dict[str, Any]] | None = None
            ws_notifications: list[dict[str, Any]] | None = None
            error_log_text = ""
            supervisor_available = False
            core_online = False

            async with aiohttp.ClientSession() as session:
                # 1. Core API calls (ha_client._request returns (status, text) | None)
                if self.ha_client and self.ha_client.enabled:
                    cfg_res = await self.ha_client._request(session, "GET", "/config", timeout=6.0)
                    if cfg_res and cfg_res[0] == 200:
                        try:
                            parsed_cfg = json.loads(cfg_res[1])
                            if isinstance(parsed_cfg, dict):
                                core_cfg = parsed_cfg
                                core_online = True
                        except json.JSONDecodeError:
                            pass

                    states_res = await self.ha_client._request(session, "GET", "/states", timeout=10.0)
                    if states_res and states_res[0] == 200:
                        try:
                            parsed_states = json.loads(states_res[1])
                            if isinstance(parsed_states, list):
                                states = parsed_states
                                core_online = True
                        except json.JSONDecodeError:
                            pass

                    # HA 2026.12+: GET /error_log returns 404 -> use WS system_log/list + persistent_notification/get
                    if hasattr(self.ha_client, "ws_batch"):
                        ws_res = await self.ha_client.ws_batch(
                            [
                                {"type": "system_log/list"},
                                {"type": "persistent_notification/get"},
                            ],
                            timeout=6.0,
                        )
                        if isinstance(ws_res, list) and len(ws_res) == 2:
                            if isinstance(ws_res[0], list):
                                ws_sys_logs = ws_res[0]
                                core_online = True
                            if isinstance(ws_res[1], list):
                                ws_notifications = ws_res[1]
                                core_online = True

                    if include_logs and ws_sys_logs is None:
                        log_res = await self.ha_client._request(session, "GET", "/error_log", timeout=8.0)
                        if log_res and log_res[0] == 200 and isinstance(log_res[1], str):
                            error_log_text = log_res[1]

                # 2. Supervisor API calls (in parallel for speed)
                if self.supervisor_token:
                    sup_results = await asyncio.gather(
                        self._supervisor_request(session, "GET", "/core/info", timeout=5.0),
                        self._supervisor_request(session, "GET", "/core/stats", timeout=5.0),
                        self._supervisor_request(session, "GET", "/host/info", timeout=5.0),
                        self._supervisor_request(session, "GET", "/supervisor/info", timeout=5.0),
                        self._supervisor_request(session, "GET", "/os/info", timeout=5.0),
                        self._supervisor_request(session, "GET", "/addons", timeout=6.0),
                        self._supervisor_request(session, "GET", "/backups", timeout=6.0),
                        return_exceptions=True,
                    )

                    def _ok_dict(idx: int) -> dict[str, Any]:
                        item = sup_results[idx]
                        if isinstance(item, tuple) and item[0] and isinstance(item[1], dict):
                            return item[1]
                        return {}

                    core_info = _ok_dict(0)
                    core_stats = _ok_dict(1)
                    host_info = _ok_dict(2)
                    sup_info = _ok_dict(3)
                    os_info = _ok_dict(4)
                    addons_data = _ok_dict(5)
                    backups_data = _ok_dict(6)

                    if core_info or host_info or sup_info:
                        supervisor_available = True
                        if core_info:
                            core_online = True

                    if isinstance(addons_data.get("addons"), list):
                        addons_raw = [a for a in addons_data["addons"] if isinstance(a, dict)]
                    if isinstance(backups_data.get("backups"), list):
                        backups_raw = [b for b in backups_data["backups"] if isinstance(b, dict)]

            # 3. Extract entities, update.* items, automations, fallback host sensors
            entities_summary, state_updates, automations_summary, fallback_host = _extract_state_metrics(states)

            # 4. Assemble host metrics
            cpu_percent = _safe_float(core_stats.get("cpu_percent"))
            if cpu_percent is None:
                cpu_percent = fallback_host["cpu_percent"]

            mem_percent = _safe_float(core_stats.get("memory_percent"))
            if mem_percent is None:
                mem_percent = fallback_host["memory_percent"]
            mem_used_mb = (
                round(float(core_stats["memory_usage"]) / (1024 * 1024), 0)
                if isinstance(core_stats.get("memory_usage"), (int, float))
                else None
            )
            mem_total_mb = (
                round(float(core_stats["memory_limit"]) / (1024 * 1024), 0)
                if isinstance(core_stats.get("memory_limit"), (int, float))
                else None
            )

            disk_total_gb = _safe_float(host_info.get("disk_total"), 1)
            disk_used_gb = _safe_float(host_info.get("disk_used"), 1)
            disk_free_gb = _safe_float(host_info.get("disk_free"), 1)
            disk_percent: float | None = None
            if disk_total_gb and disk_used_gb is not None and disk_total_gb > 0:
                disk_percent = round((disk_used_gb / disk_total_gb) * 100.0, 1)
            elif fallback_host["disk_percent"] is not None:
                disk_percent = fallback_host["disk_percent"]

            cpu_temp_c = fallback_host["cpu_temp_c"]
            if cpu_temp_c is None:
                cpu_temp_c = _read_local_cpu_temp()

            uptime_seconds: float | None = None
            boot_ts = host_info.get("boot_timestamp")
            if isinstance(boot_ts, (int, float)) and boot_ts > 0:
                boot_sec = float(boot_ts)
                if boot_sec > 1e12:
                    boot_sec /= 1e6  # microseconds -> seconds
                uptime_seconds = max(0.0, datetime.now(timezone.utc).timestamp() - boot_sec)

            # 5. Merge updates (Supervisor Core/OS/Supervisor/Add-ons + HA update.* entities)
            merged_updates: list[dict[str, Any]] = []
            seen_keys: set[str] = set()

            def _add_update(item: dict[str, Any], dedup_key: str) -> None:
                k = dedup_key.lower().strip()
                if k in seen_keys:
                    return
                seen_keys.add(k)
                merged_updates.append(item)

            if core_info.get("update_available"):
                _add_update(
                    {
                        "id": "supervisor:core",
                        "title": "Home Assistant Core",
                        "category": "Core",
                        "installed_version": str(core_info.get("version") or ""),
                        "latest_version": str(core_info.get("version_latest") or ""),
                    },
                    "home assistant core",
                )
            if os_info.get("update_available"):
                _add_update(
                    {
                        "id": "supervisor:os",
                        "title": "Home Assistant Operating System",
                        "category": "OS",
                        "installed_version": str(os_info.get("version") or ""),
                        "latest_version": str(os_info.get("version_latest") or ""),
                    },
                    "home assistant operating system",
                )
            if sup_info.get("update_available"):
                _add_update(
                    {
                        "id": "supervisor:supervisor",
                        "title": "Home Assistant Supervisor",
                        "category": "Supervisor",
                        "installed_version": str(sup_info.get("version") or ""),
                        "latest_version": str(sup_info.get("version_latest") or ""),
                    },
                    "home assistant supervisor",
                )

            # 6. Process add-ons
            addons_items: list[dict[str, Any]] = []
            running_addons = 0
            stopped_addons = 0
            for a in addons_raw:
                slug = str(a.get("slug") or "")
                name = str(a.get("name") or slug)
                st_str = str(a.get("state") or "unknown").lower()
                is_running = st_str == "started"
                if is_running:
                    running_addons += 1
                else:
                    stopped_addons += 1
                upd_avail = bool(a.get("update_available"))
                if upd_avail:
                    _add_update(
                        {
                            "id": f"addon:{slug}",
                            "title": name,
                            "category": "Add-on",
                            "installed_version": str(a.get("version") or ""),
                            "latest_version": str(a.get("version_latest") or ""),
                        },
                        name,
                    )
                addons_items.append(
                    {
                        "slug": slug,
                        "name": name,
                        "state": st_str,
                        "running": is_running,
                        "version": str(a.get("version") or ""),
                        "version_latest": str(a.get("version_latest") or ""),
                        "update_available": upd_avail,
                        "description": str(a.get("description") or "")[:140],
                        "is_self": slug.endswith("offline_home"),
                    }
                )
            addons_items.sort(key=lambda x: (not x["running"], x["name"].lower()))

            for u in state_updates:
                _add_update(u, str(u.get("title") or u.get("id") or ""))

            # 7. Process backups
            backups_items: list[dict[str, Any]] = []
            for b in backups_raw:
                backups_items.append(
                    {
                        "slug": str(b.get("slug") or ""),
                        "name": str(b.get("name") or b.get("slug") or "Backup"),
                        "date": str(b.get("date") or ""),
                        "type": str(b.get("type") or "full"),
                        "size_mb": _safe_float(b.get("size"), 1),
                    }
                )
            backups_items.sort(key=lambda x: str(x.get("date") or ""), reverse=True)

            # 8. Error log (prefer WS system_log/list, fallback to REST /error_log)
            if ws_sys_logs is not None:
                error_log_summary = parse_system_log_entries(ws_sys_logs, limit=25)
                login_attempts = parse_http_ban_entries(ws_sys_logs, limit=25)
            elif include_logs:
                error_log_summary = parse_error_log(error_log_text, limit=25)
                login_attempts = (self.latest_status.get("security") or {}).get("login_attempts") or []
            else:
                error_log_summary = self.latest_status.get("error_log") or {
                    "error_count": 0,
                    "warning_count": 0,
                    "entries": [],
                }
                login_attempts = (self.latest_status.get("security") or {}).get("login_attempts") or []

            # 9. Security: persistent notifications, HTTP ban config, ip_bans.yaml & optional auto-dismiss
            notifications_list: list[dict[str, Any]] = []
            if ws_notifications is not None:
                for n in ws_notifications:
                    if not isinstance(n, dict):
                        continue
                    nid = str(n.get("notification_id") or "").strip()
                    if not nid:
                        continue
                    msg = str(n.get("message") or "")
                    title = str(n.get("title") or nid)
                    notifications_list.append(
                        {
                            "notification_id": nid,
                            "title": title,
                            "message": msg,
                            "created_at": str(n.get("created_at") or ""),
                            "is_http_login": (nid == "http-login") or ("login attempt" in title.lower()),
                            "ip": extract_ip_from_notification(msg),
                        }
                    )
            else:
                notifications_list = list((self.latest_status.get("security") or {}).get("notifications") or [])

            auto_dismiss = bool(self._security_state.get("auto_dismiss_scanners", False))
            if auto_dismiss and notifications_list and login_attempts and self.ha_client and self.ha_client.enabled:
                remaining_notifs: list[dict[str, Any]] = []
                for n in notifications_list:
                    if not n.get("is_http_login"):
                        remaining_notifs.append(n)
                        continue
                    n_ip = str(n.get("ip") or "").strip()
                    # Fail-safe: only auto-dismiss if IP positively matches a scanner entry and has NO real_login entry
                    matching = [a for a in login_attempts if n_ip and a.get("ip") == n_ip]
                    has_real = any(a.get("classification") == "real_login" for a in matching)
                    has_scanner = any(a.get("classification") == "scanner" for a in matching)
                    if matching and has_scanner and not has_real:
                        try:
                            async with aiohttp.ClientSession() as dismiss_sess:
                                ok = await self.ha_client.call_service(
                                    dismiss_sess,
                                    "persistent_notification",
                                    "dismiss",
                                    {"notification_id": n["notification_id"]},
                                )
                            if ok:
                                sample_url = matching[0].get("requested_url") or ""
                                self._append_security_activity(
                                    "auto_dismiss",
                                    f"Bot/Scanner-Meldung ({n['notification_id']}) automatisch quittiert: {n_ip} → {sample_url}",
                                    ip=n_ip,
                                    url=sample_url,
                                )
                                continue
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("Auto-Quittieren für %s fehlgeschlagen: %s", n["notification_id"], exc)
                    remaining_notifs.append(n)
                notifications_list = remaining_notifs

            http_ban_cfg = _read_http_ban_config(self.ha_config_dir)
            banned_ips = _read_ip_bans(self.ha_config_dir)
            security_payload = {
                "http_ban": http_ban_cfg,
                "banned_ips": banned_ips,
                "notifications": notifications_list,
                "login_attempts": login_attempts,
                "auto_dismiss_scanners": auto_dismiss,
                "activity_log": list(self._security_state.get("activity_log") or [])[:30],
            }

            components = core_cfg.get("components")
            self.latest_status = {
                "online": core_online,
                "web_url": DEFAULT_HA_WEB_URL,
                "checked_at": checked_at,
                "core": {
                    "version": str(core_cfg.get("version") or core_info.get("version") or ""),
                    "version_latest": str(core_info.get("version_latest") or ""),
                    "update_available": bool(core_info.get("update_available")),
                    "state": str(core_cfg.get("state") or ("RUNNING" if core_online else "OFFLINE")),
                    "arch": str(core_info.get("arch") or ""),
                    "machine": str(core_info.get("machine") or ""),
                    "ip_address": str(core_info.get("ip_address") or ""),
                    "location_name": str(core_cfg.get("location_name") or ""),
                    "time_zone": str(core_cfg.get("time_zone") or ""),
                    "external_url": str(core_cfg.get("external_url") or DEFAULT_HA_WEB_URL),
                    "components_count": len(components) if isinstance(components, list) else None,
                },
                "supervisor": {
                    "available": supervisor_available,
                    "version": str(sup_info.get("version") or ""),
                    "version_latest": str(sup_info.get("version_latest") or ""),
                    "update_available": bool(sup_info.get("update_available")),
                    "healthy": sup_info.get("healthy"),
                    "supported": sup_info.get("supported"),
                },
                "os": {
                    "version": str(os_info.get("version") or ""),
                    "version_latest": str(os_info.get("version_latest") or ""),
                    "update_available": bool(os_info.get("update_available")),
                    "board": str(os_info.get("board") or ""),
                    "operating_system": str(host_info.get("operating_system") or ""),
                    "kernel": str(host_info.get("kernel") or ""),
                    "hostname": str(host_info.get("hostname") or ""),
                },
                "host": {
                    "cpu_percent": cpu_percent,
                    "memory_percent": mem_percent,
                    "memory_used_mb": mem_used_mb,
                    "memory_total_mb": mem_total_mb,
                    "disk_percent": disk_percent,
                    "disk_used_gb": disk_used_gb,
                    "disk_total_gb": disk_total_gb,
                    "disk_free_gb": disk_free_gb,
                    "cpu_temp_c": cpu_temp_c,
                    "uptime_seconds": uptime_seconds,
                    "uptime_label": _format_uptime(uptime_seconds),
                },
                "database": _read_db_info(self.ha_config_dir),
                "entities": entities_summary,
                "updates": merged_updates,
                "updates_count": len(merged_updates),
                "backups": {
                    "count": len(backups_items),
                    "latest": backups_items[0] if backups_items else None,
                    "items": backups_items[:10],
                },
                "addons": {
                    "total": len(addons_items),
                    "running": running_addons,
                    "stopped": stopped_addons,
                    "items": addons_items,
                },
                "error_log": error_log_summary,
                "automations": automations_summary,
                "security": security_payload,
            }

            await self._sync_tile()
            return self.latest_status

    async def check_config(self) -> dict[str, Any]:
        """Run Home Assistant Core configuration check."""
        if not self.ha_client or not self.ha_client.enabled:
            raise RuntimeError("Home Assistant Core API nicht verfügbar.")
        async with aiohttp.ClientSession() as session:
            raw = await self.ha_client._request(
                session, "POST", "/config/core/check_config", timeout=25.0
            )
        if not raw or raw[0] >= 400:
            raise RuntimeError("Konfigurationsprüfung lieferte keine gültige Antwort.")
        try:
            res = json.loads(raw[1])
        except json.JSONDecodeError as exc:
            raise RuntimeError("Konfigurationsprüfung lieferte ungültiges JSON.") from exc
        if not isinstance(res, dict):
            raise RuntimeError("Konfigurationsprüfung lieferte keine gültige Antwort.")
        result = str(res.get("result") or "unknown").lower()
        errors = res.get("errors")
        return {
            "valid": result == "valid",
            "result": result,
            "errors": str(errors).strip() if errors else None,
        }

    async def reload_target(self, target: str) -> dict[str, Any]:
        """Reload Home Assistant YAML / automations / scripts / scenes / templates."""
        if not self.ha_client or not self.ha_client.enabled:
            raise RuntimeError("Home Assistant Core API nicht verfügbar.")
        key = (target or "all").strip().lower()
        if key not in _RELOAD_TARGETS:
            raise ValueError(f"Unbekanntes Reload-Ziel: {target}")
        domain, service, msg = _RELOAD_TARGETS[key]
        async with aiohttp.ClientSession() as session:
            ok = await self.ha_client.call_service(session, domain, service, {})
        if not ok:
            raise RuntimeError(f"Service {domain}.{service} fehlgeschlagen.")
        return {"ok": True, "target": key, "message": msg}

    async def create_backup(self, name: str | None = None) -> dict[str, Any]:
        """Trigger a full Home Assistant backup via Supervisor API (or Core backup.create fallback)."""
        label = (name or "").strip() or f"Offline Home {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        async with aiohttp.ClientSession() as session:
            if self.supervisor_token:
                ok, data, err = await self._supervisor_request(
                    session,
                    "POST",
                    "/backups/new/full",
                    json_body={"name": label},
                    timeout=180.0,
                )
                if ok:
                    slug = data.get("slug") if isinstance(data, dict) else None
                    return {
                        "ok": True,
                        "name": label,
                        "slug": slug,
                        "message": f"Voll-Backup „{label}“ erstellt.",
                    }
                logger.warning("Supervisor backup failed (%s), trying Core backup.create fallback", err)

            if self.ha_client and self.ha_client.enabled:
                ok = await self.ha_client.call_service(session, "backup", "create", {})
                if ok:
                    return {
                        "ok": True,
                        "name": label,
                        "slug": None,
                        "message": "Backup über Home Assistant gestartet.",
                    }
        raise RuntimeError("Backup konnte nicht gestartet werden (Supervisor/Core API nicht erreichbar).")

    async def restart_core(self) -> dict[str, Any]:
        """Restart Home Assistant Core."""
        async with aiohttp.ClientSession() as session:
            if self.ha_client and self.ha_client.enabled:
                ok = await self.ha_client.call_service(session, "homeassistant", "restart", {})
                if ok:
                    return {"ok": True, "message": "Home Assistant Core wird neu gestartet…"}
            if self.supervisor_token:
                ok, _, err = await self._supervisor_request(session, "POST", "/core/restart", timeout=20.0)
                if ok:
                    return {"ok": True, "message": "Home Assistant Core wird über Supervisor neu gestartet…"}
                raise RuntimeError(f"Core-Neustart fehlgeschlagen: {err}")
        raise RuntimeError("Home Assistant Core API nicht verfügbar.")

    async def reboot_host(self) -> dict[str, Any]:
        """Reboot the Home Assistant host machine via Supervisor API."""
        if not self.supervisor_token:
            raise RuntimeError("Supervisor-API nicht verfügbar (hassio_api erforderlich).")
        async with aiohttp.ClientSession() as session:
            ok, _, err = await self._supervisor_request(session, "POST", "/host/reboot", timeout=20.0)
            if not ok:
                raise RuntimeError(f"Host-Neustart fehlgeschlagen: {err}")
        return {"ok": True, "message": "Host / Server wird neu gestartet…"}

    async def addon_action(self, slug: str, action: str) -> dict[str, Any]:
        """Start, stop, or restart a Home Assistant add-on via Supervisor API."""
        clean_slug = (slug or "").strip()
        clean_action = (action or "").strip().lower()
        if not clean_slug or not re.match(r"^[a-zA-Z0-9_\-]+$", clean_slug):
            raise ValueError("Ungültiger Add-on-Slug.")
        if clean_action not in ("start", "stop", "restart"):
            raise ValueError("Ungültige Add-on-Aktion (erlaubt: start, stop, restart).")
        if clean_action == "stop" and clean_slug.endswith("offline_home"):
            raise ValueError("Offline Home Control kann sich nicht selbst stoppen.")
        if not self.supervisor_token:
            raise RuntimeError("Supervisor-API nicht verfügbar (hassio_api erforderlich).")

        async with aiohttp.ClientSession() as session:
            ok, _, err = await self._supervisor_request(
                session,
                "POST",
                f"/addons/{clean_slug}/{clean_action}",
                timeout=60.0,
            )
            if not ok:
                raise RuntimeError(f"Add-on-Aktion fehlgeschlagen: {err}")

        verb = {"start": "gestartet", "stop": "gestoppt", "restart": "neu gestartet"}[clean_action]
        return {
            "ok": True,
            "slug": clean_slug,
            "action": clean_action,
            "message": f"Add-on „{clean_slug}“ wurde {verb}.",
        }

    async def dismiss_notification(self, notification_id: str) -> dict[str, Any]:
        """Dismiss a single Home Assistant persistent_notification."""
        clean_id = (notification_id or "").strip()
        if not clean_id or len(clean_id) > 120:
            raise ValueError("Ungültige Benachrichtigungs-ID.")
        if not self.ha_client or not self.ha_client.enabled:
            raise RuntimeError("Home Assistant Core API nicht verfügbar.")
        async with aiohttp.ClientSession() as session:
            ok = await self.ha_client.call_service(
                session,
                "persistent_notification",
                "dismiss",
                {"notification_id": clean_id},
            )
        if not ok:
            raise RuntimeError(f"Benachrichtigung „{clean_id}“ konnte nicht quittiert werden.")
        self._append_security_activity("dismiss", f"HA-Benachrichtigung „{clean_id}“ manuell quittiert.")
        # Optimistically remove from cached status
        sec = self.latest_status.get("security")
        if isinstance(sec, dict) and isinstance(sec.get("notifications"), list):
            sec["notifications"] = [
                n for n in sec["notifications"] if str(n.get("notification_id") or "") != clean_id
            ]
            sec["activity_log"] = list(self._security_state.get("activity_log") or [])[:30]
        await self._sync_tile()
        return {"ok": True, "notification_id": clean_id, "message": f"Meldung „{clean_id}“ quittiert."}

    async def dismiss_login_notifications(self) -> dict[str, Any]:
        """Dismiss all active login-related persistent notifications (e.g. `http-login`)."""
        if not self.ha_client or not self.ha_client.enabled:
            raise RuntimeError("Home Assistant Core API nicht verfügbar.")
        sec = self.latest_status.get("security") or {}
        notifs = list(sec.get("notifications") or [])
        targets = [
            str(n.get("notification_id") or "").strip()
            for n in notifs
            if n.get("is_http_login") and str(n.get("notification_id") or "").strip()
        ]
        if not targets:
            targets = ["http-login"]
        dismissed: list[str] = []
        async with aiohttp.ClientSession() as session:
            for nid in targets:
                ok = await self.ha_client.call_service(
                    session,
                    "persistent_notification",
                    "dismiss",
                    {"notification_id": nid},
                )
                if ok:
                    dismissed.append(nid)
        if not dismissed:
            raise RuntimeError("Login-Meldungen konnten nicht quittiert werden.")
        self._append_security_activity(
            "dismiss_login",
            f"{len(dismissed)} Login-Meldung(en) quittiert ({', '.join(dismissed)}).",
        )
        if isinstance(sec, dict) and isinstance(sec.get("notifications"), list):
            sec["notifications"] = [
                n for n in sec["notifications"] if str(n.get("notification_id") or "") not in dismissed
            ]
            sec["activity_log"] = list(self._security_state.get("activity_log") or [])[:30]
        await self._sync_tile()
        return {
            "ok": True,
            "dismissed": dismissed,
            "message": f"{len(dismissed)} Login-Meldung(en) in Home Assistant gelöscht.",
        }

    async def unban_ip(self, ip: str) -> dict[str, Any]:
        """Remove a banned IP address from `/config/ip_bans.yaml`."""
        clean_ip = (ip or "").strip()
        removed = _remove_ip_from_bans_file(self.ha_config_dir, clean_ip)
        if not removed:
            raise ValueError(f"IP {clean_ip} wurde in ip_bans.yaml nicht gefunden.")
        self._append_security_activity(
            "unban_ip",
            f"IP {clean_ip} aus ip_bans.yaml entfernt (HA-Core-Neustart erforderlich).",
            ip=clean_ip,
        )
        sec = self.latest_status.get("security")
        if isinstance(sec, dict):
            sec["banned_ips"] = _read_ip_bans(self.ha_config_dir)
            sec["activity_log"] = list(self._security_state.get("activity_log") or [])[:30]
        await self._sync_tile()
        return {
            "ok": True,
            "ip": clean_ip,
            "restart_required": True,
            "message": f"IP {clean_ip} aus ip_bans.yaml entfernt. Bitte Home Assistant Core neu starten, damit die Entsperrung wirksam wird.",
        }

    async def set_security_config(self, *, auto_dismiss_scanners: bool) -> dict[str, Any]:
        """Persist the optional auto-dismiss toggle for pure bot/scanner `http-login` notifications."""
        val = bool(auto_dismiss_scanners)
        self._security_state["auto_dismiss_scanners"] = val
        self._append_security_activity(
            "config",
            f"Automatisches Quittieren reiner Bot-/Scanner-Meldungen {'aktiviert' if val else 'deaktiviert'}.",
        )
        sec = self.latest_status.get("security")
        if isinstance(sec, dict):
            sec["auto_dismiss_scanners"] = val
            sec["activity_log"] = list(self._security_state.get("activity_log") or [])[:30]
        await self._sync_tile()
        return {
            "ok": True,
            "auto_dismiss_scanners": val,
            "message": (
                "Reine Bot-/Scanner-Meldungen werden ab sofort automatisch quittiert."
                if val
                else "Automatisches Quittieren deaktiviert."
            ),
        }

