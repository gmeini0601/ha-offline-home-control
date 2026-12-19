"""Home Assistant Supervisor Core API client for device/area registry matching and ha_entity control."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field

import aiohttp

from .room_inference import infer_room_from_name
from .storage import Device
from .vendors import normalize_mac

logger = logging.getLogger(__name__)


def supervisor_ws_urls(api_base: str) -> list[str]:
    """Derive ordered Home Assistant WebSocket URLs from an HTTP API base URL."""
    base = api_base.rstrip("/")
    urls: list[str] = []

    if base == "http://supervisor/core/api":
        urls.append("ws://supervisor/core/websocket")
        urls.append("ws://127.0.0.1:8123/api/websocket")
        return urls

    if base.startswith("https://"):
        ws_base = "wss://" + base[len("https://") :]
    elif base.startswith("http://"):
        ws_base = "ws://" + base[len("http://") :]
    else:
        ws_base = base

    if ws_base.endswith("/core/api"):
        urls.append(ws_base[: -len("/api")] + "/websocket")
    elif ws_base.endswith("/api"):
        urls.append(ws_base + "/websocket")
    else:
        urls.append(ws_base + "/api/websocket")

    if "supervisor" in base and "ws://127.0.0.1:8123/api/websocket" not in urls:
        urls.append("ws://127.0.0.1:8123/api/websocket")
    return urls


_HA_CAMERAS_TEMPLATE = """{%- set ns = namespace(items=[]) -%}
{%- for st in states.camera -%}
  {%- set did = device_id(st.entity_id) -%}
  {%- set dev_area_id = device_attr(did, 'area_id') if did else '' -%}
  {%- set area = (area_name(dev_area_id) if dev_area_id else '') or (area_name(did) if did else '') or area_name(st.entity_id) or '' -%}
  {%- set ns.items = ns.items + [{
    "entity_id": st.entity_id,
    "device_id": did or "",
    "friendly_name": st.attributes.get("friendly_name", st.name),
    "state": st.state,
    "area": area or "",
    "name_by_user": (device_attr(did, "name_by_user") or "") if did else "",
    "device_name": (device_attr(did, "name") or "") if did else "",
    "manufacturer": (device_attr(did, "manufacturer") or "") if did else "",
    "model": (device_attr(did, "model") or "") if did else "",
    "brand": st.attributes.get("brand") or "",
    "model_name": st.attributes.get("model_name") or "",
    "supported_features": st.attributes.get("supported_features", 0)
  }] -%}
{%- endfor -%}
{{ ns.items | to_json }}"""

# Comprehensive Jinja2 template evaluated via POST /core/api/template.
# Extracts device MACs (device_attr connections & identifiers + entity attributes),
# IP addresses (configuration_url + entity attributes like FRITZ!Box device_tracker),
# user-defined names (name_by_user, device name, friendly_name), and HA areas (rooms).
_HA_METADATA_TEMPLATE = """{%- set ns = namespace(items=[]) -%}
{%- for st in states -%}
  {%- set did = device_id(st.entity_id) -%}
  {%- set dev_area_id = device_attr(did, 'area_id') if did else '' -%}
  {%- set area_ns = namespace(name=(area_name(dev_area_id) if dev_area_id else '') or (area_name(did) if did else '') or area_name(st.entity_id) or '') -%}
  {%- if not area_ns.name and did -%}
    {%- for ent_id in device_entities(did) -%}
      {%- if not area_ns.name -%}
        {%- set ent_area = area_name(ent_id) -%}
        {%- if ent_area -%}
          {%- set area_ns.name = ent_area -%}
        {%- endif -%}
      {%- endif -%}
    {%- endfor -%}
  {%- endif -%}
  {%- set area = area_ns.name -%}
  {%- set attr_ip = st.attributes.get('ip') or st.attributes.get('ip_address') or st.attributes.get('host') or '' -%}
  {%- set attr_mac = st.attributes.get('mac') or st.attributes.get('mac_address') or '' -%}
  {%- if did or area or attr_ip or attr_mac -%}
    {%- set conns = namespace(list=[]) -%}
    {%- if did and device_attr(did, 'connections') -%}
      {%- for c in device_attr(did, 'connections') -%}
        {%- set conns.list = conns.list + [[c[0] | string, c[1] | string]] -%}
      {%- endfor -%}
    {%- endif -%}
    {%- set idents = namespace(list=[]) -%}
    {%- if did and device_attr(did, 'identifiers') -%}
      {%- for ident in device_attr(did, 'identifiers') -%}
        {%- set idents.list = idents.list + [[ident[0] | string, ident[1] | string]] -%}
      {%- endfor -%}
    {%- endif -%}
    {%- set ns.items = ns.items + [{
      "entity_id": st.entity_id,
      "domain": st.domain,
      "friendly_name": st.attributes.get("friendly_name", st.name),
      "state": st.state,
      "area": area or "",
      "area_id": dev_area_id or "",
      "name_by_user": (device_attr(did, "name_by_user") or "") if did else "",
      "device_name": (device_attr(did, "name") or "") if did else "",
      "config_url": (device_attr(did, "configuration_url") or "") if did else "",
      "attr_ip": attr_ip | string,
      "attr_mac": attr_mac | string,
      "connections": conns.list,
      "identifiers": idents.list
    }] -%}
  {%- endif -%}
{%- endfor -%}
{{ ns.items | to_json }}"""

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_MAC_12_RE = re.compile(r"([0-9a-fA-F]{12})")


def compact_mac(raw: str | None) -> str | None:
    """Normalize any MAC string to 12 lowercase hex chars without colons (e.g. c82e18aabbcc)."""
    norm = normalize_mac(raw)
    return norm.replace(":", "") if norm else None


@dataclass
class HAMatch:
    """Matched Home Assistant metadata for a discovered local device."""

    name_by_user: str = ""
    device_name: str = ""
    friendly_name: str = ""
    room: str = ""
    entity_id: str | None = None

    @property
    def name(self) -> str:
        """Best overall HA name (prefers name_by_user -> device_name -> friendly_name)."""
        return self.name_by_user or self.device_name or self.friendly_name

    @property
    def secondary_name(self) -> str:
        """Non-user-overridden HA integration name (device_name -> friendly_name)."""
        return self.device_name or self.friendly_name


@dataclass
class HAMetadataIndex:
    """Lookup index built from Home Assistant states + device/area registry template."""

    by_mac: dict[str, HAMatch] = field(default_factory=dict)  # compact 12-hex lowercase key
    by_ip: dict[str, HAMatch] = field(default_factory=dict)
    by_token: dict[str, HAMatch] = field(default_factory=dict)
    states_by_entity: dict[str, dict] = field(default_factory=dict)

    def match(
        self,
        *,
        mac: str | None = None,
        ip: str | None = None,
        shelly_id: str | None = None,
    ) -> HAMatch | None:
        """Match by compact MAC first, then IP, then Shelly/device identifier; merges complementary fields."""
        matches: list[HAMatch] = []

        c_mac = compact_mac(mac)
        if c_mac and c_mac in self.by_mac:
            matches.append(self.by_mac[c_mac])
        if ip and ip in self.by_ip:
            matches.append(self.by_ip[ip])
        if shelly_id:
            token = shelly_id.lower().strip()
            if token in self.by_token:
                matches.append(self.by_token[token])
            compact = re.sub(r"[^0-9a-f]", "", token)
            if len(compact) >= 6:
                suffix = compact[-12:] if len(compact) >= 12 else compact[-6:]
                if suffix in self.by_token:
                    matches.append(self.by_token[suffix])

        if not matches:
            return None

        combined = matches[0]
        for extra in matches[1:]:
            combined = _merge_matches(combined, extra)
        return combined


def _domain_priority(entity_id: str | None) -> int:
    if not entity_id or "." not in entity_id:
        return 0
    domain = entity_id.split(".", 1)[0]
    if domain in ("switch", "light", "cover", "fan", "climate", "water_heater"):
        return 3
    if domain in ("sensor", "binary_sensor", "camera", "button"):
        return 2
    if domain == "device_tracker":
        return 1
    return 1


def _merge_matches(current: HAMatch | None, candidate: HAMatch) -> HAMatch:
    """Combine two HA records for the same physical device, keeping highest-quality name & room."""
    if current is None:
        return candidate

    def score(m: HAMatch) -> tuple[int, int, int, int]:
        return (
            1 if m.name_by_user else 0,
            1 if m.room else 0,
            _domain_priority(m.entity_id),
            1 if (m.device_name or m.friendly_name) else 0,
        )

    primary, secondary = (candidate, current) if score(candidate) > score(current) else (current, candidate)
    return HAMatch(
        name_by_user=primary.name_by_user or secondary.name_by_user,
        device_name=primary.device_name or secondary.device_name,
        friendly_name=primary.friendly_name or secondary.friendly_name,
        room=primary.room or secondary.room,
        entity_id=(
            primary.entity_id
            if _domain_priority(primary.entity_id) >= _domain_priority(secondary.entity_id)
            else secondary.entity_id
        ),
    )


class HomeAssistantClient:
    """Client for Home Assistant Supervisor Core API using SUPERVISOR_TOKEN."""

    def __init__(
        self,
        token: str | None,
        api_base: str = "http://supervisor/core/api",
    ) -> None:
        self.token = token
        self.api_base = api_base.rstrip("/")
        self._fallback_base = "http://127.0.0.1:8123/api"
        self._cached_external_host: str | None = None
        self._external_host_checked: bool = False
        self._cached_vitocal_avg_kwh: float | None = None
        self._vitocal_avg_ts: float = 0.0
        self._cached_vicare_entry_id: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        session: aiohttp.ClientSession,
        method: str,
        path: str,
        *,
        json_body: dict | None = None,
        timeout: float = 4.0,
    ) -> tuple[int, str] | None:
        if not self.token:
            return None

        bases = [self.api_base]
        if self.api_base != self._fallback_base:
            bases.append(self._fallback_base)

        for base in bases:
            url = f"{base}{path}"
            try:
                async with session.request(
                    method,
                    url,
                    headers=self._headers(),
                    json=json_body,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    text = await resp.text()
                    if resp.status < 500:
                        return resp.status, text
            except Exception as exc:  # noqa: BLE001
                logger.debug("HA-API-Anfrage %s fehlgeschlagen: %s", url, exc)
        return None

    async def fetch_metadata_index(
        self, session: aiohttp.ClientSession
    ) -> HAMetadataIndex:
        """Query /states and /template in parallel to build a rich device/area lookup index."""
        index = HAMetadataIndex()
        if not self.token:
            logger.debug("Kein SUPERVISOR_TOKEN gesetzt — überspringe HA-Metadatenabgleich.")
            return index

        states_res, template_res = await asyncio.gather(
            self._request(session, "GET", "/states", timeout=4.0),
            self._request(
                session,
                "POST",
                "/template",
                json_body={"template": _HA_METADATA_TEMPLATE},
                timeout=6.0,
            ),
            return_exceptions=True,
        )

        # Parse /states (and also index direct ip/mac attributes as fallback if template is empty)
        if isinstance(states_res, tuple) and states_res[0] == 200:
            try:
                states_list = json.loads(states_res[1])
                if isinstance(states_list, list):
                    for st in states_list:
                        eid = st.get("entity_id")
                        if not eid:
                            continue
                        index.states_by_entity[eid] = st
                        attrs = st.get("attributes") or {}
                        attr_mac = compact_mac(
                            str(attrs.get("mac") or attrs.get("mac_address") or "")
                        )
                        attr_ip_raw = str(
                            attrs.get("ip") or attrs.get("ip_address") or attrs.get("host") or ""
                        )
                        ip_m = _IPV4_RE.search(attr_ip_raw)
                        if attr_mac or ip_m:
                            st_match = HAMatch(
                                friendly_name=str(attrs.get("friendly_name") or "").strip(),
                                entity_id=eid,
                            )
                            if attr_mac:
                                index.by_mac[attr_mac] = _merge_matches(
                                    index.by_mac.get(attr_mac), st_match
                                )
                            if ip_m:
                                ip_val = ip_m.group(1)
                                index.by_ip[ip_val] = _merge_matches(
                                    index.by_ip.get(ip_val), st_match
                                )
            except json.JSONDecodeError as exc:
                logger.warning("Ungültiges JSON von HA /states: %s", exc)

        # Parse /template (authoritative Device & Area Registry metadata)
        if isinstance(template_res, tuple) and template_res[0] == 200:
            try:
                items = json.loads(template_res[1])
            except json.JSONDecodeError as exc:
                logger.warning("Ungültiges JSON von HA /template: %s", exc)
                items = []

            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    entity_id = item.get("entity_id") or None
                    name_by_user = str(item.get("name_by_user") or "").strip()
                    device_name = str(item.get("device_name") or "").strip()
                    friendly_name = str(item.get("friendly_name") or "").strip()
                    room = str(item.get("area") or "").strip()

                    match = HAMatch(
                        name_by_user=name_by_user,
                        device_name=device_name,
                        friendly_name=friendly_name,
                        room=room,
                        entity_id=entity_id,
                    )

                    # 1. Index by MAC addresses from device connections
                    for conn in item.get("connections") or []:
                        if isinstance(conn, list) and len(conn) >= 2:
                            c_mac = compact_mac(str(conn[1]))
                            if c_mac:
                                index.by_mac[c_mac] = _merge_matches(
                                    index.by_mac.get(c_mac), match
                                )
                                index.by_token[c_mac] = _merge_matches(
                                    index.by_token.get(c_mac), match
                                )

                    # 2. Index by entity MAC attribute (e.g., FRITZ!Box Tools device_tracker)
                    c_attr_mac = compact_mac(str(item.get("attr_mac") or ""))
                    if c_attr_mac:
                        index.by_mac[c_attr_mac] = _merge_matches(
                            index.by_mac.get(c_attr_mac), match
                        )
                        index.by_token[c_attr_mac] = _merge_matches(
                            index.by_token.get(c_attr_mac), match
                        )

                    # 3. Index by identifiers (Shelly, Fronius, eufy, Viessmann, FRITZ!Box)
                    for ident in item.get("identifiers") or []:
                        if isinstance(ident, list) and len(ident) >= 2:
                            raw_id = str(ident[1]).strip().lower()
                            if raw_id:
                                index.by_token[raw_id] = _merge_matches(
                                    index.by_token.get(raw_id), match
                                )
                                c_ident_mac = compact_mac(raw_id)
                                if c_ident_mac:
                                    index.by_mac[c_ident_mac] = _merge_matches(
                                        index.by_mac.get(c_ident_mac), match
                                    )
                                for m in _MAC_12_RE.findall(raw_id):
                                    c_sub = compact_mac(m)
                                    if c_sub:
                                        index.by_mac[c_sub] = _merge_matches(
                                            index.by_mac.get(c_sub), match
                                        )
                                ip_ident = _IPV4_RE.search(raw_id)
                                if ip_ident:
                                    ip_val = ip_ident.group(1)
                                    index.by_ip[ip_val] = _merge_matches(
                                        index.by_ip.get(ip_val), match
                                    )

                    # 4. Index by IP from configuration_url and entity IP attributes
                    for raw_ip_source in (
                        str(item.get("config_url") or ""),
                        str(item.get("attr_ip") or ""),
                    ):
                        ip_match = _IPV4_RE.search(raw_ip_source)
                        if ip_match:
                            ip_addr = ip_match.group(1)
                            index.by_ip[ip_addr] = _merge_matches(
                                index.by_ip.get(ip_addr), match
                            )

        logger.info(
            "HA-Metadaten geladen: %d States, %d MAC-Einträge, %d IP-Einträge.",
            len(index.states_by_entity),
            len(index.by_mac),
            len(index.by_ip),
        )
        return index

    async def toggle_entity(
        self,
        session: aiohttp.ClientSession,
        entity_id: str,
        *,
        on: bool | None = None,
    ) -> bool | None:
        """Toggle or turn on/off a Home Assistant entity via Supervisor Core API."""
        if not self.token or "." not in entity_id:
            return None

        domain = entity_id.split(".", 1)[0]
        service = "toggle" if on is None else ("turn_on" if on else "turn_off")
        res = await self._request(
            session,
            "POST",
            f"/services/{domain}/{service}",
            json_body={"entity_id": entity_id},
            timeout=4.0,
        )
        if not res or res[0] >= 400:
            return None

        state_res = await self._request(
            session, "GET", f"/states/{entity_id}", timeout=3.0
        )
        if state_res and state_res[0] == 200:
            try:
                data = json.loads(state_res[1])
                return str(data.get("state", "")).lower() == "on"
            except json.JSONDecodeError:
                pass
        return on

    async def fetch_cameras(
        self,
        session: aiohttp.ClientSession,
        *,
        timeout: float = 5.0,
    ) -> list[Device]:
        """Discover all Home Assistant camera.* entities (e.g. Google Nest Doorbell & Cam)."""
        if not self.token:
            return []

        raw_items: list[dict] = []
        template_res = await self._request(
            session,
            "POST",
            "/template",
            json_body={"template": _HA_CAMERAS_TEMPLATE},
            timeout=timeout,
        )
        if template_res and template_res[0] == 200:
            try:
                parsed = json.loads(template_res[1])
                if isinstance(parsed, list):
                    raw_items = [item for item in parsed if isinstance(item, dict)]
            except json.JSONDecodeError as exc:
                logger.warning("Ungültiges JSON von HA Kamera-Template: %s", exc)

        # Fallback to /states if template returned nothing
        if not raw_items:
            states_res = await self._request(session, "GET", "/states", timeout=timeout)
            if states_res and states_res[0] == 200:
                try:
                    states_list = json.loads(states_res[1])
                    if isinstance(states_list, list):
                        for st in states_list:
                            eid = str(st.get("entity_id") or "")
                            if not eid.startswith("camera."):
                                continue
                            attrs = st.get("attributes") or {}
                            raw_items.append(
                                {
                                    "entity_id": eid,
                                    "friendly_name": attrs.get("friendly_name", eid),
                                    "state": st.get("state", "unknown"),
                                    "area": "",
                                    "name_by_user": "",
                                    "device_name": "",
                                    "manufacturer": "",
                                    "model": "",
                                    "brand": attrs.get("brand") or "",
                                    "model_name": attrs.get("model_name") or "",
                                    "supported_features": attrs.get(
                                        "supported_features", 0
                                    ),
                                }
                            )
                except json.JSONDecodeError as exc:
                    logger.warning("Ungültiges JSON von HA /states (Kameras): %s", exc)

        cameras: list[Device] = []
        for item in raw_items:
            entity_id = str(item.get("entity_id") or "").strip()
            if not entity_id.startswith("camera."):
                continue

            name = (
                str(item.get("name_by_user") or "").strip()
                or str(item.get("friendly_name") or "").strip()
                or str(item.get("device_name") or "").strip()
                or entity_id.split(".", 1)[1].replace("_", " ").title()
            )
            vendor = (
                str(item.get("brand") or "").strip()
                or str(item.get("manufacturer") or "").strip()
                or "Home Assistant"
            )
            model = (
                str(item.get("model_name") or "").strip()
                or str(item.get("model") or "").strip()
                or "Kamera"
            )
            room = str(item.get("area") or "").strip() or infer_room_from_name(
                name, vendor=vendor, device_type="ha_camera"
            )
            state_str = str(item.get("state") or "").lower()
            online = state_str not in ("unavailable", "unknown")
            ha_device_id = str(item.get("device_id") or "").strip()

            cameras.append(
                Device(
                    id=entity_id,
                    ip="",
                    mac=None,
                    vendor=vendor,
                    type="ha_camera",
                    name=name,
                    room=room,
                    visible=True,
                    web_url=None,
                    ws_supported=True,
                    is_new=True,
                    model=model,
                    ha_entity_id=entity_id,
                    online=online,
                    extra={"ha_device_id": ha_device_id} if ha_device_id else {},
                )
            )

        if cameras:
            logger.info("HA-Kameras erkannt: %d (%s)", len(cameras), ", ".join(c.id for c in cameras))
        return cameras

    async def fetch_camera_snapshot(
        self,
        session: aiohttp.ClientSession,
        entity_id: str,
        *,
        timeout: float = 6.0,
    ) -> tuple[bytes, str] | None:
        """Fetch raw camera snapshot image bytes via Home Assistant camera_proxy."""
        if not self.token or not entity_id.startswith("camera."):
            return None

        bases = [self.api_base]
        if self.api_base != self._fallback_base:
            bases.append(self._fallback_base)

        headers = {"Authorization": f"Bearer {self.token}"}
        for base in bases:
            url = f"{base}/camera_proxy/{entity_id}"
            try:
                async with session.get(
                    url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        content_type = resp.headers.get("Content-Type", "image/jpeg")
                        return data, content_type
            except Exception as exc:  # noqa: BLE001
                logger.debug("Kamera-Snapshot %s fehlgeschlagen: %s", url, exc)
        return None

    async def fetch_image_entity(
        self,
        session: aiohttp.ClientSession,
        entity_id: str,
        *,
        timeout: float = 6.0,
    ) -> tuple[bytes, str] | None:
        """Fetch raw image bytes for a Home Assistant image.* entity (e.g. FRITZ!Box Guest Wi-Fi QR)."""
        if not self.token or not entity_id.startswith("image."):
            return None

        # Resolve fresh access_token via entity state so /api/image_proxy succeeds cleanly
        picture_path = f"/image_proxy/{entity_id}"
        st_res = await self._request(session, "GET", f"/states/{entity_id}", timeout=timeout)
        if st_res and st_res[0] == 200:
            try:
                st_json = json.loads(st_res[1])
                raw_pic = str((st_json.get("attributes") or {}).get("entity_picture") or "").strip()
                if raw_pic.startswith("/api/"):
                    picture_path = raw_pic[4:]  # strip leading "/api"
                elif raw_pic.startswith("/"):
                    picture_path = raw_pic
            except (TypeError, ValueError, json.JSONDecodeError):
                pass

        bases = [self.api_base]
        if self.api_base != self._fallback_base:
            bases.append(self._fallback_base)

        headers = {"Authorization": f"Bearer {self.token}"}
        for base in bases:
            url = f"{base}{picture_path}"
            try:
                async with session.get(
                    url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        content_type = resp.headers.get("Content-Type", "image/png")
                        return data, content_type
            except Exception as exc:  # noqa: BLE001
                logger.debug("HA-Bildabruf %s fehlgeschlagen: %s", url, exc)
        return None

    async def fetch_all_states(
        self,
        session: aiohttp.ClientSession,
        *,
        timeout: float = 5.0,
    ) -> list[dict[str, Any]]:
        """Fetch raw list of all Home Assistant entity states from /states."""
        if not self.enabled:
            return []
        res = await self._request(session, "GET", "/states", timeout=timeout)
        if not res or res[0] != 200:
            return []
        try:
            data = json.loads(res[1])
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    async def fetch_entity_areas(
        self,
        session: aiohttp.ClientSession,
        *,
        timeout: float = 5.0,
    ) -> dict[str, str]:
        """Fetch entity_id -> area_name mapping for climate/wallbox/powerstation entities."""
        if not self.enabled:
            return {}
        template = (
            "{% set ns = namespace(items=[]) %}"
            "{% for s in states %}"
            "{% if s.domain in ['climate','water_heater','select','switch','button'] %}"
            "{% set a = area_name(s.entity_id) or '' %}"
            "{% if a %}"
            "{% set ns.items = ns.items + [{'id': s.entity_id, 'a': a}] %}"
            "{% endif %}"
            "{% endif %}"
            "{% endfor %}"
            "{{ ns.items | tojson }}"
        )
        res = await self._request(
            session, "POST", "/template", json_body={"template": template}, timeout=timeout
        )
        if not res or res[0] != 200:
            return {}
        try:
            items = json.loads(res[1])
            if not isinstance(items, list):
                return {}
            return {
                str(it["id"]): str(it["a"]).strip()
                for it in items
                if isinstance(it, dict) and it.get("id") and it.get("a")
            }
        except json.JSONDecodeError:
            return {}

    async def get_device_id_for_entity(
        self,
        session: aiohttp.ClientSession,
        entity_id: str,
        *,
        timeout: float = 5.0,
    ) -> str | None:
        """Resolve Home Assistant's device_id for an entity_id via POST /template."""
        if not self.enabled or not entity_id:
            return None
        safe_eid = entity_id.replace("'", "").replace('"', "").strip()
        if not safe_eid:
            return None
        template = f"{{{{ device_id('{safe_eid}') or '' }}}}"
        res = await self._request(
            session, "POST", "/template", json_body={"template": template}, timeout=timeout
        )
        if not res or res[0] != 200:
            return None
        val = res[1].strip()
        return val if val and val.lower() not in ("none", "unknown", "unavailable") else None

    async def fetch_services(
        self,
        session: aiohttp.ClientSession,
        *,
        timeout: float = 5.0,
    ) -> dict[str, set[str]]:
        """Fetch available Home Assistant service names grouped by domain via GET /services."""
        if not self.enabled:
            return {}
        res = await self._request(session, "GET", "/services", timeout=timeout)
        if not res or res[0] != 200:
            return {}
        try:
            items = json.loads(res[1])
            if not isinstance(items, list):
                return {}
            out: dict[str, set[str]] = {}
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                dom = str(entry.get("domain") or "").strip()
                svcs = entry.get("services")
                if dom and isinstance(svcs, dict):
                    out[dom] = {str(k) for k in svcs.keys()}
            return out
        except json.JSONDecodeError:
            return {}

    async def call_service(
        self,
        session: aiohttp.ClientSession,
        domain: str,
        service: str,
        service_data: dict[str, Any],
        *,
        timeout: float = 5.0,
    ) -> bool:
        """Invoke any Home Assistant service (e.g. climate/set_temperature, button/press, select/select_option)."""
        if not self.enabled:
            return False
        res = await self._request(
            session,
            "POST",
            f"/services/{domain}/{service}",
            json_body=service_data,
            timeout=timeout,
        )
        if not res or res[0] not in (200, 201):
            logger.warning(
                "HA-Dienst %s.%s fehlgeschlagen (HTTP %s)",
                domain,
                service,
                res[0] if res else "keine Antwort",
            )
            return False
        return True

    async def fetch_external_host(
        self,
        session: aiohttp.ClientSession,
        *,
        timeout: float = 3.0,
    ) -> str | None:
        """Fetch and cache the Home Assistant external_url hostname via GET /config."""
        if not self.enabled:
            return None
        if self._external_host_checked:
            return self._cached_external_host
        self._external_host_checked = True
        res = await self._request(session, "GET", "/config", timeout=timeout)
        if not res or res[0] != 200:
            return None
        try:
            from urllib.parse import urlparse

            cfg = json.loads(res[1])
            if not isinstance(cfg, dict):
                return None
            ext_url = str(cfg.get("external_url") or "").strip()
            if ext_url:
                host = urlparse(ext_url).hostname
                if host:
                    self._cached_external_host = host
                    return host
        except Exception:  # noqa: BLE001
            return None
        return None

    async def fetch_vitocal_3d_avg_kwh(
        self,
        *,
        statistic_id: str = "sensor.e3_vitocal_16_vitocal_energie_heute",
        timeout: float = 5.0,
    ) -> float | None:
        """Fetch 3-day average daily Vitocal kWh from HA recorder long-term statistics (cached 3h)."""
        if not self.enabled:
            return None
        import time
        from datetime import datetime, timedelta, timezone

        now_m = time.monotonic()
        if self._vitocal_avg_ts > 0 and (now_m - self._vitocal_avg_ts) < 10800.0:
            return self._cached_vitocal_avg_kwh
        self._vitocal_avg_ts = now_m

        import websockets

        now_utc = datetime.now(timezone.utc)
        start_utc = now_utc - timedelta(days=5)
        for ws_url in supervisor_ws_urls(self.api_base):
            try:
                async with websockets.connect(
                    ws_url, open_timeout=timeout, close_timeout=2.0
                ) as ws:
                    first = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if first.get("type") != "auth_required":
                        continue
                    await ws.send(json.dumps({"type": "auth", "access_token": self.token}))
                    auth_res = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if auth_res.get("type") != "auth_ok":
                        continue
                    await ws.send(
                        json.dumps(
                            {
                                "id": 1,
                                "type": "recorder/statistics_during_period",
                                "start_time": start_utc.isoformat(),
                                "end_time": now_utc.isoformat(),
                                "statistic_ids": [statistic_id],
                                "period": "day",
                                "types": ["change"],
                            }
                        )
                    )
                    reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if reply.get("success") is False:
                        continue
                    rows = (reply.get("result") or {}).get(statistic_id) or []
                    # Exclude incomplete current UTC day if present; average last 3 full days
                    today_iso = now_utc.strftime("%Y-%m-%d")
                    vals: list[float] = []
                    for row in rows:
                        start_ms = row.get("start")
                        chg = row.get("change")
                        if chg is None or not isinstance(chg, (int, float)) or chg < 0:
                            continue
                        if isinstance(start_ms, (int, float)):
                            d_str = datetime.fromtimestamp(
                                start_ms / 1000.0, tz=timezone.utc
                            ).strftime("%Y-%m-%d")
                            if d_str == today_iso:
                                continue
                        vals.append(float(chg))
                    if vals:
                        recent = vals[-3:]
                        avg = round(sum(recent) / len(recent), 1)
                        self._cached_vitocal_avg_kwh = avg
                        return avg
                    return self._cached_vitocal_avg_kwh
            except Exception:  # noqa: BLE001
                continue
        return self._cached_vitocal_avg_kwh

    async def fetch_statistics(
        self,
        statistic_ids: list[str],
        *,
        start: "datetime",
        end: "datetime",
        period: str = "hour",
        types: list[str] | None = None,
        timeout: float = 8.0,
    ) -> dict[str, list[dict]] | None:
        """Generic ``recorder/statistics_during_period`` query via HA WebSocket (None on failure)."""
        if not self.enabled or not statistic_ids:
            return None
        import websockets

        for ws_url in supervisor_ws_urls(self.api_base):
            try:
                async with websockets.connect(
                    ws_url, open_timeout=timeout, close_timeout=2.0, max_size=16 * 1024 * 1024
                ) as ws:
                    first = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if first.get("type") != "auth_required":
                        continue
                    await ws.send(json.dumps({"type": "auth", "access_token": self.token}))
                    auth_res = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if auth_res.get("type") != "auth_ok":
                        continue
                    await ws.send(
                        json.dumps(
                            {
                                "id": 1,
                                "type": "recorder/statistics_during_period",
                                "start_time": start.isoformat(),
                                "end_time": end.isoformat(),
                                "statistic_ids": list(statistic_ids),
                                "period": period,
                                "types": list(types or ["mean", "min", "max", "change"]),
                            }
                        )
                    )
                    while True:
                        reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                        if reply.get("id") == 1:
                            break
                    if reply.get("success") is False:
                        continue
                    res = reply.get("result") or {}
                    return {k: v for k, v in res.items() if isinstance(v, list)}
            except Exception as exc:  # noqa: BLE001
                logger.debug("Recorder-Statistik über %s fehlgeschlagen: %s", ws_url, exc)
                continue
        return None

    async def fetch_vicare_entry_id(self, *, timeout: float = 5.0) -> str | None:
        """Discover and cache the Home Assistant config_entry_id for the ViCare integration."""
        if not self.enabled:
            return None
        if self._cached_vicare_entry_id:
            return self._cached_vicare_entry_id

        import websockets

        for ws_url in supervisor_ws_urls(self.api_base):
            try:
                async with websockets.connect(
                    ws_url, open_timeout=timeout, close_timeout=2.0
                ) as ws:
                    first = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if first.get("type") != "auth_required":
                        continue
                    await ws.send(json.dumps({"type": "auth", "access_token": self.token}))
                    auth_res = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if auth_res.get("type") != "auth_ok":
                        continue
                    await ws.send(
                        json.dumps({"id": 1, "type": "config_entries/get", "domain": "vicare"})
                    )
                    reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if reply.get("success") is False:
                        continue
                    entries = reply.get("result") or []
                    if isinstance(entries, list):
                        for entry in entries:
                            if not isinstance(entry, dict):
                                continue
                            if str(entry.get("domain") or "").lower() == "vicare":
                                eid = str(entry.get("entry_id") or "").strip()
                                if eid:
                                    self._cached_vicare_entry_id = eid
                                    return eid
            except Exception as exc:  # noqa: BLE001
                logger.debug("ViCare config_entry Ermittlung über %s fehlgeschlagen: %s", ws_url, exc)
                continue
        return None

    async def fetch_vicare_diagnostics(
        self,
        session: aiohttp.ClientSession,
        entry_id: str | None = None,
        *,
        timeout: float = 8.0,
    ) -> dict[str, Any] | None:
        """Fetch ViCare config-entry diagnostics JSON from Home Assistant Core API."""
        if not self.enabled:
            return None
        resolved_id = (entry_id or "").strip() or await self.fetch_vicare_entry_id(timeout=5.0)
        if not resolved_id:
            return None
        res = await self._request(
            session,
            "GET",
            f"/diagnostics/config_entry/{resolved_id}",
            timeout=timeout,
        )
        if not res or res[0] != 200:
            logger.debug(
                "ViCare Diagnostics Abruf fehlgeschlagen (HTTP %s)",
                res[0] if res else "keine Antwort",
            )
            return None
        try:
            data = json.loads(res[1])
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError as exc:
            logger.warning("Ungültiges JSON von ViCare Diagnostics: %s", exc)
            return None

    async def publish_sensor_state(
        self,
        session: aiohttp.ClientSession,
        entity_id: str,
        state: Any,
        attributes: dict[str, Any],
        *,
        timeout: float = 5.0,
    ) -> bool:
        """Create or update a sensor state in Home Assistant via POST /states/{entity_id}."""
        if not self.enabled or not entity_id:
            return False
        res = await self._request(
            session,
            "POST",
            f"/states/{entity_id}",
            json_body={"state": str(state), "attributes": attributes},
            timeout=timeout,
        )
        if not res or res[0] not in (200, 201):
            logger.debug(
                "HA-State %s konnte nicht veröffentlicht werden (HTTP %s)",
                entity_id,
                res[0] if res else "keine Antwort",
            )
            return False
        return True

    async def ws_batch(
        self,
        commands: list[dict[str, Any]],
        *,
        timeout: float = 8.0,
    ) -> list[Any] | None:
        """Execute one or more Home Assistant WebSocket commands over a single connection.

        Returns a list of `result` payloads (or `None` per failed command) aligned with
        `commands`, or `None` if no WebSocket connection could be established.
        """
        if not self.enabled or not commands:
            return None
        import websockets

        for ws_url in supervisor_ws_urls(self.api_base):
            try:
                async with websockets.connect(
                    ws_url, open_timeout=timeout, close_timeout=2.0, max_size=16 * 1024 * 1024
                ) as ws:
                    first = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if first.get("type") != "auth_required":
                        continue
                    await ws.send(json.dumps({"type": "auth", "access_token": self.token}))
                    auth_res = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                    if auth_res.get("type") != "auth_ok":
                        continue

                    pending_ids: dict[int, int] = {}
                    for idx, cmd in enumerate(commands):
                        req_id = idx + 1
                        pending_ids[req_id] = idx
                        msg = dict(cmd)
                        msg["id"] = req_id
                        await ws.send(json.dumps(msg))

                    results: list[Any] = [None] * len(commands)
                    remaining = set(pending_ids.keys())
                    while remaining:
                        reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                        rid = reply.get("id")
                        if rid in remaining:
                            remaining.discard(rid)
                            if reply.get("success") is not False:
                                results[pending_ids[rid]] = reply.get("result")
                    return results
            except Exception as exc:  # noqa: BLE001
                logger.debug("HA WebSocket-Batch über %s fehlgeschlagen: %s", ws_url, exc)
                continue
        return None

    async def ws_call(
        self,
        msg_type: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 8.0,
    ) -> Any | None:
        """Execute a single Home Assistant WebSocket command and return its result."""
        cmd = dict(payload or {})
        cmd["type"] = msg_type
        res = await self.ws_batch([cmd], timeout=timeout)
        if not res:
            return None
        return res[0]





