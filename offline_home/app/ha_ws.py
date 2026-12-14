"""Home Assistant WebSocket bridge for doorbell event monitoring and Nest WebRTC camera streaming."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import websockets
from fastapi import WebSocket, WebSocketDisconnect

from .controllers import ClientWSManager
from .ha_client import supervisor_ws_urls
from .storage import Device, DeviceStore, utc_now_iso

logger = logging.getLogger(__name__)

_DOORBELL_HINTS = ("haustür", "haustur", "haustuer", "doorbell", "klingel", "eingang", "front")
_DOOR_OPENER_HINTS = ("haustür", "haustur", "haustuer", "türöffner", "tueroeffner", "tuer", "door_opener")


def is_doorbell_event(event_type: str, event_data: dict[str, Any]) -> tuple[bool, str]:
    """Return (True, label) when a Home Assistant WebSocket event indicates a doorbell ring."""
    if not isinstance(event_data, dict):
        return False, ""

    if event_type == "nest_event":
        nest_type = str(event_data.get("type") or "").lower()
        if nest_type in ("doorbell_chime", "ring"):
            return True, "Haustüre"
        return False, ""

    if event_type == "state_changed":
        entity_id = str(event_data.get("entity_id") or "")
        if not entity_id.startswith("event."):
            return False, ""

        old_state = event_data.get("old_state")
        new_state = event_data.get("new_state")
        if not isinstance(new_state, dict):
            return False, ""

        attrs = new_state.get("attributes") or {}
        device_class = str(attrs.get("device_class") or "").lower()
        eid_lower = entity_id.lower()
        is_doorbell_entity = (
            device_class == "doorbell"
            or "klingel" in eid_lower
            or "doorbell" in eid_lower
        )
        if not is_doorbell_entity:
            return False, ""

        # Ignore initial HA boot/restore events without a real state transition
        if not isinstance(old_state, dict):
            return False, ""

        old_val = str(old_state.get("state") or "").strip().lower()
        new_val = str(new_state.get("state") or "").strip().lower()
        if not new_val or new_val in ("unknown", "unavailable", "none"):
            return False, ""
        if new_val == old_val:
            return False, ""

        # If event_type attribute is present, ensure it is a ring/chime event
        ev_subtype = str(attrs.get("event_type") or "").strip().lower()
        if ev_subtype and ev_subtype not in ("ring", "doorbell_chime", "pressed", "single"):
            return False, ""

        friendly = str(attrs.get("friendly_name") or "").strip() or "Haustüre"
        return True, friendly

    return False, ""


def resolve_doorbell_camera(
    devices: list[Device], preferred_id: str | None = None
) -> Device | None:
    """Pick the best ha_camera device for the doorbell pop-up."""
    cameras = [d for d in devices if d.type == "ha_camera"]
    if not cameras:
        return None

    if preferred_id:
        for cam in cameras:
            if cam.id == preferred_id or cam.ha_entity_id == preferred_id:
                return cam

    visible_cams = [c for c in cameras if c.visible] or cameras
    for cam in visible_cams:
        haystack = f"{cam.id} {cam.name} {cam.room} {cam.model or ''}".lower()
        if any(hint in haystack for hint in _DOORBELL_HINTS):
            return cam

    return visible_cams[0]


def resolve_door_opener(devices: list[Device]) -> Device | None:
    """Pick an optional controllable Haustüre / Türöffner switch from stored devices."""
    candidates = [
        d
        for d in devices
        if d.visible
        and d.type in ("shelly_gen1", "shelly_gen2", "ha_entity")
        and d.safety_mode != "readonly"
    ]
    for dev in candidates:
        haystack = f"{dev.id} {dev.name} {dev.room} {dev.ha_entity_id or ''}".lower()
        if any(hint in haystack for hint in _DOOR_OPENER_HINTS):
            return dev
    return None


async def build_doorbell_payload(
    store: DeviceStore,
    *,
    camera_id: str | None = None,
    source_label: str = "Haustüre",
    ha_fallback_opener: str | None = None,
) -> dict[str, Any]:
    """Build the WebSocket payload broadcast to all UI clients on doorbell ring."""
    devices = await store.list_devices()
    camera = resolve_doorbell_camera(devices, preferred_id=camera_id)
    opener = resolve_door_opener(devices)

    door_opener_id: str | None = None
    door_opener_name: str | None = None
    if opener is not None:
        door_opener_id = opener.id
        door_opener_name = opener.name
    elif ha_fallback_opener:
        door_opener_id = ha_fallback_opener
        door_opener_name = "Haustüre"

    return {
        "type": "doorbell_ring",
        "title": f"Es klingelt an der {camera.name if camera else source_label}!",
        "source": source_label,
        "silent": True,
        "camera_id": camera.id if camera else None,
        "camera_name": camera.name if camera else source_label,
        "camera_room": camera.room if camera else "",
        "door_opener_id": door_opener_id,
        "door_opener_name": door_opener_name,
        "timestamp": utc_now_iso(),
    }


async def _connect_and_auth_ha_ws(
    api_base: str, token: str
) -> websockets.ClientConnection:
    """Connect to the first reachable Home Assistant WebSocket URL and complete auth."""
    urls = supervisor_ws_urls(api_base)
    last_exc: Exception | None = None

    for url in urls:
        try:
            ws = await websockets.connect(
                url,
                open_timeout=8,
                ping_interval=30,
                ping_timeout=20,
                max_size=4 * 1024 * 1024,
            )
            try:
                first_raw = await asyncio.wait_for(ws.recv(), timeout=5)
                first_msg = json.loads(first_raw)
                if first_msg.get("type") == "auth_required":
                    await ws.send(json.dumps({"type": "auth", "access_token": token}))
                    auth_raw = await asyncio.wait_for(ws.recv(), timeout=5)
                    auth_msg = json.loads(auth_raw)
                    if auth_msg.get("type") != "auth_ok":
                        raise RuntimeError(
                            f"HA-WebSocket-Authentifizierung fehlgeschlagen: {auth_msg.get('message', auth_msg.get('type'))}"
                        )
                return ws
            except Exception:
                await ws.close()
                raise
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            logger.debug("HA-WebSocket %s nicht erreichbar: %s", url, exc)

    raise RuntimeError(f"Home Assistant WebSocket nicht erreichbar: {last_exc}")


class HAEventMonitor:
    """Persistent Home Assistant WebSocket listener that broadcasts silent doorbell pop-ups."""

    def __init__(
        self,
        *,
        token: str | None,
        api_base: str,
        store: DeviceStore,
        ws_bridge: ClientWSManager,
        debounce_seconds: float = 4.0,
        recorder: Any = None,
        controllers: Any = None,
    ) -> None:
        self.token = token
        self.api_base = api_base
        self.store = store
        self.ws_bridge = ws_bridge
        self.debounce_seconds = debounce_seconds
        self.recorder = recorder
        self.controllers = controllers
        self.ha_fallback_opener: str | None = None
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._last_ring_monotonic: float = 0.0
        self._last_doorbell_payload: dict[str, Any] | None = None
        self._last_doorbell_recorded_at: float = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def record_doorbell_event(self, payload: dict[str, Any]) -> None:
        """Remember the latest doorbell ring so newly opened Ingress/PWA clients pop open the camera."""
        self._last_doorbell_payload = dict(payload)
        self._last_doorbell_recorded_at = time.monotonic()

    def get_recent_doorbell(self, max_age_seconds: float = 45.0) -> dict[str, Any] | None:
        """Return the latest doorbell event if it occurred within max_age_seconds."""
        if not self._last_doorbell_payload:
            return None
        if time.monotonic() - self._last_doorbell_recorded_at > max_age_seconds:
            return None
        return dict(self._last_doorbell_payload)

    async def start(self) -> None:
        if not self.token:
            logger.debug("Kein SUPERVISOR_TOKEN — HAEventMonitor deaktiviert.")
            return
        if self._task and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="ha-event-monitor")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def handle_event(
        self,
        event_type: str,
        event_data: dict[str, Any],
        *,
        context: dict[str, Any] | None = None,
    ) -> bool:
        """Process a single HA WebSocket event; triggers recorder, control bridge, Caretaker & doorbell_ring."""
        if event_type == "offline_home_control" and self.controllers is not None:
            try:
                return bool(await self.controllers.handle_ha_control_event(event_data))
            except Exception as exc:  # noqa: BLE001
                logger.warning("offline_home_control Event-Handler Fehler: %s", exc)
                return False

        sig_hit = False
        caretaker = getattr(self.controllers, "caretaker", None) if self.controllers is not None else None
        if caretaker is not None:
            try:
                sig_hit = bool(caretaker.process_ha_event(event_type, event_data, context=context))
            except Exception as exc:  # noqa: BLE001
                logger.debug("Caretaker HA-Event-Handler Fehler: %s", exc)
                sig_hit = False
            if event_type == "google_assistant_command":
                return sig_hit
        elif event_type == "google_assistant_command":
            return False

        if self.recorder is not None:
            try:
                await self.recorder.on_ha_event(event_type, event_data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Recorder-Event-Handler Fehler: %s", exc)

        matched, label = is_doorbell_event(event_type, event_data)
        if not matched:
            return sig_hit

        now = time.monotonic()
        if now - self._last_ring_monotonic < self.debounce_seconds:
            logger.debug("Klingel-Event innerhalb Debounce-Fenster ignoriert (%s).", event_type)
            return False
        self._last_ring_monotonic = now

        payload = await build_doorbell_payload(
            self.store,
            source_label=label,
            ha_fallback_opener=self.ha_fallback_opener,
        )
        self.record_doorbell_event(payload)
        logger.info(
            "Klingel-Event erkannt (%s) — sende lautloses Pop-up an UI (Kamera: %s).",
            event_type,
            payload.get("camera_id"),
        )
        await self.ws_bridge.broadcast(payload)
        return True

    async def _run_loop(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            ws = None
            try:
                assert self.token is not None
                ws = await _connect_and_auth_ha_ws(self.api_base, self.token)
                backoff = 2.0
                logger.info("Home Assistant Event-Monitor verbunden (Klingel- & Steuerungs-Bridge aktiv).")

                await ws.send(
                    json.dumps(
                        {
                            "id": 1,
                            "type": "subscribe_events",
                            "event_type": "state_changed",
                        }
                    )
                )
                await ws.send(
                    json.dumps(
                        {
                            "id": 2,
                            "type": "subscribe_events",
                            "event_type": "nest_event",
                        }
                    )
                )
                await ws.send(
                    json.dumps(
                        {
                            "id": 3,
                            "type": "subscribe_events",
                            "event_type": "offline_home_control",
                        }
                    )
                )
                await ws.send(
                    json.dumps(
                        {
                            "id": 4,
                            "type": "subscribe_events",
                            "event_type": "google_assistant_command",
                        }
                    )
                )

                async for raw in ws:
                    if self._stop_event.is_set():
                        break
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("type") != "event":
                        continue
                    event_obj = msg.get("event")
                    if not isinstance(event_obj, dict):
                        continue
                    ev_type = str(event_obj.get("event_type") or "")
                    ev_data = event_obj.get("data") or {}
                    ev_ctx = event_obj.get("context")
                    await self.handle_event(ev_type, ev_data, context=ev_ctx)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "HA Event-Monitor getrennt (%s) — Neuverbindung in %.0fs.",
                    exc,
                    backoff,
                )
            finally:
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception:  # noqa: BLE001
                        pass

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2.0, 30.0)


async def proxy_camera_webrtc(
    browser_ws: WebSocket,
    *,
    entity_id: str,
    token: str | None,
    api_base: str,
) -> None:
    """Bridge browser RTCPeerConnection signaling <-> Home Assistant WebSocket WebRTC API."""
    await browser_ws.accept()

    if not token:
        await browser_ws.send_text(
            json.dumps(
                {
                    "type": "error",
                    "message": "Kein Home-Assistant-Token verfügbar — Live-Stream nur im Add-on-Betrieb möglich.",
                },
                ensure_ascii=False,
            )
        )
        await browser_ws.close()
        return

    ha_ws = None
    try:
        ha_ws = await _connect_and_auth_ha_ws(api_base, token)

        # 1. Fetch WebRTC client configuration (STUN servers + required Nest dataChannel)
        await ha_ws.send(
            json.dumps(
                {
                    "id": 1,
                    "type": "camera/webrtc/get_client_config",
                    "entity_id": entity_id,
                }
            )
        )
        cfg_raw = await asyncio.wait_for(ha_ws.recv(), timeout=8)
        cfg_msg = json.loads(cfg_raw)
        if cfg_msg.get("type") == "result" and cfg_msg.get("success"):
            client_cfg = cfg_msg.get("result") or {}
        else:
            client_cfg = {
                "configuration": {
                    "iceServers": [{"urls": ["stun:stun.home-assistant.io:3478"]}]
                },
                "dataChannel": "dataSendChannel",
            }

        await browser_ws.send_text(
            json.dumps({"type": "config", "config": client_cfg}, ensure_ascii=False)
        )

        # 2. Bidirectional signaling bridge
        next_ha_id = 2
        offer_sub_id: int | None = None
        session_id: str | None = None
        pending_browser_candidates: list[dict[str, Any]] = []

        async def _send_ha_candidate(candidate: dict[str, Any]) -> None:
            nonlocal next_ha_id
            if not session_id or ha_ws is None:
                return
            cid = next_ha_id
            next_ha_id += 1
            await ha_ws.send(
                json.dumps(
                    {
                        "id": cid,
                        "type": "camera/webrtc/candidate",
                        "entity_id": entity_id,
                        "session_id": session_id,
                        "candidate": candidate,
                    }
                )
            )

        async def _browser_to_ha() -> None:
            nonlocal next_ha_id, offer_sub_id
            while True:
                raw = await browser_ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue

                mtype = msg.get("type")
                if mtype == "offer" and isinstance(msg.get("sdp"), str):
                    offer_sub_id = next_ha_id
                    next_ha_id += 1
                    await ha_ws.send(
                        json.dumps(
                            {
                                "id": offer_sub_id,
                                "type": "camera/webrtc/offer",
                                "entity_id": entity_id,
                                "offer": msg["sdp"],
                            }
                        )
                    )
                elif mtype == "candidate" and isinstance(msg.get("candidate"), dict):
                    if session_id:
                        await _send_ha_candidate(msg["candidate"])
                    else:
                        pending_browser_candidates.append(msg["candidate"])
                elif mtype == "ping":
                    await browser_ws.send_text(json.dumps({"type": "pong"}))

        async def _ha_to_browser() -> None:
            nonlocal session_id
            async for raw in ha_ws:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue

                mtype = msg.get("type")
                if mtype == "event" and msg.get("id") == offer_sub_id:
                    ev = msg.get("event") or {}
                    ev_type = ev.get("type")
                    if ev_type == "session":
                        session_id = str(ev.get("session_id") or "") or None
                        await browser_ws.send_text(
                            json.dumps(
                                {"type": "session", "session_id": session_id},
                                ensure_ascii=False,
                            )
                        )
                        if session_id and pending_browser_candidates:
                            queued = list(pending_browser_candidates)
                            pending_browser_candidates.clear()
                            for cand in queued:
                                await _send_ha_candidate(cand)
                    elif ev_type == "answer" and isinstance(ev.get("answer"), str):
                        await browser_ws.send_text(
                            json.dumps(
                                {"type": "answer", "sdp": ev["answer"]},
                                ensure_ascii=False,
                            )
                        )
                    elif ev_type == "candidate" and ev.get("candidate"):
                        await browser_ws.send_text(
                            json.dumps(
                                {"type": "candidate", "candidate": ev["candidate"]},
                                ensure_ascii=False,
                            )
                        )
                    elif ev_type == "error":
                        await browser_ws.send_text(
                            json.dumps(
                                {
                                    "type": "error",
                                    "code": ev.get("code"),
                                    "message": ev.get("message")
                                    or "Kamera-Stream meldet einen Fehler.",
                                },
                                ensure_ascii=False,
                            )
                        )
                elif mtype == "result" and msg.get("success") is False:
                    err = msg.get("error") or {}
                    await browser_ws.send_text(
                        json.dumps(
                            {
                                "type": "error",
                                "code": err.get("code"),
                                "message": err.get("message")
                                or "WebRTC-Stream konnte nicht gestartet werden.",
                            },
                            ensure_ascii=False,
                        )
                    )

        t_in = asyncio.create_task(_browser_to_ha(), name=f"cam-in-{entity_id}")
        t_out = asyncio.create_task(_ha_to_browser(), name=f"cam-out-{entity_id}")
        done, pending = await asyncio.wait(
            {t_in, t_out}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, WebSocketDisconnect, Exception):  # noqa: BLE001
                pass
        for task in done:
            try:
                task.result()
            except (WebSocketDisconnect, asyncio.CancelledError):
                pass
            except Exception as exc:  # noqa: BLE001
                logger.debug("WebRTC-Proxy für %s beendet: %s", entity_id, exc)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("WebRTC-Proxy für %s fehlgeschlagen: %s", entity_id, exc)
        try:
            await browser_ws.send_text(
                json.dumps(
                    {
                        "type": "error",
                        "message": f"Live-Stream nicht verfügbar: {exc}",
                    },
                    ensure_ascii=False,
                )
            )
        except Exception:  # noqa: BLE001
            pass
    finally:
        # Always close HA WebSocket immediately so battery cameras stop streaming!
        if ha_ws is not None:
            try:
                await ha_ws.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            await browser_ws.close()
        except Exception:  # noqa: BLE001
            pass
