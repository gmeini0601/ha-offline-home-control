"""FastAPI application entrypoint for Offline Home Control (port 8099)."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .baseline import cop_expected, summarize_baselines, ww_floor_for_hour
from .caretaker import (
    DOMAIN_LABELS,
    PRESENCE_SIGNAL_CATALOG,
    WATCHER_CATALOG,
    build_presence_indicator_catalog,
    is_caretaker_light_device,
    is_in_quiet_hours,
    prune_event_log,
    prune_push_log,
    sanitize_caretaker_config,
    state_map_from,
    vitocal_reduced_temp_c,
    vitocal_ww_status,
)
from .config import AppSettings, load_settings
from .controllers import ClientWSManager, DeviceControllerManager
from .dhw_automation import DHWAutomationManager
from .energy_portal import EnergyPortalManager
from .gdrive_backup import GoogleDriveBackupManager, HAFullBackupManager
from .vitocal_provider import execute_vitocal_command
from .google_assistant import (
    PLACEHOLDER_PIN,
    GoogleAssistantConfigError,
    build_entity_config_entries,
    build_google_assistant_payload,
    entities_path,
    pin_path,
    read_entity_config,
    read_google_agent_user_ids,
    read_google_pin,
    restore_files,
    snapshot_files,
    validate_pin,
    write_entity_config,
    write_google_pin,
)
from .ha_client import HomeAssistantClient
from .ha_system import HASystemManager
from .ha_ws import HAEventMonitor, build_doorbell_payload, proxy_camera_webrtc
from .help_registry import build_help_payload
from .recorder import CameraRecorderManager
from .scanner import collect_resync_enrichments, scan_network
from .shelly_cloud import fetch_shelly_cloud_rooms
from .storage import (
    DeviceControlRequest,
    DeviceReorderRequest,
    DeviceStore,
    DeviceUpdate,
    ToggleRequest,
)
from .voice import (
    parse_voice_command_gemini,
    parse_voice_command_offline,
    transcribe_audio_with_gemini,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("offline_home")

STATIC_DIR = Path(__file__).resolve().parent / "static"


class RoomTurnOffRequest(BaseModel):
    room: str
    include_confirm: bool = False


class VoiceCommandRequest(BaseModel):
    text: str
    confirmed: bool = False


class VoiceAudioRequest(BaseModel):
    audio_base64: str
    mime_type: str = "audio/webm"
    confirmed: bool = False


class UndoActionItem(BaseModel):
    id: str
    on: bool


class VoiceUndoRequest(BaseModel):
    actions: list[UndoActionItem] = Field(default_factory=list)


class PinVerifyRequest(BaseModel):
    pin: str


class DoorbellTestRequest(BaseModel):
    camera_id: str | None = None


class DoorOpenRequest(BaseModel):
    device_id: str | None = None


class EnergyTariffItem(BaseModel):
    valid_from: str
    import_eur_kwh: float
    export_eur_kwh: float
    self_consumption_bonus_eur_kwh: float = 0.0
    label: str = ""


class EnergyTariffsRequest(BaseModel):
    tariffs: list[EnergyTariffItem]


class EvComparisonConfigRequest(BaseModel):
    bev_kwh_per_100km: float = 20.0
    ice_l_per_100km: float = 6.8
    fuel_type: str = "diesel"
    fuel_price_eur_l: float = 1.65
    annual_km: float = 15000.0
    cost_mode: str = "opportunity"


class HASecurityUnbanRequest(BaseModel):
    ip: str
    pin: str = ""


class HASecurityConfigRequest(BaseModel):
    auto_dismiss_scanners: bool = False


class VitocalControlRequest(BaseModel):
    action: str
    value: Any = None


class VitocalProviderRequest(BaseModel):
    mode: str | None = None
    open3e_overrides: dict[str, str] | None = None


class DHWAutoConfigRequest(BaseModel):
    enabled: bool | None = None
    base_temp_c: int | None = None
    pv_boost_enabled: bool | None = None
    pv_boost_temp_c: int | None = None
    pv_soc_on_pct: int | None = None
    pv_soc_off_pct: int | None = None
    pv_power_min_w: int | None = None
    pv_power_off_w: int | None = None
    midday_charge_enabled: bool | None = None
    midday_start: str | None = None
    midday_end: str | None = None
    midday_trigger_below_c: float | None = None
    min_switch_interval_min: int | None = None
    heizstab_guard_enabled: bool | None = None
    notify_enabled: bool | None = None
    notify_service: str | None = None


class DHWAutoEvaluateRequest(BaseModel):
    dry_run: bool = False
    reset_heizstab_lockout: bool = False


class VitocalScheduleRequest(BaseModel):
    kind: str  # "heating" | "dhw"
    action: str = "set"  # "set" | "reset" | "copy_from_heating"
    schedule: dict[str, Any] | None = None


class VitocalHygieneRequest(BaseModel):
    enabled: bool | None = None
    active: bool | None = None
    target_temp_c: int | None = None
    mode: str | None = None
    weekday: str | None = None
    start_hour: int | None = None
    start_minute: int | None = None


class SolarwebExportRequest(BaseModel):
    username: str
    password: str
    pv_system_id: str
    date_from: str = "2022-01-01"
    date_to: str | None = None
    include_5min: bool = False
    five_min_year: int | None = None
    background: bool = False


class HaImportExecuteRequest(BaseModel):
    filename: str = "ohc_import/ohc_history_delta_import.tsv"
    timezone_identifier: str = "Europe/Berlin"


class ViCarePyViCareExportRequest(BaseModel):
    username: str
    password: str
    client_id: str


class ViCareReferenceBackfillRequest(BaseModel):
    commissioning_date: str = "2023-09-21"
    yearly_refs: list[dict[str, Any]] | None = None


class DriveBackupRunRequest(BaseModel):
    upload_to_drive: bool = True


class DriveBackupAuthRequest(BaseModel):
    action: str = "save"  # "auth_url" | "exchange_code" | "save" | "disconnect"
    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""
    code: str = ""
    redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob"
    folder_id: str | None = None


class HAFullBackupConfigRequest(BaseModel):
    enabled: bool | None = None
    interval: str | None = None
    weekday: str | None = None
    day_of_month: int | None = None
    time: str | None = None
    max_local_backups: int | None = None
    max_drive_backups: int | None = None
    drive_folder_name: str | None = None


class HAFullBackupSyncExistingRequest(BaseModel):
    slug: str | None = None
    prune_all_local_to_max: bool = False


class RecordingTriggerRequest(BaseModel):
    camera_id: str
    duration_seconds: int | None = None


class ShellyBatchUpdateRequest(BaseModel):
    device_ids: list[str] = Field(default_factory=list)


class CaretakerCheckRequest(BaseModel):
    allow_actions: bool = False


class CaretakerReportRequest(BaseModel):
    send_push: bool = False


class CaretakerTestTtsRequest(BaseModel):
    message: str = "Achtung! Test-Durchsage vom Offline Home Hausmeister."
    players: list[str] | None = None


class CaretakerSuppressRequest(BaseModel):
    finding_id: str
    mode: str
    hours: int = 24


class NotstromOverrideRequest(BaseModel):
    mode: str


class NotstromSimulateRequest(BaseModel):
    soc_pct: float = 45.0
    outdoor_c: float = -2.0
    pv_w: float = 0.0
    forecast_kwh: float = 3.0
    load_w: float | None = None
    vitocal_live_w: float = 2400.0
    vicare_online: bool = True
    ww_betriebsart: str = "efficient"
    override_mode: str | None = None


class GoogleAssistantSaveRequest(BaseModel):
    pin: str | None = None
    exposed_entity_ids: list[str] = Field(default_factory=list)
    sync: bool = True


class HASystemReloadRequest(BaseModel):
    target: str = "all"


class HASystemBackupRequest(BaseModel):
    name: str | None = None


class HASystemPinActionRequest(BaseModel):
    pin: str = ""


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
            fronius_web_user=settings.fronius_web_user,
            fronius_web_password=settings.fronius_web_password,
            shelly_cloud_server=settings.shelly_cloud_server,
            shelly_cloud_key=settings.shelly_cloud_key,
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
        )
        recordings_dir = settings.recordings_dir or (settings.data_dir / "recordings")
        self.recorder = CameraRecorderManager(
            recordings_dir=recordings_dir,
            token=settings.supervisor_token,
            api_base=settings.supervisor_api_base,
            store=self.store,
            ws_bridge=self.ws_bridge,
            enabled=settings.recording_enabled,
            duration_seconds=settings.recording_duration_seconds,
            retention_days=settings.recording_retention_days,
            cooldown_seconds=settings.recording_cooldown_seconds,
            trigger_mode=settings.recording_triggers,
        )
        self.controllers.set_recorder(self.recorder)
        self.recorder.set_garage_motion_entity_fn(
            lambda: (
                (self.controllers.caretaker.persistence.config.get("garage") or {}).get(
                    "motion_entity_id"
                )
                if getattr(self.controllers, "caretaker", None) is not None
                else None
            )
        )
        self.ha_events = HAEventMonitor(
            token=settings.supervisor_token,
            api_base=settings.supervisor_api_base,
            store=self.store,
            ws_bridge=self.ws_bridge,
            recorder=self.recorder,
            controllers=self.controllers,
        )
        self.ha_system = HASystemManager(
            store=self.store,
            ha_client=self.ha_client,
            ws_bridge=self.ws_bridge,
            supervisor_token=settings.supervisor_token,
            supervisor_api_base=settings.supervisor_api_base,
            ha_config_dir=settings.ha_config_dir,
            data_dir=settings.data_dir,
        )
        self.energy_portal = EnergyPortalManager(
            data_dir=settings.data_dir,
            ha_config_dir=settings.ha_config_dir,
        )
        self.gdrive_backup = GoogleDriveBackupManager(
            data_dir=settings.data_dir,
            backup_root=self.energy_portal.backup_root,
            supervisor_token=settings.supervisor_token,
            supervisor_api_base=settings.supervisor_api_base,
        )
        self.ha_full_backup = HAFullBackupManager(
            data_dir=settings.data_dir,
            drive_manager=self.gdrive_backup,
        )
        self.dhw_auto = DHWAutomationManager(data_dir=settings.data_dir)
        self._energy_sampler_task: asyncio.Task | None = None
        self._daily_backup_task: asyncio.Task | None = None
        self._ha_full_backup_task: asyncio.Task | None = None
        self._ha_full_backup_run_task: asyncio.Task | None = None
        self._dhw_auto_task: asyncio.Task | None = None
        self._migration_task: asyncio.Task | None = None
        self.scan_lock = asyncio.Lock()
        self.scanning = False
        self.resync_lock = asyncio.Lock()
        self.resyncing = False
        self.cloud_lock = asyncio.Lock()
        self.ga_lock = asyncio.Lock()
        self._startup_camera_task: asyncio.Task | None = None


def _sync_bundled_lovelace_cards() -> None:
    """Copy bundled custom Lovelace card JS files into HA's /homeassistant/www (or /config/www) if mounted."""
    src_dir = STATIC_DIR / "lovelace"
    if not src_dir.is_dir():
        return
    target_www: Path | None = None
    for base in (Path("/homeassistant"), Path("/config")):
        if base.is_dir():
            target_www = base / "www"
            break
    if target_www is None:
        return
    try:
        target_www.mkdir(parents=True, exist_ok=True)
        for src in src_dir.glob("*.js"):
            dst = target_www / src.name
            raw = src.read_bytes()
            if not dst.exists() or dst.read_bytes() != raw:
                dst.write_bytes(raw)
                logger.info("Lovelace-Karte aktualisiert: %s", dst)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Konnte Lovelace-Karten nicht nach %s kopieren: %s", target_www, exc)


def create_app(settings: AppSettings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or load_settings()
    runtime = AppRuntime(resolved_settings)

    async def _sync_ha_cameras_background() -> None:
        if not runtime.ha_client.enabled:
            return
        try:
            async with aiohttp.ClientSession() as session:
                cameras = await runtime.ha_client.fetch_cameras(session)
                if cameras:
                    all_devices, _, new_count = await runtime.store.merge_scan_results(
                        cameras
                    )
                    if new_count > 0:
                        rooms = await runtime.store.list_rooms()
                        await runtime.ws_bridge.broadcast(
                            {
                                "type": "devices_sync",
                                "devices": [d.model_dump(mode="json") for d in all_devices],
                                "rooms": rooms,
                                "new_count": new_count,
                            }
                        )
                # Detect optional HA door opener switch (e.g. switch.hausture) as fallback
                st_res = await runtime.ha_client._request(
                    session, "GET", "/states/switch.hausture", timeout=3.0
                )
                if st_res and st_res[0] == 200:
                    runtime.ha_events.ha_fallback_opener = "switch.hausture"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.debug("Initialer HA-Kamera-Abgleich fehlgeschlagen: %s", exc)

    async def _energy_sampler_loop() -> None:
        # Initial brief wait so HA states & Fronius cache are warm
        await asyncio.sleep(10)
        tick = 0
        while True:
            try:
                ha_states = state_map_from(runtime.controllers._last_ha_states)
                if not ha_states and runtime.ha_client.enabled:
                    async with aiohttp.ClientSession() as sess:
                        raw_st = await runtime.ha_client.fetch_all_states(sess, timeout=6.0) or []
                        if raw_st:
                            runtime.controllers._last_ha_states = raw_st
                            ha_states = state_map_from(raw_st)
                runtime.energy_portal.integrate_consumer_sources(
                    ha_states, runtime.controllers.latest_energy
                )
                if tick % 6 == 0:
                    runtime.energy_portal.sample_live_5min(
                        ha_states, runtime.controllers.latest_energy
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Energy Sampler Fehler: %s", exc)
            tick += 1
            await asyncio.sleep(10)

    async def _daily_backup_loop() -> None:
        await asyncio.sleep(45)
        while True:
            try:
                if runtime.gdrive_backup.should_run_daily_now():
                    await runtime.gdrive_backup.run_backup(
                        runtime.energy_portal.db,
                        upload_to_drive=runtime.gdrive_backup.is_drive_configured(),
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Tägliches Energie-Backup Fehler: %s", exc)
            await asyncio.sleep(300)

    async def _ha_full_backup_loop() -> None:
        await asyncio.sleep(60)
        while True:
            try:
                if runtime.ha_full_backup.should_run_scheduled_now():
                    await runtime.ha_full_backup.run_full_backup(trigger="scheduled")
                    await runtime.ha_system.refresh(include_logs=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("Geplantes HA-Vollbackup Fehler: %s", exc)
            await asyncio.sleep(60)

    def _is_notstrom_active() -> bool:
        ct = getattr(runtime.controllers, "caretaker", None)
        return bool(ct is not None and ct.is_notstrom_fast_poll())

    async def _dhw_auto_loop() -> None:
        await asyncio.sleep(35)
        while True:
            try:
                ha_states = state_map_from(runtime.controllers._last_ha_states)
                if not ha_states and runtime.ha_client.enabled:
                    async with aiohttp.ClientSession() as sess:
                        raw_st = await runtime.ha_client.fetch_all_states(sess, timeout=6.0) or []
                        if raw_st:
                            runtime.controllers._last_ha_states = raw_st
                            ha_states = state_map_from(raw_st)
                if ha_states:
                    await runtime.dhw_auto.tick(
                        ha_client=runtime.ha_client,
                        provider=runtime.energy_portal.vitocal_provider,
                        sync_lock=runtime.energy_portal.vitocal_sync,
                        state_map=ha_states,
                        notstrom_active=_is_notstrom_active(),
                        dry_run=False,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Smarte WW-Automatik Fehler: %s", exc)
            await asyncio.sleep(60)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _sync_bundled_lovelace_cards()
        runtime.store.load_sync()
        await runtime.controllers.start()
        await runtime.recorder.start()
        await runtime.ha_events.start()
        await runtime.ha_system.start()
        runtime._energy_sampler_task = asyncio.create_task(
            _energy_sampler_loop(), name="energy-5min-sampler"
        )
        runtime._daily_backup_task = asyncio.create_task(
            _daily_backup_loop(), name="daily-energy-backup"
        )
        runtime._ha_full_backup_task = asyncio.create_task(
            _ha_full_backup_loop(), name="ha-full-backup-scheduler"
        )
        runtime._dhw_auto_task = asyncio.create_task(
            _dhw_auto_loop(), name="dhw-smart-automation"
        )
        if runtime.ha_client.enabled:
            runtime._startup_camera_task = asyncio.create_task(
                _sync_ha_cameras_background(), name="startup-ha-camera-sync"
            )
        logger.info(
            "Offline Home Control v%s bereit (Subnetz: %s, Daten: %s, Aufnahmen: %s)",
            __version__,
            runtime.settings.subnet,
            runtime.settings.devices_file,
            runtime.recorder.recordings_dir,
        )
        try:
            yield
        finally:
            for t in (
                runtime._startup_camera_task,
                runtime._energy_sampler_task,
                runtime._daily_backup_task,
                runtime._ha_full_backup_task,
                runtime._ha_full_backup_run_task,
                runtime._dhw_auto_task,
                runtime._migration_task,
            ):
                if t and not t.done():
                    t.cancel()
                    try:
                        await t
                    except asyncio.CancelledError:
                        pass
            try:
                runtime.energy_portal.flush_consumer_sources()
            except Exception:
                pass
            await runtime.ha_system.stop()
            await runtime.ha_events.stop()
            await runtime.recorder.stop()
            await runtime.controllers.stop()

    application = FastAPI(
        title="Offline Home Control",
        version=__version__,
        lifespan=lifespan,
    )
    application.state.runtime = runtime

    class _RevalidatingStaticFiles(StaticFiles):
        async def get_response(self, path: str, scope) -> Response:
            resp = await super().get_response(path, scope)
            if path.endswith((".css", ".js", ".html", ".webmanifest")):
                resp.headers["Cache-Control"] = "no-cache, must-revalidate"
            return resp

    # Serve static assets locally (zero external CDNs or fonts)
    if STATIC_DIR.is_dir():
        application.mount(
            "/static",
            _RevalidatingStaticFiles(directory=str(STATIC_DIR)),
            name="static",
        )

    @application.get("/", include_in_schema=False)
    async def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        html = html.replace(
            './static/styles.css"', f'./static/styles.css?v={__version__}"'
        ).replace(
            './static/energy_portal.js"', f'./static/energy_portal.js?v={__version__}"'
        ).replace(
            './static/app.js"', f'./static/app.js?v={__version__}"'
        )
        return HTMLResponse(
            content=html,
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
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
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Service-Worker-Allowed": "./",
            },
        )

    @application.get("/download/OfflineHome.apk", include_in_schema=False)
    async def download_android_apk() -> FileResponse:
        apk_path = STATIC_DIR / "OfflineHome.apk"
        if not apk_path.is_file():
            raise HTTPException(status_code=404, detail="Android APK ist nicht verfügbar.")
        return FileResponse(
            apk_path,
            media_type="application/vnd.android.package-archive",
            filename="OfflineHome.apk",
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )

    @application.get("/download/OfflineHome.exe", include_in_schema=False)
    async def download_windows_exe() -> FileResponse:
        exe_path = STATIC_DIR / "OfflineHome.exe"
        if not exe_path.is_file():
            raise HTTPException(status_code=404, detail="Windows-App (.exe) ist nicht verfügbar.")
        return FileResponse(
            exe_path,
            media_type="application/vnd.microsoft.portable-executable",
            filename="OfflineHome.exe",
            headers={"Cache-Control": "no-cache, must-revalidate"},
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
            "doorbell_monitor_active": runtime.ha_events.enabled,
            "pin_protected": bool(runtime.settings.admin_pin),
            "shelly_cloud_configured": bool(
                runtime.settings.shelly_cloud_server
                and runtime.settings.shelly_cloud_key
            ),
            "gemini_configured": bool(runtime.settings.gemini_api_key),
            "shelly_updates_available": runtime.controllers.shelly_updates_available_count,
        }

    @application.post("/api/auth/verify-pin")
    async def verify_pin(body: PinVerifyRequest) -> dict[str, Any]:
        submitted = body.pin.strip()
        expected = runtime.settings.admin_pin.strip()
        if not submitted or not hmac.compare_digest(submitted, expected):
            raise HTTPException(status_code=401, detail="Falsche PIN.")
        return {"valid": True}

    def _verify_admin_pin_or_401(pin: str | None) -> None:
        expected = runtime.settings.admin_pin.strip()
        if not expected:
            return
        submitted = (pin or "").strip()
        if not submitted or not hmac.compare_digest(submitted, expected):
            raise HTTPException(status_code=401, detail="Falsche Admin-PIN.")

    @application.get("/api/help")
    async def get_help_registry() -> dict[str, Any]:
        return build_help_payload()

    @application.get("/api/ha-system")
    async def get_ha_system(refresh: bool = False) -> dict[str, Any]:
        if refresh or not runtime.ha_system.latest_status.get("checked_at"):
            status = await runtime.ha_system.refresh(include_logs=True)
        else:
            status = runtime.ha_system.latest_status
        return {"system": status}

    @application.post("/api/ha-system/check-config")
    async def check_ha_config_api() -> dict[str, Any]:
        try:
            res = await runtime.ha_system.check_config()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", "check": res}

    @application.post("/api/ha-system/reload")
    async def reload_ha_target_api(body: HASystemReloadRequest) -> dict[str, Any]:
        try:
            res = await runtime.ha_system.reload_target(body.target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.post("/api/ha-system/backup")
    async def create_ha_backup_api(body: HASystemBackupRequest | None = None) -> dict[str, Any]:
        try:
            res = await runtime.ha_system.create_backup(body.name if body else None)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.get("/api/ha/backup/config")
    async def get_ha_full_backup_config_api(refresh: bool = False) -> dict[str, Any]:
        return await runtime.ha_full_backup.build_config_payload(refresh_drive=refresh)

    @application.post("/api/ha/backup/config")
    async def update_ha_full_backup_config_api(body: HAFullBackupConfigRequest) -> dict[str, Any]:
        try:
            runtime.ha_full_backup.update_config(body.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await runtime.ha_full_backup.build_config_payload()

    @application.post("/api/ha/backup/run-now")
    async def run_ha_full_backup_now_api() -> dict[str, Any]:
        if runtime.ha_full_backup._job_lock.locked():
            return {
                "status": "running",
                "backup": await runtime.ha_full_backup.build_config_payload(),
            }

        async def _bg_full_backup() -> None:
            try:
                await runtime.ha_full_backup.run_full_backup(trigger="manual")
                await runtime.ha_system.refresh(include_logs=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Manuelles HA-Vollbackup fehlgeschlagen: %s", exc)

        runtime._ha_full_backup_run_task = asyncio.create_task(
            _bg_full_backup(), name="ha-full-backup-manual"
        )
        await asyncio.sleep(0.15)
        return {
            "status": "started",
            "backup": await runtime.ha_full_backup.build_config_payload(),
        }

    @application.post("/api/ha/backup/sync-existing")
    async def sync_existing_ha_backup_api(
        body: HAFullBackupSyncExistingRequest | None = None,
    ) -> dict[str, Any]:
        if runtime.ha_full_backup._job_lock.locked():
            return {
                "status": "running",
                "backup": await runtime.ha_full_backup.build_config_payload(),
            }
        req = body or HAFullBackupSyncExistingRequest()

        async def _bg_sync_existing() -> None:
            try:
                await runtime.ha_full_backup.sync_existing_backup_to_drive(
                    slug=req.slug,
                    prune_all_local_to_max=req.prune_all_local_to_max,
                )
                await runtime.ha_system.refresh(include_logs=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("HA Bestands-Sync fehlgeschlagen: %s", exc)

        runtime._ha_full_backup_run_task = asyncio.create_task(
            _bg_sync_existing(), name="ha-full-backup-sync-existing"
        )
        await asyncio.sleep(0.15)
        return {
            "status": "started",
            "backup": await runtime.ha_full_backup.build_config_payload(),
        }

    @application.post("/api/ha-system/restart-core")
    async def restart_ha_core_api(body: HASystemPinActionRequest) -> dict[str, Any]:
        _verify_admin_pin_or_401(body.pin)
        try:
            res = await runtime.ha_system.restart_core()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.post("/api/ha-system/reboot-host")
    async def reboot_ha_host_api(body: HASystemPinActionRequest) -> dict[str, Any]:
        _verify_admin_pin_or_401(body.pin)
        try:
            res = await runtime.ha_system.reboot_host()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.post("/api/ha-system/addons/{slug}/{action}")
    async def ha_addon_action_api(
        slug: str,
        action: str,
        body: HASystemPinActionRequest | None = None,
    ) -> dict[str, Any]:
        if action.strip().lower() in ("stop", "restart"):
            _verify_admin_pin_or_401(body.pin if body else "")
        try:
            res = await runtime.ha_system.addon_action(slug, action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.post("/api/ha-system/notifications/{notification_id}/dismiss")
    async def ha_dismiss_notification_api(notification_id: str) -> dict[str, Any]:
        try:
            res = await runtime.ha_system.dismiss_notification(notification_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.post("/api/ha-system/notifications/dismiss-login")
    async def ha_dismiss_login_notifications_api() -> dict[str, Any]:
        try:
            res = await runtime.ha_system.dismiss_login_notifications()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.post("/api/ha-system/security/unban")
    async def ha_security_unban_api(body: HASecurityUnbanRequest) -> dict[str, Any]:
        _verify_admin_pin_or_401(body.pin)
        try:
            res = await runtime.ha_system.unban_ip(body.ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", **res}

    @application.post("/api/ha-system/security/config")
    async def ha_security_config_api(body: HASecurityConfigRequest) -> dict[str, Any]:
        res = await runtime.ha_system.set_security_config(
            auto_dismiss_scanners=body.auto_dismiss_scanners
        )
        return {"status": "ok", **res}

    @application.get("/api/energy")
    async def get_energy() -> dict[str, Any]:
        return {"energy": runtime.controllers.latest_energy}

    async def _ensure_ha_state_map() -> dict[str, dict[str, Any]]:
        ha_states = state_map_from(runtime.controllers._last_ha_states)
        if not ha_states and runtime.ha_client.enabled:
            async with aiohttp.ClientSession() as sess:
                raw_st = await runtime.ha_client.fetch_all_states(sess, timeout=6.0) or []
                if raw_st:
                    runtime.controllers._last_ha_states = raw_st
                    ha_states = state_map_from(raw_st)
        return ha_states

    @application.get("/api/energy/solar")
    async def get_energy_solar(
        range: str = "day",  # noqa: A002
        date: str | None = None,
    ) -> dict[str, Any]:
        ha_states = await _ensure_ha_state_map()
        return runtime.energy_portal.build_solar_payload(
            state_map=ha_states,
            latest_energy=runtime.controllers.latest_energy,
            range_kind=range,
            ref_date=date,
        )

    @application.get("/api/energy/consumer-mix")
    async def get_energy_consumer_mix(
        range: str = "day",  # noqa: A002
        date: str | None = None,
    ) -> dict[str, Any]:
        return runtime.energy_portal.build_consumer_mix_payload(
            range_kind=range,
            ref_date=date,
        )

    @application.get("/api/energy/wallbox/history")
    async def get_energy_wallbox_history(
        consumer: str = "all",
        range: str = "total",  # noqa: A002
        date: str | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> dict[str, Any]:
        return runtime.energy_portal.db.query_wallbox_history(
            consumer=consumer,
            range_kind=range,
            ref_date=date,
            limit=limit,
            offset=offset,
        )

    @application.post("/api/energy/migration/wattpilot-csv")
    async def import_energy_wattpilot_csv(body: dict[str, Any]) -> dict[str, Any]:
        csv_text = str((body or {}).get("csv_text") or "")
        consumer = (body or {}).get("consumer")
        filename = str((body or {}).get("filename") or "")
        if not csv_text.strip():
            raise HTTPException(status_code=400, detail="csv_text darf nicht leer sein.")
        try:
            res = runtime.energy_portal.db.import_wattpilot_csv(
                csv_text,
                consumer=str(consumer) if consumer else None,
                filename=filename,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return res

    @application.post("/api/energy/migration/solarweb-5min-bulk")
    async def import_energy_solarweb_5min_bulk(request: Request) -> dict[str, Any]:
        import gzip as _gzip

        raw_bytes = await request.body()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Leerer Request-Body.")
        if (request.headers.get("content-encoding") or "").lower() == "gzip" or raw_bytes[:2] == b"\x1f\x8b":
            raw_bytes = _gzip.decompress(raw_bytes)
        try:
            body = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Ungültiges JSON: {exc}") from exc
        res = runtime.energy_portal.db.upsert_solarweb_5min_bulk(
            solar_5min=body.get("solar_5min"),
            solar_daily=body.get("solar_daily"),
            consumer_source_daily=body.get("consumer_source_daily"),
            label=str(body.get("label") or "solarweb_5min"),
        )
        return {"status": "ok", **res}

    @application.get("/api/energy/tariffs")
    async def get_energy_tariffs() -> dict[str, Any]:
        return {"tariffs": runtime.energy_portal.db.list_tariffs()}

    @application.post("/api/energy/tariffs")
    async def set_energy_tariffs(body: EnergyTariffsRequest) -> dict[str, Any]:
        try:
            saved = runtime.energy_portal.db.replace_tariffs(
                [t.model_dump() for t in body.tariffs]
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "ok", "tariffs": saved}

    @application.get("/api/energy/ev-comparison")
    async def get_ev_comparison_config() -> dict[str, Any]:
        return {"config": runtime.energy_portal.db.get_ev_comparison_config()}

    @application.post("/api/energy/ev-comparison")
    async def set_ev_comparison_config(body: EvComparisonConfigRequest) -> dict[str, Any]:
        saved = runtime.energy_portal.db.save_ev_comparison_config(body.model_dump())
        return {"status": "ok", "config": saved}

    @application.get("/api/energy/vitocal")
    async def get_energy_vitocal(
        range: str = "month",  # noqa: A002
        date: str | None = None,
    ) -> dict[str, Any]:
        ha_states = await _ensure_ha_state_map()
        return runtime.energy_portal.build_vitocal_payload(
            state_map=ha_states,
            vitocal_history_data=runtime.controllers.vitocal_history.data,
            range_kind=range,
            ref_date=date,
        )

    @application.get("/api/energy/vitocal/report")
    async def get_energy_vitocal_report(
        date_from: str = "2023-09-21",
        date_to: str | None = None,
        granularity: str = "month",
        metric: str = "elec",
    ) -> dict[str, Any]:
        return runtime.energy_portal.build_vitocal_report_payload(
            date_from=date_from,
            date_to=date_to,
            granularity=granularity,
            metric=metric,
        )

    def _schedule_vicare_entity_refresh(
        entity_id: str | None, *, sync_field: str | None = None
    ) -> None:
        if (
            not entity_id
            or not runtime.ha_client.enabled
            or runtime.energy_portal.vitocal_provider.mode != "vicare_cloud"
        ):
            return

        async def _refresh_job() -> None:
            for wait_s in (8.0, 22.0, 35.0):
                await asyncio.sleep(wait_s)
                if sync_field and sync_field not in runtime.energy_portal.vitocal_sync.get_pending_map(
                    provider_mode=runtime.energy_portal.vitocal_provider.mode
                ):
                    break
                try:
                    async with aiohttp.ClientSession() as sess:
                        await runtime.ha_client.call_service(
                            sess,
                            "homeassistant",
                            "update_entity",
                            {"entity_id": entity_id},
                            timeout=12.0,
                        )
                        await asyncio.sleep(1.5)
                        raw_st = await runtime.ha_client.fetch_all_states(sess, timeout=6.0) or []
                        if raw_st:
                            runtime.controllers._last_ha_states = raw_st
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.debug("ViCare Delayed Refresh für %s fehlgeschlagen: %s", entity_id, exc)

        asyncio.create_task(_refresh_job(), name=f"vicare-refresh-{sync_field or 'entity'}")

    @application.post("/api/energy/vitocal/control")
    async def control_energy_vitocal(body: VitocalControlRequest) -> dict[str, Any]:
        if not runtime.ha_client.enabled:
            raise HTTPException(status_code=503, detail="Home Assistant Verbindung nicht aktiv.")
        try:
            async with aiohttp.ClientSession() as sess:
                res = await execute_vitocal_command(
                    ha_client=runtime.ha_client,
                    session=sess,
                    provider=runtime.energy_portal.vitocal_provider,
                    action=body.action,
                    value=body.value,
                )
                pmode = runtime.energy_portal.vitocal_provider.mode
                sync_field = res.get("sync_field")
                if sync_field:
                    runtime.energy_portal.vitocal_sync.set_pending(
                        str(sync_field),
                        res.get("expected_value"),
                        provider_mode=pmode,
                        label=str(res.get("sync_label") or body.action),
                    )
                # Refresh cached HA states briefly after command
                await asyncio.sleep(0.4)
                raw_st = await runtime.ha_client.fetch_all_states(sess, timeout=5.0) or []
                if raw_st:
                    runtime.controllers._last_ha_states = raw_st
            _schedule_vicare_entity_refresh(res.get("entity_id"), sync_field=sync_field)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        ha_states = state_map_from(runtime.controllers._last_ha_states)
        return {
            "status": "ok",
            "command": res,
            "vitocal": runtime.energy_portal.build_vitocal_payload(
                state_map=ha_states,
                vitocal_history_data=runtime.controllers.vitocal_history.data,
            ),
        }

    @application.get("/api/energy/vitocal/schedules")
    async def get_energy_vitocal_schedules() -> dict[str, Any]:
        ha_states = await _ensure_ha_state_map()
        return await runtime.energy_portal.vitocal_schedules.get_schedules_payload(
            ha_client=runtime.ha_client,
            state_map=ha_states,
        )

    @application.post("/api/energy/vitocal/schedules")
    async def update_energy_vitocal_schedules(body: VitocalScheduleRequest) -> dict[str, Any]:
        if not runtime.ha_client.enabled and runtime.energy_portal.vitocal_provider.mode == "vicare_cloud":
            raise HTTPException(status_code=503, detail="Home Assistant Verbindung nicht aktiv.")
        ha_states = await _ensure_ha_state_map()
        try:
            res = await runtime.energy_portal.vitocal_schedules.apply_schedule_update(
                ha_client=runtime.ha_client,
                state_map=ha_states,
                kind=body.kind,
                action=body.action,
                schedule=body.schedule,
            )
            _schedule_vicare_entity_refresh(
                runtime.energy_portal.vitocal_provider.active_map().get("outdoor_temp"),
                sync_field="heating_schedule" if body.kind == "heating" else "dhw_schedule",
            )
            return {"status": "ok", **res}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.post("/api/energy/vitocal/hygiene")
    async def update_energy_vitocal_hygiene(body: VitocalHygieneRequest) -> dict[str, Any]:
        if not runtime.ha_client.enabled and runtime.energy_portal.vitocal_provider.mode == "vicare_cloud":
            raise HTTPException(status_code=503, detail="Home Assistant Verbindung nicht aktiv.")
        ha_states = await _ensure_ha_state_map()
        try:
            res = await runtime.energy_portal.vitocal_schedules.apply_hygiene_update(
                ha_client=runtime.ha_client,
                state_map=ha_states,
                enabled=body.enabled,
                active=body.active,
                target_temp_c=body.target_temp_c,
                mode=body.mode,
                weekday=body.weekday,
                start_hour=body.start_hour,
                start_minute=body.start_minute,
            )
            _schedule_vicare_entity_refresh(
                runtime.energy_portal.vitocal_provider.active_map().get("outdoor_temp"),
                sync_field="hygiene",
            )
            return {"status": "ok", **res}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.get("/api/energy/vitocal/provider")
    async def get_energy_vitocal_provider() -> dict[str, Any]:
        return {"provider": runtime.energy_portal.vitocal_provider.to_dict()}

    @application.post("/api/energy/vitocal/provider")
    async def set_energy_vitocal_provider(body: VitocalProviderRequest) -> dict[str, Any]:
        try:
            updated = runtime.energy_portal.vitocal_provider.update(
                mode=body.mode,
                open3e_overrides=body.open3e_overrides,
            )
            if updated.get("mode") == "open3e_mqtt":
                runtime.energy_portal.vitocal_sync.clear()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "ok", "provider": updated}

    @application.get("/api/energy/vitocal/dhw-auto")
    async def get_energy_vitocal_dhw_auto() -> dict[str, Any]:
        ha_states = await _ensure_ha_state_map()
        return runtime.dhw_auto.build_payload(
            state_map=ha_states,
            provider=runtime.energy_portal.vitocal_provider,
            notstrom_active=_is_notstrom_active(),
        )

    @application.post("/api/energy/vitocal/dhw-auto")
    async def update_energy_vitocal_dhw_auto(body: DHWAutoConfigRequest) -> dict[str, Any]:
        try:
            runtime.dhw_auto.update_config(body.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ha_states = await _ensure_ha_state_map()
        tick_res = await runtime.dhw_auto.tick(
            ha_client=runtime.ha_client,
            provider=runtime.energy_portal.vitocal_provider,
            sync_lock=runtime.energy_portal.vitocal_sync,
            state_map=ha_states,
            notstrom_active=_is_notstrom_active(),
            dry_run=not runtime.ha_client.enabled,
        )
        return {
            "status": "ok",
            **runtime.dhw_auto.build_payload(
                state_map=ha_states,
                provider=runtime.energy_portal.vitocal_provider,
                notstrom_active=_is_notstrom_active(),
            ),
            "last_tick": tick_res,
        }

    @application.post("/api/energy/vitocal/dhw-auto/evaluate")
    async def evaluate_energy_vitocal_dhw_auto(
        body: DHWAutoEvaluateRequest | None = None,
    ) -> dict[str, Any]:
        req = body or DHWAutoEvaluateRequest()
        ha_states = await _ensure_ha_state_map()
        if req.reset_heizstab_lockout:
            from .dhw_automation import extract_dhw_auto_sensors

            sens = extract_dhw_auto_sensors(
                ha_states, runtime.energy_portal.vitocal_provider.active_map()
            )
            runtime.dhw_auto.reset_heizstab_lockout(sens.get("heizstab_starts"))
        res = await runtime.dhw_auto.tick(
            ha_client=runtime.ha_client,
            provider=runtime.energy_portal.vitocal_provider,
            sync_lock=runtime.energy_portal.vitocal_sync,
            state_map=ha_states,
            notstrom_active=_is_notstrom_active(),
            dry_run=req.dry_run or not runtime.ha_client.enabled,
        )
        return {
            "status": "ok",
            **runtime.dhw_auto.build_payload(
                state_map=ha_states,
                provider=runtime.energy_portal.vitocal_provider,
                notstrom_active=_is_notstrom_active(),
            ),
            "tick": res,
        }

    @application.get("/api/energy/migration/status")
    async def get_energy_migration_status() -> dict[str, Any]:
        return {
            "migration": runtime.energy_portal.migration_status,
            "db_stats": runtime.energy_portal.db.stats_overview(),
            "backup_root": str(runtime.energy_portal.backup_root),
            "ha_config_dir": str(runtime.settings.ha_config_dir) if runtime.settings.ha_config_dir else None,
        }

    @application.post("/api/energy/migration/solarweb")
    async def run_solarweb_migration_api(body: SolarwebExportRequest) -> dict[str, Any]:
        from .cloud_migration import export_solarweb_history

        ms = runtime.energy_portal.migration_status
        if ms.get("running"):
            raise HTTPException(status_code=409, detail=f"Migration laeuft bereits ({ms.get('task')}).")

        # Keep credentials strictly in local scope (never persisted or logged)
        user_val = body.username
        pass_val = body.password
        sys_val = body.pv_system_id

        def _prog(msg: str) -> None:
            ms["progress"] = msg

        async def _run_job() -> dict[str, Any]:
            ms["running"] = True
            ms["task"] = f"solarweb ({'5min ' + str(body.five_min_year or 'all') if body.include_5min else 'daily+monthly'})"
            ms["progress"] = "Starte Solar.web Export…"
            ms["last_error"] = None
            try:
                res = await export_solarweb_history(
                    username=user_val,
                    password=pass_val,
                    pv_system_id=sys_val,
                    backup_root=runtime.energy_portal.backup_root,
                    db=runtime.energy_portal.db,
                    date_from=body.date_from,
                    date_to=body.date_to,
                    include_5min=body.include_5min,
                    five_min_year=body.five_min_year,
                    progress_cb=_prog,
                )
                ms["last_result"] = res
                ms["progress"] = "Abgeschlossen"
                return res
            except Exception as exc:  # noqa: BLE001
                ms["last_error"] = str(exc)
                ms["progress"] = f"Fehler: {exc}"
                raise
            finally:
                ms["running"] = False

        if body.background:
            runtime._migration_task = asyncio.create_task(_run_job(), name="solarweb-export")
            return {"status": "started", "migration": ms}

        try:
            res = await _run_job()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", "result": res}

    @application.post("/api/energy/migration/vicare")
    async def run_vicare_migration_api() -> dict[str, Any]:
        from .cloud_migration import export_vicare_history

        try:
            res = await export_vicare_history(
                ha_client=runtime.ha_client,
                backup_root=runtime.energy_portal.backup_root,
                db=runtime.energy_portal.db,
                ha_config_dir=runtime.settings.ha_config_dir,
                vitocal_history_store=runtime.controllers.vitocal_history,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", "result": res}

    @application.post("/api/energy/migration/vicare-pyvicare")
    async def run_vicare_pyvicare_api(body: ViCarePyViCareExportRequest) -> dict[str, Any]:
        from .cloud_migration import export_vicare_pyvicare

        # Credentials live strictly in memory/subprocess env (never logged or persisted)
        try:
            res = await export_vicare_pyvicare(
                username=body.username,
                password=body.password,
                client_id=body.client_id,
                backup_root=runtime.energy_portal.backup_root,
                db=runtime.energy_portal.db,
                ha_client=runtime.ha_client,
                ha_config_dir=runtime.settings.ha_config_dir,
                vitocal_history_store=runtime.controllers.vitocal_history,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", "result": res}

    @application.post("/api/energy/migration/vicare-backfill-refs")
    async def run_vicare_backfill_refs_api(
        body: ViCareReferenceBackfillRequest | None = None,
    ) -> dict[str, Any]:
        from .cloud_migration import (
            backfill_vitocal_reference_history,
            build_ha_import_tsv_files,
        )

        try:
            comm = body.commissioning_date if body else "2023-09-21"
            refs = body.yearly_refs if body else None
            bf = backfill_vitocal_reference_history(
                db=runtime.energy_portal.db,
                vc_dir=runtime.energy_portal.backup_root / "vicare",
                commissioning_date=comm,
                yearly_refs=refs,
            )
            tsv_report = None
            if runtime.settings.ha_config_dir:
                tsv_report = await build_ha_import_tsv_files(
                    db=runtime.energy_portal.db,
                    ha_client=runtime.ha_client,
                    ha_config_dir=runtime.settings.ha_config_dir,
                    backup_root=runtime.energy_portal.backup_root,
                )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", "backfill": bf, "tsv": tsv_report}

    @application.post("/api/energy/migration/ha-import/prepare")
    async def prepare_ha_statistics_import_api() -> dict[str, Any]:
        from .cloud_migration import (
            build_ha_import_tsv_files,
            install_import_statistics_component,
        )

        cfg_dir = runtime.settings.ha_config_dir
        if not cfg_dir:
            raise HTTPException(status_code=503, detail="Home Assistant Config-Ordner nicht gemountet.")
        try:
            comp = await install_import_statistics_component(cfg_dir)
            tsv_report = await build_ha_import_tsv_files(
                db=runtime.energy_portal.db,
                ha_client=runtime.ha_client,
                ha_config_dir=cfg_dir,
                backup_root=runtime.energy_portal.backup_root,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", "component": comp, "tsv": tsv_report}

    @application.post("/api/energy/migration/ha-import/execute")
    async def execute_ha_statistics_import_api(body: HaImportExecuteRequest) -> dict[str, Any]:
        if not runtime.ha_client.enabled:
            raise HTTPException(status_code=503, detail="Home Assistant Verbindung nicht aktiv.")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as sess:
            ok = await runtime.ha_client.call_service(
                sess,
                "import_statistics",
                "import_from_file",
                {
                    "filename": body.filename,
                    "delimiter": "\t",
                    "decimal": ".",
                    "datetime_format": "%Y-%m-%d %H:%M",
                    "timezone_identifier": body.timezone_identifier,
                    "counter_mode": "delta",
                },
                timeout=240.0,
            )
        if not ok:
            raise HTTPException(
                status_code=502,
                detail="import_statistics.import_from_file fehlgeschlagen (ist HA nach Installation neu gestartet worden?).",
            )
        runtime.energy_portal.db.log_migration(
            "ha_import_statistics",
            "ok",
            {"filename": body.filename, "timezone": body.timezone_identifier},
        )
        return {"status": "ok", "filename": body.filename}

    @application.post("/api/energy/migration/outdoor-temps")
    async def run_outdoor_temp_backfill_api() -> dict[str, Any]:
        from .cloud_migration import backfill_outdoor_temperatures

        try:
            res = await backfill_outdoor_temperatures(
                db=runtime.energy_portal.db,
                ha_client=runtime.ha_client,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"status": "ok", "result": res}

    @application.get("/api/energy/backup/status")
    async def get_energy_backup_status_api() -> dict[str, Any]:
        return await runtime.gdrive_backup.build_status_payload()

    @application.post("/api/energy/backup/run")
    async def run_energy_backup_api(
        body: DriveBackupRunRequest | None = None,
    ) -> dict[str, Any]:
        try:
            res = await runtime.gdrive_backup.run_backup(
                runtime.energy_portal.db,
                upload_to_drive=bool(body.upload_to_drive if body else True),
            )
            status_payload = await runtime.gdrive_backup.build_status_payload()
            res["backup"] = status_payload
            return res
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.post("/api/energy/backup/auth")
    async def configure_energy_backup_auth_api(body: DriveBackupAuthRequest) -> dict[str, Any]:
        act = (body.action or "save").strip().lower()
        try:
            if act == "auth_url":
                url = runtime.gdrive_backup.build_oauth_url(
                    body.client_id, body.redirect_uri
                )
                return {"status": "ok", "auth_url": url}
            if act == "exchange_code":
                res = await runtime.gdrive_backup.exchange_auth_code(
                    client_id=body.client_id,
                    client_secret=body.client_secret,
                    code=body.code,
                    redirect_uri=body.redirect_uri,
                    folder_id=body.folder_id,
                )
                return {"status": "ok", **res, "backup": await runtime.gdrive_backup.build_status_payload()}
            if act == "disconnect":
                runtime.gdrive_backup.disconnect()
                return {"status": "ok", "backup": await runtime.gdrive_backup.build_status_payload()}
            res = await runtime.gdrive_backup.save_credentials(
                client_id=body.client_id,
                client_secret=body.client_secret,
                refresh_token=body.refresh_token,
                folder_id=body.folder_id,
            )
            return {"status": "ok", **res, "backup": await runtime.gdrive_backup.build_status_payload()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.post("/api/energy/backup/install-ha-addon")
    async def install_sabeechen_addon_api() -> dict[str, Any]:
        try:
            ha_status = await runtime.gdrive_backup.install_sabeechen_gdrive_addon()
            return {"status": "ok", "ha_backup": ha_status, "backup": await runtime.gdrive_backup.build_status_payload()}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.get("/api/vitocal/history")
    async def get_vitocal_history() -> dict[str, Any]:
        from .vitocal_history import build_vitocal_history_payload

        return {
            "history": build_vitocal_history_payload(
                runtime.controllers.vitocal_history.data
            )
        }

    @application.post("/api/vitocal/history/sync")
    async def sync_vitocal_history_api() -> dict[str, Any]:
        try:
            payload = await runtime.controllers.sync_vitocal_history(force=True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=502,
                detail=f"ViCare-Archiv konnte nicht aktualisiert werden: {exc}",
            ) from exc
        return {"status": "ok", "history": payload}

    @application.get("/api/shelly/firmware")
    async def get_shelly_firmware() -> dict[str, Any]:
        if not runtime.controllers.latest_shelly_firmware.get("checked_at"):
            await runtime.controllers.refresh_shelly_firmware(force=True)
        return {"firmware": runtime.controllers.latest_shelly_firmware}

    @application.post("/api/shelly/firmware/check")
    async def check_shelly_firmware_api() -> dict[str, Any]:
        report = await runtime.controllers.refresh_shelly_firmware(force=True)
        return {"status": "ok", "firmware": report}

    @application.post("/api/shelly/firmware/update")
    async def update_shelly_firmware_batch(
        body: ShellyBatchUpdateRequest,
    ) -> dict[str, Any]:
        if not body.device_ids:
            raise HTTPException(
                status_code=400, detail="Bitte mindestens einen Shelly auswählen."
            )
        return await runtime.controllers.run_batch_shelly_updates(body.device_ids)

    async def _build_caretaker_payload() -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        ha_states = state_map_from(runtime.controllers._last_ha_states)
        notify_set: set[str] = set(engine.persistence.config.get("notify_services") or [])
        if runtime.ha_client.enabled:
            async with aiohttp.ClientSession() as sess:
                if not ha_states:
                    raw_states = await runtime.ha_client.fetch_all_states(sess, timeout=5.0) or []
                    runtime.controllers._last_ha_states = raw_states
                    ha_states = state_map_from(raw_states)
                svcs = await runtime.ha_client.fetch_services(sess, timeout=5.0)
                for nsvc in svcs.get("notify") or ():
                    if nsvc.startswith("mobile_app_") or nsvc in notify_set:
                        notify_set.add(nsvc)

        checked_at = str(engine.latest_eval.get("checked_at") or "")
        sig_rt = (engine.persistence.runtime.get("presence_signals") or {}) if isinstance(engine.persistence.runtime, dict) else {}
        has_newer_signal = any(
            isinstance(v, dict) and str(v.get("last_seen") or "") > checked_at
            for v in sig_rt.values()
        )
        sup_rt = (engine.persistence.runtime.get("suppressed_findings") or {}) if isinstance(engine.persistence.runtime, dict) else {}
        now_utc_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        has_expired_mute = any(
            isinstance(v, dict)
            and v.get("mode") == "mute_24h"
            and bool(v.get("expires_at"))
            and str(v.get("expires_at")) <= now_utc_iso
            for v in sup_rt.values()
        )
        if not checked_at or has_newer_signal or has_expired_mute:
            await engine.run_check(
                allow_actions=False,
                ha_states=ha_states or None,
                shelly_firmware=runtime.controllers.latest_shelly_firmware,
                energy=runtime.controllers.latest_energy,
            )

        cfg = engine.persistence.config
        eval_res = engine.latest_eval
        devices = await runtime.store.list_devices()
        excluded_lights = set((cfg.get("presence") or {}).get("lights_excluded_ids") or [])

        media_players: list[dict[str, Any]] = []
        family_order = {
            "device_tracker.galaxy_z_fold8": 0,
            "device_tracker.s23_von_ivonne": 1,
            "device_tracker.galaxy_s24": 2,
            "device_tracker.a56_von_simon_2": 3,
        }
        eval_tracker_by_id = {
            str(t.get("entity_id") or ""): t
            for t in ((eval_res.get("presence") or {}).get("trackers") or [])
            if isinstance(t, dict)
        }
        trackers_map: dict[str, dict[str, Any]] = {}
        for tr in (cfg.get("presence") or {}).get("trackers") or []:
            eid = str((tr or {}).get("entity_id") or "").strip()
            if eid in family_order:
                ev_tr = eval_tracker_by_id.get(eid) or {}
                trackers_map[eid] = {
                    "entity_id": eid,
                    "name": str((tr or {}).get("label") or eid),
                    "state": str(ev_tr.get("state") or "unknown"),
                    "reason": str(ev_tr.get("reason") or ""),
                    "via": str(ev_tr.get("via") or ""),
                    "configured": True,
                }
        for eid, st in ha_states.items():
            attrs = (st or {}).get("attributes") or {}
            if eid.startswith("media_player."):
                media_players.append(
                    {
                        "entity_id": eid,
                        "name": str(attrs.get("friendly_name") or eid),
                        "state": str((st or {}).get("state") or "unknown"),
                    }
                )
            elif eid in trackers_map and not trackers_map[eid].get("via"):
                trackers_map[eid]["state"] = str((st or {}).get("state") or "unknown")

        media_players.sort(key=lambda m: m["name"].lower())
        candidate_trackers = sorted(
            trackers_map.values(),
            key=lambda t: (family_order.get(t["entity_id"], 99), t["name"].lower()),
        )
        pres_eval = eval_res.get("presence") or {}
        silenced_ids = list(pres_eval.get("silenced_device_ids") or [])
        silenced_set = set(silenced_ids)
        indicator_catalog = build_presence_indicator_catalog(devices=devices, ha_states=ha_states)
        candidate_lights = [
            {
                "id": d.id,
                "name": d.name,
                "room": d.room or "",
                "is_on": bool(d.is_on),
                "excluded": d.id in excluded_lights,
                "silenced_by_indicator": d.id in silenced_set,
            }
            for d in devices
            if d.visible
            and (is_caretaker_light_device(d, set()) or d.id in excluded_lights)
        ]
        garage_doors = [
            {
                "id": d.id,
                "name": d.name,
                "ip": d.ip,
                "room": d.room or "",
                "door_sensor_present": bool((d.extra or {}).get("door_sensor_present")),
                "door_open": (d.extra or {}).get("door_open"),
                "door_sensor_raw": (d.extra or {}).get("door_sensor_raw"),
                "inverted": engine.is_door_inverted(d.id),
                "door_state_changed_at": (d.extra or {}).get("door_state_changed_at"),
            }
            for d in devices
            if d.visible
            and (
                "garagentor" in (d.name or "").lower()
                or bool((d.extra or {}).get("door_sensor_present"))
            )
        ]
        candidate_evu_shellys = sorted(
            [
                {
                    "id": d.id,
                    "name": d.name,
                    "room": d.room or "",
                    "ip": d.ip,
                    "online": bool(d.online),
                }
                for d in devices
                if d.visible
                and d.type in ("shelly_gen1", "shelly_gen2")
                and (d.safety_mode or "normal") != "readonly"
                and not bool((d.extra or {}).get("door_sensor_present"))
                and not any(
                    bad in (d.name or "").lower()
                    for bad in ("garagentor", "haustür", "haustur", "gefrier", "truhe", "gateway")
                )
            ],
            key=lambda x: (x["room"].lower(), x["name"].lower()),
        )
        now_local = datetime.now(ZoneInfo("Europe/Berlin"))
        in_quiet = bool(
            cfg.get("quiet_hours_enabled", True)
            and is_in_quiet_hours(
                now_local,
                cfg.get("quiet_start", "22:00"),
                cfg.get("quiet_end", "07:00"),
            )
        )
        return {
            "status": "ok",
            "config": cfg,
            "watcher_catalog": WATCHER_CATALOG,
            "presence_signal_catalog": indicator_catalog,
            "silenced_indicator_device_ids": silenced_ids,
            "domain_labels": DOMAIN_LABELS,
            "eval": eval_res,
            "presence": pres_eval,
            "notstrom": eval_res.get("notstrom") or {},
            "findings": eval_res.get("findings") or [],
            "suppressed_findings": eval_res.get("suppressed_findings") or [],
            "summary": eval_res.get("summary") or {},
            "in_quiet_hours": in_quiet,
            "vitocal_reduced_temp_c": vitocal_reduced_temp_c(ha_states),
            "vitocal_ww_info": vitocal_ww_status(
                ha_states,
                params=((cfg.get("watchers") or {}).get("vitocal_health") or {}).get("params"),
            ),
            "event_log": prune_event_log(engine.persistence.event_log),
            "push_log": prune_push_log(engine.persistence.runtime.get("push_log")),
            "baselines": _baseline_payload(engine),
            "ai_judge": _ai_judge_payload(engine),
            "daily_reports": engine.persistence.daily_reports,
            "gemini_configured": bool(engine.gemini_api_key),
            "gemini_model": engine.gemini_model,
            "notify_services": sorted(notify_set),
            "media_players": media_players,
            "candidate_trackers": candidate_trackers,
            "candidate_lights": candidate_lights,
            "garage_doors": garage_doors,
            "candidate_evu_shellys": candidate_evu_shellys,
        }

    def _baseline_payload(engine: Any) -> dict[str, Any]:
        rt = engine.persistence.runtime
        bl = rt.get("baselines") if isinstance(rt.get("baselines"), dict) else {}
        out = summarize_baselines(bl)
        try:
            from .caretaker import _local_now

            hour = _local_now().hour
            out["ww_now"] = ww_floor_for_hour(bl.get("ww_profile"), hour)
            if out["ww_now"] is not None:
                out["ww_now"]["hour"] = hour
            oda = rt.get("outdoor_day_avg") if isinstance(rt.get("outdoor_day_avg"), dict) else {}
            avg = round(float(oda["sum"]) / int(oda["n"]), 1) if oda.get("n") else None
            out["cop_now"] = cop_expected(bl.get("cop_model"), avg)
        except Exception:  # noqa: BLE001
            out["ww_now"] = None
            out["cop_now"] = None
        return out

    def _ai_judge_payload(engine: Any) -> dict[str, Any]:
        from .ai_judge import summarize_ai_judgments
        from .caretaker import _local_now

        out = summarize_ai_judgments(engine.persistence.runtime, _local_now().strftime("%Y-%m-%d"))
        out["active"] = engine.ai_judge_active()
        out["mode"] = engine.persistence.config.get("ai_judge_mode", "shadow")
        return out

    @application.post("/api/caretaker/ai-judge/test")
    async def test_caretaker_ai_judge_api() -> dict[str, Any]:
        """Judge the newest open warning now (or a sample if none) – shadow mode, nothing is muted."""
        from .ai_judge import finding_is_ai_eligible

        engine = runtime.controllers.caretaker
        cand = None
        for f in engine.latest_eval.get("findings") or []:
            if finding_is_ai_eligible(f):
                cand = f
                break
        sample = cand is None
        if sample:
            cand = {
                "id": "ai_judge_test",
                "watcher_id": "ai_judge_test",
                "severity": "warning",
                "title": "Testmeldung: Warmwasser 38 °C",
                "message": "Beispiel: Warmwasserspeicher 38 °C, Soll 45 °C, Hysterese 5 K.",
                "detail": "Synthetische Testmeldung zur Prüfung des KI-Richters.",
            }
        rec = await engine.judge_finding_ai(cand, force=True)
        return {"status": "ok", "sample": sample, "judgment": rec, "ai_judge": _ai_judge_payload(engine)}

    @application.get("/api/caretaker")
    async def get_caretaker_state() -> dict[str, Any]:
        return await _build_caretaker_payload()

    @application.post("/api/caretaker/baselines/refresh")
    async def refresh_caretaker_baselines_api() -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        await engine.refresh_baselines(force=True)
        engine.persistence.save_sync()
        return {"status": "ok", "baselines": _baseline_payload(engine)}

    @application.put("/api/caretaker/config")
    async def update_caretaker_config(payload: dict[str, Any]) -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        cfg_in = payload.get("config") if isinstance(payload.get("config"), dict) else payload
        engine.persistence.config = sanitize_caretaker_config(
            cfg_in, base=engine.persistence.config
        )
        engine.persistence.save_sync()
        await runtime.controllers.recompute_door_polarities()
        await engine.run_check(
            allow_actions=False,
            ha_states=runtime.controllers._last_ha_states or None,
            shelly_firmware=runtime.controllers.latest_shelly_firmware,
            energy=runtime.controllers.latest_energy,
        )
        return await _build_caretaker_payload()

    @application.post("/api/caretaker/check")
    async def run_caretaker_check_api(
        body: CaretakerCheckRequest = Body(default_factory=CaretakerCheckRequest),
    ) -> dict[str, Any]:
        await runtime.controllers.caretaker.run_check(
            allow_actions=bool(body.allow_actions),
            ha_states=runtime.controllers._last_ha_states or None,
            shelly_firmware=runtime.controllers.latest_shelly_firmware,
            energy=runtime.controllers.latest_energy,
        )
        return await _build_caretaker_payload()

    @application.post("/api/caretaker/report")
    async def run_caretaker_report_api(
        body: CaretakerReportRequest = Body(default_factory=CaretakerReportRequest),
    ) -> dict[str, Any]:
        report = await runtime.controllers.caretaker.generate_daily_report(
            send_push=bool(body.send_push),
            ha_states=runtime.controllers._last_ha_states or None,
        )
        return {
            "status": "ok",
            "report": report,
            "caretaker": await _build_caretaker_payload(),
        }

    @application.post("/api/caretaker/test-push")
    async def test_caretaker_push_api() -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        if not runtime.ha_client.enabled:
            return {
                "status": "ok",
                "sent": 0,
                "detail": "Home Assistant API im Standalone-Modus nicht verbunden.",
            }
        async with aiohttp.ClientSession() as sess:
            sent = await engine.send_push(
                sess,
                title="🧑‍🔧 Offline Home Hausmeister · Test",
                message="Test-Benachrichtigung erfolgreich zugestellt ✅",
                emergency=False,
                tag="hausmeister_test",
                watcher_id="test_push",
            )
        engine.append_event(
            "notify",
            "Test-Push gesendet",
            f"{sent} Push-Ziel(e) ausgelöst",
            severity="info" if sent > 0 else "warning",
        )
        engine.persistence.save_sync()
        return {"status": "ok", "sent": sent}

    @application.post("/api/caretaker/test-tts")
    async def test_caretaker_tts_api(
        body: CaretakerTestTtsRequest = Body(default_factory=CaretakerTestTtsRequest),
    ) -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        if not runtime.ha_client.enabled:
            return {
                "status": "ok",
                "spoken": 0,
                "detail": "Home Assistant API im Standalone-Modus nicht verbunden.",
            }
        async with aiohttp.ClientSession() as sess:
            ha_states = state_map_from(runtime.controllers._last_ha_states)
            if not ha_states:
                raw_states = await runtime.ha_client.fetch_all_states(sess, timeout=5.0)
                ha_states = state_map_from(raw_states)
            spoken = await engine.speak_tts_warning(
                sess,
                ha_states,
                message=body.message,
                players=body.players,
            )
        engine.append_event(
            "tts",
            "Test-Sprachansage",
            f"{spoken} Lautsprecher angesprochen",
            severity="info" if spoken > 0 else "warning",
        )
        engine.persistence.save_sync()
        return {"status": "ok", "spoken": spoken}

    @application.post("/api/caretaker/findings/suppress")
    async def suppress_caretaker_finding_api(
        body: CaretakerSuppressRequest,
    ) -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        try:
            await engine.suppress_finding(
                body.finding_id,
                mode=body.mode,
                hours=body.hours,
                ha_states=runtime.controllers._last_ha_states or None,
                shelly_firmware=runtime.controllers.latest_shelly_firmware,
                energy=runtime.controllers.latest_energy,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await _build_caretaker_payload()

    @application.delete("/api/caretaker/findings/suppress/{finding_id:path}")
    async def unsuppress_caretaker_finding_api(finding_id: str) -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        try:
            await engine.unsuppress_finding(
                finding_id,
                ha_states=runtime.controllers._last_ha_states or None,
                shelly_firmware=runtime.controllers.latest_shelly_firmware,
                energy=runtime.controllers.latest_energy,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await _build_caretaker_payload()

    @application.post("/api/caretaker/notstrom/override")
    async def set_caretaker_notstrom_override_api(
        body: NotstromOverrideRequest,
    ) -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        try:
            await engine.set_notstrom_override(
                body.mode,
                ha_states=runtime.controllers._last_ha_states or None,
                shelly_firmware=runtime.controllers.latest_shelly_firmware,
                energy=runtime.controllers.latest_energy,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await _build_caretaker_payload()

    @application.post("/api/caretaker/notstrom/simulate")
    async def simulate_caretaker_notstrom_api(
        body: NotstromSimulateRequest = Body(default_factory=NotstromSimulateRequest),
    ) -> dict[str, Any]:
        engine = runtime.controllers.caretaker
        result = engine.simulate_notstrom(body.model_dump())
        return {"status": "ok", "simulation": result}

    async def _build_google_assistant_payload(
        sess: aiohttp.ClientSession | None = None,
    ) -> dict[str, Any]:
        ha_dir = runtime.settings.ha_config_dir
        raw_states: list[dict[str, Any]] = []
        if runtime.ha_client.enabled:
            if sess is None:
                async with aiohttp.ClientSession() as own_sess:
                    raw_states = await runtime.ha_client.fetch_all_states(own_sess, timeout=6.0)
            else:
                raw_states = await runtime.ha_client.fetch_all_states(sess, timeout=6.0)
        devices = await runtime.store.list_devices()
        payload = await asyncio.to_thread(
            build_google_assistant_payload,
            ha_config_dir=ha_dir if ha_dir and Path(ha_dir).is_dir() else None,
            ha_states=raw_states,
            devices=devices,
        )
        payload["ha_connected"] = runtime.ha_client.enabled
        return payload

    @application.get("/api/google-assistant/config")
    async def get_google_assistant_config() -> dict[str, Any]:
        return await _build_google_assistant_payload()

    @application.post("/api/google-assistant/config")
    async def save_google_assistant_config(body: GoogleAssistantSaveRequest) -> dict[str, Any]:
        ha_dir = runtime.settings.ha_config_dir
        if not ha_dir or not Path(ha_dir).is_dir():
            raise HTTPException(
                status_code=503,
                detail="Home-Assistant-Konfigurationsordner ist im Add-on nicht verfügbar.",
            )
        ha_dir = Path(ha_dir)
        new_pin: str | None = None
        if body.pin is not None and str(body.pin).strip() != "":
            try:
                new_pin = validate_pin(body.pin)
            except GoogleAssistantConfigError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        async with runtime.ga_lock:
            async with aiohttp.ClientSession() as sess:
                current = await _build_google_assistant_payload(sess)
                existing = await asyncio.to_thread(read_entity_config, ha_dir)
                entries, warnings = build_entity_config_entries(
                    body.exposed_entity_ids, current["entities"], existing
                )
                if new_pin is None and read_google_pin(ha_dir) is None:
                    new_pin = PLACEHOLDER_PIN
                files = [entities_path(ha_dir)] + ([pin_path(ha_dir)] if new_pin else [])
                backups = snapshot_files(files)
                try:
                    write_entity_config(ha_dir, entries)
                    if new_pin:
                        write_google_pin(ha_dir, new_pin)
                except Exception as exc:  # noqa: BLE001
                    restore_files(backups)
                    raise HTTPException(
                        status_code=500, detail=f"Speichern fehlgeschlagen: {exc}"
                    ) from exc

                checked = reloaded = synced = False
                if not runtime.ha_client.enabled:
                    warnings.append(
                        "Home-Assistant-API nicht verbunden – Dateien gespeichert, Reload ausstehend."
                    )
                else:
                    res = await runtime.ha_client._request(
                        sess, "POST", "/config/core/check_config", timeout=120.0
                    )
                    result: dict[str, Any] = {}
                    if res and res[0] == 200:
                        try:
                            parsed = json.loads(res[1])
                            result = parsed if isinstance(parsed, dict) else {}
                        except json.JSONDecodeError:
                            result = {}
                    if str(result.get("result") or "").lower() != "valid":
                        restore_files(backups)
                        errors = result.get("errors") if result else None
                        detail = (
                            f"Home-Assistant-Konfigurationsprüfung fehlgeschlagen – Änderungen zurückgerollt: {errors}"
                            if errors
                            else "Home-Assistant-Konfigurationsprüfung nicht erreichbar – Änderungen zurückgerollt."
                        )
                        raise HTTPException(status_code=400, detail=detail)
                    checked = True
                    reloaded = await runtime.ha_client.call_service(
                        sess, "google_assistant", "reload", {}, timeout=30.0
                    )
                    if not reloaded:
                        warnings.append("google_assistant.reload fehlgeschlagen.")
                    if body.sync and reloaded:
                        agents = await asyncio.to_thread(read_google_agent_user_ids, ha_dir)
                        targets: list[dict[str, Any]] = (
                            [{"agent_user_id": a} for a in agents] if agents else [{}]
                        )
                        results = [
                            await runtime.ha_client.call_service(
                                sess, "google_assistant", "request_sync", data, timeout=30.0
                            )
                            for data in targets
                        ]
                        synced = any(results)
                        if not synced:
                            warnings.append("google_assistant.request_sync fehlgeschlagen.")
                    if warnings:
                        logger.info("Google-Home-Freigaben gespeichert mit Hinweisen: %s", warnings)

                refreshed = await _build_google_assistant_payload(sess)
        return {
            "status": "ok",
            "saved": True,
            "checked": checked,
            "reloaded": reloaded,
            "synced": synced,
            "pin_changed": bool(body.pin),
            "exposed_count": sum(1 for e in entries.values() if e.get("expose")),
            "warnings": warnings,
            "config": refreshed,
        }

    @application.get("/api/devices")
    async def get_devices() -> dict[str, Any]:
        devices = await runtime.store.list_devices()
        rooms = await runtime.store.list_rooms()
        return {
            "devices": [d.model_dump(mode="json") for d in devices],
            "rooms": rooms,
            "scanning": runtime.scanning,
            "energy": runtime.controllers.latest_energy,
            "recent_doorbell": runtime.ha_events.get_recent_doorbell(),
            "ha_connected": runtime.ha_client.enabled,
            "pin_protected": bool(runtime.settings.admin_pin),
            "shelly_cloud_configured": bool(
                runtime.settings.shelly_cloud_server
                and runtime.settings.shelly_cloud_key
            ),
            "gemini_configured": bool(runtime.settings.gemini_api_key),
            "shelly_updates_available": runtime.controllers.shelly_updates_available_count,
        }

    @application.put("/api/devices/reorder")
    async def reorder_devices(body: DeviceReorderRequest) -> dict[str, Any]:
        if not body.ordered_ids:
            raise HTTPException(status_code=400, detail="Keine Geräte-IDs zum Sortieren übergeben.")
        devices = await runtime.store.reorder_devices(body.ordered_ids)
        rooms = await runtime.store.list_rooms()
        serialized = [d.model_dump(mode="json") for d in devices]
        await runtime.ws_bridge.broadcast(
            {"type": "devices_sync", "devices": serialized, "rooms": rooms}
        )
        return {"devices": serialized, "rooms": rooms}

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

    @application.post("/api/devices/{device_id}/seen")
    async def mark_device_seen_api(device_id: str) -> dict[str, Any]:
        updated = await runtime.store.mark_device_seen(device_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden.")
        payload = updated.model_dump(mode="json")
        await runtime.ws_bridge.broadcast(
            {"type": "device_update", "device": payload}
        )
        return {"device": payload}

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
                if runtime.ha_client.enabled:
                    try:
                        async with aiohttp.ClientSession() as session:
                            ha_cameras = await runtime.ha_client.fetch_cameras(session)
                        if ha_cameras:
                            all_devices, _, new_cams = (
                                await runtime.store.merge_scan_results(ha_cameras)
                            )
                            updated_count += new_cams
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("HA-Kamera-Sync beim Resync übersprungen: %s", exc)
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
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            logger.warning("Schalten von %s (%s) fehlgeschlagen: %s", device.name, device.ip, exc)
            raise HTTPException(
                status_code=502,
                detail=f"Gerät '{device.name}' ist lokal nicht erreichbar: {exc}",
            ) from exc

        runtime.controllers.caretaker.on_local_switch_toggle(
            updated, new_is_on=updated.is_on, source="App"
        )
        return {"device": updated.model_dump(mode="json")}

    @application.post("/api/devices/{device_id}/control")
    async def control_device(
        device_id: str,
        body: DeviceControlRequest,
    ) -> dict[str, Any]:
        device = await runtime.store.get_device(device_id)
        if device is None:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden.")

        try:
            updated = await runtime.controllers.control_device(device, body)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Steuerung '%s' für %s (%s) fehlgeschlagen: %s",
                body.action,
                device.name,
                device.ip,
                exc,
            )
            raise HTTPException(
                status_code=502,
                detail=f"Steuerung fehlgeschlagen: {exc}",
            ) from exc

        if (body.action or "").strip().lower() not in (
            "shelly_cloud_refresh",
            "vitocal_history_sync",
            "fronius_soc_auto_run",
            "shelly_update",
        ):
            runtime.controllers.caretaker.on_local_switch_toggle(
                updated, new_is_on=updated.is_on, source="App"
            )
        return {"device": updated.model_dump(mode="json")}

    @application.get("/api/devices/{device_id}/guest-wifi-qr")
    async def get_guest_wifi_qr(device_id: str) -> Response:
        device = await runtime.store.get_device(device_id)
        if device is None:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden.")
        if not runtime.ha_client.enabled:
            raise HTTPException(
                status_code=503,
                detail="Home-Assistant-Bridge im Offline-Modus nicht verfügbar.",
            )
        qr_eid = str((device.extra.get("entities") or {}).get("guest_wifi_qr") or "").strip()
        if not qr_eid:
            raise HTTPException(
                status_code=404,
                detail="Kein Gast-WLAN-QR-Code in Home Assistant hinterlegt.",
            )
        async with aiohttp.ClientSession() as session:
            result = await runtime.ha_client.fetch_image_entity(session, qr_eid, timeout=6.0)
        if not result:
            raise HTTPException(
                status_code=502,
                detail="Gast-WLAN-QR-Code konnte nicht von Home Assistant geladen werden.",
            )
        raw_bytes, content_type = result
        return Response(
            content=raw_bytes,
            media_type=content_type,
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    @application.post("/api/rooms/turn-off")
    async def turn_off_room(body: RoomTurnOffRequest) -> dict[str, Any]:
        target_room = body.room.strip()
        if not target_room:
            raise HTTPException(status_code=400, detail="Bitte einen Raum angeben.")

        devices = await runtime.store.list_devices()
        candidates = [
            d
            for d in devices
            if d.visible
            and d.room.strip() == target_room
            and d.type in ("shelly_gen1", "shelly_gen2", "govee_lan", "ha_entity")
            and d.is_on is True
        ]

        to_switch = []
        skipped_readonly: list[str] = []
        needs_confirmation: list[dict[str, str]] = []

        for dev in candidates:
            if dev.safety_mode == "readonly":
                skipped_readonly.append(dev.name)
            elif dev.safety_mode == "confirm" and not body.include_confirm:
                needs_confirmation.append({"id": dev.id, "name": dev.name})
            else:
                to_switch.append(dev)

        executed: list[dict[str, Any]] = []
        failed: list[str] = []
        undo_actions: list[dict[str, Any]] = []

        async def _turn_off_one(dev) -> None:
            prev_state = dev.is_on
            try:
                updated = await runtime.controllers.toggle_device(dev, on=False)
                executed.append(updated.model_dump(mode="json"))
                if isinstance(prev_state, bool):
                    undo_actions.append({"id": dev.id, "on": prev_state})
            except Exception as exc:  # noqa: BLE001
                logger.warning("Raum-Aus für %s fehlgeschlagen: %s", dev.name, exc)
                failed.append(dev.name)

        if to_switch:
            await asyncio.gather(*(_turn_off_one(d) for d in to_switch))

        return {
            "status": "ok",
            "room": target_room,
            "switched_count": len(executed),
            "executed": executed,
            "failed": failed,
            "skipped_readonly": skipped_readonly,
            "needs_confirmation": needs_confirmation,
            "undo_actions": undo_actions,
        }

    async def _execute_voice_text(text: str, *, confirmed: bool = False) -> dict[str, Any]:
        devices = await runtime.store.list_devices()
        energy = runtime.controllers.latest_energy

        plan = None
        if runtime.settings.gemini_api_key:
            ai_plan = await parse_voice_command_gemini(
                text,
                devices,
                api_key=runtime.settings.gemini_api_key,
                model=runtime.settings.gemini_model,
                energy=energy,
                timeout=6.0,
            )
            if ai_plan is not None and ai_plan.intent != "unknown":
                plan = ai_plan

        if plan is None:
            plan = parse_voice_command_offline(text, devices, energy=energy)

        logger.info(
            "Sprachbefehl „%s“ -> source=%s, intent=%s, actions=%d",
            text,
            plan.source,
            plan.intent,
            len(plan.actions),
        )

        if plan.intent == "query":
            return {
                "status": "info",
                "source": plan.source,
                "reply": plan.reply,
                "executed": [],
                "pending_confirm": [],
                "skipped_readonly": plan.skipped_readonly,
                "undo_actions": [],
            }

        if plan.intent == "unknown" or not plan.actions:
            return {
                "status": "unknown",
                "source": plan.source,
                "reply": plan.reply or f"Befehl nicht verstanden: „{text}“.",
                "executed": [],
                "pending_confirm": [],
                "skipped_readonly": plan.skipped_readonly,
                "undo_actions": [],
            }

        # Require explicit confirmation when safety_mode=='confirm' or large mass switch
        if plan.require_confirm and not confirmed:
            pending = [
                {
                    "id": a.device_id,
                    "name": a.device_name,
                    "room": a.room,
                    "on": a.on,
                    "safety_mode": a.safety_mode,
                }
                for a in plan.actions
            ]
            names_preview = ", ".join(a.device_name for a in plan.actions[:5])
            if len(plan.actions) > 5:
                names_preview += f" (+{len(plan.actions) - 5})"
            action_word = (
                "einschalten"
                if all(a.on is True for a in plan.actions)
                else ("ausschalten" if all(a.on is False for a in plan.actions) else "umschalten")
            )
            return {
                "status": "confirm",
                "source": plan.source,
                "reply": f"Sicherheitsabfrage: {len(plan.actions)} Geräte {action_word}? ({names_preview})",
                "executed": [],
                "pending_confirm": pending,
                "skipped_readonly": plan.skipped_readonly,
                "undo_actions": [],
            }

        by_id = {d.id: d for d in devices}
        executed: list[dict[str, Any]] = []
        failed: list[str] = []
        undo_actions: list[dict[str, Any]] = []

        async def _exec_action(act) -> None:
            dev = by_id.get(act.device_id)
            if dev is None:
                return
            prev_state = dev.is_on
            try:
                if act.control:
                    ctrl_data = dict(act.control)
                    if "on" not in ctrl_data and act.on is not None:
                        ctrl_data["on"] = act.on
                    updated = await runtime.controllers.control_device(
                        dev, DeviceControlRequest(**ctrl_data)
                    )
                else:
                    updated = await runtime.controllers.toggle_device(dev, on=act.on)
                runtime.controllers.caretaker.on_local_switch_toggle(
                    updated, new_is_on=updated.is_on, source="App-Sprache"
                )
                executed.append(updated.model_dump(mode="json"))
                if not act.control:
                    if isinstance(prev_state, bool):
                        undo_actions.append({"id": dev.id, "on": prev_state})
                    elif isinstance(updated.is_on, bool):
                        undo_actions.append({"id": dev.id, "on": not updated.is_on})
            except PermissionError as exc:
                logger.info("Sprachbefehl für %s durch Schaltschutz blockiert: %s", dev.name, exc)
                if dev.name not in plan.skipped_readonly:
                    plan.skipped_readonly.append(dev.name)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Sprachbefehl für %s fehlgeschlagen: %s", dev.name, exc)
                failed.append(dev.name)

        await asyncio.gather(*(_exec_action(a) for a in plan.actions))

        if executed:
            if plan.reply:
                reply = plan.reply
            else:
                all_on = all(a.on is True for a in plan.actions)
                all_off = all(a.on is False for a in plan.actions)
                verb = "eingeschaltet" if all_on else ("ausgeschaltet" if all_off else "umgeschaltet")
                if len(executed) == 1:
                    reply = f"{executed[0]['name']} {verb}."
                else:
                    reply = f"{len(executed)} Geräte {verb}."
            if plan.skipped_readonly:
                reply += f" ({len(plan.skipped_readonly)} geschützt übersprungen)"
        else:
            reply = (
                f"Geräte lokal nicht erreichbar: {', '.join(failed)}."
                if failed
                else "Keine Änderung ausgeführt."
            )

        return {
            "status": "ok" if executed else "error",
            "source": plan.source,
            "reply": reply,
            "executed": executed,
            "failed": failed,
            "pending_confirm": [],
            "skipped_readonly": plan.skipped_readonly,
            "undo_actions": undo_actions,
        }

    @application.post("/api/voice/command")
    async def voice_command(body: VoiceCommandRequest) -> dict[str, Any]:
        text = body.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Bitte einen Befehl eingeben.")
        return await _execute_voice_text(text, confirmed=body.confirmed)

    @application.post("/api/voice/audio")
    async def voice_audio(body: VoiceAudioRequest) -> dict[str, Any]:
        if not runtime.settings.gemini_api_key:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Für die direkte Audio-Spracheingabe muss ein Gemini API-Key in den "
                    "Add-on-Einstellungen hinterlegt sein."
                ),
            )
        raw_b64 = (body.audio_base64 or "").strip()
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            audio_bytes = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail="Ungültige Audio-Daten.") from exc

        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Audio-Aufnahme ist leer.")
        if len(audio_bytes) > 4 * 1024 * 1024:
            raise HTTPException(
                status_code=413, detail="Audio-Aufnahme ist zu lang (max. 4 MB)."
            )

        devices = await runtime.store.list_devices()
        transcript = await transcribe_audio_with_gemini(
            audio_bytes,
            body.mime_type,
            devices,
            api_key=runtime.settings.gemini_api_key,
            model=runtime.settings.gemini_model,
        )
        if not transcript:
            return {
                "status": "unknown",
                "source": "gemini",
                "transcript": "",
                "reply": "Keine Sprache verstanden. Bitte deutlicher sprechen oder erneut versuchen.",
                "executed": [],
                "pending_confirm": [],
                "skipped_readonly": [],
                "undo_actions": [],
            }

        result = await _execute_voice_text(transcript, confirmed=body.confirmed)
        result["transcript"] = transcript
        return result

    @application.post("/api/voice/undo")
    async def voice_undo(body: VoiceUndoRequest) -> dict[str, Any]:
        if not body.actions:
            return {"status": "ok", "restored_count": 0, "executed": []}

        devices = await runtime.store.list_devices()
        by_id = {d.id: d for d in devices}
        restored: list[dict[str, Any]] = []

        async def _restore_one(item: UndoActionItem) -> None:
            dev = by_id.get(item.id)
            if dev is None or dev.safety_mode == "readonly":
                return
            try:
                updated = await runtime.controllers.toggle_device(dev, on=item.on)
                restored.append(updated.model_dump(mode="json"))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Rückgängig für %s fehlgeschlagen: %s", dev.name, exc)

        await asyncio.gather(*(_restore_one(item) for item in body.actions))
        return {
            "status": "ok",
            "restored_count": len(restored),
            "executed": restored,
        }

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
                        "energy": runtime.controllers.latest_energy,
                        "recent_doorbell": runtime.ha_events.get_recent_doorbell(),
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

    @application.get("/api/cameras/{device_id}/snapshot")
    async def camera_snapshot(device_id: str) -> Response:
        dev = await runtime.store.get_device(device_id)
        if dev is None or dev.type != "ha_camera":
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden.")
        if not runtime.ha_client.enabled:
            raise HTTPException(
                status_code=503,
                detail="Home Assistant API nicht verbunden.",
            )
        entity_id = dev.ha_entity_id or dev.id
        async with aiohttp.ClientSession() as session:
            result = await runtime.ha_client.fetch_camera_snapshot(session, entity_id)
        if result is None:
            raise HTTPException(
                status_code=502,
                detail=f"Kamerabild für '{dev.name}' konnte nicht geladen werden.",
            )
        data, content_type = result
        return Response(
            content=data,
            media_type=content_type,
            headers={"Cache-Control": "no-store"},
        )

    @application.websocket("/ws/camera/{device_id}")
    async def camera_webrtc_endpoint(websocket: WebSocket, device_id: str) -> None:
        dev = await runtime.store.get_device(device_id)
        if dev is not None and dev.type == "ha_camera":
            entity_id = dev.ha_entity_id or dev.id
        elif device_id.startswith("camera."):
            entity_id = device_id
        else:
            await websocket.accept()
            await websocket.send_text(
                json.dumps(
                    {"type": "error", "message": "Kamera nicht gefunden."},
                    ensure_ascii=False,
                )
            )
            await websocket.close()
            return

        await proxy_camera_webrtc(
            websocket,
            entity_id=entity_id,
            token=runtime.settings.supervisor_token,
            api_base=runtime.settings.supervisor_api_base,
        )

    @application.post("/api/doorbell/test")
    async def trigger_doorbell_test(
        body: DoorbellTestRequest | None = None,
    ) -> dict[str, Any]:
        preferred_cam = body.camera_id if body is not None else None
        payload = await build_doorbell_payload(
            runtime.store,
            camera_id=preferred_cam,
            source_label="Haustüre (Test)",
            ha_fallback_opener=runtime.ha_events.ha_fallback_opener,
        )
        runtime.ha_events.record_doorbell_event(payload)
        await runtime.ws_bridge.broadcast(payload)
        return {"status": "ok", "event": payload}

    @application.post("/api/doorbell/open-door")
    async def open_door_from_doorbell(
        body: DoorOpenRequest | None = None,
    ) -> dict[str, Any]:
        target_id = (body.device_id if body else None) or runtime.ha_events.ha_fallback_opener
        if not target_id:
            raise HTTPException(
                status_code=404,
                detail="Kein Türöffner konfiguriert oder gefunden.",
            )

        dev = await runtime.store.get_device(target_id)
        if dev is not None:
            try:
                updated = await runtime.controllers.toggle_device(dev, on=True)
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(
                    status_code=502,
                    detail=f"Türöffner '{dev.name}' nicht erreichbar: {exc}",
                ) from exc
            return {
                "status": "ok",
                "opened": True,
                "target": updated.name,
                "device": updated.model_dump(mode="json"),
            }

        if "." in target_id and runtime.ha_client.enabled:
            async with aiohttp.ClientSession() as session:
                res = await runtime.ha_client.toggle_entity(
                    session, target_id, on=True
                )
            if res is None:
                raise HTTPException(
                    status_code=502,
                    detail=f"Home Assistant Entity '{target_id}' konnte nicht ausgelöst werden.",
                )
            return {
                "status": "ok",
                "opened": True,
                "target": target_id,
            }

        raise HTTPException(status_code=404, detail="Türöffner nicht gefunden.")

    @application.get("/api/recordings")
    async def list_recordings(camera_id: str | None = None) -> dict[str, Any]:
        return await runtime.recorder.list_recordings(camera_id=camera_id)

    @application.get("/api/recordings/{filename}/video")
    async def get_recording_video(filename: str) -> FileResponse:
        path = runtime.recorder.get_recording_path(filename)
        if path is None:
            raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden.")
        return FileResponse(
            path,
            media_type="video/mp4",
            filename=path.name,
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @application.post("/api/recordings/trigger")
    async def trigger_recording(body: RecordingTriggerRequest) -> dict[str, Any]:
        dev = await runtime.store.get_device(body.camera_id)
        if dev is not None and dev.type == "ha_camera":
            entity_id = dev.ha_entity_id or dev.id
        elif body.camera_id.startswith("camera."):
            entity_id = body.camera_id
        else:
            raise HTTPException(status_code=404, detail="Kamera nicht gefunden.")

        if not runtime.ha_client.enabled:
            raise HTTPException(
                status_code=503,
                detail="Home Assistant API nicht verbunden.",
            )

        started = runtime.recorder.start_manual_recording(
            entity_id, duration_seconds=body.duration_seconds
        )
        if not started:
            raise HTTPException(
                status_code=409,
                detail="Für diese Kamera läuft bereits eine Aufnahme.",
            )
        return {
            "status": "ok",
            "recording": True,
            "camera_id": entity_id,
            "duration_seconds": body.duration_seconds
            or runtime.recorder.duration_seconds,
        }

    @application.delete("/api/recordings/{filename}")
    async def delete_recording(filename: str) -> dict[str, Any]:
        deleted = runtime.recorder.delete_recording(filename)
        if not deleted:
            raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden.")
        return {"deleted": True, "filename": filename}

    return application


app = create_app()
