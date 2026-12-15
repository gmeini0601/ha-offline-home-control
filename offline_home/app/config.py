"""Configuration loader for Offline Home Control."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppSettings:
    """Runtime settings loaded from environment and Home Assistant options.json."""

    data_dir: Path
    devices_file: Path
    subnet: str
    scan_timeout: float
    gen1_poll_interval: int
    fronius_poll_interval: int
    supervisor_token: str | None
    supervisor_api_base: str
    arp_table_path: Path
    dns_server: str = "192.168.178.1"
    dns_port: int = 53
    shelly_cloud_server: str = ""
    shelly_cloud_key: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    admin_pin: str = "0601"
    recording_enabled: bool = True
    recording_duration_seconds: int = 25
    recording_retention_days: int = 30
    recording_cooldown_seconds: int = 30
    recording_triggers: str = "all"
    recordings_dir: Path | None = None
    fronius_web_user: str = "technician"
    fronius_web_password: str = ""
    # Mounted Home Assistant config directory (/homeassistant in add-on, /config fallback).
    ha_config_dir: Path | None = None


def _resolve_ha_config_dir() -> Path | None:
    env_dir = os.environ.get("HA_CONFIG_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    for candidate in (Path("/homeassistant"), Path("/config")):
        if (candidate / "configuration.yaml").is_file():
            return candidate
    return None


def _resolve_recordings_dir(data_dir: Path) -> Path:
    env_dir = os.environ.get("RECORDINGS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    media_root = Path("/media")
    if media_root.is_dir() and os.access(media_root, os.W_OK):
        return media_root / "offline_home_recordings"
    return data_dir / "recordings"


def load_settings() -> AppSettings:
    """Load settings from /data/options.json with safe defaults and env overrides."""
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    options_file = data_dir / "options.json"

    options: dict = {}
    if options_file.is_file():
        try:
            options = json.loads(options_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            options = {}

    subnet = str(
        os.environ.get("SCAN_SUBNET")
        or options.get("subnet")
        or "192.168.178.0/24"
    ).strip()

    try:
        scan_timeout = float(
            os.environ.get("SCAN_TIMEOUT")
            or options.get("scan_timeout")
            or 1.2
        )
    except (TypeError, ValueError):
        scan_timeout = 1.2
    scan_timeout = max(0.3, min(scan_timeout, 5.0))

    try:
        gen1_poll_interval = int(
            os.environ.get("GEN1_POLL_INTERVAL")
            or options.get("gen1_poll_interval")
            or 3
        )
    except (TypeError, ValueError):
        gen1_poll_interval = 3
    gen1_poll_interval = max(1, min(gen1_poll_interval, 60))

    try:
        fronius_poll_interval = int(os.environ.get("FRONIUS_POLL_INTERVAL", "5"))
    except (TypeError, ValueError):
        fronius_poll_interval = 5
    fronius_poll_interval = max(2, min(fronius_poll_interval, 60))

    supervisor_token = (
        os.environ.get("SUPERVISOR_TOKEN")
        or os.environ.get("HASSIO_TOKEN")
        or None
    )
    supervisor_api_base = os.environ.get(
        "SUPERVISOR_API_BASE", "http://supervisor/core/api"
    ).rstrip("/")
    arp_table_path = Path(os.environ.get("ARP_TABLE_PATH", "/proc/net/arp"))
    dns_server = str(
        os.environ.get("DNS_SERVER")
        or options.get("dns_server")
        or "192.168.178.1"
    ).strip()
    try:
        dns_port = int(os.environ.get("DNS_PORT", "53"))
    except (TypeError, ValueError):
        dns_port = 53

    shelly_cloud_server = str(
        os.environ.get("SHELLY_CLOUD_SERVER")
        or options.get("shelly_cloud_server")
        or ""
    ).strip()
    shelly_cloud_key = str(
        os.environ.get("SHELLY_CLOUD_KEY")
        or options.get("shelly_cloud_key")
        or ""
    ).strip()

    gemini_api_key = str(
        os.environ.get("GEMINI_API_KEY")
        or options.get("gemini_api_key")
        or ""
    ).strip()
    gemini_model = str(
        os.environ.get("GEMINI_MODEL")
        or options.get("gemini_model")
        or "gemini-3.5-flash-lite"
    ).strip()

    admin_pin = str(
        os.environ.get("ADMIN_PIN")
        or options.get("admin_pin")
        or "0601"
    ).strip() or "0601"

    raw_rec_enabled = os.environ.get("RECORDING_ENABLED")
    if raw_rec_enabled is not None:
        recording_enabled = raw_rec_enabled.strip().lower() not in ("0", "false", "no")
    elif "recording_enabled" in options:
        recording_enabled = bool(options["recording_enabled"])
    else:
        recording_enabled = True

    try:
        recording_duration_seconds = int(
            os.environ.get("RECORDING_DURATION_SECONDS")
            or options.get("recording_duration_seconds")
            or 25
        )
    except (TypeError, ValueError):
        recording_duration_seconds = 25
    recording_duration_seconds = max(10, min(recording_duration_seconds, 120))

    try:
        recording_retention_days = int(
            os.environ.get("RECORDING_RETENTION_DAYS")
            or options.get("recording_retention_days")
            or 30
        )
    except (TypeError, ValueError):
        recording_retention_days = 30
    recording_retention_days = max(1, min(recording_retention_days, 365))

    try:
        recording_cooldown_seconds = int(
            os.environ.get("RECORDING_COOLDOWN_SECONDS")
            or options.get("recording_cooldown_seconds")
            or 30
        )
    except (TypeError, ValueError):
        recording_cooldown_seconds = 30
    recording_cooldown_seconds = max(5, min(recording_cooldown_seconds, 300))

    recording_triggers = str(
        os.environ.get("RECORDING_TRIGGERS")
        or options.get("recording_triggers")
        or "all"
    ).strip().lower()
    if recording_triggers not in ("all", "person_doorbell", "doorbell_only"):
        recording_triggers = "all"

    fronius_web_user = str(
        os.environ.get("FRONIUS_WEB_USER")
        or options.get("fronius_web_user")
        or "technician"
    ).strip().lower()
    if fronius_web_user not in ("technician", "customer"):
        fronius_web_user = "technician"
    fronius_web_password = str(
        os.environ.get("FRONIUS_WEB_PASSWORD")
        or options.get("fronius_web_password")
        or ""
    ).strip()

    return AppSettings(
        data_dir=data_dir,
        devices_file=data_dir / "devices.json",
        subnet=subnet,
        scan_timeout=scan_timeout,
        gen1_poll_interval=gen1_poll_interval,
        fronius_poll_interval=fronius_poll_interval,
        supervisor_token=supervisor_token,
        supervisor_api_base=supervisor_api_base,
        arp_table_path=arp_table_path,
        dns_server=dns_server,
        dns_port=dns_port,
        shelly_cloud_server=shelly_cloud_server,
        shelly_cloud_key=shelly_cloud_key,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
        admin_pin=admin_pin,
        recording_enabled=recording_enabled,
        recording_duration_seconds=recording_duration_seconds,
        recording_retention_days=recording_retention_days,
        recording_cooldown_seconds=recording_cooldown_seconds,
        recording_triggers=recording_triggers,
        recordings_dir=_resolve_recordings_dir(data_dir),
        fronius_web_user=fronius_web_user,
        fronius_web_password=fronius_web_password,
        ha_config_dir=_resolve_ha_config_dir(),
    )
