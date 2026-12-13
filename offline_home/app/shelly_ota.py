"""Local & HA-assisted Shelly firmware checker and stable OTA updater (Gen1, Gen2/3/Gateway, BLU TRV)."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import aiohttp

from .ha_client import HomeAssistantClient
from .shelly_blu import extract_blutrv_mac, is_blu_gateway_device, is_blu_trv_device
from .storage import Device

logger = logging.getLogger(__name__)

_SHORT_VER_RE = re.compile(r"(v?\d+\.\d+\.\d+(?:-[a-zA-Z0-9]+)?)")


def normalize_fw_version(raw: Any) -> str | None:
    """Turn verbose Shelly Gen1/Gen2 firmware strings into clean short labels (e.g. '1.14.0' or '2.2.1')."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or text.lower() in ("unknown", "unavailable", "none"):
        return None
    # e.g. "20230913-112003/v1.14.0-gcb84623" -> "v1.14.0"
    if "/" in text:
        after = text.split("/", 1)[1]
        m = re.match(r"(v?\d+\.\d+\.\d+)", after)
        if m:
            return m.group(1)
    m2 = _SHORT_VER_RE.search(text)
    if m2:
        ver = m2.group(1)
        # Strip git hash suffix like "-gcb84623"
        ver = re.sub(r"-g[0-9a-f]{6,}$", "", ver)
        return ver
    return text


def is_updatable_shelly(device: Device) -> bool:
    """Return True if the device is a Shelly Gen1, Gen2/3/Gateway, or Shelly BLU TRV."""
    if device.type in ("shelly_gen1", "shelly_gen2"):
        return True
    return is_blu_trv_device(device)


def _find_ha_update_entity(
    device: Device,
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Match a Shelly device to its Home Assistant update.*_firmware entity by compact MAC."""
    if not ha_states:
        return None, None
    mac = extract_blutrv_mac(device)
    if not mac:
        return None, None
    if isinstance(ha_states, list):
        items = [
            (str(st.get("entity_id") or ""), st)
            for st in ha_states
            if isinstance(st, dict) and st.get("entity_id")
        ]
    elif isinstance(ha_states, dict):
        items = list(ha_states.items())
    else:
        return None, None
    for eid, st in items:
        if not eid.startswith("update.") or not isinstance(st, dict):
            continue
        if mac in eid.lower() and "beta" not in eid.lower():
            return eid, st
    return None, None


async def check_shelly_firmware(
    session: aiohttp.ClientSession,
    device: Device,
    *,
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    gw_ip: str | None = None,
    timeout: float = 4.5,
) -> dict[str, Any]:
    """Check current and latest stable firmware version for one Shelly device."""
    generation = (
        "gen1"
        if device.type == "shelly_gen1"
        else "blu_trv"
        if is_blu_trv_device(device)
        else "gen2"
    )
    ha_upd_eid, ha_upd_state = _find_ha_update_entity(device, ha_states)

    result: dict[str, Any] = {
        "device_id": device.id,
        "name": device.name,
        "room": device.room or "",
        "ip": device.ip or "",
        "model": device.model or "",
        "generation": generation,
        "is_blu_gateway": is_blu_gateway_device(device),
        "safety_mode": device.safety_mode or "normal",
        "online": bool(device.online),
        "installed_version": None,
        "latest_version": None,
        "has_update": False,
        "updating": False,
        "ha_update_entity": ha_upd_eid,
        "trv_id": (device.extra or {}).get("blu_trv_id"),
        "gw_ip": (device.extra or {}).get("blu_gw_ip") or gw_ip,
        "error": None,
    }

    # Pre-seed from Home Assistant update entity if present
    if isinstance(ha_upd_state, dict):
        attrs = ha_upd_state.get("attributes") or {}
        inst = normalize_fw_version(attrs.get("installed_version"))
        lat = normalize_fw_version(attrs.get("latest_version"))
        if inst:
            result["installed_version"] = inst
        if lat:
            result["latest_version"] = lat
        if ha_upd_state.get("state") == "on" or (inst and lat and inst != lat):
            result["has_update"] = bool(inst and lat and inst != lat)
        if attrs.get("in_progress"):
            result["updating"] = True

    # 1) Shelly Gen2 / Gen3 / BLU Gateway via local RPC
    if generation == "gen2" and device.ip:
        try:
            async with session.get(
                f"http://{device.ip}/rpc/Shelly.GetDeviceInfo",
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status == 200:
                    info = await resp.json(content_type=None)
                    if isinstance(info, dict) and info.get("ver"):
                        result["installed_version"] = normalize_fw_version(str(info["ver"]))
                        result["online"] = True
        except Exception as exc:  # noqa: BLE001
            result["online"] = False
            result["error"] = f"Nicht erreichbar ({exc.__class__.__name__})"
            return result

        try:
            async with session.get(
                f"http://{device.ip}/rpc/Shelly.CheckForUpdate",
                timeout=aiohttp.ClientTimeout(total=timeout + 2.0),
            ) as resp:
                if resp.status == 200:
                    upd = await resp.json(content_type=None)
                    if isinstance(upd, dict):
                        stable = upd.get("stable")
                        if isinstance(stable, dict) and stable.get("version"):
                            lat = normalize_fw_version(str(stable["version"]))
                            result["latest_version"] = lat
                            result["has_update"] = bool(
                                lat and lat != result["installed_version"]
                            )
                        else:
                            # Explicitly up to date according to Shelly
                            result["latest_version"] = result["installed_version"]
                            result["has_update"] = False
        except Exception:  # noqa: BLE001
            pass

        if not result["latest_version"]:
            result["latest_version"] = result["installed_version"]
        return result

    # 2) Shelly Gen1 via local HTTP /ota/check + /status
    if generation == "gen1" and device.ip:
        try:
            try:
                async with session.get(
                    f"http://{device.ip}/ota/check",
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as _:
                    pass
            except Exception:  # noqa: BLE001
                pass

            async with session.get(
                f"http://{device.ip}/status",
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status == 200:
                    st = await resp.json(content_type=None)
                    if isinstance(st, dict):
                        result["online"] = True
                        upd = st.get("update") if isinstance(st.get("update"), dict) else {}
                        inst = normalize_fw_version(upd.get("old_version"))
                        lat = normalize_fw_version(upd.get("new_version"))
                        if inst:
                            result["installed_version"] = inst
                        if lat:
                            result["latest_version"] = lat
                        result["has_update"] = bool(
                            upd.get("has_update") and lat and lat != inst
                        )
                        result["updating"] = str(upd.get("status") or "").lower() == "updating"
        except Exception as exc:  # noqa: BLE001
            result["online"] = False
            result["error"] = f"Nicht erreichbar ({exc.__class__.__name__})"
            return result

        if not result["latest_version"]:
            result["latest_version"] = result["installed_version"]
        return result

    # 3) Shelly BLU TRV via local BLU Gateway RPC (with HA update entity fallback already loaded)
    if generation == "blu_trv":
        if not result["installed_version"]:
            ex_fw = normalize_fw_version((device.extra or {}).get("fw_ver"))
            if ex_fw:
                result["installed_version"] = ex_fw
        trv_gw = result.get("gw_ip")
        trv_id = result.get("trv_id")
        if trv_gw and trv_id is not None:
            try:
                async with session.post(
                    f"http://{trv_gw}/rpc/BluTrv.CheckForUpdates",
                    json={"id": int(trv_id)},
                    timeout=aiohttp.ClientTimeout(total=timeout + 2.0),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        if isinstance(data, dict):
                            stable = data.get("stable")
                            if isinstance(stable, dict) and stable.get("version"):
                                lat = normalize_fw_version(str(stable["version"]))
                                result["latest_version"] = lat
                                if result["installed_version"]:
                                    result["has_update"] = bool(
                                        lat and lat != result["installed_version"]
                                    )
            except Exception:  # noqa: BLE001
                pass
        if not result["latest_version"]:
            result["latest_version"] = result["installed_version"]
        return result

    return result


async def check_all_shelly_firmware(
    session: aiohttp.ClientSession,
    devices: list[Device],
    *,
    ha_states: dict[str, dict[str, Any]] | None = None,
    timeout: float = 4.5,
) -> list[dict[str, Any]]:
    """Check firmware versions for all Shelly devices in parallel."""
    gw = next((d for d in devices if is_blu_gateway_device(d) and d.ip), None)
    gw_ip = gw.ip if gw else None
    targets = [d for d in devices if is_updatable_shelly(d)]
    if not targets:
        return []

    sem = asyncio.Semaphore(8)

    async def _one(dev: Device) -> dict[str, Any]:
        async with sem:
            return await check_shelly_firmware(
                session, dev, ha_states=ha_states, gw_ip=gw_ip, timeout=timeout
            )

    rows = await asyncio.gather(*(_one(d) for d in targets))
    # Sort: updates available first, then online, then name
    rows.sort(
        key=lambda r: (
            0 if r["has_update"] else 1,
            0 if r["online"] else 1,
            r["name"].lower(),
        )
    )
    return rows


async def trigger_shelly_update(
    session: aiohttp.ClientSession,
    device: Device,
    *,
    ha_client: HomeAssistantClient | None = None,
    ha_update_entity: str | None = None,
    gw_ip: str | None = None,
    trv_id: int | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Start official stable OTA firmware update on a single Shelly (Gen1, Gen2/3, or BLU TRV)."""
    if device.type == "shelly_gen2":
        if not device.ip:
            return {"ok": False, "device_id": device.id, "name": device.name, "error": "Keine IP-Adresse"}
        try:
            async with session.post(
                f"http://{device.ip}/rpc/Shelly.Update",
                json={"stage": "stable"},
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status == 200:
                    return {
                        "ok": True,
                        "device_id": device.id,
                        "name": device.name,
                        "message": "Stable-Update gestartet (Gerät startet kurz neu)",
                    }
                txt = await resp.text()
                return {
                    "ok": False,
                    "device_id": device.id,
                    "name": device.name,
                    "error": f"HTTP {resp.status}: {txt[:120]}",
                }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "device_id": device.id, "name": device.name, "error": str(exc)}

    if device.type == "shelly_gen1":
        if not device.ip:
            return {"ok": False, "device_id": device.id, "name": device.name, "error": "Keine IP-Adresse"}
        try:
            async with session.get(
                f"http://{device.ip}/ota?update=true",
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status == 200:
                    return {
                        "ok": True,
                        "device_id": device.id,
                        "name": device.name,
                        "message": "Gen1 Stable-Update gestartet (Neustart in Kürze)",
                    }
                return {
                    "ok": False,
                    "device_id": device.id,
                    "name": device.name,
                    "error": f"HTTP {resp.status}",
                }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "device_id": device.id, "name": device.name, "error": str(exc)}

    if is_blu_trv_device(device):
        # 1) Try local BLU Gateway RPC first
        resolved_gw = gw_ip or (device.extra or {}).get("blu_gw_ip")
        resolved_trv_id = trv_id if trv_id is not None else (device.extra or {}).get("blu_trv_id")
        if resolved_gw and resolved_trv_id is not None:
            try:
                async with session.post(
                    f"http://{resolved_gw}/rpc/BluTrv.UpdateFirmware",
                    json={"id": int(resolved_trv_id), "stage": "stable"},
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    if resp.status == 200:
                        return {
                            "ok": True,
                            "device_id": device.id,
                            "name": device.name,
                            "message": "BLU-TRV Update über Gateway gestartet",
                        }
            except Exception:  # noqa: BLE001
                pass

        # 2) Fallback: Home Assistant update.install
        if ha_client and ha_client.enabled and ha_update_entity:
            ok = await ha_client.call_service(
                session, "update", "install", {"entity_id": ha_update_entity}, timeout=12.0
            )
            if ok:
                return {
                    "ok": True,
                    "device_id": device.id,
                    "name": device.name,
                    "message": "BLU-TRV Update über Home Assistant gestartet",
                }
        return {
            "ok": False,
            "device_id": device.id,
            "name": device.name,
            "error": "Weder BLU Gateway RPC noch HA-Update-Entität verfügbar",
        }

    return {
        "ok": False,
        "device_id": device.id,
        "name": device.name,
        "error": f"Gerätetyp '{device.type}' unterstützt kein Shelly-OTA",
    }
