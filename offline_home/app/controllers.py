"""Live device controllers (Shelly Gen2/3/4 WS, Shelly Gen1 HTTP, Fronius) and UI WS bridge."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import aiohttp
import websockets
from fastapi import WebSocket

from .ha_client import HomeAssistantClient
from .storage import Device, DeviceStore, utc_now_iso

logger = logging.getLogger(__name__)


def extract_fronius_energy(
    payload: dict[str, Any], *, source_ip: str = "", source_name: str = ""
) -> dict[str, Any] | None:
    """Extract local Fronius energy telemetry (PV, load, grid, battery, SOC) from GetPowerFlowRealtimeData."""
    data_block = payload.get("Body", {}).get("Data")
    if not isinstance(data_block, dict):
        return None
    site = data_block.get("Site")
    if not isinstance(site, dict):
        return None

    def _opt_float(val: Any) -> float | None:
        if val is None:
            return None
        try:
            return round(float(val), 1)
        except (TypeError, ValueError):
            return None

    pv_w = _opt_float(site.get("P_PV"))
    raw_load = _opt_float(site.get("P_Load"))
    load_w = round(abs(raw_load), 1) if raw_load is not None else None
    grid_w = _opt_float(site.get("P_Grid"))
    battery_w = _opt_float(site.get("P_Akku"))

    battery_soc: float | None = None
    inverters = data_block.get("Inverters")
    if isinstance(inverters, dict):
        for inv in inverters.values():
            if isinstance(inv, dict) and inv.get("SOC") is not None:
                soc_val = _opt_float(inv.get("SOC"))
                if soc_val is not None:
                    battery_soc = round(soc_val, 0)
                    break

    if pv_w is None and load_w is None and grid_w is None and battery_soc is None:
        return None

    return {
        "pv_w": max(0.0, pv_w) if pv_w is not None else 0.0,
        "load_w": load_w,
        "grid_w": grid_w,  # > 0 Netzbezug (Import), < 0 Einspeisung (Export)
        "battery_w": battery_w,  # < 0 Laden, > 0 Entladen
        "battery_soc": battery_soc,
        "source_ip": source_ip,
        "source_name": source_name,
        "updated_at": utc_now_iso(),
    }


def extract_shelly_gen2_telemetry(
    payload: dict[str, Any], switch_id: int = 0
) -> tuple[bool | None, float | None]:
    """Extract (is_on, power_w) from a Shelly Gen2/3/4 status or NotifyStatus dict."""
    is_on: bool | None = None
    power_w: float | None = None

    switch_key = f"switch:{switch_id}"
    light_key = f"light:{switch_id}"

    for key in (switch_key, light_key):
        block = payload.get(key)
        if isinstance(block, dict):
            if "output" in block and isinstance(block["output"], bool):
                is_on = block["output"]
            if "apower" in block and block["apower"] is not None:
                try:
                    power_w = round(float(block["apower"]), 1)
                except (TypeError, ValueError):
                    pass

    # Energy meter devices (Shelly Plus PM Mini, Pro EM, Pro 3EM)
    if power_w is None:
        for meter_key, field_name in (
            (f"pm1:{switch_id}", "apower"),
            ("pm1:0", "apower"),
            (f"em1:{switch_id}", "act_power"),
            ("em1:0", "act_power"),
            ("em:0", "total_act_power"),
        ):
            block = payload.get(meter_key)
            if isinstance(block, dict) and block.get(field_name) is not None:
                try:
                    power_w = round(float(block[field_name]), 1)
                    break
                except (TypeError, ValueError):
                    pass

    return is_on, power_w


def extract_shelly_gen1_telemetry(
    payload: dict[str, Any], switch_id: int = 0
) -> tuple[bool | None, float | None]:
    """Extract (is_on, power_w) from a Shelly Gen1 /status response."""
    is_on: bool | None = None
    power_w: float | None = None

    relays = payload.get("relays")
    if isinstance(relays, list) and len(relays) > switch_id:
        relay = relays[switch_id]
        if isinstance(relay, dict) and isinstance(relay.get("ison"), bool):
            is_on = relay["ison"]

    if is_on is None:
        lights = payload.get("lights")
        if isinstance(lights, list) and len(lights) > switch_id:
            light = lights[switch_id]
            if isinstance(light, dict) and isinstance(light.get("ison"), bool):
                is_on = light["ison"]

    for key in ("meters", "emeters"):
        meters = payload.get(key)
        if isinstance(meters, list) and len(meters) > switch_id:
            meter = meters[switch_id]
            if isinstance(meter, dict) and meter.get("power") is not None:
                try:
                    power_w = round(float(meter["power"]), 1)
                    break
                except (TypeError, ValueError):
                    pass

    return is_on, power_w


class ClientWSManager:
    """Broadcast manager for frontend WebSocket connections at /ws."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._connections)
        if not targets:
            return

        payload = json.dumps(message, ensure_ascii=False)
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:  # noqa: BLE001
                dead.append(ws)

        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)


class _ShellyGen2Connection:
    """Persistent ws://<IP>/rpc client for a single Shelly Gen2/3/4 device."""

    def __init__(
        self,
        device_id: str,
        ip: str,
        switch_id: int,
        store: DeviceStore,
        ws_bridge: ClientWSManager,
    ) -> None:
        self.device_id = device_id
        self.ip = ip
        self.switch_id = switch_id
        self.store = store
        self.ws_bridge = ws_bridge
        self._ws: Any = None
        self._req_id = 1
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(
                self._run_loop(), name=f"shelly-ws-{self.device_id}"
            )

    async def stop(self) -> None:
        self._stop_event.set()
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._fail_pending()

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("Shelly WebSocket getrennt"))
        self._pending.clear()

    async def _send_rpc(
        self, method: str, params: dict[str, Any] | None = None, timeout: float = 3.0
    ) -> dict[str, Any]:
        ws = self._ws
        if ws is None:
            raise ConnectionError("Shelly WebSocket nicht verbunden")

        req_id = self._req_id
        self._req_id += 1
        frame: dict[str, Any] = {
            "id": req_id,
            "src": "offline_home",
            "method": method,
        }
        if params is not None:
            frame["params"] = params

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await ws.send(json.dumps(frame))
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(req_id, None)

    async def toggle_or_set(self, on: bool | None = None) -> dict[str, Any]:
        if on is None:
            return await self._send_rpc("Switch.Toggle", {"id": self.switch_id})
        return await self._send_rpc("Switch.Set", {"id": self.switch_id, "on": on})

    async def _run_loop(self) -> None:
        backoff = 1.5
        url = f"ws://{self.ip}/rpc"

        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    url,
                    open_timeout=4.0,
                    ping_interval=20.0,
                    ping_timeout=15.0,
                    close_timeout=2.0,
                ) as ws:
                    self._ws = ws
                    backoff = 1.5
                    logger.debug("Shelly Gen2 WS verbunden: %s (%s)", self.device_id, url)

                    # Mark online & request initial full status
                    dev, changed = await self.store.update_runtime_state(
                        self.device_id, online=True, persist=False
                    )
                    if dev and changed:
                        await self.ws_bridge.broadcast(
                            {"type": "device_update", "device": dev.model_dump(mode="json")}
                        )

                    init_id = self._req_id
                    self._req_id += 1
                    await ws.send(
                        json.dumps(
                            {
                                "id": init_id,
                                "src": "offline_home",
                                "method": "Shelly.GetStatus",
                            }
                        )
                    )

                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        await self._handle_message(raw)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Shelly Gen2 WS getrennt (%s / %s): %s", self.device_id, url, exc
                )
            finally:
                self._ws = None
                self._fail_pending()

            if self._stop_event.is_set():
                break

            dev, changed = await self.store.update_runtime_state(
                self.device_id, online=False, persist=False
            )
            if dev and changed:
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": dev.model_dump(mode="json")}
                )

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 1.6, 30.0)

    async def _handle_message(self, raw: str | bytes) -> None:
        try:
            msg = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return
        if not isinstance(msg, dict):
            return

        # Resolve awaiting RPC caller if present
        msg_id = msg.get("id")
        if isinstance(msg_id, int) and msg_id in self._pending:
            fut = self._pending.pop(msg_id)
            if not fut.done():
                fut.set_result(msg)

        # Parse telemetry from either Shelly.GetStatus result or NotifyStatus/NotifyFullStatus
        telemetry_block: dict[str, Any] | None = None
        if isinstance(msg.get("result"), dict):
            telemetry_block = msg["result"]
        elif msg.get("method") in ("NotifyStatus", "NotifyFullStatus") and isinstance(
            msg.get("params"), dict
        ):
            telemetry_block = msg["params"]

        if telemetry_block:
            is_on, power_w = extract_shelly_gen2_telemetry(
                telemetry_block, self.switch_id
            )
            if is_on is not None or power_w is not None:
                dev, changed = await self.store.update_runtime_state(
                    self.device_id,
                    is_on=is_on,
                    power_w=power_w,
                    online=True,
                    persist=True,
                )
                if dev and changed:
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": dev.model_dump(mode="json")}
                    )


class DeviceControllerManager:
    """Coordinates Shelly Gen2 WS connections, Shelly Gen1/Fronius polling, and toggling."""

    def __init__(
        self,
        store: DeviceStore,
        ws_bridge: ClientWSManager,
        ha_client: HomeAssistantClient,
        *,
        gen1_poll_interval: int = 3,
        fronius_poll_interval: int = 5,
    ) -> None:
        self.store = store
        self.ws_bridge = ws_bridge
        self.ha_client = ha_client
        self.gen1_poll_interval = gen1_poll_interval
        self.fronius_poll_interval = fronius_poll_interval

        self._gen2_conns: dict[str, _ShellyGen2Connection] = {}
        self._http_session: aiohttp.ClientSession | None = None
        self._gen1_task: asyncio.Task[None] | None = None
        self._fronius_task: asyncio.Task[None] | None = None
        self._running = False
        self.latest_energy: dict[str, Any] | None = None

    async def start(self) -> None:
        self._running = True
        self._http_session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=64, ssl=False)
        )
        await self.reconcile_devices()
        self._gen1_task = asyncio.create_task(
            self._gen1_poll_loop(), name="shelly-gen1-poller"
        )
        self._fronius_task = asyncio.create_task(
            self._fronius_poll_loop(), name="fronius-poller"
        )

    async def stop(self) -> None:
        self._running = False
        for task in (self._gen1_task, self._fronius_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._gen1_task = None
        self._fronius_task = None

        await asyncio.gather(
            *(conn.stop() for conn in self._gen2_conns.values()),
            return_exceptions=True,
        )
        self._gen2_conns.clear()

        if self._http_session is not None:
            await self._http_session.close()
            self._http_session = None

    async def reconcile_devices(self) -> None:
        """Ensure persistent WS connections match all known shelly_gen2 devices."""
        if not self._running:
            return
        devices = await self.store.list_devices()
        desired: dict[str, Device] = {
            dev.id: dev
            for dev in devices
            if dev.type == "shelly_gen2" and dev.ip
        }

        # Stop removed or IP-changed connections
        for dev_id in list(self._gen2_conns.keys()):
            conn = self._gen2_conns[dev_id]
            target = desired.get(dev_id)
            if target is None or target.ip != conn.ip or target.switch_id != conn.switch_id:
                await conn.stop()
                del self._gen2_conns[dev_id]

        # Start missing connections
        for dev_id, dev in desired.items():
            if dev_id not in self._gen2_conns:
                conn = _ShellyGen2Connection(
                    device_id=dev.id,
                    ip=dev.ip,
                    switch_id=dev.switch_id,
                    store=self.store,
                    ws_bridge=self.ws_bridge,
                )
                self._gen2_conns[dev_id] = conn
                conn.start()

    async def _gen1_poll_loop(self) -> None:
        """Poll all Shelly Gen1 devices locally via http://<IP>/status every 3s."""
        while self._running:
            try:
                devices = await self.store.list_devices()
                gen1_devices = [
                    dev for dev in devices if dev.type == "shelly_gen1" and dev.ip
                ]
                if gen1_devices and self._http_session:
                    await asyncio.gather(
                        *(self._poll_single_gen1(dev) for dev in gen1_devices),
                        return_exceptions=True,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Fehler im Shelly-Gen1-Polling: %s", exc)

            await asyncio.sleep(self.gen1_poll_interval)

    async def _poll_single_gen1(self, device: Device) -> None:
        if not self._http_session:
            return
        url = f"http://{device.ip}/status"
        try:
            async with self._http_session.get(
                url, timeout=aiohttp.ClientTimeout(total=2.0)
            ) as resp:
                if resp.status != 200:
                    raise aiohttp.ClientError(f"HTTP {resp.status}")
                data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    return
                is_on, power_w = extract_shelly_gen1_telemetry(data, device.switch_id)
                updated, changed = await self.store.update_runtime_state(
                    device.id,
                    is_on=is_on,
                    power_w=power_w,
                    online=True,
                    persist=True,
                )
                if updated and changed:
                    await self.ws_bridge.broadcast(
                        {"type": "device_update", "device": updated.model_dump(mode="json")}
                    )
        except Exception:  # noqa: BLE001
            updated, changed = await self.store.update_runtime_state(
                device.id, online=False, persist=False
            )
            if updated and changed:
                await self.ws_bridge.broadcast(
                    {"type": "device_update", "device": updated.model_dump(mode="json")}
                )

    async def _fronius_poll_loop(self) -> None:
        """Poll Fronius inverters for live PV Watt telemetry."""
        while self._running:
            try:
                devices = await self.store.list_devices()
                fronius_devices = [
                    dev for dev in devices if dev.type == "fronius" and dev.ip
                ]
                if fronius_devices and self._http_session:
                    await asyncio.gather(
                        *(self._poll_single_fronius(dev) for dev in fronius_devices),
                        return_exceptions=True,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Fehler im Fronius-Polling: %s", exc)

            await asyncio.sleep(self.fronius_poll_interval)

    async def _poll_single_fronius(self, device: Device) -> None:
        if not self._http_session:
            return
        url = f"http://{device.ip}/solar_api/v1/GetPowerFlowRealtimeData.fcgi"
        try:
            async with self._http_session.get(
                url, timeout=aiohttp.ClientTimeout(total=2.5)
            ) as resp:
                if resp.status != 200:
                    return
                data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    return

                energy = extract_fronius_energy(
                    data, source_ip=device.ip, source_name=device.name
                )
                if energy is not None:
                    prev = self.latest_energy
                    energy_changed = (
                        prev is None
                        or prev.get("pv_w") != energy.get("pv_w")
                        or prev.get("load_w") != energy.get("load_w")
                        or prev.get("grid_w") != energy.get("grid_w")
                        or prev.get("battery_soc") != energy.get("battery_soc")
                    )
                    self.latest_energy = energy
                    if energy_changed:
                        await self.ws_bridge.broadcast(
                            {"type": "energy_update", "energy": energy}
                        )

                    updated, changed = await self.store.update_runtime_state(
                        device.id,
                        power_w=energy["pv_w"],
                        online=True,
                        persist=True,
                    )
                    if updated and changed:
                        await self.ws_bridge.broadcast(
                            {
                                "type": "device_update",
                                "device": updated.model_dump(mode="json"),
                            }
                        )
        except Exception:  # noqa: BLE001
            pass

    async def toggle_device(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        """Switch a Shelly Gen2/3/4, Shelly Gen1, or ha_entity device locally."""
        if device.safety_mode == "readonly":
            raise PermissionError(
                f"Gerät '{device.name}' ist im Nur-Messen-Modus (Schaltschutz)."
            )
        if device.type == "shelly_gen2":
            return await self._toggle_shelly_gen2(device, on=on)
        if device.type == "shelly_gen1":
            return await self._toggle_shelly_gen1(device, on=on)
        if device.type == "ha_entity" and device.ha_entity_id:
            return await self._toggle_ha_entity(device, on=on)
        raise ValueError(f"Gerätetyp '{device.type}' unterstützt kein direktes Schalten.")

    async def _toggle_shelly_gen2(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        new_state: bool | None = None

        # Prefer persistent local WebSocket RPC
        conn = self._gen2_conns.get(device.id)
        if conn is not None:
            try:
                resp = await conn.toggle_or_set(on=on)
                res = resp.get("result")
                if isinstance(res, dict) and isinstance(res.get("was_on"), bool):
                    new_state = (not res["was_on"]) if on is None else on
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Shelly Gen2 WS-Toggle fehlgeschlagen (%s), nutze HTTP-RPC-Fallback: %s",
                    device.ip,
                    exc,
                )

        # Seamless local HTTP RPC fallback if WS was reconnecting
        if new_state is None:
            session = self._http_session
            owns_session = False
            if session is None:
                session = aiohttp.ClientSession()
                owns_session = True
            try:
                if on is None:
                    url = f"http://{device.ip}/rpc/Switch.Toggle?id={device.switch_id}"
                else:
                    flag = "true" if on else "false"
                    url = f"http://{device.ip}/rpc/Switch.Set?id={device.switch_id}&on={flag}"
                async with session.get(
                    url, timeout=aiohttp.ClientTimeout(total=3.0)
                ) as resp:
                    if resp.status != 200:
                        raise RuntimeError(f"Shelly Gen2 antwortete mit HTTP {resp.status}")
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict) and isinstance(data.get("was_on"), bool):
                        new_state = (not data["was_on"]) if on is None else on
                    elif on is not None:
                        new_state = on
                    else:
                        new_state = not bool(device.is_on)
            finally:
                if owns_session:
                    await session.close()

        updated, _ = await self.store.update_runtime_state(
            device.id, is_on=new_state, online=True, persist=True
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _toggle_shelly_gen1(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        turn = "toggle" if on is None else ("on" if on else "off")
        url = f"http://{device.ip}/relay/{device.switch_id}?turn={turn}"

        session = self._http_session
        owns_session = False
        if session is None:
            session = aiohttp.ClientSession()
            owns_session = True
        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=3.0)
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Shelly Gen1 antwortete mit HTTP {resp.status}")
                data = await resp.json(content_type=None)
                is_on = (
                    bool(data["ison"])
                    if isinstance(data, dict) and "ison" in data
                    else (on if on is not None else not bool(device.is_on))
                )
        finally:
            if owns_session:
                await session.close()

        updated, _ = await self.store.update_runtime_state(
            device.id, is_on=is_on, online=True, persist=True
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated

    async def _toggle_ha_entity(
        self, device: Device, *, on: bool | None = None
    ) -> Device:
        if not self.ha_client.enabled or not device.ha_entity_id:
            raise RuntimeError("Home-Assistant-API nicht verfügbar.")

        session = self._http_session
        owns_session = False
        if session is None:
            session = aiohttp.ClientSession()
            owns_session = True
        try:
            new_state = await self.ha_client.toggle_entity(
                session, device.ha_entity_id, on=on
            )
        finally:
            if owns_session:
                await session.close()

        if new_state is None:
            raise RuntimeError("Home-Assistant-Dienstaufruf fehlgeschlagen.")

        updated, _ = await self.store.update_runtime_state(
            device.id, is_on=new_state, online=True, persist=True
        )
        assert updated is not None
        await self.ws_bridge.broadcast(
            {"type": "device_update", "device": updated.model_dump(mode="json")}
        )
        return updated
