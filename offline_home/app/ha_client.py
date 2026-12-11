"""Home Assistant Supervisor Core API client for room/name enrichment and ha_entity control."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

import aiohttp

from .vendors import normalize_mac

logger = logging.getLogger(__name__)

# Jinja2 template evaluated via POST /core/api/template to retrieve area names,
# user device names, MAC connections, identifiers, and configuration URLs.
_HA_METADATA_TEMPLATE = """{%- set ns = namespace(items=[]) -%}
{%- for st in states -%}
  {%- set did = device_id(st.entity_id) -%}
  {%- set area = area_name(st.entity_id) -%}
  {%- if did or area -%}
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
      "device_name": (device_attr(did, "name_by_user") or device_attr(did, "name") or "") if did else "",
      "config_url": (device_attr(did, "configuration_url") or "") if did else "",
      "connections": conns.list,
      "identifiers": idents.list
    }] -%}
  {%- endif -%}
{%- endfor -%}
{{ ns.items | to_json }}"""

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_MAC_12_RE = re.compile(r"([0-9a-fA-F]{12})")


@dataclass
class HAMatch:
    """Matched Home Assistant metadata for a discovered local device."""

    name: str = ""
    room: str = ""
    entity_id: str | None = None


@dataclass
class HAMetadataIndex:
    """Lookup index built from Home Assistant states + template metadata."""

    by_mac: dict[str, HAMatch] = field(default_factory=dict)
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
        norm = normalize_mac(mac)
        if norm and norm in self.by_mac:
            return self.by_mac[norm]
        if ip and ip in self.by_ip:
            return self.by_ip[ip]
        if shelly_id:
            token = shelly_id.lower().strip()
            if token in self.by_token:
                return self.by_token[token]
            # Also try the hex suffix (often MAC)
            compact = re.sub(r"[^0-9a-f]", "", token)
            if len(compact) >= 6:
                suffix = compact[-12:] if len(compact) >= 12 else compact[-6:]
                if suffix in self.by_token:
                    return self.by_token[suffix]
        return None


def _pick_better_match(current: HAMatch | None, candidate: HAMatch) -> HAMatch:
    """Prefer matches that have a room and a switch/light entity_id."""
    if current is None:
        return candidate

    def score(m: HAMatch) -> tuple[int, int, int]:
        has_room = 1 if m.room else 0
        has_name = 1 if m.name else 0
        is_ctrl = (
            1
            if m.entity_id
            and m.entity_id.split(".", 1)[0] in ("switch", "light", "cover", "fan")
            else 0
        )
        return (has_room, is_ctrl, has_name)

    if score(candidate) > score(current):
        return HAMatch(
            name=candidate.name or current.name,
            room=candidate.room or current.room,
            entity_id=candidate.entity_id or current.entity_id,
        )
    return HAMatch(
        name=current.name or candidate.name,
        room=current.room or candidate.room,
        entity_id=current.entity_id or candidate.entity_id,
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
        """Query /states and /template in parallel to build a rich room & name lookup index."""
        index = HAMetadataIndex()
        if not self.token:
            logger.debug("Kein SUPERVISOR_TOKEN gesetzt — überspringe HA-Metadatenabgleich.")
            return index

        import asyncio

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

        # Parse /states
        if isinstance(states_res, tuple) and states_res[0] == 200:
            try:
                states_list = json.loads(states_res[1])
                if isinstance(states_list, list):
                    for st in states_list:
                        eid = st.get("entity_id")
                        if eid:
                            index.states_by_entity[eid] = st
            except json.JSONDecodeError as exc:
                logger.warning("Ungültiges JSON von HA /states: %s", exc)

        # Parse /template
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
                    device_name = str(item.get("device_name") or "").strip()
                    friendly_name = str(item.get("friendly_name") or "").strip()
                    room = str(item.get("area") or "").strip()
                    best_name = device_name or friendly_name

                    match = HAMatch(
                        name=best_name,
                        room=room,
                        entity_id=entity_id,
                    )

                    # Index by MAC addresses from connections
                    for conn in item.get("connections") or []:
                        if isinstance(conn, list) and len(conn) >= 2:
                            norm = normalize_mac(str(conn[1]))
                            if norm:
                                index.by_mac[norm] = _pick_better_match(
                                    index.by_mac.get(norm), match
                                )
                                compact = norm.replace(":", "")
                                index.by_token[compact] = _pick_better_match(
                                    index.by_token.get(compact), match
                                )

                    # Index by identifiers (Shelly / Fronius / etc. often put MAC or device ID here)
                    for ident in item.get("identifiers") or []:
                        if isinstance(ident, list) and len(ident) >= 2:
                            raw_id = str(ident[1]).strip().lower()
                            if raw_id:
                                index.by_token[raw_id] = _pick_better_match(
                                    index.by_token.get(raw_id), match
                                )
                                norm = normalize_mac(raw_id)
                                if norm:
                                    index.by_mac[norm] = _pick_better_match(
                                        index.by_mac.get(norm), match
                                    )
                                for m in _MAC_12_RE.findall(raw_id):
                                    norm_sub = normalize_mac(m)
                                    if norm_sub:
                                        index.by_mac[norm_sub] = _pick_better_match(
                                            index.by_mac.get(norm_sub), match
                                        )

                    # Index by IP from configuration_url
                    config_url = str(item.get("config_url") or "")
                    ip_match = _IPV4_RE.search(config_url)
                    if ip_match:
                        ip_addr = ip_match.group(1)
                        index.by_ip[ip_addr] = _pick_better_match(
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

        # Fetch updated state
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
