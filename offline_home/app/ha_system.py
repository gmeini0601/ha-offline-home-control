"""Home Assistant System & Supervisor integration for the virtual Home Assistant tile."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any

import aiohttp

from .storage import Device, DeviceStore, utc_now_iso

logger = logging.getLogger(__name__)

HA_SYSTEM_DEVICE_ID = "ha_system:home_assistant"
DEFAULT_HA_WEB_URL = "https://gmeini-ha.duckdns.org/"
DEFAULT_HA_ROOM = "Heizungskeller"

_LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+(ERROR|WARNING)\s+\([^)]*\)\s+\[([^\]]+)\]\s*(.*)$"
)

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
        poll_interval: int = 30,
    ) -> None:
        self.store = store
        self.ha_client = ha_client
        self.ws_bridge = ws_bridge
        self.supervisor_token = (supervisor_token or "").strip() or None
        self.supervisor_root = _derive_supervisor_root(supervisor_api_base)
        self.ha_config_dir = ha_config_dir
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
        }
        self._task: asyncio.Task | None = None
        self._refresh_lock = asyncio.Lock()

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
            all_devs, _, new_cnt = await self.store.merge_scan_results([dev])
            if new_cnt > 0 and self.ws_bridge is not None:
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

                    if include_logs:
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

            # 8. Error log (keep previous if include_logs=False)
            if include_logs:
                error_log_summary = parse_error_log(error_log_text, limit=25)
            else:
                error_log_summary = self.latest_status.get("error_log") or {
                    "error_count": 0,
                    "warning_count": 0,
                    "entries": [],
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
