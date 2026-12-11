"""Async UDP Reverse-DNS (PTR) lookup against the local FRITZ!Box DNS server."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import random
import re
import struct

logger = logging.getLogger(__name__)

_GENERIC_FRITZ_HOST_RE = re.compile(
    r"^(?:pc|android|iphone|ipad|host)?[-_]?\d{1,3}[-_.]\d{1,3}[-_.]\d{1,3}[-_.]\d{1,3}$",
    re.IGNORECASE,
)


def _build_ptr_query(ip: str, tx_id: int) -> bytes:
    """Build a minimal RFC 1035 DNS PTR query packet for an IPv4 address."""
    ipv4 = ipaddress.IPv4Address(ip)
    reversed_octets = reversed(str(ipv4).split("."))
    labels = [*reversed_octets, "in-addr", "arpa"]

    header = struct.pack("!HHHHHH", tx_id, 0x0100, 1, 0, 0, 0)
    qname = b"".join(bytes([len(lbl)]) + lbl.encode("ascii") for lbl in labels) + b"\x00"
    question = struct.pack("!HH", 12, 1)  # QTYPE=PTR (12), QCLASS=IN (1)
    return header + qname + question


def _decode_dns_name(packet: bytes, offset: int) -> tuple[str, int]:
    """Decode a DNS domain name starting at offset, supporting RFC 1035 compression pointers."""
    labels: list[str] = []
    jumped = False
    end_offset = offset
    visited: set[int] = set()

    while offset < len(packet):
        if offset in visited:
            break
        visited.add(offset)

        length = packet[offset]
        if length == 0:
            if not jumped:
                end_offset = offset + 1
            break
        # Compression pointer (top two bits set: 11xxxxxx)
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(packet):
                break
            pointer = ((length & 0x3F) << 8) | packet[offset + 1]
            if not jumped:
                end_offset = offset + 2
                jumped = True
            offset = pointer
            continue

        offset += 1
        if offset + length > len(packet):
            break
        labels.append(packet[offset : offset + length].decode("utf-8", errors="ignore"))
        offset += length
        if not jumped:
            end_offset = offset

    return ".".join(labels), end_offset


def _parse_ptr_response(packet: bytes, expected_tx_id: int) -> str | None:
    """Parse the first PTR record from a DNS response packet."""
    if len(packet) < 12:
        return None
    tx_id, flags, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", packet[:12])
    if tx_id != expected_tx_id:
        return None
    # Check QR=1 (response) and RCODE=0 (NOERROR)
    if not (flags & 0x8000) or (flags & 0x000F) != 0 or ancount == 0:
        return None

    offset = 12
    # Skip question section
    for _ in range(qdcount):
        _, offset = _decode_dns_name(packet, offset)
        offset += 4  # QTYPE + QCLASS
        if offset > len(packet):
            return None

    # Walk answer records to find first PTR (type 12)
    for _ in range(ancount):
        _, offset = _decode_dns_name(packet, offset)
        if offset + 10 > len(packet):
            return None
        rtype, _rclass, _ttl, rdlength = struct.unpack("!HHIH", packet[offset : offset + 10])
        offset += 10
        if offset + rdlength > len(packet):
            return None
        if rtype == 12:  # PTR
            hostname, _ = _decode_dns_name(packet, offset)
            return hostname.strip(".") or None
        offset += rdlength

    return None


def clean_fritz_hostname(raw_hostname: str | None) -> str | None:
    """Clean a FRITZ!Box PTR hostname into a readable device name or return None if generic."""
    if not raw_hostname:
        return None
    host = raw_hostname.strip().rstrip(".")
    if not host:
        return None

    lower = host.lower()
    if lower in ("fritz.box", "fritz.repeater", "fritz.nas"):
        if lower == "fritz.box":
            return "FRITZ!Box"
        if lower == "fritz.repeater":
            return "FRITZ!Repeater"
        return "FRITZ!NAS"

    for suffix in (".fritz.box", ".local", ".lan", ".home", ".localdomain"):
        if lower.endswith(suffix):
            host = host[: -len(suffix)]
            lower = host.lower()
            break

    host = host.strip(".")
    if not host:
        return None

    # Ignore unhelpful FRITZ!Box default names such as "PC-192-168-178-42"
    if _GENERIC_FRITZ_HOST_RE.match(host):
        return None

    return host


class _UDPResponseProtocol(asyncio.DatagramProtocol):
    def __init__(self, future: asyncio.Future[bytes]) -> None:
        self._future = future

    def datagram_received(self, data: bytes, _addr) -> None:
        if not self._future.done():
            self._future.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self._future.done():
            self._future.set_exception(exc)


async def reverse_dns_lookup(
    ip: str,
    *,
    dns_server: str = "192.168.178.1",
    dns_port: int = 53,
    timeout: float = 0.8,
) -> str | None:
    """Perform an async UDP PTR DNS lookup against the local FRITZ!Box DNS server."""
    try:
        ipaddress.IPv4Address(ip)
    except ValueError:
        return None

    tx_id = random.randint(0, 0xFFFF)
    query = _build_ptr_query(ip, tx_id)

    loop = asyncio.get_running_loop()
    response_future: asyncio.Future[bytes] = loop.create_future()
    transport = None
    try:
        transport, _ = await asyncio.wait_for(
            loop.create_datagram_endpoint(
                lambda: _UDPResponseProtocol(response_future),
                remote_addr=(dns_server, dns_port),
            ),
            timeout=timeout,
        )
        transport.sendto(query)
        packet = await asyncio.wait_for(response_future, timeout=timeout)
        raw_host = _parse_ptr_response(packet, tx_id)
        return clean_fritz_hostname(raw_host)
    except Exception as exc:  # noqa: BLE001
        logger.debug("PTR-Lookup für %s via %s:%d fehlgeschlagen: %s", ip, dns_server, dns_port, exc)
        return None
    finally:
        if transport is not None:
            transport.close()
