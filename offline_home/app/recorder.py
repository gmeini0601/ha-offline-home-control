"""Local WebRTC-to-MP4 event camera recorder with configurable duration and 30-day retention."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp

from .controllers import ClientWSManager
from .ha_ws import _connect_and_auth_ha_ws
from .storage import Device, DeviceStore

logger = logging.getLogger(__name__)

TRIGGER_LABELS: dict[str, str] = {
    "doorbell": "Klingeln",
    "person": "Person",
    "motion": "Bewegung",
    "blu_motion": "BLU Bewegung",
    "garage_door": "Garagentor",
    "garage_door_motion": "Tor + Bewegung",
    "manual": "Manuell",
    "preroll_doorbell": "Klingeln · Vorlauf",
    "preroll_person": "Person · Vorlauf",
    "preroll_motion": "Bewegung · Vorlauf",
}

DEFAULT_GARAGE_MOTION_ENTITY_ID = "binary_sensor.bthome_sensor_2019_bewegung"
GARAGE_DOOR_CONTACT_ENTITIES: tuple[str, ...] = (
    "binary_sensor.garagentor_1_kontakt",
    "binary_sensor.garagentor_2_kontakt",
)

_WEBRTC_CONFIG_TTL_SECONDS = 600.0
_ICE_MAX_GATHER_SECONDS = 0.9
_ICE_POST_SRFLX_GRACE_SECONDS = 0.12
RECORDING_EXTENSION_SECONDS = 20
RECORDING_MAX_DURATION_SECONDS = 60


@dataclass
class _ActiveRecording:
    camera_id: str
    trigger: str
    started_mono: float
    deadline_mono: float
    max_deadline_mono: float
    extended_count: int = 0

_EVENT_SUFFIX_RE = re.compile(
    r"_(bewegung|klingeln|motion|doorbell|person|chime|sound|geraeusch)$",
    re.IGNORECASE,
)
_FILENAME_RE = re.compile(
    r"^(?P<ts>\d{8}_\d{6})__(?P<cam>[a-z0-9_]+)__(?P<trigger>[a-z_]+)\.mp4$"
)
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def sanitize_nest_sdp(sdp: str) -> str:
    """Fix Google Nest SDM answer SDP quirks for aiortc (missing foundation & ssltcp lines)."""
    fixed: list[str] = []
    idx = 1
    for line in sdp.splitlines():
        if line.startswith("a=candidate:"):
            val = line[len("a=candidate:") :]
            if " ssltcp " in val.lower():
                continue
            if val.startswith(" "):
                line = f"a=candidate:nest{idx}{val}"
                idx += 1
        fixed.append(line)
    return "\r\n".join(fixed) + "\r\n"


def _camera_slug(entity_id: str) -> str:
    return _SAFE_SLUG_RE.sub("_", entity_id.lower().strip()).strip("_") or "camera"


def _match_camera_for_event_entity(
    event_entity_id: str,
    friendly_name: str,
    devices: list[Device],
) -> Device | None:
    """Match an HA event.* entity (e.g. event.haustur_hausture_bewegung) to its ha_camera."""
    cameras = [d for d in devices if d.type == "ha_camera"]
    if not cameras:
        return None

    raw_slug = event_entity_id.split(".", 1)[1].lower() if "." in event_entity_id else event_entity_id.lower()
    stripped = _EVENT_SUFFIX_RE.sub("", raw_slug)

    # 1. Exact prefix match (event.haustur_hausture_bewegung -> camera.haustur_hausture)
    for cam in cameras:
        cam_eid = (cam.ha_entity_id or cam.id).lower()
        cam_slug = cam_eid.split(".", 1)[1] if "." in cam_eid else cam_eid
        if cam_slug == stripped or raw_slug.startswith(cam_slug + "_"):
            return cam

    # 2. Token overlap against camera id/name/room
    tokens = {t for t in re.split(r"[^a-z0-9äöüß]+", f"{stripped} {friendly_name.lower()}") if len(t) >= 3}
    tokens -= {"bewegung", "klingeln", "motion", "doorbell", "person", "camera", "kamera", "event"}
    if tokens:
        best_cam: Device | None = None
        best_score = 0
        for cam in cameras:
            hay = f"{cam.id} {cam.name} {cam.room}".lower()
            score = sum(1 for tok in tokens if tok in hay)
            if score > best_score:
                best_score = score
                best_cam = cam
        if best_cam is not None:
            return best_cam

    # 3. Single camera fallback
    if len(cameras) == 1:
        return cameras[0]
    return None


def _match_camera_by_ha_device_id(
    ha_device_id: str,
    devices: list[Device],
    device_to_camera: dict[str, str] | None = None,
) -> Device | None:
    """Resolve an HA device_id (from nest_event) to its ha_camera Device."""
    if not ha_device_id:
        return None
    cameras = [d for d in devices if d.type == "ha_camera"]
    if not cameras:
        return None

    mapped_eid = (device_to_camera or {}).get(ha_device_id)
    for cam in cameras:
        cam_eid = cam.ha_entity_id or cam.id
        if mapped_eid and cam_eid == mapped_eid:
            return cam
        if isinstance(cam.extra, dict) and str(cam.extra.get("ha_device_id") or "") == ha_device_id:
            return cam
    return None


def _find_garage_camera(devices: list[Device]) -> Device | None:
    """Locate the Garage camera (prefers camera.garage_garage_camera, then any ha_camera with 'garage')."""
    cameras = [d for d in devices if d.type == "ha_camera"]
    for cam in cameras:
        cid = (cam.ha_entity_id or cam.id or "").lower()
        if cid == "camera.garage_garage_camera":
            return cam
    for cam in cameras:
        haystack = f"{cam.ha_entity_id or ''} {cam.id} {cam.name} {cam.room}".lower()
        if "garage" in haystack:
            return cam
    return None


def classify_camera_event(
    event_type: str,
    event_data: dict[str, Any],
    devices: list[Device],
    *,
    trigger_mode: str = "all",
    device_to_camera: dict[str, str] | None = None,
    garage_motion_entity_id: str | None = DEFAULT_GARAGE_MOTION_ENTITY_ID,
) -> tuple[str | None, str]:
    """Return (camera_entity_id, trigger_kind) if an HA event should trigger recording."""
    if not isinstance(event_data, dict):
        return None, ""

    trigger_kind = ""
    camera: Device | None = None

    if event_type == "state_changed":
        entity_id = str(event_data.get("entity_id") or "")
        old_state = event_data.get("old_state")
        new_state = event_data.get("new_state")
        if not isinstance(old_state, dict) or not isinstance(new_state, dict):
            return None, ""

        old_val = str(old_state.get("state") or "").strip().lower()
        new_val = str(new_state.get("state") or "").strip().lower()
        if not new_val or new_val in ("unknown", "unavailable", "none") or new_val == old_val:
            return None, ""

        # Instant local Garage triggers (< 1s latency): BLU Motion (Reserve) & Garage Door 1/2 contacts
        blu_eid = (garage_motion_entity_id or "").strip().lower()
        eid_lower = entity_id.lower()
        if blu_eid and eid_lower == blu_eid:
            if new_val == "on" and old_val != "on":
                cam = _find_garage_camera(devices)
                if cam is not None:
                    return cam.ha_entity_id or cam.id, "blu_motion"
            return None, ""

        if eid_lower in GARAGE_DOOR_CONTACT_ENTITIES:
            if new_val == "on" and old_val == "off":
                cam = _find_garage_camera(devices)
                if cam is not None:
                    return cam.ha_entity_id or cam.id, "garage_door"
            return None, ""

        if not entity_id.startswith("event."):
            return None, ""

        attrs = new_state.get("attributes") or {}
        device_class = str(attrs.get("device_class") or "").lower()
        ev_subtype = str(attrs.get("event_type") or "").lower()
        friendly = str(attrs.get("friendly_name") or "")

        if (
            device_class == "doorbell"
            or ev_subtype in ("ring", "doorbell_chime")
            or "klingel" in eid_lower
            or "doorbell" in eid_lower
        ):
            trigger_kind = "doorbell"
        elif ev_subtype == "camera_person" or "person" in ev_subtype:
            trigger_kind = "person"
        elif (
            device_class == "motion"
            or ev_subtype in ("camera_motion", "camera_sound", "motion")
            or "bewegung" in eid_lower
            or "motion" in eid_lower
        ):
            trigger_kind = "motion"
        else:
            return None, ""

        camera = _match_camera_for_event_entity(entity_id, friendly, devices)

    elif event_type == "nest_event":
        nest_type = str(event_data.get("type") or "").lower()
        if nest_type in ("doorbell_chime", "ring"):
            trigger_kind = "doorbell"
        elif nest_type == "camera_person":
            trigger_kind = "person"
        elif nest_type in ("camera_motion", "camera_sound"):
            trigger_kind = "motion"
        else:
            return None, ""

        # 1. Exact match via HA device_id (works cleanly for multi-camera setups)
        ev_dev_id = str(event_data.get("device_id") or "").strip()
        if ev_dev_id:
            camera = _match_camera_by_ha_device_id(ev_dev_id, devices, device_to_camera)

        # 2. Doorbell hint or single-camera fallback
        cameras = [d for d in devices if d.type == "ha_camera"]
        if camera is None and trigger_kind == "doorbell":
            for cam in cameras:
                h = f"{cam.id} {cam.name} {cam.model or ''}".lower()
                if any(k in h for k in ("haustür", "haustur", "doorbell", "klingel")):
                    camera = cam
                    break
        if camera is None and len(cameras) == 1:
            camera = cameras[0]
    else:
        return None, ""

    if not camera or not trigger_kind:
        return None, ""

    if trigger_mode == "doorbell_only" and trigger_kind != "doorbell":
        return None, ""
    if trigger_mode == "person_doorbell" and trigger_kind not in ("person", "doorbell"):
        return None, ""

    return camera.ha_entity_id or camera.id, trigger_kind


def extract_nest_event_meta(
    event_type: str,
    event_data: dict[str, Any],
    devices: list[Device],
    *,
    trigger_mode: str = "all",
    device_to_camera: dict[str, str] | None = None,
    camera_to_device: dict[str, str] | None = None,
) -> tuple[str | None, str | None, str | None, str]:
    """Extract (camera_entity_id, ha_device_id, nest_event_id, trigger_kind) for Nest Pre-Roll clips."""
    camera_id, trigger_kind = classify_camera_event(
        event_type,
        event_data,
        devices,
        trigger_mode=trigger_mode,
        device_to_camera=device_to_camera,
    )
    if not camera_id or not trigger_kind:
        return None, None, None, ""

    nest_event_id = ""
    ha_device_id = ""

    if event_type == "nest_event":
        nest_event_id = str(event_data.get("nest_event_id") or "").strip()
        ha_device_id = str(event_data.get("device_id") or "").strip()
    elif event_type == "state_changed":
        new_state = event_data.get("new_state") or {}
        attrs = new_state.get("attributes") or {} if isinstance(new_state, dict) else {}
        nest_event_id = str(attrs.get("nest_event_id") or "").strip()

    if not nest_event_id:
        return None, None, None, ""

    if not ha_device_id:
        ha_device_id = str((camera_to_device or {}).get(camera_id) or "").strip()
    if not ha_device_id:
        for dev in devices:
            if dev.type == "ha_camera" and (dev.ha_entity_id or dev.id) == camera_id:
                if isinstance(dev.extra, dict):
                    ha_device_id = str(dev.extra.get("ha_device_id") or "").strip()
                break

    if not ha_device_id:
        return None, None, None, ""

    return camera_id, ha_device_id, nest_event_id, trigger_kind


class CameraRecorderManager:
    """Manages local WebRTC-to-MP4 camera recordings and automatic retention cleanup."""

    def __init__(
        self,
        *,
        recordings_dir: Path,
        token: str | None,
        api_base: str,
        store: DeviceStore,
        ws_bridge: ClientWSManager,
        enabled: bool = True,
        duration_seconds: int = 25,
        retention_days: int = 30,
        cooldown_seconds: int = 30,
        trigger_mode: str = "all",
    ) -> None:
        self.recordings_dir = recordings_dir
        self.token = token
        self.api_base = api_base
        self.store = store
        self.ws_bridge = ws_bridge
        self.enabled = enabled
        self.duration_seconds = max(10, min(int(duration_seconds), 120))
        self.retention_days = max(1, min(int(retention_days), 365))
        self.cooldown_seconds = max(5, min(int(cooldown_seconds), 300))
        self.trigger_mode = trigger_mode

        self._active_cameras: set[str] = set()
        self._active_sessions: dict[str, _ActiveRecording] = {}
        self._last_started: dict[str, float] = {}
        self._last_started_trigger: dict[str, str] = {}
        self._tasks: set[asyncio.Task] = set()
        self._cleanup_task: asyncio.Task | None = None
        self._warmup_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

        # Pre-warmed HA camera metadata & WebRTC client config cache
        self._device_to_camera: dict[str, str] = {}
        self._camera_to_device: dict[str, str] = {}
        self._webrtc_config_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._seen_nest_events: dict[str, float] = {}
        self._preroll_404_streak: dict[str, int] = {}
        self._garage_motion_entity_fn: Any = None
        self._last_local_trigger: dict[str, float] = {}

    def set_garage_motion_entity_fn(self, fn: Any) -> None:
        self._garage_motion_entity_fn = fn

    def _get_garage_motion_entity_id(self) -> str:
        if callable(self._garage_motion_entity_fn):
            try:
                val = str(self._garage_motion_entity_fn() or "").strip()
                if val:
                    return val
            except Exception:  # noqa: BLE001
                pass
        return DEFAULT_GARAGE_MOTION_ENTITY_ID

    @property
    def active_cameras(self) -> list[str]:
        return sorted(self._active_cameras)

    async def start(self) -> None:
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        self._stop_event.clear()
        removed = self.cleanup_old_recordings()
        if removed:
            logger.info("Aufnahmen-Bereinigung beim Start: %d alte Dateien entfernt.", removed)
        if not self._cleanup_task or self._cleanup_task.done():
            self._cleanup_task = asyncio.create_task(
                self._retention_loop(), name="recording-retention-cleanup"
            )
        if self.token and (not self._warmup_task or self._warmup_task.done()):
            self._warmup_task = asyncio.create_task(
                self._warm_up_cameras(), name="recording-camera-warmup"
            )

    async def stop(self) -> None:
        self._stop_event.set()
        for bg_task_attr in ("_cleanup_task", "_warmup_task"):
            bg_task = getattr(self, bg_task_attr, None)
            if bg_task is not None:
                bg_task.cancel()
                try:
                    await bg_task
                except asyncio.CancelledError:
                    pass
                setattr(self, bg_task_attr, None)

        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
        self._active_cameras.clear()
        self._active_sessions.clear()

    def _sync_device_map_from_store(self, devices: list[Device]) -> None:
        for dev in devices:
            if dev.type != "ha_camera":
                continue
            cam_eid = dev.ha_entity_id or dev.id
            ha_dev_id = str(dev.extra.get("ha_device_id") or "").strip() if isinstance(dev.extra, dict) else ""
            if ha_dev_id and cam_eid:
                self._device_to_camera[ha_dev_id] = cam_eid
                self._camera_to_device[cam_eid] = ha_dev_id

    async def _warm_up_cameras(self) -> None:
        """Pre-load HA camera device_id mappings and cache WebRTC client configs."""
        if not self.token:
            return
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=1.5)
            return
        except asyncio.TimeoutError:
            pass

        ha_ws = None
        try:
            ha_ws = await _connect_and_auth_ha_ws(self.api_base, self.token)
            await ha_ws.send(json.dumps({"id": 1, "type": "config/entity_registry/list"}))
            raw = await asyncio.wait_for(ha_ws.recv(), timeout=8)
            msg = json.loads(raw)
            camera_eids: list[str] = []
            if msg.get("success") and isinstance(msg.get("result"), list):
                for entry in msg["result"]:
                    if not isinstance(entry, dict):
                        continue
                    eid = str(entry.get("entity_id") or "")
                    did = str(entry.get("device_id") or "")
                    if eid.startswith("camera."):
                        camera_eids.append(eid)
                        if did:
                            self._device_to_camera[did] = eid
                            self._camera_to_device[eid] = did

            req_id = 2
            warmed = 0
            for cam_eid in camera_eids:
                if self._stop_event.is_set():
                    break
                await ha_ws.send(
                    json.dumps(
                        {
                            "id": req_id,
                            "type": "camera/webrtc/get_client_config",
                            "entity_id": cam_eid,
                        }
                    )
                )
                cfg_raw = await asyncio.wait_for(ha_ws.recv(), timeout=6)
                cfg_msg = json.loads(cfg_raw)
                if cfg_msg.get("success") and isinstance(cfg_msg.get("result"), dict):
                    self._webrtc_config_cache[cam_eid] = (time.monotonic(), cfg_msg["result"])
                    warmed += 1
                req_id += 1

            if camera_eids:
                # Pre-import aiortc/av in a worker thread so even the first recording after restart starts in ~1.2s
                def _preload_aiortc() -> None:
                    import aiortc  # noqa: F401
                    from aiortc.contrib.media import MediaRecorder  # noqa: F401

                try:
                    await asyncio.to_thread(_preload_aiortc)
                except Exception:  # noqa: BLE001
                    pass
                logger.info(
                    "Kamera-Recorder vorgewärmt: %d Kamera(s) zugeordnet, %d WebRTC-Configs gecacht.",
                    len(self._device_to_camera),
                    warmed,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.debug("Kamera-Vorwärmung übersprungen: %s", exc)
        finally:
            if ha_ws is not None:
                try:
                    await ha_ws.close()
                except Exception:  # noqa: BLE001
                    pass

    def _get_cached_webrtc_config(self, camera_id: str) -> dict[str, Any] | None:
        cached = self._webrtc_config_cache.get(camera_id)
        if not cached:
            return None
        ts, cfg = cached
        if time.monotonic() - ts > _WEBRTC_CONFIG_TTL_SECONDS:
            self._webrtc_config_cache.pop(camera_id, None)
            return None
        return cfg

    def _ha_api_bases(self) -> list[str]:
        base = self.api_base.rstrip("/")
        bases = [base]
        if base == "http://supervisor/core/api":
            bases.append("http://127.0.0.1:8123/api")
        return bases

    async def _retention_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=3600)
                break
            except asyncio.TimeoutError:
                removed = self.cleanup_old_recordings()
                if removed:
                    logger.info(
                        "Aufnahmen-Bereinigung: %d Dateien älter als %d Tage gelöscht.",
                        removed,
                        self.retention_days,
                    )

    def cleanup_old_recordings(self, *, now_ts: float | None = None) -> int:
        """Delete MP4 recordings older than retention_days and stale partial files."""
        if not self.recordings_dir.is_dir():
            return 0

        now = now_ts if now_ts is not None else time.time()
        cutoff = now - (self.retention_days * 86400)
        part_cutoff = now - 600
        removed = 0

        for entry in self.recordings_dir.iterdir():
            if not entry.is_file():
                continue
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue

            if entry.name.endswith(".part.mp4") and mtime < part_cutoff:
                try:
                    entry.unlink()
                    removed += 1
                except OSError:
                    pass
            elif entry.name.endswith(".mp4") and not entry.name.endswith(".part.mp4") and mtime < cutoff:
                try:
                    entry.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    async def on_ha_event(self, event_type: str, event_data: dict[str, Any]) -> bool:
        """Inspect an HA event and spawn Nest Pre-Roll clip archiving + Turbo WebRTC recording."""
        if not self.enabled or not self.token:
            return False

        devices = await self.store.list_devices()
        self._sync_device_map_from_store(devices)

        garage_motion_eid = self._get_garage_motion_entity_id()
        camera_id, trigger_kind = classify_camera_event(
            event_type,
            event_data,
            devices,
            trigger_mode=self.trigger_mode,
            device_to_camera=self._device_to_camera,
            garage_motion_entity_id=garage_motion_eid,
        )
        if not camera_id or not trigger_kind:
            return False

        now_mono = time.monotonic()
        is_local_garage_trigger = trigger_kind in ("blu_motion", "garage_door")
        if is_local_garage_trigger:
            if camera_id in self._active_sessions:
                if self._extend_active_recording(camera_id, trigger=trigger_kind, now_mono=now_mono):
                    return True
            webrtc_scheduled = self._schedule_recording(
                camera_id,
                trigger=trigger_kind,
                duration_seconds=self.duration_seconds,
                respect_cooldown=True,
            )
            if webrtc_scheduled:
                self._last_local_trigger[camera_id] = now_mono
            return webrtc_scheduled

        # Suppress duplicate Nest clips if a local BLU Motion / Garage Door clip just started within cooldown
        last_local = self._last_local_trigger.get(camera_id, 0.0)
        if camera_id in self._active_cameras or (now_mono - last_local) < self.cooldown_seconds:
            logger.debug(
                "Nest-Event (%s) für %s unterdrückt — lokaler Sofort-Clip läuft bereits oder im Cooldown.",
                trigger_kind,
                camera_id,
            )
            return False

        preroll_scheduled = False
        pr_cam, ha_dev_id, nest_event_id, pr_trigger = extract_nest_event_meta(
            event_type,
            event_data,
            devices,
            trigger_mode=self.trigger_mode,
            device_to_camera=self._device_to_camera,
            camera_to_device=self._camera_to_device,
        )
        if pr_cam and ha_dev_id and nest_event_id and pr_trigger:
            preroll_scheduled = self._schedule_nest_preroll_clip(
                pr_cam,
                ha_device_id=ha_dev_id,
                nest_event_id=nest_event_id,
                trigger=pr_trigger,
            )

        webrtc_scheduled = self._schedule_recording(
            camera_id,
            trigger=trigger_kind,
            duration_seconds=self.duration_seconds,
            respect_cooldown=True,
        )
        return webrtc_scheduled or preroll_scheduled

    def _schedule_nest_preroll_clip(
        self,
        camera_id: str,
        *,
        ha_device_id: str,
        nest_event_id: str,
        trigger: str,
    ) -> bool:
        """Archive Google Nest's Pre-Roll event MP4 clip (deduplicated by nest_event_id)."""
        now = time.monotonic()
        # Prune stale event IDs (> 30 min)
        stale_keys = [k for k, ts in self._seen_nest_events.items() if now - ts > 1800.0]
        for k in stale_keys:
            self._seen_nest_events.pop(k, None)

        dedup_key = f"{ha_device_id}:{nest_event_id}"
        if dedup_key in self._seen_nest_events:
            return False
        self._seen_nest_events[dedup_key] = now

        task = asyncio.create_task(
            self._fetch_and_save_nest_preroll_clip(
                camera_id=camera_id,
                ha_device_id=ha_device_id,
                nest_event_id=nest_event_id,
                trigger=trigger,
            ),
            name=f"preroll-{camera_id}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _download_nest_event_media(
        self,
        ha_device_id: str,
        nest_event_id: str,
    ) -> tuple[int, bytes, str]:
        """Fetch /api/nest/event_media/{device_id}/{event_id} from Home Assistant."""
        assert self.token is not None
        headers = {"Authorization": f"Bearer {self.token}"}
        path_suffix = f"/nest/event_media/{quote(ha_device_id, safe='')}/{quote(nest_event_id, safe='')}"
        timeout = aiohttp.ClientTimeout(total=10.0)
        last_status = 0

        async with aiohttp.ClientSession(timeout=timeout) as session:
            for base in self._ha_api_bases():
                url = f"{base}{path_suffix}"
                try:
                    async with session.get(url, headers=headers) as resp:
                        last_status = resp.status
                        if resp.status == 200:
                            data = await resp.read()
                            ct = str(resp.headers.get("Content-Type") or "").lower()
                            return 200, data, ct
                        if resp.status == 404:
                            return 404, b"", ""
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Nest Event-Media Abruf %s fehlgeschlagen: %s", url, exc)
        return last_status, b"", ""

    async def _fetch_and_save_nest_preroll_clip(
        self,
        *,
        camera_id: str,
        ha_device_id: str,
        nest_event_id: str,
        trigger: str,
    ) -> bool:
        """Retry fetching a Google Nest Pre-Roll MP4 clip from HA and persist it locally."""
        delays = (2.5, 5.0) if self._preroll_404_streak.get(ha_device_id, 0) >= 3 else (2.0, 4.0, 6.0, 8.0)
        mp4_bytes: bytes | None = None

        for delay in delays:
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                return False
            except asyncio.TimeoutError:
                pass

            status, data, content_type = await self._download_nest_event_media(
                ha_device_id, nest_event_id
            )
            if status == 200 and len(data) > 4096 and (
                "video/mp4" in content_type or b"ftyp" in data[:64]
            ):
                mp4_bytes = data
                self._preroll_404_streak[ha_device_id] = 0
                break
            if status == 200:
                # HA returned an image/snapshot rather than MP4 video; stop retrying
                return False

        if not mp4_bytes:
            self._preroll_404_streak[ha_device_id] = self._preroll_404_streak.get(ha_device_id, 0) + 1
            logger.debug(
                "Kein Nest Vorlauf-MP4 für %s verfügbar (Event %s).",
                camera_id,
                nest_event_id[:16],
            )
            return False

        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = _camera_slug(camera_id)
        preroll_trigger = f"preroll_{trigger}" if f"preroll_{trigger}" in TRIGGER_LABELS else "preroll_motion"
        final_name = f"{stamp}__{slug}__{preroll_trigger}.mp4"
        final_path = self.recordings_dir / final_name
        part_path = self.recordings_dir / f".{stamp}__{slug}__{preroll_trigger}.part.mp4"

        try:
            part_path.write_bytes(mp4_bytes)
            os.replace(part_path, final_path)
            devices = await self.store.list_devices()
            saved_meta = self._build_entry(final_path, devices)
            logger.info(
                "Nest Vorlauf-Clip gespeichert: %s (%.1f KB)",
                final_name,
                len(mp4_bytes) / 1024.0,
            )
            await self.ws_bridge.broadcast(
                {
                    "type": "recording_status",
                    "active_cameras": self.active_cameras,
                    "completed": saved_meta,
                }
            )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Nest Vorlauf-Clip speichern für %s fehlgeschlagen: %s", camera_id, exc)
            part_path.unlink(missing_ok=True)
            return False

    def start_manual_recording(
        self,
        camera_id: str,
        *,
        duration_seconds: int | None = None,
    ) -> bool:
        """Start a manual recording immediately for camera_id."""
        if not self.token:
            return False
        dur = (
            max(5, min(int(duration_seconds), 120))
            if duration_seconds is not None
            else self.duration_seconds
        )
        return self._schedule_recording(
            camera_id,
            trigger="manual",
            duration_seconds=dur,
            respect_cooldown=False,
        )

    def _extend_active_recording(
        self,
        camera_id: str,
        *,
        trigger: str,
        now_mono: float | None = None,
    ) -> bool:
        """Dynamically extend a running recording on BLU Garage / door activity (up to max cap)."""
        session = self._active_sessions.get(camera_id)
        if session is None:
            return False

        now = now_mono if now_mono is not None else time.monotonic()
        should_extend = False
        upgraded = False

        if trigger == "blu_motion" and session.trigger in (
            "garage_door",
            "garage_door_motion",
            "blu_motion",
            "motion",
            "person",
        ):
            should_extend = True
            if session.trigger == "garage_door":
                session.trigger = "garage_door_motion"
                upgraded = True
        elif trigger == "garage_door" and session.trigger in ("blu_motion", "garage_door_motion"):
            should_extend = True
            if session.trigger == "blu_motion":
                session.trigger = "garage_door_motion"
                upgraded = True

        if not should_extend:
            return False

        new_deadline = min(session.max_deadline_mono, now + float(RECORDING_EXTENSION_SECONDS))
        extended = False
        if new_deadline > session.deadline_mono:
            session.deadline_mono = new_deadline
            session.extended_count += 1
            extended = True

        self._last_local_trigger[camera_id] = now
        self._last_started_trigger[camera_id] = session.trigger

        if extended or upgraded:
            remaining = max(0.0, session.deadline_mono - now)
            logger.info(
                "Laufende Aufnahme für %s dynamisch verlängert (Event: %s -> Auslöser: %s, Restzeit: %.0fs, Verlängerungen: %d).",
                camera_id,
                trigger,
                TRIGGER_LABELS.get(session.trigger, session.trigger),
                remaining,
                session.extended_count,
            )
        return True

    def _schedule_recording(
        self,
        camera_id: str,
        *,
        trigger: str,
        duration_seconds: int,
        respect_cooldown: bool,
    ) -> bool:
        if camera_id in self._active_cameras:
            logger.debug("Aufnahme für %s läuft bereits — überspringe (%s).", camera_id, trigger)
            return False

        now = time.monotonic()
        if respect_cooldown:
            last = self._last_started.get(camera_id, 0.0)
            last_trig = self._last_started_trigger.get(camera_id, "")
            bypass_for_blu_after_door = trigger == "blu_motion" and last_trig == "garage_door"
            if not bypass_for_blu_after_door and (now - last < self.cooldown_seconds):
                logger.debug(
                    "Aufnahme für %s im Cooldown (%.0fs/%ds) — überspringe (%s).",
                    camera_id,
                    now - last,
                    self.cooldown_seconds,
                    trigger,
                )
                return False
            if bypass_for_blu_after_door and (now - last < self.cooldown_seconds):
                logger.info(
                    "Cooldown für %s übersprungen: BLU Garage startet sofort nach Garagentor-Clip (%.1fs nach Tor-Öffnung).",
                    camera_id,
                    now - last,
                )

        safe_trigger = trigger if trigger in TRIGGER_LABELS else "motion"
        max_dur = max(RECORDING_MAX_DURATION_SECONDS, int(duration_seconds))
        session = _ActiveRecording(
            camera_id=camera_id,
            trigger=safe_trigger,
            started_mono=now,
            deadline_mono=now + float(duration_seconds),
            max_deadline_mono=now + float(max_dur),
        )
        self._active_cameras.add(camera_id)
        self._active_sessions[camera_id] = session
        self._last_started[camera_id] = now
        self._last_started_trigger[camera_id] = safe_trigger
        task = asyncio.create_task(
            self._run_recording_job(
                camera_id,
                trigger=safe_trigger,
                duration_seconds=duration_seconds,
                session=session,
            ),
            name=f"rec-{camera_id}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _run_recording_job(
        self,
        camera_id: str,
        *,
        trigger: str,
        duration_seconds: int,
        session: _ActiveRecording | None = None,
    ) -> None:
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = _camera_slug(camera_id)
        safe_trigger = trigger if trigger in TRIGGER_LABELS else "motion"
        part_path = self.recordings_dir / f".{stamp}__{slug}__{safe_trigger}.part.mp4"

        logger.info(
            "Starte Kamera-Aufnahme: %s (Auslöser: %s, Dauer: %ds, max. %ds)",
            camera_id,
            TRIGGER_LABELS.get(safe_trigger, safe_trigger),
            duration_seconds,
            max(RECORDING_MAX_DURATION_SECONDS, int(duration_seconds)),
        )
        await self.ws_bridge.broadcast(
            {
                "type": "recording_status",
                "active_cameras": self.active_cameras,
                "started": {"camera_id": camera_id, "trigger": safe_trigger},
            }
        )

        saved_meta: dict[str, Any] | None = None
        try:
            ok = await self._record_webrtc_clip(
                camera_id=camera_id,
                output_path=part_path,
                duration_seconds=duration_seconds,
                session=session,
            )
            final_trigger = session.trigger if session is not None else safe_trigger
            final_trigger = final_trigger if final_trigger in TRIGGER_LABELS else safe_trigger
            final_name = f"{stamp}__{slug}__{final_trigger}.mp4"
            final_path = self.recordings_dir / final_name
            if ok and part_path.is_file() and part_path.stat().st_size > 4096:
                os.replace(part_path, final_path)
                devices = await self.store.list_devices()
                saved_meta = self._build_entry(final_path, devices)
                logger.info(
                    "Kamera-Aufnahme gespeichert: %s (%.1f KB%s)",
                    final_name,
                    final_path.stat().st_size / 1024.0,
                    f", {session.extended_count}× verlängert" if (session and session.extended_count) else "",
                )
            else:
                logger.warning("Kamera-Aufnahme für %s lieferte keine gültigen Daten.", camera_id)
                if part_path.exists():
                    part_path.unlink(missing_ok=True)
        except asyncio.CancelledError:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("Kamera-Aufnahme für %s fehlgeschlagen: %s", camera_id, exc)
            if part_path.exists():
                part_path.unlink(missing_ok=True)
        finally:
            self._active_cameras.discard(camera_id)
            if session is not None:
                if self._active_sessions.get(camera_id) is session:
                    self._active_sessions.pop(camera_id, None)
                self._last_started_trigger[camera_id] = session.trigger
            await self.ws_bridge.broadcast(
                {
                    "type": "recording_status",
                    "active_cameras": self.active_cameras,
                    "completed": saved_meta,
                }
            )

    async def _record_webrtc_clip(
        self,
        *,
        camera_id: str,
        output_path: Path,
        duration_seconds: int,
        session: _ActiveRecording | None = None,
    ) -> bool:
        """Connect to Home Assistant WebRTC API using aiortc (Turbo startup) and write MP4."""
        from aiortc import (
            RTCConfiguration,
            RTCIceServer,
            RTCPeerConnection,
            RTCSessionDescription,
        )
        from aiortc.contrib.media import MediaRecorder

        assert self.token is not None
        t_start = time.monotonic()
        ha_ws = None
        ws_task: asyncio.Task | None = None
        pc = None
        recorder = None
        tracks_received = 0
        used_cached_cfg = False

        try:
            # Start HA WebSocket connect in parallel while preparing WebRTC offer & ICE
            ws_task = asyncio.create_task(_connect_and_auth_ha_ws(self.api_base, self.token))
            cfg = self._get_cached_webrtc_config(camera_id)

            if cfg is not None:
                used_cached_cfg = True
            else:
                ha_ws = await ws_task
                await ha_ws.send(
                    json.dumps(
                        {
                            "id": 1,
                            "type": "camera/webrtc/get_client_config",
                            "entity_id": camera_id,
                        }
                    )
                )
                cfg_msg = json.loads(await asyncio.wait_for(ha_ws.recv(), timeout=8))
                cfg = cfg_msg.get("result") if cfg_msg.get("success") else {}
                if not isinstance(cfg, dict):
                    cfg = {}
                else:
                    self._webrtc_config_cache[camera_id] = (time.monotonic(), cfg)

            ice_servers: list[RTCIceServer] = []
            for srv in (cfg.get("configuration") or {}).get("iceServers", []):
                urls = srv.get("urls")
                if urls:
                    ice_servers.append(
                        RTCIceServer(
                            urls=urls,
                            username=srv.get("username"),
                            credential=srv.get("credential"),
                        )
                    )
            if not ice_servers:
                ice_servers.append(RTCIceServer(urls=["stun:stun.home-assistant.io:3478"]))

            pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))
            pc.addTransceiver("audio", direction="recvonly")
            pc.addTransceiver("video", direction="recvonly")
            data_channel_name = cfg.get("dataChannel") or "dataSendChannel"
            pc.createDataChannel(data_channel_name)

            recorder = MediaRecorder(
                str(output_path),
                options={"movflags": "+faststart"},
            )
            video_ready = asyncio.Event()

            @pc.on("track")
            def on_track(track) -> None:
                nonlocal tracks_received
                tracks_received += 1
                recorder.addTrack(track)
                if track.kind == "video":
                    video_ready.set()

            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)

            # Fast ICE gathering: proceed shortly after first srflx candidate (max 0.9s vs 3.0s)
            t_ice = time.monotonic()
            srflx_seen_at: float | None = None
            while pc.iceGatheringState != "complete":
                elapsed = time.monotonic() - t_ice
                if elapsed >= _ICE_MAX_GATHER_SECONDS:
                    break
                sdp_now = pc.localDescription.sdp if pc.localDescription else ""
                if " typ srflx " in sdp_now:
                    if srflx_seen_at is None:
                        srflx_seen_at = elapsed
                    elif elapsed - srflx_seen_at >= _ICE_POST_SRFLX_GRACE_SECONDS:
                        break
                await asyncio.sleep(0.025)

            if ha_ws is None:
                ha_ws = await ws_task

            await ha_ws.send(
                json.dumps(
                    {
                        "id": 2,
                        "type": "camera/webrtc/offer",
                        "entity_id": camera_id,
                        "offer": pc.localDescription.sdp,
                    }
                )
            )

            answer_sdp: str | None = None
            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                rem = max(0.5, deadline - time.monotonic())
                raw = await asyncio.wait_for(ha_ws.recv(), timeout=rem)
                msg = json.loads(raw)
                if msg.get("type") == "event" and msg.get("id") == 2:
                    ev = msg.get("event") or {}
                    ev_type = ev.get("type")
                    if ev_type == "answer" and isinstance(ev.get("answer"), str):
                        answer_sdp = ev["answer"]
                        break
                    if ev_type == "error":
                        if used_cached_cfg:
                            self._webrtc_config_cache.pop(camera_id, None)
                        raise RuntimeError(ev.get("message") or "HA WebRTC-Fehler")
                elif msg.get("type") == "result" and msg.get("id") == 2 and msg.get("success") is False:
                    if used_cached_cfg:
                        self._webrtc_config_cache.pop(camera_id, None)
                    err = msg.get("error") or {}
                    raise RuntimeError(err.get("message") or "HA WebRTC-Offer abgelehnt")

            if not answer_sdp:
                if used_cached_cfg:
                    self._webrtc_config_cache.pop(camera_id, None)
                raise RuntimeError("Keine SDP-Antwort von Home Assistant erhalten.")

            await pc.setRemoteDescription(
                RTCSessionDescription(sdp=sanitize_nest_sdp(answer_sdp), type="answer")
            )

            await recorder.start()
            try:
                await asyncio.wait_for(video_ready.wait(), timeout=8.0)
            except asyncio.TimeoutError:
                pass

            logger.info(
                "WebRTC-Stream für %s bereit nach %.2fs (Cache=%s).",
                camera_id,
                time.monotonic() - t_start,
                "ja" if used_cached_cfg else "nein",
            )

            # Record for the configured (and dynamically extendable) duration or until shutdown
            if session is not None:
                t_ready = time.monotonic()
                max_dur = max(RECORDING_MAX_DURATION_SECONDS, int(duration_seconds))
                session.max_deadline_mono = t_ready + float(max_dur)
                base_deadline = t_ready + float(duration_seconds)
                if session.deadline_mono < base_deadline:
                    session.deadline_mono = base_deadline
                if session.deadline_mono > session.max_deadline_mono:
                    session.deadline_mono = session.max_deadline_mono

                while not self._stop_event.is_set():
                    remaining = session.deadline_mono - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=min(remaining, 1.0))
                    except asyncio.TimeoutError:
                        continue
            else:
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=float(duration_seconds))
                except asyncio.TimeoutError:
                    pass

            return tracks_received > 0
        finally:
            if recorder is not None:
                try:
                    await recorder.stop()
                except Exception:  # noqa: BLE001
                    pass
            if pc is not None:
                try:
                    await pc.close()
                except Exception:  # noqa: BLE001
                    pass
            if ha_ws is None and ws_task is not None:
                if not ws_task.done():
                    ws_task.cancel()
                    try:
                        await ws_task
                    except BaseException:  # noqa: BLE001
                        pass
                else:
                    try:
                        ha_ws = ws_task.result()
                    except Exception:  # noqa: BLE001
                        ha_ws = None
            if ha_ws is not None:
                try:
                    await ha_ws.close()
                except Exception:  # noqa: BLE001
                    pass

    def _build_entry(self, path: Path, devices: list[Device]) -> dict[str, Any]:
        stat = path.stat()
        name = path.name
        m = _FILENAME_RE.match(name)

        cam_slug = m.group("cam") if m else ""
        trigger = m.group("trigger") if m else "motion"
        created_dt = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        if m:
            try:
                created_dt = datetime.strptime(m.group("ts"), "%Y%m%d_%H%M%S").astimezone()
            except ValueError:
                pass

        camera_id = cam_slug
        camera_name = cam_slug.replace("_", " ").title() or "Kamera"
        camera_room = ""
        for dev in devices:
            if dev.type != "ha_camera":
                continue
            eid = dev.ha_entity_id or dev.id
            if _camera_slug(eid) == cam_slug or _camera_slug(dev.id) == cam_slug:
                camera_id = dev.id
                camera_name = dev.name
                camera_room = dev.room
                break

        return {
            "filename": name,
            "camera_id": camera_id,
            "camera_name": camera_name,
            "camera_room": camera_room,
            "trigger": trigger,
            "trigger_label": TRIGGER_LABELS.get(trigger, trigger),
            "size_bytes": stat.st_size,
            "created_at": created_dt.isoformat(timespec="seconds"),
            "video_url": f"./api/recordings/{name}/video",
        }

    async def list_recordings(
        self, *, camera_id: str | None = None
    ) -> dict[str, Any]:
        """Return sorted list of saved MP4 recordings plus storage summary."""
        devices = await self.store.list_devices()
        target_slug = _camera_slug(camera_id) if camera_id else None

        items: list[dict[str, Any]] = []
        total_bytes = 0
        if self.recordings_dir.is_dir():
            files = sorted(
                (
                    p
                    for p in self.recordings_dir.iterdir()
                    if p.is_file()
                    and p.name.endswith(".mp4")
                    and not p.name.endswith(".part.mp4")
                    and not p.name.startswith(".")
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for p in files:
                try:
                    entry = self._build_entry(p, devices)
                except OSError:
                    continue
                total_bytes += entry["size_bytes"]
                if target_slug:
                    if _camera_slug(entry["camera_id"]) != target_slug:
                        continue
                items.append(entry)

        return {
            "recordings": items,
            "count": len(items),
            "total_size_bytes": total_bytes,
            "total_size_mb": round(total_bytes / (1024 * 1024), 2),
            "enabled": self.enabled,
            "duration_seconds": self.duration_seconds,
            "retention_days": self.retention_days,
            "cooldown_seconds": self.cooldown_seconds,
            "trigger_mode": self.trigger_mode,
            "active_cameras": self.active_cameras,
            "recordings_dir": str(self.recordings_dir),
        }

    def get_recording_path(self, filename: str) -> Path | None:
        """Safely resolve a recording filename inside recordings_dir."""
        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or ".." in filename
            or not filename.endswith(".mp4")
            or filename.startswith(".")
        ):
            return None
        candidate = (self.recordings_dir / filename).resolve()
        try:
            root = self.recordings_dir.resolve()
            candidate.relative_to(root)
        except ValueError:
            return None
        return candidate if candidate.is_file() else None

    def delete_recording(self, filename: str) -> bool:
        path = self.get_recording_path(filename)
        if path is None:
            return False
        try:
            path.unlink()
            return True
        except OSError:
            return False
