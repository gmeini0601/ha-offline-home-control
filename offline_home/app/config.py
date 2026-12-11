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
    gemini_model: str = "gemini-2.5-flash"
    admin_pin: str = "0601"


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
        or "gemini-2.5-flash"
    ).strip()

    admin_pin = str(
        os.environ.get("ADMIN_PIN")
        or options.get("admin_pin")
        or "0601"
    ).strip() or "0601"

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
    )
