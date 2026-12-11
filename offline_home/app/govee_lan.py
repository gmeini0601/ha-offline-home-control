"""100% local Govee LAN API (UDP 4001/4002/4003) discovery, status polling, and ON/OFF control."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
import struct
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)

GOVEE_MULTICAST_ADDR = "239.255.255.250"
GOVEE_SCAN_PORT = 4001
GOVEE_LISTEN_PORT = 4002
GOVEE_CONTROL_PORT = 4003

_SCAN_PAYLOAD = json.dumps(
    {"msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}},
    separators=(",", ":"),
).encode("utf-8")

_STATUS_PAYLOAD = json.dumps(
    {"msg": {"cmd": "devStatus", "data": {}}},
    separators=(",", ":"),
).encode("utf-8")


@dataclass
class GoveeDiscoveredDevice:
    """Device discovered via Govee LAN UDP multicast/broadcast scan."""

    ip: str
    device_id: str
    sku: str = "Govee LED"
    firmware: str | None = None
    is_on: bool | None = None


def parse_govee_scan_reply(
    raw: bytes, sender_ip: str
) -> GoveeDiscoveredDevice | None:
    """Parse a Govee UDP 4002 scan reply packet."""
    try:
        payload = json.loads(raw.decode("utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    msg = payload.get("msg")
    if not isinstance(msg, dict) or msg.get("cmd") != "scan":
        return None
    data = msg.get("data")
    if not isinstance(data, dict):
        return None

    ip = str(data.get("ip") or sender_ip or "").strip()
    dev_id = str(data.get("device") or "").strip()
    if not ip:
        return None
    sku = str(data.get("sku") or "Govee LED").strip() or "Govee LED"
    fw = str(data.get("wifiVersionSoft") or "").strip() or None
    return GoveeDiscoveredDevice(
        ip=ip,
        device_id=dev_id or ip,
        sku=sku,
        firmware=fw,
    )


def parse_govee_status_reply(raw: bytes) -> bool | None:
    """Parse a Govee UDP 4002 devStatus reply packet and return onOff boolean."""
    try:
        payload = json.loads(raw.decode("utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    msg = payload.get("msg")
    if not isinstance(msg, dict) or msg.get("cmd") != "devStatus":
        return None
    data = msg.get("data")
    if not isinstance(data, dict) or "onOff" not in data:
        return None
    try:
        return int(data["onOff"]) == 1
    except (TypeError, ValueError):
        return None


def _subnet_broadcast(subnet: str) -> str | None:
    try:
        net = ipaddress.ip_network(subnet, strict=False)
        if isinstance(net, ipaddress.IPv4Network):
            return str(net.broadcast_address)
    except ValueError:
        pass
    return None


def _open_reuse_udp_listener(listen_port: int, *, join_multicast: bool = True) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    sock.bind(("0.0.0.0", listen_port))
    if join_multicast:
        try:
            mreq = struct.pack(
                "4s4s",
                socket.inet_aton(GOVEE_MULTICAST_ADDR),
                socket.inet_aton("0.0.0.0"),
            )
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError:
            pass
    sock.setblocking(False)
    return sock


def _open_udp_sender() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    except OSError:
        pass
    sock.setblocking(False)
    return sock


async def scan_govee_lan(
    *,
    subnet: str = "192.168.178.0/24",
    timeout: float = 1.8,
    multicast_addr: str = GOVEE_MULTICAST_ADDR,
    scan_port: int = GOVEE_SCAN_PORT,
    listen_port: int = GOVEE_LISTEN_PORT,
    control_port: int = GOVEE_CONTROL_PORT,
) -> list[GoveeDiscoveredDevice]:
    """Discover local Govee LAN-enabled devices via UDP 4001 scan and 4002 replies."""
    try:
        recv_sock = _open_reuse_udp_listener(listen_port)
    except OSError as exc:
        logger.warning(
            "Govee-LAN-Scan übersprungen (UDP-Port %d belegt: %s).",
            listen_port,
            exc,
        )
        return []

    send_sock = _open_udp_sender()
    loop = asyncio.get_running_loop()
    found: dict[str, GoveeDiscoveredDevice] = {}
    targets: list[tuple[str, int]] = [(multicast_addr, scan_port)]
    bcast = _subnet_broadcast(subnet)
    if bcast and bcast != multicast_addr:
        targets.append((bcast, scan_port))

    class _ScanProto(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            sender_ip = addr[0]
            dev = parse_govee_scan_reply(data, sender_ip)
            if dev is not None:
                is_new = dev.ip not in found
                if is_new:
                    found[dev.ip] = dev
                    # Immediately ask for live onOff state
                    try:
                        send_sock.sendto(_STATUS_PAYLOAD, (dev.ip, control_port))
                    except OSError:
                        pass
                return

            st = parse_govee_status_reply(data)
            if st is not None and sender_ip in found:
                found[sender_ip].is_on = st

    transport = None
    try:
        transport, _ = await loop.create_datagram_endpoint(
            _ScanProto, sock=recv_sock
        )
        for attempt in range(2):
            for host, port in targets:
                try:
                    send_sock.sendto(_SCAN_PAYLOAD, (host, port))
                except OSError as exc:
                    logger.debug("Govee-Scan Sendefehler (%s:%d): %s", host, port, exc)
            if attempt == 0:
                await asyncio.sleep(min(0.45, timeout * 0.35))

        remaining = max(0.3, timeout - min(0.45, timeout * 0.35))
        await asyncio.sleep(remaining)
    finally:
        if transport is not None:
            transport.close()
        else:
            recv_sock.close()
        send_sock.close()

    devices = list(found.values())
    if devices:
        logger.info(
            "Govee-LAN-Scan abgeschlossen: %d Geräte erkannt (%s).",
            len(devices),
            ", ".join(f"{d.sku}@{d.ip}" for d in devices),
        )
    return devices


async def send_govee_turn(
    ip: str,
    on: bool,
    *,
    control_port: int = GOVEE_CONTROL_PORT,
) -> None:
    """Turn a Govee LAN device ON or OFF locally via UDP port 4003."""
    payload = json.dumps(
        {"msg": {"cmd": "turn", "data": {"value": 1 if on else 0}}},
        separators=(",", ":"),
    ).encode("utf-8")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.sendto(payload, (ip, control_port))
    finally:
        sock.close()


async def poll_govee_statuses(
    ips: list[str],
    *,
    timeout: float = 1.0,
    listen_port: int = GOVEE_LISTEN_PORT,
    control_port: int = GOVEE_CONTROL_PORT,
) -> dict[str, bool]:
    """Query devStatus on UDP 4003 for all known Govee IPs and collect replies on UDP 4002."""
    if not ips:
        return {}
    try:
        recv_sock = _open_reuse_udp_listener(listen_port, join_multicast=False)
    except OSError:
        return {}

    send_sock = _open_udp_sender()
    loop = asyncio.get_running_loop()
    expected = set(ips)
    results: dict[str, bool] = {}
    all_done = asyncio.Event()

    class _StatusProto(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            sender_ip = addr[0]
            if sender_ip not in expected:
                return
            st = parse_govee_status_reply(data)
            if st is not None:
                results[sender_ip] = st
                if len(results) >= len(expected):
                    all_done.set()

    transport = None
    try:
        transport, _ = await loop.create_datagram_endpoint(
            _StatusProto, sock=recv_sock
        )
        for ip in expected:
            try:
                send_sock.sendto(_STATUS_PAYLOAD, (ip, control_port))
            except OSError:
                pass
        deadline = time.monotonic() + timeout
        try:
            await asyncio.wait_for(all_done.wait(), timeout=max(0.1, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            pass
    finally:
        if transport is not None:
            transport.close()
        else:
            recv_sock.close()
        send_sock.close()

    return results
