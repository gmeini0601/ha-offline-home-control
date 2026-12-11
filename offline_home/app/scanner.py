"""Parallel local network scanner for Shelly Gen1/2/3/4, Fronius, and local Web UIs."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp

from .ha_client import HAMetadataIndex, HomeAssistantClient
from .storage import Device, DeviceType
from .vendors import lookup_vendor, normalize_mac, read_arp_table

logger = logging.getLogger(__name__)

SCAN_PORTS: tuple[int, ...] = (80, 443, 8080, 8123, 8443)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


@dataclass
class _ProbeResult:
    ip: str
    open_ports: list[int] = field(default_factory=list)
    device_type: DeviceType = "http_web"
    mac: str | None = None
    shelly_id: str | None = None
    shelly_name: str | None = None
    model: str | None = None
    firmware: str | None = None
    gen: int | None = None
    ws_supported: bool = False
    web_url: str | None = None
    page_title: str | None = None
    server_header: str | None = None
    is_on: bool | None = None
    power_w: float | None = None


def _expand_subnet(subnet: str) -> list[str]:
    """Expand a CIDR string into host IPv4 addresses (e.g. 192.168.178.1..254)."""
    try:
        network = ipaddress.ip_network(subnet, strict=False)
        hosts = [str(ip) for ip in network.hosts()]
        # Safety cap to avoid scanning massive /16 networks accidentally
        if len(hosts) > 1024:
            logger.warning(
                "Subnetz %s enthält %d Hosts — begrenze Scan auf erste 1024 Hosts.",
                subnet,
                len(hosts),
            )
            hosts = hosts[:1024]
        return hosts
    except ValueError:
        logger.warning(
            "Ungültiges Subnetz '%s' — verwende Standard 192.168.178.0/24.", subnet
        )
        return [f"192.168.178.{i}" for i in range(1, 255)]


async def _check_tcp_port(ip: str, port: int, timeout: float) -> int | None:
    """Test whether a TCP port accepts connections within timeout seconds."""
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port),
            timeout=timeout,
        )
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        return port
    except Exception:  # noqa: BLE001
        return None


def _build_web_url(ip: str, ports: list[int]) -> str | None:
    """Choose the best local Web-UI URL from discovered open ports."""
    if 80 in ports:
        return f"http://{ip}"
    if 443 in ports:
        return f"https://{ip}"
    if 8123 in ports:
        return f"http://{ip}:8123"
    if 8080 in ports:
        return f"http://{ip}:8080"
    if 8443 in ports:
        return f"https://{ip}:8443"
    return None


async def _probe_shelly(
    session: aiohttp.ClientSession,
    ip: str,
    timeout: float,
) -> dict | None:
    """Query http://<IP>/shelly to identify Shelly Gen1 vs Gen2/3/4."""
    url = f"http://{ip}/shelly"
    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            if isinstance(data, dict) and (
                "gen" in data or "type" in data or "mac" in data or "app" in data
            ):
                return data
    except Exception:  # noqa: BLE001
        return None
    return None


async def _probe_fronius(
    session: aiohttp.ClientSession,
    ip: str,
    timeout: float,
) -> dict | None:
    """Query http://<IP>/solar_api/GetAPIVersion.cgi to identify Fronius inverters."""
    url = f"http://{ip}/solar_api/GetAPIVersion.cgi"
    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            if isinstance(data, dict) and ("APIVersion" in data or "BaseURL" in data):
                return data
    except Exception:  # noqa: BLE001
        return None
    return None


async def _probe_fronius_power(
    session: aiohttp.ClientSession,
    ip: str,
    timeout: float,
) -> float | None:
    """Optionally read live PV power (W) from Fronius Solar API."""
    url = f"http://{ip}/solar_api/v1/GetPowerFlowRealtimeData.fcgi"
    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            site = data.get("Body", {}).get("Data", {}).get("Site", {})
            p_pv = site.get("P_PV")
            if p_pv is not None:
                return round(float(p_pv), 1)
    except Exception:  # noqa: BLE001
        return None
    return None


async def _probe_http_metadata(
    session: aiohttp.ClientSession,
    url: str,
    timeout: float,
) -> tuple[str | None, str | None]:
    """Fetch HTML <title> and Server header from a local Web-UI for nicer auto-naming."""
    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=timeout),
            ssl=False,
            allow_redirects=True,
        ) as resp:
            server_header = resp.headers.get("Server")
            content_type = resp.headers.get("Content-Type", "").lower()
            if "html" in content_type or "text" in content_type or not content_type:
                chunk = await resp.content.read(8192)
                text = chunk.decode("utf-8", errors="ignore")
                match = _TITLE_RE.search(text)
                if match:
                    title = " ".join(match.group(1).split()).strip()
                    if title and len(title) <= 80:
                        return title, server_header
            return None, server_header
    except Exception:  # noqa: BLE001
        return None, None


async def _probe_host(
    ip: str,
    session: aiohttp.ClientSession,
    timeout: float,
    semaphore: asyncio.Semaphore,
) -> _ProbeResult | None:
    """Scan a single IP across web ports and identify Shelly, Fronius, or Web-UI."""
    async with semaphore:
        port_checks = await asyncio.gather(
            *(_check_tcp_port(ip, port, timeout) for port in SCAN_PORTS),
            return_exceptions=False,
        )
        open_ports = sorted(p for p in port_checks if p is not None)
        if not open_ports:
            return None

        result = _ProbeResult(
            ip=ip,
            open_ports=open_ports,
            web_url=_build_web_url(ip, open_ports),
        )

        # If port 80 is open, check Shelly and Fronius APIs in parallel
        if 80 in open_ports:
            shelly_data, fronius_data = await asyncio.gather(
                _probe_shelly(session, ip, timeout),
                _probe_fronius(session, ip, timeout),
            )

            if shelly_data:
                raw_gen = shelly_data.get("gen")
                mac = normalize_mac(shelly_data.get("mac"))
                result.mac = mac
                result.shelly_id = str(shelly_data.get("id") or "") or None
                result.shelly_name = str(shelly_data.get("name") or "").strip() or None
                result.web_url = f"http://{ip}"

                if isinstance(raw_gen, int) and raw_gen >= 2:
                    result.device_type = "shelly_gen2"
                    result.gen = raw_gen
                    result.ws_supported = True
                    result.model = str(
                        shelly_data.get("model") or shelly_data.get("app") or f"Shelly Gen{raw_gen}"
                    )
                    result.firmware = str(
                        shelly_data.get("ver") or shelly_data.get("fw_id") or ""
                    ) or None
                else:
                    result.device_type = "shelly_gen1"
                    result.gen = 1
                    result.ws_supported = False
                    result.model = str(shelly_data.get("type") or "Shelly Gen1")
                    result.firmware = str(shelly_data.get("fw") or "") or None

                return result

            if fronius_data:
                result.device_type = "fronius"
                result.ws_supported = False
                result.web_url = f"http://{ip}"
                api_ver = fronius_data.get("APIVersion")
                result.model = f"Fronius Solar API v{api_ver}" if api_ver else "Fronius Wechselrichter"
                result.firmware = str(fronius_data.get("CompatibilityRange") or "") or None
                result.power_w = await _probe_fronius_power(session, ip, timeout)
                return result

        # Generic local Web-UI: grab <title> / Server header for friendlier defaults
        if result.web_url:
            title, server_hdr = await _probe_http_metadata(
                session, result.web_url, timeout
            )
            result.page_title = title
            result.server_header = server_hdr

        return result


def _derive_default_name(
    probe: _ProbeResult,
    vendor: str | None,
    ha_name: str | None,
) -> str:
    """Pick the cleanest human-readable German default name for a newly discovered device."""
    if ha_name:
        return ha_name
    if probe.shelly_name:
        return probe.shelly_name
    if probe.device_type == "shelly_gen2":
        suffix = probe.ip.split(".")[-1]
        return f"Shelly {probe.model or f'Gen{probe.gen or 2}'} ({suffix})"
    if probe.device_type == "shelly_gen1":
        suffix = probe.ip.split(".")[-1]
        return f"Shelly {probe.model or 'Gen1'} ({suffix})"
    if probe.device_type == "fronius":
        return "Fronius Wechselrichter"
    if probe.page_title:
        return probe.page_title
    if 8123 in probe.open_ports:
        return f"Home Assistant ({probe.ip})"
    if vendor:
        return f"{vendor} ({probe.ip})"
    return f"Netzwerkgerät {probe.ip}"


async def scan_network(
    *,
    subnet: str = "192.168.178.0/24",
    timeout: float = 1.2,
    ha_client: HomeAssistantClient | None = None,
    arp_path: Path = Path("/proc/net/arp"),
    max_concurrency: int = 96,
) -> list[Device]:
    """Scan local subnet in parallel, enrich with ARP/vendor and Home Assistant metadata."""
    hosts = _expand_subnet(subnet)
    semaphore = asyncio.Semaphore(max_concurrency)
    connector = aiohttp.TCPConnector(limit=max_concurrency, ssl=False)

    logger.info(
        "Starte Netzwerk-Scan für %s (%d Hosts, Timeout %.1fs)...",
        subnet,
        len(hosts),
        timeout,
    )

    async with aiohttp.ClientSession(connector=connector) as session:
        # Run host probes and Home Assistant metadata query in parallel
        probe_task = asyncio.gather(
            *(_probe_host(ip, session, timeout, semaphore) for ip in hosts),
            return_exceptions=False,
        )
        ha_task = (
            ha_client.fetch_metadata_index(session)
            if ha_client and ha_client.enabled
            else asyncio.sleep(0, result=HAMetadataIndex())
        )
        probes_raw, ha_index = await asyncio.gather(probe_task, ha_task)

    # Read /proc/net/arp AFTER scanning so kernel ARP entries are freshly populated
    arp_map = read_arp_table(arp_path)
    discovered: list[Device] = []

    for probe in probes_raw:
        if probe is None:
            continue

        mac = normalize_mac(probe.mac or arp_map.get(probe.ip))
        vendor = lookup_vendor(
            mac,
            device_type=probe.device_type,
            page_title=probe.page_title,
            server_header=probe.server_header,
        )
        ha_match = ha_index.match(
            mac=mac,
            ip=probe.ip,
            shelly_id=probe.shelly_id,
        )

        device_id = mac if mac else probe.ip
        name = _derive_default_name(
            probe,
            vendor,
            ha_match.name if ha_match else None,
        )
        room = ha_match.room if ha_match else ""

        discovered.append(
            Device(
                id=device_id,
                ip=probe.ip,
                mac=mac,
                vendor=vendor,
                type=probe.device_type,
                name=name,
                room=room,
                visible=True,
                web_url=probe.web_url,
                ws_supported=probe.ws_supported,
                is_new=True,
                is_on=probe.is_on,
                power_w=probe.power_w,
                model=probe.model,
                firmware=probe.firmware,
                gen=probe.gen,
                ports=probe.open_ports,
                ha_entity_id=ha_match.entity_id if ha_match else None,
                online=True,
            )
        )

    logger.info("Netzwerk-Scan abgeschlossen: %d aktive Geräte erkannt.", len(discovered))
    return discovered
