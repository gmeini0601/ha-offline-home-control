"""Local authenticated Fronius GEN24 Web API client for BYD battery SoC limits.

Speaks directly to the GEN24 on the LAN (100% offline, no cloud or HA required)
using Fronius's custom `X-WWW-Authenticate` HTTP Digest authentication
(supporting both legacy MD5 and modern SHA-256 hashing versions via
`/api/status/common`).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from typing import Any
from urllib.parse import urlparse

import aiohttp

logger = logging.getLogger(__name__)

_DIGEST_PAIR_RE = re.compile(
    r'([a-zA-Z0-9_-]+)\s*=\s*(?:"([^"]*)"|([^,\s]*))'
)


class FroniusWebAuthError(RuntimeError):
    """Raised when local Fronius GEN24 Web API authentication fails (401/403)."""


class FroniusWebUnsupportedError(RuntimeError):
    """Raised when the inverter does not expose /api/config/batteries (e.g. non-hybrid Symo)."""


def parse_digest_challenge(header_val: str | None) -> dict[str, str]:
    """Parse an HTTP Digest challenge from X-WWW-Authenticate / WWW-Authenticate."""
    if not header_val:
        return {}
    cleaned = re.sub(r"^\s*Digest\s+", "", header_val.strip(), flags=re.IGNORECASE)
    out: dict[str, str] = {}
    for match in _DIGEST_PAIR_RE.finditer(cleaned):
        key = match.group(1).lower()
        val = match.group(2) if match.group(2) is not None else (match.group(3) or "")
        out[key] = val
    return out


def build_digest_header(
    username: str,
    password: str,
    method: str,
    uri: str,
    challenge: dict[str, str],
    *,
    ha1_mode: str = "sha256",
    nc_count: int = 1,
    cnonce: str | None = None,
) -> str:
    """Build an RFC-2617/7616 Digest Authorization header compatible with Fronius GEN24."""
    realm = challenge["realm"]
    nonce = challenge["nonce"]
    qop_raw = challenge.get("qop", "")
    qop = qop_raw.split(",")[0].strip() if qop_raw else ""
    alg_header = challenge.get("algorithm", "").strip().upper()

    # HA1 uses MD5 on GEN24 hashingVersion==1, SHA-256 on hashingVersion>=2
    ha1_bytes = f"{username}:{realm}:{password}".encode("utf-8")
    if ha1_mode == "md5":
        ha1 = hashlib.md5(ha1_bytes).hexdigest()  # noqa: S324
    else:
        ha1 = hashlib.sha256(ha1_bytes).hexdigest()

    # HA2 and final digest use MD5 only when explicitly requested by algorithm=MD5;
    # modern GEN24 firmware (1.28+) uses SHA-256 even when ha1_mode is md5.
    use_md5_body = alg_header == "MD5"
    hash_fn = hashlib.md5 if use_md5_body else hashlib.sha256

    ha2 = hash_fn(f"{method.upper()}:{uri}".encode("utf-8")).hexdigest()

    nc = f"{max(1, int(nc_count)):08x}"
    client_nonce = cnonce or os.urandom(8).hex()

    if qop:
        resp_input = f"{ha1}:{nonce}:{nc}:{client_nonce}:{qop}:{ha2}"
    else:
        resp_input = f"{ha1}:{nonce}:{ha2}"
    digest = hash_fn(resp_input.encode("utf-8")).hexdigest()

    parts = [
        f'username="{username}"',
        f'realm="{realm}"',
        f'nonce="{nonce}"',
        f'uri="{uri}"',
        f'response="{digest}"',
    ]
    if qop:
        parts.append(f"qop={qop}")
        parts.append(f"nc={nc}")
        parts.append(f'cnonce="{client_nonce}"')
    if challenge.get("opaque"):
        parts.append(f'opaque="{challenge["opaque"]}"')
    return "Digest " + ", ".join(parts)


def parse_battery_config_payload(payload: Any) -> dict[str, Any] | None:
    """Extract normalized SoC limit fields from GEN24 /api/config/batteries JSON."""
    if not isinstance(payload, dict):
        return None
    raw_mode = payload.get("BAT_M0_SOC_MODE")
    raw_min = payload.get("BAT_M0_SOC_MIN")
    raw_max = payload.get("BAT_M0_SOC_MAX")
    if raw_mode is None and raw_min is None and raw_max is None:
        return None

    mode_str = str(raw_mode or "auto").strip().lower()
    if mode_str not in ("manual", "auto"):
        mode_str = "manual" if mode_str in ("1", "true", "manuell") else "auto"

    def _int_or_none(v: Any) -> int | None:
        if v is None:
            return None
        try:
            return int(round(float(v)))
        except (TypeError, ValueError):
            return None

    soc_min = _int_or_none(raw_min)
    soc_max = _int_or_none(raw_max)
    backup_res = _int_or_none(payload.get("HYB_BACKUP_RESERVED"))

    result: dict[str, Any] = {
        "configured": True,
        "mode": mode_str,
        "soc_min": soc_min if soc_min is not None else 5,
        "soc_max": soc_max if soc_max is not None else 100,
    }
    if backup_res is not None:
        result["backup_reserved"] = backup_res
    if "HYB_BM_CHARGEFROMAC" in payload:
        result["charge_from_ac"] = bool(payload.get("HYB_BM_CHARGEFROMAC"))
    if "HYB_EVU_CHARGEFROMGRID" in payload:
        result["charge_from_grid"] = bool(payload.get("HYB_EVU_CHARGEFROMGRID"))
    return result


class FroniusGen24WebClient:
    """Async client for local authenticated Fronius GEN24 battery config."""

    def __init__(self) -> None:
        self._ha1_mode_cache: dict[tuple[str, str], str] = {}
        self._unsupported_ips: set[str] = set()

    def clear_caches(self) -> None:
        self._ha1_mode_cache.clear()
        self._unsupported_ips.clear()

    async def detect_ha1_mode(
        self,
        session: aiohttp.ClientSession,
        ip: str,
        username: str,
        *,
        timeout: float = 2.5,
    ) -> str:
        """Query /api/status/common to determine whether HA1 uses MD5 (v1) or SHA-256 (v2+)."""
        user = username.strip().lower()
        cache_key = (ip, user)
        if cache_key in self._ha1_mode_cache:
            return self._ha1_mode_cache[cache_key]

        url = f"http://{ip}/api/status/common"
        mode = "sha256"
        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=timeout)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict):
                        ver = (
                            (data.get("authenticationOptions") or {})
                            .get("digest", {})
                            .get(f"{user}HashingVersion")
                        )
                        if ver == 1:
                            mode = "md5"
                        elif ver is not None:
                            mode = "sha256"
        except Exception:  # noqa: BLE001
            pass

        self._ha1_mode_cache[cache_key] = mode
        return mode

    async def _digest_request(
        self,
        session: aiohttp.ClientSession,
        ip: str,
        method: str,
        path: str,
        *,
        username: str,
        password: str,
        json_body: dict[str, Any] | None = None,
        timeout: float = 4.0,
    ) -> tuple[int, Any]:
        """Perform an authenticated HTTP request using Fronius X-WWW-Authenticate Digest."""
        user = (username or "technician").strip().lower()
        url = f"http://{ip}{path}"
        parsed = urlparse(url)
        digest_uri = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        req_timeout = aiohttp.ClientTimeout(total=timeout)

        # Step 1: Unauthenticated request to receive Digest challenge
        async with session.request(
            method, url, json=json_body, timeout=req_timeout
        ) as initial:
            if initial.status == 404:
                raise FroniusWebUnsupportedError(
                    f"Endpunkt {path} auf {ip} nicht vorhanden (kein GEN24-Speicher-Wechselrichter)."
                )
            if initial.status != 401:
                body = await initial.json(content_type=None) if initial.status == 200 else None
                return initial.status, body

            challenge_hdr = (
                initial.headers.get("X-WWW-Authenticate")
                or initial.headers.get("WWW-Authenticate")
                or ""
            )

        challenge = parse_digest_challenge(challenge_hdr)
        if "realm" not in challenge or "nonce" not in challenge:
            raise FroniusWebAuthError(
                "Fronius GEN24 hat keine gültige Digest-Challenge gesendet."
            )

        primary_mode = await self.detect_ha1_mode(session, ip, user, timeout=min(timeout, 2.5))
        modes_to_try = [primary_mode, "md5" if primary_mode == "sha256" else "sha256"]

        last_status = 401
        for attempt_idx, ha1_mode in enumerate(modes_to_try):
            auth_hdr = build_digest_header(
                user,
                password,
                method,
                digest_uri,
                challenge,
                ha1_mode=ha1_mode,
                nc_count=attempt_idx + 1,
            )
            async with session.request(
                method,
                url,
                json=json_body,
                headers={"Authorization": auth_hdr},
                timeout=req_timeout,
            ) as resp:
                last_status = resp.status
                if resp.status == 200:
                    self._ha1_mode_cache[(ip, user)] = ha1_mode
                    try:
                        data = await resp.json(content_type=None)
                    except Exception:  # noqa: BLE001
                        data = {}
                    return 200, data
                if resp.status == 403:
                    raise FroniusWebAuthError(
                        f"GEN24 Benutzer '{user}' hat keine Berechtigung (HTTP 403) – bitte 'technician' nutzen."
                    )
                if resp.status == 404:
                    raise FroniusWebUnsupportedError(f"Endpunkt {path} nicht vorhanden (HTTP 404).")
                if resp.status != 401:
                    text = (await resp.text())[:200]
                    raise RuntimeError(
                        f"Fronius GEN24 antwortete mit HTTP {resp.status}: {text}"
                    )
                # Refresh challenge nonce if server sent a new one before alternate mode retry
                next_hdr = (
                    resp.headers.get("X-WWW-Authenticate")
                    or resp.headers.get("WWW-Authenticate")
                    or ""
                )
                next_ch = parse_digest_challenge(next_hdr)
                if "realm" in next_ch and "nonce" in next_ch:
                    challenge = next_ch

        raise FroniusWebAuthError(
            f"Fronius GEN24 Login fehlgeschlagen (HTTP {last_status}) – bitte Benutzername & Passwort prüfen."
        )

    async def get_battery_soc_config(
        self,
        session: aiohttp.ClientSession,
        ip: str,
        *,
        username: str,
        password: str,
        timeout: float = 4.0,
    ) -> dict[str, Any] | None:
        """Read current BYD Min/Max SoC configuration from GEN24 /api/config/batteries."""
        if ip in self._unsupported_ips:
            return None
        try:
            status, payload = await self._digest_request(
                session,
                ip,
                "GET",
                "/api/config/batteries",
                username=username,
                password=password,
                timeout=timeout,
            )
        except FroniusWebUnsupportedError:
            self._unsupported_ips.add(ip)
            return None
        if status != 200:
            return None
        parsed = parse_battery_config_payload(payload)
        if parsed is None:
            self._unsupported_ips.add(ip)
        return parsed

    async def set_battery_soc_config(
        self,
        session: aiohttp.ClientSession,
        ip: str,
        *,
        username: str,
        password: str,
        mode: str,
        soc_min: int | None = None,
        soc_max: int | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Write BYD Min/Max SoC limits to GEN24 /api/config/batteries."""
        mode_l = (mode or "").strip().lower()
        if mode_l not in ("manual", "auto"):
            raise ValueError("Modus muss 'manual' oder 'auto' sein.")

        if mode_l == "auto":
            payload: dict[str, Any] = {
                "BAT_M0_SOC_MODE": "auto",
                "BAT_M0_SOC_MIN": 5,
                "BAT_M0_SOC_MAX": 100,
            }
            eff_min = 5
            eff_max = 100
        else:
            if soc_min is None or soc_max is None:
                raise ValueError("Für den Modus 'Manuell' müssen Min- und Max-SoC angegeben werden.")
            eff_min = int(round(float(soc_min)))
            eff_max = int(round(float(soc_max)))
            if not (5 <= eff_min <= 95):
                raise ValueError("Minimaler Ladezustand muss zwischen 5 % und 95 % liegen.")
            if not (10 <= eff_max <= 100):
                raise ValueError("Maximaler Ladezustand muss zwischen 10 % und 100 % liegen.")
            if eff_min > eff_max:
                raise ValueError(
                    "Minimaler Ladezustand darf nicht größer als Maximaler Ladezustand sein."
                )
            payload = {
                "BAT_M0_SOC_MODE": "manual",
                "BAT_M0_SOC_MIN": eff_min,
                "BAT_M0_SOC_MAX": eff_max,
            }

        status, resp_data = await self._digest_request(
            session,
            ip,
            "POST",
            "/api/config/batteries",
            username=username,
            password=password,
            json_body=payload,
            timeout=timeout,
        )
        if status != 200:
            raise RuntimeError(f"GEN24 hat die SoC-Änderung abgelehnt (HTTP {status}).")

        # Try parsing returned JSON or re-reading to verify persisted values
        confirmed = parse_battery_config_payload(resp_data)
        if confirmed is None:
            try:
                confirmed = await self.get_battery_soc_config(
                    session, ip, username=username, password=password, timeout=timeout
                )
            except Exception:  # noqa: BLE001
                confirmed = None

        if confirmed is not None:
            return confirmed

        return {
            "configured": True,
            "mode": mode_l,
            "soc_min": eff_min,
            "soc_max": eff_max,
        }
