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
    """Return True if the device is a Shelly Gen1, Gen2/3/Gateway, BLU TRV, or Shelly Button1."""
    if device.type in ("shelly_gen1", "shelly_gen2", "shelly_button"):
        return True
    return is_blu_trv_device(device)


def _compact_mac_any(raw: Any) -> str:
    if not raw:
        return ""
    h = re.sub(r"[^0-9a-fA-F]", "", str(raw)).lower()
    return h if len(h) == 12 else ""


def _iter_ha_states(
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
) -> list[tuple[str, dict[str, Any]]]:
    if not ha_states:
        return []
    if isinstance(ha_states, list):
        return [
            (str(st.get("entity_id") or ""), st)
            for st in ha_states
            if isinstance(st, dict) and st.get("entity_id")
        ]
    if isinstance(ha_states, dict):
        return [
            (str(eid), st)
            for eid, st in ha_states.items()
            if isinstance(st, dict)
        ]
    return []


def _lookup_cloud_fw(
    cloud_firmware: dict[str, dict[str, Any]] | None,
    *,
    mac12: str = "",
    ip: str = "",
) -> dict[str, Any] | None:
    if not cloud_firmware:
        return None
    if mac12:
        if mac12 in cloud_firmware:
            return cloud_firmware[mac12]
        suffix6 = mac12[-6:]
        if suffix6 in cloud_firmware:
            return cloud_firmware[suffix6]
        for cf in cloud_firmware.values():
            cf_mac = _compact_mac_any(cf.get("mac") or cf.get("id"))
            if cf_mac == mac12:
                return cf
    if ip:
        for cf in cloud_firmware.values():
            if str(cf.get("ip") or "").strip() == ip:
                return cf
    return None


def _find_ha_update_entity(
    device: Device,
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Match a Shelly device to its Home Assistant update.*_firmware entity by compact MAC."""
    items = _iter_ha_states(ha_states)
    if not items:
        return None, None
    mac = extract_blutrv_mac(device) or _compact_mac_any(device.mac) or _compact_mac_any(device.id)
    if not mac:
        return None, None
    for eid, st in items:
        if not eid.startswith("update."):
            continue
        if mac in eid.lower() and "beta" not in eid.lower():
            return eid, st
    return None, None


def _apply_fallback_versions(
    result: dict[str, Any],
    *,
    device_extra: dict[str, Any] | None = None,
    cloud_fw: dict[str, Any] | None = None,
) -> None:
    """Fill missing installed/latest firmware from cached extra or Shelly Cloud when a device is offline/sleeping."""
    ex = device_extra or {}
    cached_fw = ex.get("fw") if isinstance(ex.get("fw"), dict) else {}
    raw_fw_str = ex.get("fw") if isinstance(ex.get("fw"), str) else None

    if not result["installed_version"]:
        inst = (
            normalize_fw_version(raw_fw_str)
            or normalize_fw_version(cached_fw.get("installed"))
            or normalize_fw_version((cloud_fw or {}).get("fw"))
        )
        if inst:
            result["installed_version"] = inst

    if not result["latest_version"]:
        lat = (
            normalize_fw_version(ex.get("latest_fw"))
            or normalize_fw_version(cached_fw.get("latest"))
            or normalize_fw_version((cloud_fw or {}).get("latest_fw"))
            or result["installed_version"]
        )
        if lat:
            result["latest_version"] = lat

    if not result["has_update"]:
        inst = result["installed_version"]
        lat = result["latest_version"]
        if (
            bool(ex.get("has_update"))
            or bool((cloud_fw or {}).get("has_update"))
            or bool(inst and lat and inst != lat)
        ):
            result["has_update"] = bool(inst and lat and inst != lat)


async def check_shelly_firmware(
    session: aiohttp.ClientSession,
    device: Device,
    *,
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    cloud_firmware: dict[str, dict[str, Any]] | None = None,
    gw_ip: str | None = None,
    timeout: float = 4.5,
) -> dict[str, Any]:
    """Check current and latest stable firmware version for one Shelly device."""
    generation = (
        "button"
        if device.type == "shelly_button"
        else "gen1"
        if device.type == "shelly_gen1"
        else "blu_trv"
        if is_blu_trv_device(device)
        else "gen2"
    )
    ha_upd_eid, ha_upd_state = _find_ha_update_entity(device, ha_states)
    mac12 = extract_blutrv_mac(device) or _compact_mac_any(device.mac) or _compact_mac_any(device.id)
    cloud_fw = _lookup_cloud_fw(cloud_firmware, mac12=mac12, ip=device.ip or "")
    extra = device.extra or {}

    result: dict[str, Any] = {
        "device_id": device.id,
        "mac": mac12,
        "name": device.name,
        "room": device.room or (cloud_fw or {}).get("room") or "",
        "ip": device.ip or (cloud_fw or {}).get("ip") or "",
        "model": device.model or (cloud_fw or {}).get("model") or "",
        "generation": generation,
        "is_blu_gateway": is_blu_gateway_device(device),
        "safety_mode": device.safety_mode or "normal",
        "online": bool(device.online),
        "sleeping": False,
        "is_ble_only": False,
        "ota_supported": True,
        "source": "local",
        "battery_pct": extra.get("battery_pct") if device.type == "shelly_button" else None,
        "installed_version": None,
        "latest_version": None,
        "has_update": False,
        "updating": False,
        "ha_update_entity": ha_upd_eid,
        "trv_id": extra.get("blu_trv_id"),
        "gw_ip": extra.get("blu_gw_ip") or gw_ip,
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
                    if isinstance(info, dict):
                        if info.get("mac"):
                            result["mac"] = _compact_mac_any(info["mac"]) or result["mac"]
                        if info.get("ver"):
                            result["installed_version"] = normalize_fw_version(str(info["ver"]))
                            result["online"] = True
        except Exception as exc:  # noqa: BLE001
            result["online"] = False
            result["error"] = f"Nicht erreichbar ({exc.__class__.__name__})"
            _apply_fallback_versions(result, device_extra=extra, cloud_fw=cloud_fw)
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

    # 2) Shelly Gen1 or Shelly Button1 via local HTTP /ota/check + /status
    if generation in ("gen1", "button"):
        local_timeout = min(timeout, 2.2) if generation == "button" else timeout
        if result["ip"]:
            try:
                try:
                    async with session.get(
                        f"http://{result['ip']}/ota/check",
                        timeout=aiohttp.ClientTimeout(total=local_timeout),
                    ) as _:
                        pass
                except Exception:  # noqa: BLE001
                    pass

                async with session.get(
                    f"http://{result['ip']}/status",
                    timeout=aiohttp.ClientTimeout(total=local_timeout),
                ) as resp:
                    if resp.status == 200:
                        st = await resp.json(content_type=None)
                        if isinstance(st, dict):
                            result["online"] = True
                            result["sleeping"] = False
                            if st.get("mac"):
                                result["mac"] = _compact_mac_any(st["mac"]) or result["mac"]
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
                            if not result["latest_version"]:
                                result["latest_version"] = result["installed_version"]
                            return result
            except Exception as exc:  # noqa: BLE001
                result["online"] = False
                if generation == "button":
                    result["sleeping"] = True
                    result["source"] = "cloud" if cloud_fw else "ha"
                else:
                    result["error"] = f"Nicht erreichbar ({exc.__class__.__name__})"
                _apply_fallback_versions(result, device_extra=extra, cloud_fw=cloud_fw)
                return result

        # Button without reachable IP -> sleeping battery device
        result["online"] = False
        result["sleeping"] = generation == "button"
        result["source"] = "cloud" if cloud_fw else "ha"
        _apply_fallback_versions(result, device_extra=extra, cloud_fw=cloud_fw)
        return result

    # 3) Shelly BLU TRV via local BLU Gateway RPC (with HA update entity fallback already loaded)
    if generation == "blu_trv":
        if not result["installed_version"]:
            ex_fw = normalize_fw_version(extra.get("fw_ver"))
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


async def _check_smoke_detector_item(
    session: aiohttp.ClientSession,
    det: dict[str, Any],
    *,
    cloud_fw: dict[str, Any] | None = None,
    timeout: float = 2.0,
) -> dict[str, Any]:
    """Build Update Center entry for one Shelly Plus Smoke detector (local check if awake, else Cloud/FRITZ)."""
    mac12 = _compact_mac_any(det.get("id") or det.get("mac"))
    ip = str(det.get("ip") or (cloud_fw or {}).get("ip") or "").strip()
    is_offline_tracker = det.get("status") == "offline"
    item: dict[str, Any] = {
        "device_id": f"shelly_smoke:{mac12 or det.get('id') or det.get('name')}",
        "name": str(det.get("name") or f"Rauchmelder {mac12[-4:].upper()}"),
        "room": str(det.get("room") or (cloud_fw or {}).get("room") or ""),
        "ip": ip,
        "model": str(det.get("model") or "Shelly Plus Smoke"),
        "generation": "plus_smoke",
        "is_blu_gateway": False,
        "safety_mode": "normal",
        "online": False,
        "sleeping": not is_offline_tracker,
        "is_ble_only": False,
        "ota_supported": True,
        "source": "cloud" if cloud_fw or det.get("source") == "cloud" else "fritz",
        "battery_pct": det.get("battery_pct"),
        "installed_version": None,
        "latest_version": None,
        "has_update": False,
        "updating": False,
        "ha_update_entity": det.get("ha_entity_id"),
        "trv_id": None,
        "gw_ip": None,
        "error": None,
    }

    # Try brief local check only if tracker/cloud hints detector might be awake
    if ip and (det.get("online") or det.get("tracker_state") == "home"):
        try:
            async with session.get(
                f"http://{ip}/rpc/Shelly.GetDeviceInfo",
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status == 200:
                    info = await resp.json(content_type=None)
                    if isinstance(info, dict) and info.get("ver"):
                        item["installed_version"] = normalize_fw_version(str(info["ver"]))
                        item["online"] = True
                        item["sleeping"] = False
                        item["source"] = "local"
        except Exception:  # noqa: BLE001
            pass

        if item["online"]:
            try:
                async with session.get(
                    f"http://{ip}/rpc/Shelly.CheckForUpdate",
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    if resp.status == 200:
                        upd = await resp.json(content_type=None)
                        stable = upd.get("stable") if isinstance(upd, dict) else None
                        if isinstance(stable, dict) and stable.get("version"):
                            lat = normalize_fw_version(str(stable["version"]))
                            item["latest_version"] = lat
                            item["has_update"] = bool(
                                lat and lat != item["installed_version"]
                            )
                        else:
                            item["latest_version"] = item["installed_version"]
                            item["has_update"] = False
            except Exception:  # noqa: BLE001
                pass
            if not item["latest_version"]:
                item["latest_version"] = item["installed_version"]
            return item

    _apply_fallback_versions(item, device_extra=det, cloud_fw=cloud_fw)
    return item


def _row_sort_key(r: dict[str, Any]) -> tuple[int, str]:
    has_upd = bool(r.get("has_update"))
    online = bool(r.get("online"))
    sleeping = bool(r.get("sleeping"))
    is_ble = bool(r.get("is_ble_only"))
    if has_upd and online and r.get("ota_supported", True):
        bucket = 0
    elif has_upd and sleeping:
        bucket = 1
    elif online and not is_ble:
        bucket = 2
    elif sleeping:
        bucket = 3
    elif is_ble:
        bucket = 4
    else:
        bucket = 5
    return (bucket, str(r.get("name") or "").lower())


async def check_all_shelly_firmware(
    session: aiohttp.ClientSession,
    devices: list[Device],
    *,
    ha_states: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    cloud_firmware: dict[str, dict[str, Any]] | None = None,
    timeout: float = 4.5,
) -> list[dict[str, Any]]:
    """Check firmware versions for ALL Shellys (Gen1/2/3, BLU GW, BLU TRVs, Plus Smoke, Button1, BLU sensors, HA/Cloud-only)."""
    gw = next((d for d in devices if is_blu_gateway_device(d) and d.ip), None)
    gw_ip = gw.ip if gw else None
    targets = [d for d in devices if is_updatable_shelly(d)]

    sem = asyncio.Semaphore(8)
    seen_macs: set[str] = set()
    seen_ips: set[str] = set()

    for dev in targets:
        m = extract_blutrv_mac(dev) or _compact_mac_any(dev.mac) or _compact_mac_any(dev.id)
        if m:
            seen_macs.add(m)
        if dev.ip:
            seen_ips.add(dev.ip.strip())

    async def _one(dev: Device) -> dict[str, Any]:
        async with sem:
            return await check_shelly_firmware(
                session,
                dev,
                ha_states=ha_states,
                cloud_firmware=cloud_firmware,
                gw_ip=gw_ip,
                timeout=timeout,
            )

    rows: list[dict[str, Any]] = list(await asyncio.gather(*(_one(d) for d in targets)))
    for row in rows:
        rmac = _compact_mac_any(row.get("mac"))
        if rmac:
            seen_macs.add(rmac)
        ha_eid = str(row.get("ha_update_entity") or "").lower()
        if ha_eid:
            m_eid = re.search(r"([0-9a-f]{12})", ha_eid)
            if m_eid:
                seen_macs.add(m_eid.group(1))
        rip = str(row.get("ip") or "").strip()
        if rip:
            seen_ips.add(rip)

    # 1) Expand Shelly Plus Smoke detectors from ha_smoke group tile
    smoke_tasks = []
    for dev in devices:
        if dev.type != "ha_smoke":
            continue
        detectors = (dev.extra or {}).get("detectors")
        if not isinstance(detectors, list):
            continue
        for det in detectors:
            if not isinstance(det, dict):
                continue
            mac12 = _compact_mac_any(det.get("id") or det.get("mac"))
            if mac12:
                if mac12 in seen_macs:
                    continue
                seen_macs.add(mac12)
            det_ip = str(det.get("ip") or "").strip()
            if det_ip:
                seen_ips.add(det_ip)
            cf = _lookup_cloud_fw(cloud_firmware, mac12=mac12, ip=det_ip)
            smoke_tasks.append(_check_smoke_detector_item(session, det, cloud_fw=cf, timeout=min(timeout, 2.0)))

    if smoke_tasks:
        async def _guarded_smoke(coro):
            async with sem:
                return await coro
        rows.extend(await asyncio.gather(*(_guarded_smoke(t) for t in smoke_tasks)))

    # 2) Expand Shelly BLU / BTHome sensors from BLU Gateway(s)
    seen_blu_suffix4: set[str] = set()
    seen_blu_names: set[str] = set()
    for dev in devices:
        if not is_blu_gateway_device(dev):
            continue
        blu_sensors = ((dev.extra or {}).get("blu_gateway") or {}).get("sensors")
        if not isinstance(blu_sensors, list):
            continue
        for sens in blu_sensors:
            if not isinstance(sens, dict):
                continue
            mac12 = _compact_mac_any(sens.get("mac") or sens.get("addr") or sens.get("address"))
            m_suf4 = re.search(r"([0-9a-f]{4})$", str(sens.get("id") or "").lower())
            suf4 = m_suf4.group(1) if m_suf4 else ""
            sens_name_norm = str(sens.get("name") or "").strip().lower()
            cf = _lookup_cloud_fw(cloud_firmware, mac12=mac12)
            if cf is None and isinstance(cloud_firmware, dict):
                matched_key = ""
                for k, c in cloud_firmware.items():
                    if not isinstance(c, dict) or not c.get("is_blu_sensor"):
                        continue
                    c_mac = _compact_mac_any(c.get("mac") or k)
                    c_name = str(c.get("name") or "").strip().lower()
                    if (suf4 and c_mac and c_mac.endswith(suf4)) or (
                        sens_name_norm and c_name and c_name == sens_name_norm
                    ):
                        cf = c
                        matched_key = str(k)
                        break
                if cf is not None and not mac12:
                    mac12 = _compact_mac_any(cf.get("mac") or matched_key)
            if mac12:
                if mac12 in seen_macs:
                    continue
                seen_macs.add(mac12)
            if suf4:
                seen_blu_suffix4.add(suf4)
            if sens_name_norm:
                seen_blu_names.add(sens_name_norm)
            slug = re.sub(r"[^a-z0-9]+", "_", str(sens.get("name") or "blu").lower()).strip("_")
            inst = normalize_fw_version(sens.get("fw_ver") or sens.get("fw")) or normalize_fw_version((cf or {}).get("fw"))
            lat = normalize_fw_version((cf or {}).get("latest_fw")) or inst
            batt = sens.get("battery_pct") if sens.get("battery_pct") is not None else sens.get("battery")
            if batt is None and cf:
                batt = cf.get("battery_pct")
            rows.append(
                {
                    "device_id": f"shelly_blu:{mac12 or sens.get('id') or slug}",
                    "name": str(sens.get("name") or f"BLU Sensor {mac12[-4:].upper()}"),
                    "room": str(sens.get("room") or (cf or {}).get("room") or ""),
                    "ip": "",
                    "model": str(sens.get("model") or (cf or {}).get("model") or "Shelly BLU"),
                    "generation": "blu_sensor",
                    "is_blu_gateway": False,
                    "safety_mode": "normal",
                    "online": True,
                    "sleeping": False,
                    "is_ble_only": True,
                    "ota_supported": False,
                    "source": "blu_gw",
                    "battery_pct": batt,
                    "installed_version": inst,
                    "latest_version": lat,
                    "has_update": bool(inst and lat and inst != lat),
                    "updating": False,
                    "ha_update_entity": None,
                    "trv_id": None,
                    "gw_ip": None,
                    "error": None,
                }
            )

    # 3) Add HA-only Shellys (e.g., unplugged Reserve Shelly Plus Plug S) from update.*_firmware
    for eid, st in _iter_ha_states(ha_states):
        eid_low = eid.lower()
        if not eid_low.startswith("update.") or "beta" in eid_low:
            continue
        attrs = st.get("attributes") or {}
        fn = str(attrs.get("friendly_name") or "").strip()
        if "shelly" not in eid_low and "shelly" not in fn.lower():
            continue
        m_mac = re.search(r"([0-9a-f]{12})", eid_low)
        mac12 = m_mac.group(1) if m_mac else ""
        if mac12 and mac12 in seen_macs:
            continue
        if mac12:
            seen_macs.add(mac12)
        cf = _lookup_cloud_fw(cloud_firmware, mac12=mac12)
        clean_name = re.sub(r"\s+Firmware$", "", fn, flags=re.I).strip()
        name = (cf or {}).get("name") or clean_name or eid.split(".", 1)[1]
        inst = normalize_fw_version(attrs.get("installed_version")) or normalize_fw_version((cf or {}).get("fw"))
        lat = (
            normalize_fw_version(attrs.get("latest_version"))
            or normalize_fw_version((cf or {}).get("latest_fw"))
            or inst
        )
        gen = "gen2" if any(k in eid_low for k in ("plus", "pro", "mini", "g3", "g4", "gw")) else "gen1"
        rows.append(
            {
                "device_id": f"shelly_ha:{mac12 or eid}",
                "name": name,
                "room": str((cf or {}).get("room") or ""),
                "ip": str((cf or {}).get("ip") or ""),
                "model": str((cf or {}).get("model") or "Shelly"),
                "generation": gen,
                "is_blu_gateway": False,
                "safety_mode": "normal",
                "online": bool((cf or {}).get("online", False)),
                "sleeping": False,
                "is_ble_only": False,
                "ota_supported": False,
                "source": "ha",
                "battery_pct": None,
                "installed_version": inst,
                "latest_version": lat,
                "has_update": bool(inst and lat and inst != lat),
                "updating": bool(attrs.get("in_progress")),
                "ha_update_entity": eid,
                "trv_id": None,
                "gw_ip": None,
                "error": None if (cf or {}).get("online") else "Offline / nicht in HA",
            }
        )

    # 4) Add any remaining Cloud-only Shellys not yet seen
    if isinstance(cloud_firmware, dict):
        for dev_id, cf in cloud_firmware.items():
            if not isinstance(cf, dict):
                continue
            mac12 = _compact_mac_any(cf.get("mac") or dev_id)
            cf_ip = str(cf.get("ip") or "").strip()
            if mac12 and mac12 in seen_macs:
                continue
            if len(dev_id) == 6 and any(m.endswith(dev_id) for m in seen_macs):
                continue
            if cf.get("is_blu_sensor"):
                cf_name_norm = str(cf.get("name") or "").strip().lower()
                if (mac12 and mac12[-4:] in seen_blu_suffix4) or (
                    cf_name_norm and cf_name_norm in seen_blu_names
                ):
                    continue
            if cf_ip and cf_ip in seen_ips:
                continue
            if mac12:
                seen_macs.add(mac12)
            if cf_ip:
                seen_ips.add(cf_ip)

            is_ble = bool(cf.get("is_blu_sensor"))
            is_sleep = bool((cf.get("is_smoke") or cf.get("is_button")) and not cf.get("online"))
            gen_raw = str(cf.get("gen") or "").upper()
            generation = (
                "blu_sensor"
                if is_ble
                else "plus_smoke"
                if cf.get("is_smoke")
                else "button"
                if cf.get("is_button")
                else ("gen1" if gen_raw == "G1" else "gen2")
            )
            inst = normalize_fw_version(cf.get("fw"))
            lat = normalize_fw_version(cf.get("latest_fw")) or inst
            rows.append(
                {
                    "device_id": f"shelly_cloud:{mac12 or dev_id}",
                    "name": str(cf.get("name") or f"Shelly {dev_id[-4:].upper()}"),
                    "room": str(cf.get("room") or ""),
                    "ip": cf_ip,
                    "model": str(cf.get("model") or "Shelly"),
                    "generation": generation,
                    "is_blu_gateway": False,
                    "safety_mode": "normal",
                    "online": True if is_ble else bool(cf.get("online", False)),
                    "sleeping": is_sleep,
                    "is_ble_only": is_ble,
                    "ota_supported": False,
                    "source": "cloud",
                    "battery_pct": cf.get("battery_pct"),
                    "installed_version": inst,
                    "latest_version": lat,
                    "has_update": bool(inst and lat and inst != lat),
                    "updating": False,
                    "ha_update_entity": None,
                    "trv_id": None,
                    "gw_ip": None,
                    "error": None,
                }
            )

    rows.sort(key=_row_sort_key)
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
    """Start official stable OTA firmware update on a single Shelly (Gen1/Button, Gen2/3/Smoke, or BLU TRV)."""
    if device.type in ("shelly_gen2", "ha_smoke"):
        target_ip = device.ip
        if not target_ip:
            return {"ok": False, "device_id": device.id, "name": device.name, "error": "Keine IP-Adresse"}
        try:
            async with session.post(
                f"http://{target_ip}/rpc/Shelly.Update",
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

    if device.type in ("shelly_gen1", "shelly_button"):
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
