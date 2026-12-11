"""FastAPI application entrypoint for Offline Home Control (port 8099)."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import AppSettings, load_settings
from .controllers import ClientWSManager, DeviceControllerManager
from .ha_client import HomeAssistantClient
from .scanner import collect_resync_enrichments, scan_network
from .shelly_cloud import fetch_shelly_cloud_rooms
from .storage import DeviceStore, DeviceUpdate, ToggleRequest

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("offline_home")

STATIC_DIR = Path(__file__).resolve().parent / "static"


class AppRuntime:
    """Container holding runtime services so tests can cleanly instantiate isolated apps."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.store = DeviceStore(settings.devices_file)
        self.ws_bridge = ClientWSManager()
        self.ha_client = HomeAssistantClient(
            token=settings.supervisor_token,
            api_base=settings.supervisor_api_base,
        )
        self.controllers = DeviceControllerManager(
            store=self.store,
            ws_bridge=self.ws_bridge,
            ha_client=self.ha_client,
            gen1_poll_interval=settings.gen1_poll_interval,
            fronius_poll_interval=settings.fronius_poll_interval,
        )
        self.scan_lock = asyncio.Lock()
        self.scanning = False
        self.resync_lock = asyncio.Lock()
        self.resyncing = False
        self.cloud_lock = asyncio.Lock()


def create_app(settings: AppSettings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or load_settings()
    runtime = AppRuntime(resolved_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        runtime.store.load_sync()
        await runtime.controllers.start()
        logger.info(
            "Offline Home Control v%s bereit (Subnetz: %s, Daten: %s)",
            __version__,
            runtime.settings.subnet,
            runtime.settings.devices_file,
        )
        try:
            yield
        finally:
            await runtime.controllers.stop()

    application = FastAPI(
        title="Offline Home Control",
        version=__version__,
        lifespan=lifespan,
    )
    application.state.runtime = runtime

    # Serve static assets locally (zero external CDNs or fonts)
    if STATIC_DIR.is_dir():
        application.mount(
            "/static",
            StaticFiles(directory=str(STATIC_DIR)),
            name="static",
        )

    @application.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.webmanifest",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/sw.js", include_in_schema=False)
    async def service_worker() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={
                "Cache-Control": "no-cache",
                "Service-Worker-Allowed": "./",
            },
        )

    @application.get("/api/health")
    async def health() -> dict[str, Any]:
        devices = await runtime.store.list_devices()
        return {
            "status": "ok",
            "version": __version__,
            "subnet": runtime.settings.subnet,
            "device_count": len(devices),
            "scanning": runtime.scanning,
            "ha_connected": runtime.ha_client.enabled,
            "shelly_cloud_configured": bool(
                runtime.settings.shelly_cloud_server
                and runtime.settings.shelly_cloud_key
            ),
        }

    @application.get("/api/devices")
    async def get_devices() -> dict[str, Any]:
        devices = await runtime.store.list_devices()
        rooms = await runtime.store.list_rooms()
        return {
            "devices": [d.model_dump(mode="json") for d in devices],
            "rooms": rooms,
            "scanning": runtime.scanning,
            "shelly_cloud_configured": bool(
                runtime.settings.shelly_cloud_server
                and runtime.settings.shelly_cloud_key
            ),
        }

    @application.put("/api/devices/{device_id}")
    @application.patch("/api/devices/{device_id}")
    async def update_device(device_id: str, patch: DeviceUpdate) -> dict[str, Any]:
        updated = await runtime.store.update_device(device_id, patch)
        if updated is None:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden.")
        payload = updated.model_dump(mode="json")
        await runtime.ws_bridge.broadcast(
            {"type": "device_update", "device": payload}
        )
        rooms = await runtime.store.list_rooms()
        return {"device": payload, "rooms": rooms}

    @application.delete("/api/devices/{device_id}")
    async def delete_device(device_id: str) -> dict[str, Any]:
        deleted = await runtime.store.delete_device(device_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden.")
        await runtime.controllers.reconcile_devices()
        devices = await runtime.store.list_devices()
        rooms = await runtime.store.list_rooms()
        await runtime.ws_bridge.broadcast(
            {
                "type": "devices_sync",
                "devices": [d.model_dump(mode="json") for d in devices],
                "rooms": rooms,
            }
        )
        return {"deleted": True, "id": device_id}

    @application.post("/api/devices/mark-seen")
    async def mark_all_seen() -> dict[str, Any]:
        devices = await runtime.store.mark_all_seen()
        rooms = await runtime.store.list_rooms()
        serialized = [d.model_dump(mode="json") for d in devices]
        await runtime.ws_bridge.broadcast(
            {"type": "devices_sync", "devices": serialized, "rooms": rooms}
        )
        return {"devices": serialized, "rooms": rooms}

    @application.post("/api/devices/resync-names")
    async def resync_names() -> dict[str, Any]:
        if runtime.resync_lock.locked():
            raise HTTPException(
                status_code=409,
                detail="Namensabgleich läuft bereits.",
            )

        async with runtime.resync_lock:
            runtime.resyncing = True
            try:
                existing = await runtime.store.list_devices()
                enrichments = await collect_resync_enrichments(
                    existing,
                    timeout=max(runtime.settings.scan_timeout, 1.5),
                    ha_client=runtime.ha_client,
                    arp_path=runtime.settings.arp_table_path,
                    dns_server=runtime.settings.dns_server,
                    dns_port=runtime.settings.dns_port,
                )
                all_devices, updated_count = await runtime.store.apply_name_resync(
                    enrichments
                )
                rooms = await runtime.store.list_rooms()
                serialized = [d.model_dump(mode="json") for d in all_devices]
                await runtime.ws_bridge.broadcast(
                    {
                        "type": "devices_sync",
                        "devices": serialized,
                        "rooms": rooms,
                        "updated_count": updated_count,
                    }
                )
                return {
                    "status": "ok",
                    "updated_count": updated_count,
                    "total_count": len(serialized),
                    "devices": serialized,
                    "rooms": rooms,
                }
            finally:
                runtime.resyncing = False

    @application.post("/api/devices/import-shelly-cloud")
    async def import_shelly_cloud() -> dict[str, Any]:
        if runtime.cloud_lock.locked():
            raise HTTPException(
                status_code=409,
                detail="Shelly-Cloud-Import läuft bereits.",
            )

        if not runtime.settings.shelly_cloud_server or not runtime.settings.shelly_cloud_key:
            raise HTTPException(
                status_code=400,
                detail="Bitte zuerst 'shelly_cloud_server' und 'shelly_cloud_key' in den Add-on-Einstellungen eintragen.",
            )

        async with runtime.cloud_lock:
            try:
                cloud_index = await fetch_shelly_cloud_rooms(
                    runtime.settings.shelly_cloud_server,
                    runtime.settings.shelly_cloud_key,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                logger.warning("Shelly-Cloud-Import fehlgeschlagen: %s", exc)
                raise HTTPException(
                    status_code=502,
                    detail=f"Shelly Cloud nicht erreichbar oder Schlüssel ungültig: {exc}",
                ) from exc

            existing = await runtime.store.list_devices()
            enrichments: dict[str, dict[str, str | None]] = {}
            matched_count = 0

            for dev in existing:
                entry = cloud_index.match(mac=dev.mac or dev.id, ip=dev.ip)
                if entry is None:
                    continue
                matched_count += 1
                enrichments[dev.id] = {
                    "room": entry.room,
                    "name": entry.name,
                }

            all_devices, updated_count = await runtime.store.apply_name_resync(
                enrichments
            )
            rooms = await runtime.store.list_rooms()
            serialized = [d.model_dump(mode="json") for d in all_devices]
            await runtime.ws_bridge.broadcast(
                {
                    "type": "devices_sync",
                    "devices": serialized,
                    "rooms": rooms,
                    "updated_count": updated_count,
                }
            )
            return {
                "status": "ok",
                "matched_count": matched_count,
                "updated_count": updated_count,
                "cloud_devices": cloud_index.cloud_device_count,
                "cloud_rooms": cloud_index.cloud_room_count,
                "devices": serialized,
                "rooms": rooms,
            }

    @application.post("/api/devices/{device_id}/toggle")
    async def toggle_device(
        device_id: str,
        body: ToggleRequest | None = None,
    ) -> dict[str, Any]:
        device = await runtime.store.get_device(device_id)
        if device is None:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden.")

        desired_on = body.on if body is not None else None
        try:
            updated = await runtime.controllers.toggle_device(device, on=desired_on)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            logger.warning("Schalten von %s (%s) fehlgeschlagen: %s", device.name, device.ip, exc)
            raise HTTPException(
                status_code=502,
                detail=f"Gerät '{device.name}' ist lokal nicht erreichbar: {exc}",
            ) from exc

        return {"device": updated.model_dump(mode="json")}

    @application.post("/api/scan")
    async def trigger_scan() -> dict[str, Any]:
        if runtime.scan_lock.locked():
            raise HTTPException(
                status_code=409,
                detail="Ein Netzwerk-Scan läuft bereits.",
            )

        async with runtime.scan_lock:
            runtime.scanning = True
            await runtime.ws_bridge.broadcast(
                {"type": "scan_status", "scanning": True}
            )
            try:
                discovered = await scan_network(
                    subnet=runtime.settings.subnet,
                    timeout=runtime.settings.scan_timeout,
                    ha_client=runtime.ha_client,
                    arp_path=runtime.settings.arp_table_path,
                    dns_server=runtime.settings.dns_server,
                    dns_port=runtime.settings.dns_port,
                )
                all_devices, found_count, new_count = (
                    await runtime.store.merge_scan_results(discovered)
                )
                await runtime.controllers.reconcile_devices()
                rooms = await runtime.store.list_rooms()
                serialized = [d.model_dump(mode="json") for d in all_devices]

                await runtime.ws_bridge.broadcast(
                    {
                        "type": "devices_sync",
                        "devices": serialized,
                        "rooms": rooms,
                        "found_count": found_count,
                        "new_count": new_count,
                    }
                )
                return {
                    "status": "ok",
                    "subnet": runtime.settings.subnet,
                    "found_count": found_count,
                    "new_count": new_count,
                    "total_count": len(serialized),
                    "devices": serialized,
                    "rooms": rooms,
                }
            finally:
                runtime.scanning = False
                await runtime.ws_bridge.broadcast(
                    {"type": "scan_status", "scanning": False}
                )

    @application.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await runtime.ws_bridge.connect(websocket)
        try:
            devices = await runtime.store.list_devices()
            rooms = await runtime.store.list_rooms()
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "init",
                        "devices": [d.model_dump(mode="json") for d in devices],
                        "rooms": rooms,
                        "scanning": runtime.scanning,
                    },
                    ensure_ascii=False,
                )
            )

            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue

                action = msg.get("action")
                if action == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))
                elif action == "toggle" and isinstance(msg.get("id"), str):
                    dev = await runtime.store.get_device(msg["id"])
                    if dev is not None:
                        desired = msg.get("on") if isinstance(msg.get("on"), bool) else None
                        try:
                            await runtime.controllers.toggle_device(dev, on=desired)
                        except Exception as exc:  # noqa: BLE001
                            await websocket.send_text(
                                json.dumps(
                                    {
                                        "type": "error",
                                        "device_id": dev.id,
                                        "message": f"Schalten fehlgeschlagen: {exc}",
                                    },
                                    ensure_ascii=False,
                                )
                            )
        except WebSocketDisconnect:
            pass
        finally:
            await runtime.ws_bridge.disconnect(websocket)

    return application


app = create_app()
