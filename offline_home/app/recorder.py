"""Local WebRTC-to-MP4 event camera recorder with configurable duration and 30-day retention."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .controllers import ClientWSManager
from .ha_ws import _connect_and_auth_ha_ws
from .storage import Device, DeviceStore

logger = logging.getLogger(__name__)

TRIGGER_LABELS: dict[str, str] = {
    "doorbell": "Klingeln",
    "person": "Person",
    "motion": "Bewegung",
    "manual": "Manuell",
}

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


def classify_camera_event(
    event_type: str,
    event_data: dict[str, Any],
    devices: list[Device],
    *,
    trigger_mode: str = "all",
) -> tuple[str | None, str]:
    """Return (camera_entity_id, trigger_kind) if an HA event should trigger recording."""
    if not isinstance(event_data, dict):
        return None, ""

    trigger_kind = ""
    camera: Device | None = None

    if event_type == "state_changed":
        entity_id = str(event_data.get("entity_id") or "")
        if not entity_id.startswith("event."):
            return None, ""

        old_state = event_data.get("old_state")
        new_state = event_data.get("new_state")
        if not isinstance(old_state, dict) or not isinstance(new_state, dict):
            return None, ""

        old_val = str(old_state.get("state") or "").strip().lower()
        new_val = str(new_state.get("state") or "").strip().lower()
        if not new_val or new_val in ("unknown", "unavailable", "none") or new_val == old_val:
            return None, ""

        attrs = new_state.get("attributes") or {}
        device_class = str(attrs.get("device_class") or "").lower()
        ev_subtype = str(attrs.get("event_type") or "").lower()
        eid_lower = entity_id.lower()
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
        # Match doorbell camera for doorbell_chime, or fallback if single camera
        cameras = [d for d in devices if d.type == "ha_camera"]
        if trigger_kind == "doorbell":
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
        self._last_started: dict[str, float] = {}
        self._tasks: set[asyncio.Task] = set()
        self._cleanup_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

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

    async def stop(self) -> None:
        self._stop_event.set()
        if self._cleanup_task:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
            self._cleanup_task = None

        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
        self._active_cameras.clear()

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
        """Inspect an HA event and spawn a background recording if matched."""
        if not self.enabled or not self.token:
            return False

        devices = await self.store.list_devices()
        camera_id, trigger_kind = classify_camera_event(
            event_type,
            event_data,
            devices,
            trigger_mode=self.trigger_mode,
        )
        if not camera_id or not trigger_kind:
            return False

        return self._schedule_recording(
            camera_id,
            trigger=trigger_kind,
            duration_seconds=self.duration_seconds,
            respect_cooldown=True,
        )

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
            if now - last < self.cooldown_seconds:
                logger.debug(
                    "Aufnahme für %s im Cooldown (%.0fs/%ds) — überspringe (%s).",
                    camera_id,
                    now - last,
                    self.cooldown_seconds,
                    trigger,
                )
                return False

        self._active_cameras.add(camera_id)
        self._last_started[camera_id] = now
        task = asyncio.create_task(
            self._run_recording_job(camera_id, trigger=trigger, duration_seconds=duration_seconds),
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
    ) -> None:
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = _camera_slug(camera_id)
        safe_trigger = trigger if trigger in TRIGGER_LABELS else "motion"
        final_name = f"{stamp}__{slug}__{safe_trigger}.mp4"
        final_path = self.recordings_dir / final_name
        part_path = self.recordings_dir / f".{stamp}__{slug}__{safe_trigger}.part.mp4"

        logger.info(
            "Starte Kamera-Aufnahme: %s (Auslöser: %s, Dauer: %ds) -> %s",
            camera_id,
            TRIGGER_LABELS.get(safe_trigger, safe_trigger),
            duration_seconds,
            final_name,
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
            )
            if ok and part_path.is_file() and part_path.stat().st_size > 4096:
                os.replace(part_path, final_path)
                devices = await self.store.list_devices()
                saved_meta = self._build_entry(final_path, devices)
                logger.info(
                    "Kamera-Aufnahme gespeichert: %s (%.1f KB)",
                    final_name,
                    final_path.stat().st_size / 1024.0,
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
    ) -> bool:
        """Connect to Home Assistant WebRTC API using aiortc and write MP4 (video + audio)."""
        from aiortc import (
            RTCConfiguration,
            RTCIceServer,
            RTCPeerConnection,
            RTCSessionDescription,
        )
        from aiortc.contrib.media import MediaRecorder

        assert self.token is not None
        ha_ws = None
        pc = None
        recorder = None
        tracks_received = 0

        try:
            ha_ws = await _connect_and_auth_ha_ws(self.api_base, self.token)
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

            t0 = time.monotonic()
            while pc.iceGatheringState != "complete" and time.monotonic() - t0 < 3.0:
                await asyncio.sleep(0.05)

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
                        raise RuntimeError(ev.get("message") or "HA WebRTC-Fehler")
                elif msg.get("type") == "result" and msg.get("id") == 2 and msg.get("success") is False:
                    err = msg.get("error") or {}
                    raise RuntimeError(err.get("message") or "HA WebRTC-Offer abgelehnt")

            if not answer_sdp:
                raise RuntimeError("Keine SDP-Antwort von Home Assistant erhalten.")

            await pc.setRemoteDescription(
                RTCSessionDescription(sdp=sanitize_nest_sdp(answer_sdp), type="answer")
            )

            await recorder.start()
            try:
                await asyncio.wait_for(video_ready.wait(), timeout=8.0)
            except asyncio.TimeoutError:
                pass

            # Record for the configured duration (or until shutdown)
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
