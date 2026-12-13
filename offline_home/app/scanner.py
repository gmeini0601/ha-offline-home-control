"""Parallel local network scanner & multi-stage name/room enrichment."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp

from .dns_lookup import reverse_dns_lookup
from .govee_lan import scan_govee_lan
from .ha_client import HAMatch, HAMetadataIndex, HomeAssistantClient
from .ha_rich import build_rich_ha_devices_from_states, build_web_enrichments_from_states
from .room_inference import infer_room_from_name
from .storage import Device, DeviceType, is_default_device_name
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
    ptr_name: str | None = None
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


async def probe_shelly_gen1_name(
    session: aiohttp.ClientSession,
    ip: str,
    timeout: float,
) -> str | None:
    """Query GET http://<IP>/settings on Shelly Gen1 and read field 'name'."""
    url = f"http://{ip}/settings"
    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            if not isinstance(data, dict):
                return None
            raw_name = str(data.get("name") or "").strip()
            if raw_name:
                return raw_name
            relays = data.get("relays")
            if isinstance(relays, list) and relays and isinstance(relays[0], dict):
                relay_name = str(relays[0].get("name") or "").strip()
                if relay_name:
                    return relay_name
    except Exception:  # noqa: BLE001
        return None
    return None


async def probe_shelly_gen2_name(
    session: aiohttp.ClientSession,
    ip: str,
    timeout: float,
) -> str | None:
    """Query GET http://<IP>/rpc/Sys.GetConfig on Shelly Gen2/3/4 and read 'device.name'."""
    url = f"http://{ip}/rpc/Sys.GetConfig"
    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            if not isinstance(data, dict):
                return None
            device_cfg = data.get("device")
            if isinstance(device_cfg, dict):
                raw_name = str(device_cfg.get("name") or "").strip()
                if raw_name:
                    return raw_name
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
    *,
    dns_server: str = "192.168.178.1",
    dns_port: int = 53,
) -> _ProbeResult | None:
    """Scan a single IP across web ports and identify Shelly, Fronius, PTR, or Web-UI."""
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

        # Start local FRITZ!Box PTR reverse-DNS lookup in parallel with HTTP probes
        ptr_task = asyncio.create_task(
            reverse_dns_lookup(
                ip,
                dns_server=dns_server,
                dns_port=dns_port,
                timeout=min(timeout, 1.0),
            )
        )

        try:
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
                    fallback_shelly_name = str(shelly_data.get("name") or "").strip() or None
                    result.web_url = f"http://{ip}"

                    if isinstance(raw_gen, int) and raw_gen >= 2:
                        result.device_type = "shelly_gen2"
                        result.gen = raw_gen
                        result.ws_supported = True
                        result.model = str(
                            shelly_data.get("model")
                            or shelly_data.get("app")
                            or f"Shelly Gen{raw_gen}"
                        )
                        result.firmware = (
                            str(shelly_data.get("ver") or shelly_data.get("fw_id") or "")
                            or None
                        )
                        cfg_name = await probe_shelly_gen2_name(session, ip, timeout)
                        result.shelly_name = cfg_name or fallback_shelly_name
                    else:
                        result.device_type = "shelly_gen1"
                        result.gen = 1
                        result.ws_supported = False
                        result.model = str(shelly_data.get("type") or "Shelly Gen1")
                        result.firmware = str(shelly_data.get("fw") or "") or None
                        settings_name = await probe_shelly_gen1_name(session, ip, timeout)
                        result.shelly_name = settings_name or fallback_shelly_name

                    result.ptr_name = await ptr_task
                    return result

                if fronius_data:
                    result.device_type = "fronius"
                    result.ws_supported = False
                    result.web_url = f"http://{ip}"
                    api_ver = fronius_data.get("APIVersion")
                    result.model = (
                        f"Fronius Solar API v{api_ver}"
                        if api_ver
                        else "Fronius Wechselrichter"
                    )
                    result.firmware = (
                        str(fronius_data.get("CompatibilityRange") or "") or None
                    )
                    result.power_w = await _probe_fronius_power(session, ip, timeout)
                    result.ptr_name = await ptr_task
                    return result

            # Generic local Web-UI: grab <title> / Server header
            if result.web_url:
                title, server_hdr = await _probe_http_metadata(
                    session, result.web_url, timeout
                )
                result.page_title = title
                result.server_header = server_hdr

            result.ptr_name = await ptr_task
            return result
        except Exception:
            ptr_task.cancel()
            raise


def resolve_best_name(
    *,
    ha_match: HAMatch | None = None,
    shelly_name: str | None = None,
    ptr_name: str | None = None,
) -> str | None:
    """Multi-stage priority name lookup: HA user name -> Shelly local -> HA integration -> FRITZ!Box PTR."""
    if ha_match and ha_match.name_by_user:
        return ha_match.name_by_user
    if shelly_name and not is_default_device_name(shelly_name):
        return shelly_name
    if ha_match and ha_match.secondary_name:
        return ha_match.secondary_name
    if shelly_name:
        return shelly_name
    if ptr_name:
        return ptr_name
    return None


def _derive_default_name(
    probe: _ProbeResult,
    vendor: str | None,
    ha_match: HAMatch | None,
) -> str:
    """Pick the cleanest human-readable German name using the multi-stage priority cascade."""
    resolved = resolve_best_name(
        ha_match=ha_match,
        shelly_name=probe.shelly_name,
        ptr_name=probe.ptr_name,
    )
    if resolved:
        return resolved

    if probe.device_type == "shelly_gen2":
        suffix = probe.ip.split(".")[-1]
        return f"Shelly {probe.model or f'Gen{probe.gen or 2}'} ({suffix})"
    if probe.device_type == "shelly_gen1":
        suffix = probe.ip.split(".")[-1]
        return f"Shelly {probe.model or 'Gen1'} ({suffix})"
    if probe.device_type == "fronius":
        return "Fronius Wechselrichter"
    if probe.page_title and not is_default_device_name(probe.page_title):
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
    dns_server: str = "192.168.178.1",
    dns_port: int = 53,
    max_concurrency: int = 96,
) -> list[Device]:
    """Scan local subnet in parallel and enrich via Shelly local, HA Registry, ARP, and FRITZ!Box PTR."""
    hosts = _expand_subnet(subnet)
    semaphore = asyncio.Semaphore(max_concurrency)
    connector = aiohttp.TCPConnector(limit=max_concurrency, ssl=False)

    logger.info(
        "Starte Netzwerk-Scan für %s (%d Hosts, Timeout %.1fs, DNS %s)...",
        subnet,
        len(hosts),
        timeout,
        dns_server,
    )

    async with aiohttp.ClientSession(connector=connector) as session:
        probe_task = asyncio.gather(
            *(
                _probe_host(
                    ip,
                    session,
                    timeout,
                    semaphore,
                    dns_server=dns_server,
                    dns_port=dns_port,
                )
                for ip in hosts
            ),
            return_exceptions=False,
        )
        ha_task = (
            ha_client.fetch_metadata_index(session)
            if ha_client and ha_client.enabled
            else asyncio.sleep(0, result=HAMetadataIndex())
        )
        cameras_task = (
            ha_client.fetch_cameras(session)
            if ha_client and ha_client.enabled
            else asyncio.sleep(0, result=[])
        )
        ha_areas_task = (
            ha_client.fetch_entity_areas(session)
            if ha_client and ha_client.enabled
            else asyncio.sleep(0, result={})
        )
        govee_task = scan_govee_lan(subnet=subnet, timeout=max(timeout, 1.8))
        probes_raw, ha_index, ha_cameras, ha_areas, govee_found = await asyncio.gather(
            probe_task, ha_task, cameras_task, ha_areas_task, govee_task
        )

    arp_map = read_arp_table(arp_path)
    discovered: list[Device] = []
    discovered_by_ip: dict[str, int] = {}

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
        name = _derive_default_name(probe, vendor, ha_match)
        room = (
            (ha_match.room if ha_match and ha_match.room else "")
            or infer_room_from_name(name, vendor=vendor, device_type=probe.device_type)
        )
        init_caps: list[str] = []
        if probe.device_type == "fronius":
            init_caps = ["solar_detail"]
        elif probe.device_type in ("shelly_gen1", "shelly_gen2"):
            init_caps = ["timer"]

        discovered_by_ip[probe.ip] = len(discovered)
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
                capabilities=init_caps,
                online=True,
            )
        )

    for gdev in govee_found:
        mac = normalize_mac(arp_map.get(gdev.ip))
        ha_match = ha_index.match(mac=mac, ip=gdev.ip)
        name = (
            (ha_match.name if ha_match and ha_match.name else "")
            or f"Govee {gdev.sku}"
        )
        room = (
            (ha_match.room if ha_match and ha_match.room else "")
            or infer_room_from_name(name, vendor="Govee", device_type="govee_lan")
        )
        dev_id = mac if mac else f"govee:{gdev.device_id.lower()}"
        govee_device = Device(
            id=dev_id,
            ip=gdev.ip,
            mac=mac,
            vendor="Govee",
            type="govee_lan",
            name=name,
            room=room,
            visible=True,
            web_url=None,
            ws_supported=False,
            is_new=True,
            is_on=gdev.is_on,
            model=gdev.sku,
            firmware=gdev.firmware,
            ports=[4003],
            ha_entity_id=ha_match.entity_id if ha_match else None,
            capabilities=["brightness", "rgb", "color_temp"],
            online=True,
        )
        if gdev.ip in discovered_by_ip:
            discovered[discovered_by_ip[gdev.ip]] = govee_device
        else:
            discovered.append(govee_device)

    if ha_cameras:
        discovered.extend(ha_cameras)

    ha_states_list = list(ha_index.states_by_entity.values())
    ha_services: dict[str, set[str]] = {}
    if ha_client and ha_client.enabled and ha_states_list:
        ha_services = await ha_client.fetch_services(session, timeout=4.0)
    rich_ha_devices = (
        build_rich_ha_devices_from_states(
            ha_states_list, area_by_entity=ha_areas, services_by_domain=ha_services
        )
        if ha_states_list
        else []
    )
    if rich_ha_devices:
        discovered.extend(rich_ha_devices)

    if ha_states_list:
        ext_host = (
            await ha_client.fetch_external_host(session, timeout=3.0)
            if ha_client and ha_client.enabled
            else None
        )
        web_enrich = build_web_enrichments_from_states(
            ha_states_list, discovered, external_host=ext_host
        )
        if web_enrich:
            for dev in discovered:
                if dev.id in web_enrich:
                    caps, extra = web_enrich[dev.id]
                    dev.capabilities = sorted(set(dev.capabilities) | set(caps))
                    dev.extra.update(extra)

    logger.info(
        "Netzwerk-Scan abgeschlossen: %d aktive Geräte erkannt (inkl. %d Govee LAN, %d HA-Kameras, %d HA-Zusatzgeräte).",
        len(discovered),
        len(govee_found),
        len(ha_cameras),
        len(rich_ha_devices),
    )
    return discovered


async def collect_resync_enrichments(
    devices: list[Device],
    *,
    timeout: float = 1.5,
    ha_client: HomeAssistantClient | None = None,
    arp_path: Path = Path("/proc/net/arp"),
    dns_server: str = "192.168.178.1",
    dns_port: int = 53,
) -> dict[str, dict[str, str | None]]:
    """Query HA Registry, Shelly local config endpoints, ARP, and FRITZ!Box PTR for existing devices."""
    arp_map = read_arp_table(arp_path)
    connector = aiohttp.TCPConnector(limit=64, ssl=False)

    async with aiohttp.ClientSession(connector=connector) as session:
        ha_task = (
            ha_client.fetch_metadata_index(session)
            if ha_client and ha_client.enabled
            else asyncio.sleep(0, result=HAMetadataIndex())
        )

        async def _enrich_single(dev: Device) -> tuple[str, str | None, str | None]:
            shelly_name: str | None = None
            ptr_name: str | None = None
            if not dev.ip:
                return dev.id, None, None

            tasks = [
                reverse_dns_lookup(
                    dev.ip,
                    dns_server=dns_server,
                    dns_port=dns_port,
                    timeout=min(timeout, 1.0),
                )
            ]
            if dev.type == "shelly_gen2":
                tasks.append(probe_shelly_gen2_name(session, dev.ip, timeout))
            elif dev.type == "shelly_gen1":
                tasks.append(probe_shelly_gen1_name(session, dev.ip, timeout))

            results = await asyncio.gather(*tasks, return_exceptions=True)
            if isinstance(results[0], str):
                ptr_name = results[0]
            if len(results) > 1 and isinstance(results[1], str):
                shelly_name = results[1]
            return dev.id, shelly_name, ptr_name

        ha_index, per_device = await asyncio.gather(
            ha_task,
            asyncio.gather(*(_enrich_single(d) for d in devices)),
        )

    per_dev_map = {dev_id: (s_name, p_name) for dev_id, s_name, p_name in per_device}
    enrichments: dict[str, dict[str, str | None]] = {}

    for dev in devices:
        mac = normalize_mac(dev.mac or (arp_map.get(dev.ip) if dev.ip else None))
        vendor = dev.vendor or lookup_vendor(mac, device_type=dev.type)
        ha_match = ha_index.match(mac=mac, ip=dev.ip)
        shelly_name, ptr_name = per_dev_map.get(dev.id, (None, None))
        best_name = resolve_best_name(
            ha_match=ha_match,
            shelly_name=shelly_name,
            ptr_name=ptr_name,
        )
        effective_name = best_name or dev.name
        resolved_room = (
            (ha_match.room if ha_match and ha_match.room else "")
            or (
                infer_room_from_name(
                    effective_name, vendor=vendor, device_type=dev.type
                )
                if not dev.room
                else ""
            )
        )
        enrichments[dev.id] = {
            "name": best_name,
            "room": resolved_room or None,
            "mac": mac,
            "vendor": vendor,
            "ha_entity_id": ha_match.entity_id if ha_match else None,
        }

    return enrichments
