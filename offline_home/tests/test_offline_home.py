"""Automated tests for Offline Home Control backend, scanner, controllers, and API."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from aiohttp import web
from fastapi.testclient import TestClient

from app.config import AppSettings
from app.controllers import (
    extract_shelly_gen1_telemetry,
    extract_shelly_gen2_telemetry,
)
from app.ha_client import HAMetadataIndex, HomeAssistantClient
from app.main import create_app
from app.scanner import _derive_default_name, _ProbeResult, scan_network
from app.storage import Device, DeviceStore, DeviceUpdate
from app.vendors import lookup_vendor, normalize_mac, read_arp_table


def test_normalize_mac_and_vendor_lookup(tmp_path: Path) -> None:
    assert normalize_mac("C8-2E-18-AA-BB-CC") == "c8:2e:18:aa:bb:cc"
    assert normalize_mac("0003AC112233") == "00:03:ac:11:22:33"
    assert normalize_mac("00:00:00:00:00:00") is None
    assert normalize_mac("invalid") is None

    assert lookup_vendor("00:03:ac:11:22:33") == "Fronius"
    assert lookup_vendor("dc:a6:32:aa:bb:cc") == "Raspberry Pi"
    assert lookup_vendor("3c:a6:2f:11:22:33") == "AVM"
    assert lookup_vendor("98:8e:79:11:22:33") == "eufy"
    assert lookup_vendor("f4:e1:1e:11:22:33") == "Bambu Lab"
    assert lookup_vendor("00:0e:8e:11:22:33") == "Viessmann"
    assert lookup_vendor("c8:2e:18:aa:bb:cc") == "Shelly"
    assert lookup_vendor("3c:61:05:11:22:33") == "Espressif / Shelly"
    assert lookup_vendor("aa:bb:cc:dd:ee:ff", page_title="FRITZ!Box 7590") == "AVM"

    arp_file = tmp_path / "arp"
    arp_file.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.178.1    0x1         0x2         3c:a6:2f:11:22:33     *        eth0\n"
        "192.168.178.20   0x1         0x0         00:00:00:00:00:00     *        eth0\n"
        "192.168.178.50   0x1         0x2         00:03:ac:44:55:66     *        eth0\n",
        encoding="utf-8",
    )
    parsed = read_arp_table(arp_file)
    assert parsed == {
        "192.168.178.1": "3c:a6:2f:11:22:33",
        "192.168.178.50": "00:03:ac:44:55:66",
    }


def test_shelly_telemetry_extractors() -> None:
    gen2_payload = {
        "switch:0": {"output": True, "apower": 42.36},
    }
    assert extract_shelly_gen2_telemetry(gen2_payload) == (True, 42.4)

    gen2_meter = {"pm1:0": {"apower": 125.14}}
    assert extract_shelly_gen2_telemetry(gen2_meter) == (None, 125.1)

    gen1_payload = {
        "relays": [{"ison": True}],
        "meters": [{"power": 18.74}],
    }
    assert extract_shelly_gen1_telemetry(gen1_payload) == (True, 18.7)


@pytest.mark.asyncio
async def test_storage_merge_preserves_user_edits(tmp_path: Path) -> None:
    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()

    initial = [
        Device(
            id="c8:2e:18:aa:bb:cc",
            ip="192.168.178.40",
            mac="c8:2e:18:aa:bb:cc",
            vendor="Shelly",
            type="shelly_gen2",
            name="Shelly Plus 1PM (40)",
            room="",
            visible=True,
            web_url="http://192.168.178.40",
            ws_supported=True,
        )
    ]
    devices, found, new_count = await store.merge_scan_results(initial)
    assert found == 1
    assert new_count == 1
    assert devices[0].is_new is True

    # User renames, sets room, and hides device
    updated = await store.update_device(
        "c8:2e:18:aa:bb:cc",
        DeviceUpdate(name="Stehlampe Sofa", room="Wohnzimmer", visible=False),
    )
    assert updated is not None
    assert updated.name == "Stehlampe Sofa"
    assert updated.room == "Wohnzimmer"
    assert updated.visible is False
    assert updated.is_new is False

    # Re-scan finds same MAC with a new IP and different default name/room
    rescan = [
        Device(
            id="c8:2e:18:aa:bb:cc",
            ip="192.168.178.99",
            mac="c8:2e:18:aa:bb:cc",
            vendor="Shelly",
            type="shelly_gen2",
            name="Shelly Default Name",
            room="Küche",
            visible=True,
            web_url="http://192.168.178.99",
            ws_supported=True,
            firmware="1.4.4",
        ),
        Device(
            id="00:03:ac:11:22:33",
            ip="192.168.178.55",
            mac="00:03:ac:11:22:33",
            vendor="Fronius",
            type="fronius",
            name="Fronius Symo",
            room="Technikraum",
            visible=True,
            web_url="http://192.168.178.55",
            ws_supported=False,
        ),
    ]
    merged, found2, new_count2 = await store.merge_scan_results(rescan)
    assert found2 == 2
    assert new_count2 == 1

    shelly = next(d for d in merged if d.id == "c8:2e:18:aa:bb:cc")
    assert shelly.ip == "192.168.178.99"  # Technical field updated
    assert shelly.firmware == "1.4.4"
    assert shelly.name == "Stehlampe Sofa"  # Preserved!
    assert shelly.room == "Wohnzimmer"  # Preserved!
    assert shelly.visible is False  # Preserved!
    assert shelly.is_new is False

    fronius = next(d for d in merged if d.id == "00:03:ac:11:22:33")
    assert fronius.is_new is True
    assert fronius.room == "Technikraum"

    # Reload from disk to verify atomic persistence
    reloaded = DeviceStore(tmp_path / "devices.json")
    reloaded.load_sync()
    persisted = await reloaded.get_device("c8:2e:18:aa:bb:cc")
    assert persisted is not None
    assert persisted.name == "Stehlampe Sofa"
    assert persisted.visible is False


@pytest.mark.asyncio
async def test_ha_client_enrichment_mock() -> None:
    async def handle_states(_request: web.Request) -> web.Response:
        return web.json_response(
            [
                {
                    "entity_id": "switch.kaffeemaschine",
                    "state": "on",
                    "attributes": {"friendly_name": "Kaffeemaschine"},
                }
            ]
        )

    async def handle_template(_request: web.Request) -> web.Response:
        payload = [
            {
                "entity_id": "switch.kaffeemaschine",
                "domain": "switch",
                "friendly_name": "Kaffeemaschine",
                "state": "on",
                "area": "Küche",
                "device_name": "Kaffeemaschine Shelly",
                "config_url": "http://192.168.178.42",
                "connections": [["mac", "c8:2e:18:11:22:33"]],
                "identifiers": [["shelly", "C82E18112233"]],
            }
        ]
        return web.Response(text=json.dumps(payload), content_type="text/plain")

    mock_app = web.Application()
    mock_app.router.add_get("/core/api/states", handle_states)
    mock_app.router.add_post("/core/api/template", handle_template)

    runner = web.AppRunner(mock_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        client = HomeAssistantClient(
            token="test-supervisor-token",
            api_base=f"http://127.0.0.1:{port}/core/api",
        )
        async with aiohttp.ClientSession() as session:
            index = await client.fetch_metadata_index(session)
        match = index.match(mac="C8:2E:18:11:22:33")
        assert match is not None
        assert match.name == "Kaffeemaschine Shelly"
        assert match.room == "Küche"
        assert match.entity_id == "switch.kaffeemaschine"
    finally:
        await runner.cleanup()


def test_fastapi_rest_and_websocket_flow(tmp_path: Path) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)

    fake_scan_devices = [
        Device(
            id="c8:2e:18:aa:bb:cc",
            ip="192.168.178.41",
            mac="c8:2e:18:aa:bb:cc",
            vendor="Shelly",
            type="shelly_gen2",
            name="Schreibtischlampe",
            room="Büro",
            visible=True,
            web_url="http://192.168.178.41",
            ws_supported=True,
            is_new=True,
            is_on=False,
            power_w=0.0,
            model="SNSW-001P16EU",
            firmware="1.4.4",
            gen=2,
        ),
        Device(
            id="00:03:ac:11:22:33",
            ip="192.168.178.50",
            mac="00:03:ac:11:22:33",
            vendor="Fronius",
            type="fronius",
            name="Fronius Symo",
            room="Technikraum",
            visible=True,
            web_url="http://192.168.178.50",
            ws_supported=False,
            is_new=True,
            power_w=3420.5,
        ),
    ]

    with TestClient(app) as client:
        # Health & static frontend
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "./static/styles.css" in index_resp.text
        assert "./static/app.js" in index_resp.text
        assert "fonts.googleapis.com" not in index_resp.text
        assert "cdn." not in index_resp.text

        # Trigger mocked scan
        with patch("app.main.scan_network", new=AsyncMock(return_value=fake_scan_devices)):
            scan_resp = client.post("/api/scan")
            assert scan_resp.status_code == 200
            body = scan_resp.json()
            assert body["found_count"] == 2
            assert body["new_count"] == 2
            assert len(body["devices"]) == 2
            assert set(body["rooms"]) == {"Büro", "Technikraum"}

        # Edit device (rename, change room, hide)
        put_resp = client.put(
            "/api/devices/c8:2e:18:aa:bb:cc",
            json={"name": "Büro Monitor", "room": "Arbeitszimmer", "visible": True},
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["device"]["name"] == "Büro Monitor"
        assert put_resp.json()["device"]["room"] == "Arbeitszimmer"
        assert put_resp.json()["device"]["is_new"] is False

        # Mocked toggle endpoint
        toggled_device = fake_scan_devices[0].model_copy(
            update={"name": "Büro Monitor", "room": "Arbeitszimmer", "is_on": True, "power_w": 38.2}
        )
        with patch.object(
            app.state.runtime.controllers,
            "toggle_device",
            new=AsyncMock(return_value=toggled_device),
        ):
            toggle_resp = client.post("/api/devices/c8:2e:18:aa:bb:cc/toggle", json={})
            assert toggle_resp.status_code == 200
            assert toggle_resp.json()["device"]["is_on"] is True

        # WebSocket /ws receives initial snapshot & responds to ping
        with client.websocket_connect("/ws") as ws:
            init_msg = json.loads(ws.receive_text())
            assert init_msg["type"] == "init"
            assert len(init_msg["devices"]) == 2

            ws.send_text(json.dumps({"action": "ping"}))
            pong_msg = json.loads(ws.receive_text())
            assert pong_msg["type"] == "pong"

        # Mark all seen
        seen_resp = client.post("/api/devices/mark-seen")
        assert seen_resp.status_code == 200
        assert all(not d["is_new"] for d in seen_resp.json()["devices"])

        # Delete device
        del_resp = client.delete("/api/devices/00:03:ac:11:22:33")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True
        remaining = client.get("/api/devices").json()["devices"]
        assert len(remaining) == 1


@pytest.mark.asyncio
async def test_shelly_gen1_http_poll_and_toggle(tmp_path: Path) -> None:
    relay_state = {"ison": False, "power": 0.0}

    async def handle_status(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "relays": [{"ison": relay_state["ison"]}],
                "meters": [{"power": relay_state["power"]}],
            }
        )

    async def handle_relay(request: web.Request) -> web.Response:
        turn = request.query.get("turn", "toggle")
        if turn == "on":
            relay_state["ison"] = True
        elif turn == "off":
            relay_state["ison"] = False
        else:
            relay_state["ison"] = not relay_state["ison"]
        relay_state["power"] = 55.4 if relay_state["ison"] else 0.0
        return web.json_response({"ison": relay_state["ison"]})

    mock_app = web.Application()
    mock_app.router.add_get("/status", handle_status)
    mock_app.router.add_get("/relay/0", handle_relay)

    runner = web.AppRunner(mock_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    from app.controllers import ClientWSManager, DeviceControllerManager

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    dev = Device(
        id="3c:61:05:aa:bb:cc",
        ip=f"127.0.0.1:{port}",
        mac="3c:61:05:aa:bb:cc",
        vendor="Shelly",
        type="shelly_gen1",
        name="Flurlicht",
        room="Flur",
        visible=True,
        web_url=f"http://127.0.0.1:{port}",
        ws_supported=False,
    )
    await store.merge_scan_results([dev])

    mgr = DeviceControllerManager(
        store=store,
        ws_bridge=ClientWSManager(),
        ha_client=HomeAssistantClient(None),
        gen1_poll_interval=60,
        fronius_poll_interval=60,
    )
    await mgr.start()
    try:
        toggled = await mgr.toggle_device(dev)
        assert toggled.is_on is True
        await mgr._poll_single_gen1(dev)
        persisted = await store.get_device(dev.id)
        assert persisted is not None
        assert persisted.is_on is True
        assert persisted.power_w == 55.4
    finally:
        await mgr.stop()
        await runner.cleanup()


@pytest.mark.asyncio
async def test_shelly_gen2_websocket_live_and_toggle(tmp_path: Path) -> None:
    import websockets

    state_box = {"output": False, "apower": 0.0}

    async def shelly_ws_handler(websocket) -> None:
        async for raw in websocket:
            msg = json.loads(raw)
            method = msg.get("method")
            req_id = msg.get("id")
            if method == "Shelly.GetStatus":
                await websocket.send(
                    json.dumps(
                        {
                            "id": req_id,
                            "src": "shellyplus1pm",
                            "result": {
                                "switch:0": {
                                    "output": state_box["output"],
                                    "apower": state_box["apower"],
                                }
                            },
                        }
                    )
                )
            elif method == "Switch.Toggle":
                was_on = state_box["output"]
                state_box["output"] = not was_on
                state_box["apower"] = 112.5 if state_box["output"] else 0.0
                await websocket.send(
                    json.dumps(
                        {
                            "id": req_id,
                            "src": "shellyplus1pm",
                            "result": {"was_on": was_on},
                        }
                    )
                )
                await websocket.send(
                    json.dumps(
                        {
                            "src": "shellyplus1pm",
                            "method": "NotifyStatus",
                            "params": {
                                "switch:0": {
                                    "output": state_box["output"],
                                    "apower": state_box["apower"],
                                }
                            },
                        }
                    )
                )

    server = await websockets.serve(shelly_ws_handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    from app.controllers import ClientWSManager, DeviceControllerManager

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    dev = Device(
        id="c8:2e:18:de:ad:be",
        ip=f"127.0.0.1:{port}",
        mac="c8:2e:18:de:ad:be",
        vendor="Shelly",
        type="shelly_gen2",
        name="Wohnzimmer TV",
        room="Wohnzimmer",
        visible=True,
        web_url=f"http://127.0.0.1:{port}",
        ws_supported=True,
    )
    await store.merge_scan_results([dev])

    mgr = DeviceControllerManager(
        store=store,
        ws_bridge=ClientWSManager(),
        ha_client=HomeAssistantClient(None),
        gen1_poll_interval=60,
        fronius_poll_interval=60,
    )
    await mgr.start()
    try:
        # Wait briefly for WS handshake & initial Shelly.GetStatus
        for _ in range(30):
            cur = await store.get_device(dev.id)
            if cur and cur.is_on is False:
                break
            await asyncio.sleep(0.05)

        cur = await store.get_device(dev.id)
        assert cur is not None
        assert cur.is_on is False

        # Toggle via live WebSocket RPC
        toggled = await mgr.toggle_device(cur)
        assert toggled.is_on is True

        # Wait for NotifyStatus power update
        for _ in range(30):
            cur = await store.get_device(dev.id)
            if cur and cur.power_w == 112.5:
                break
            await asyncio.sleep(0.05)

        assert cur is not None
        assert cur.power_w == 112.5
    finally:
        await mgr.stop()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_shelly_local_name_probes() -> None:
    from app.scanner import probe_shelly_gen1_name, probe_shelly_gen2_name

    async def handle_settings(_request: web.Request) -> web.Response:
        return web.json_response({"name": "Flur Deckenlampe", "relays": [{"name": "Relay 0"}]})

    async def handle_sys_get_config(_request: web.Request) -> web.Response:
        return web.json_response({"device": {"name": "Kaffeemaschine Küche", "mac": "C82E18AABBCC"}})

    mock_app = web.Application()
    mock_app.router.add_get("/settings", handle_settings)
    mock_app.router.add_get("/rpc/Sys.GetConfig", handle_sys_get_config)

    runner = web.AppRunner(mock_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        async with aiohttp.ClientSession() as session:
            gen1_name = await probe_shelly_gen1_name(session, f"127.0.0.1:{port}", 1.2)
            gen2_name = await probe_shelly_gen2_name(session, f"127.0.0.1:{port}", 1.2)
        assert gen1_name == "Flur Deckenlampe"
        assert gen2_name == "Kaffeemaschine Küche"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_fritzbox_udp_ptr_reverse_dns() -> None:
    import struct
    from app.dns_lookup import clean_fritz_hostname, reverse_dns_lookup

    assert clean_fritz_hostname("Bambu-P1S.fritz.box.") == "Bambu-P1S"
    assert clean_fritz_hostname("fritz.box") == "FRITZ!Box"
    assert clean_fritz_hostname("PC-192-168-178-42.fritz.box") is None

    def encode_name(name: str) -> bytes:
        return b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.split(".")) + b"\x00"

    class MockDNSServer(asyncio.DatagramProtocol):
        def connection_made(self, transport) -> None:
            self.transport = transport

        def datagram_received(self, data: bytes, addr) -> None:
            tx_id = struct.unpack("!H", data[:2])[0]
            # Echo question + PTR answer pointing to "Viessmann-Heizung.fritz.box"
            header = struct.pack("!HHHHHH", tx_id, 0x8180, 1, 1, 0, 0)
            question = data[12:]
            rdata = encode_name("Viessmann-Heizung.fritz.box")
            # Compression pointer 0xC00C to question name, TYPE=12 (PTR), CLASS=1 (IN)
            answer = struct.pack("!HHHIH", 0xC00C, 12, 1, 60, len(rdata)) + rdata
            self.transport.sendto(header + question + answer, addr)

    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        MockDNSServer, local_addr=("127.0.0.1", 0)
    )
    dns_port = transport.get_extra_info("sockname")[1]
    try:
        resolved = await reverse_dns_lookup(
            "192.168.178.77",
            dns_server="127.0.0.1",
            dns_port=dns_port,
            timeout=1.0,
        )
        assert resolved == "Viessmann-Heizung"
    finally:
        transport.close()


def test_resync_names_endpoint_updates_defaults_and_preserves_custom(tmp_path: Path) -> None:
    from app.storage import is_default_device_name

    assert is_default_device_name("Shelly Plus 1PM (41)") is True
    assert is_default_device_name("Netzwerkgerät 192.168.178.77") is True
    assert is_default_device_name("Webui") is True
    assert is_default_device_name("Web-UI") is True
    assert is_default_device_name("Stehlampe Sofa") is False

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)

    seeded = [
        Device(
            id="c8:2e:18:11:11:11",
            ip="192.168.178.41",
            mac="c8:2e:18:11:11:11",
            vendor="Shelly",
            type="shelly_gen2",
            name="Shelly Plus 1PM (41)",
            room="",
            visible=True,
            web_url="http://192.168.178.41",
            ws_supported=True,
        ),
        Device(
            id="00:0e:8e:22:22:22",
            ip="192.168.178.77",
            mac="00:0e:8e:22:22:22",
            vendor="Viessmann",
            type="http_web",
            name="Netzwerkgerät 192.168.178.77",
            room="",
            visible=True,
            web_url="http://192.168.178.77",
            ws_supported=False,
        ),
        Device(
            id="f4:e1:1e:33:33:33",
            ip="192.168.178.68",
            mac="f4:e1:1e:33:33:33",
            vendor="Bambu Lab",
            type="http_web",
            name="Webui",
            room="",
            visible=True,
            web_url="http://192.168.178.68",
            ws_supported=False,
        ),
        Device(
            id="c8:2e:18:44:44:44",
            ip="192.168.178.44",
            mac="c8:2e:18:44:44:44",
            vendor="Shelly",
            type="shelly_gen2",
            name="Shelly Manuell",
            room="Garten",
            visible=True,
            web_url="http://192.168.178.44",
            ws_supported=True,
            user_customized={"name": True, "room": True, "visible": False},
        ),
    ]

    mock_enrichments = {
        "c8:2e:18:11:11:11": {
            "name": "Kaffeemaschine",
            "room": "Küche",
            "mac": "c8:2e:18:11:11:11",
            "vendor": "Shelly",
            "ha_entity_id": "switch.kaffeemaschine",
        },
        "00:0e:8e:22:22:22": {
            "name": "Viessmann Wärmepumpe",
            "room": "Technikraum",
            "mac": "00:0e:8e:22:22:22",
            "vendor": "Viessmann",
            "ha_entity_id": "climate.viessmann",
        },
        "f4:e1:1e:33:33:33": {
            "name": "Bambu-P1S",
            "room": "Büro",
            "mac": "f4:e1:1e:33:33:33",
            "vendor": "Bambu Lab",
            "ha_entity_id": None,
        },
        "c8:2e:18:44:44:44": {
            "name": "Sollte Nicht Überschrieben Werden",
            "room": "Flur",
            "mac": "c8:2e:18:44:44:44",
            "vendor": "Shelly",
            "ha_entity_id": "switch.manuell",
        },
    }

    with TestClient(app) as client:
        with patch("app.main.scan_network", new=AsyncMock(return_value=seeded)):
            assert client.post("/api/scan").status_code == 200

        # Ensure manual edit flag is set via PUT on device 4
        assert (
            client.put(
                "/api/devices/c8:2e:18:44:44:44",
                json={"name": "Shelly Manuell", "room": "Garten"},
            ).status_code
            == 200
        )

        with patch(
            "app.main.collect_resync_enrichments",
            new=AsyncMock(return_value=mock_enrichments),
        ):
            res = client.post("/api/devices/resync-names")
            assert res.status_code == 200
            body = res.json()
            assert body["updated_count"] == 4  # 3 renamed + 1 ha_entity_id filled on #4
            by_id = {d["id"]: d for d in body["devices"]}

            assert by_id["c8:2e:18:11:11:11"]["name"] == "Kaffeemaschine"
            assert by_id["c8:2e:18:11:11:11"]["room"] == "Küche"

            assert by_id["00:0e:8e:22:22:22"]["name"] == "Viessmann Wärmepumpe"
            assert by_id["00:0e:8e:22:22:22"]["room"] == "Technikraum"

            assert by_id["f4:e1:1e:33:33:33"]["name"] == "Bambu-P1S"
            assert by_id["f4:e1:1e:33:33:33"]["room"] == "Büro"

            # Manual user customization strictly preserved!
            assert by_id["c8:2e:18:44:44:44"]["name"] == "Shelly Manuell"
            assert by_id["c8:2e:18:44:44:44"]["room"] == "Garten"


def test_smart_room_inference_rules() -> None:
    from app.room_inference import infer_room_from_name

    assert infer_room_from_name("kellerbar theke") == "Kellerbar"
    assert infer_room_from_name("Licht Partykeller") == "Partykeller"
    assert infer_room_from_name("Shelly flureg spot") == "Flur EG"
    assert infer_room_from_name("Steckdose Schuhtrockner") == "Keller / HWR"
    assert infer_room_from_name("Gästezimmer Lampe") == "Gästezimmer"
    assert infer_room_from_name("Haustüre Außenlicht") == "Eingang / Flur"
    assert infer_room_from_name("Wattpilot Home 11 J") == "Garage / Carport"
    assert infer_room_from_name("Fronius Symo GEN24") == "Technikraum"
    assert infer_room_from_name("Unbekanntes Gerät", device_type="fronius") == "Technikraum"
    assert infer_room_from_name("Unbekanntes Modul") == ""


@pytest.mark.asyncio
async def test_shelly_cloud_room_import_preserves_manual_rooms(tmp_path: Path) -> None:
    async def handle_device_list(request: web.Request) -> web.Response:
        form = await request.post()
        assert form.get("auth_key") == "secret-cloud-key"
        return web.json_response(
            {
                "isok": True,
                "data": {
                    "devices": {
                        "c82e18aa1122": {
                            "id": "c82e18aa1122",
                            "name": "Kellerbar Zapfanlage",
                            "room_id": 101,
                        },
                        "aa3344": {
                            "id": "aa3344",
                            "name": "Flur EG Decke",
                            "room_id": 202,
                        },
                        "c82e18ff9988": {
                            "id": "c82e18ff9988",
                            "name": "Manueller Raum Test",
                            "room_id": 101,
                        },
                    }
                },
            }
        )

    async def handle_room_list(request: web.Request) -> web.Response:
        form = await request.post()
        assert form.get("auth_key") == "secret-cloud-key"
        return web.json_response(
            {
                "isok": True,
                "data": {
                    "rooms": {
                        "101": {"id": 101, "name": "Kellerbar"},
                        "202": {"id": 202, "name": "Flur EG"},
                    }
                },
            }
        )

    mock_cloud = web.Application()
    mock_cloud.router.add_post("/interface/device/list", handle_device_list)
    mock_cloud.router.add_post("/interface/room/list", handle_room_list)

    runner = web.AppRunner(mock_cloud)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        settings = AppSettings(
            data_dir=tmp_path,
            devices_file=tmp_path / "devices.json",
            subnet="192.168.178.0/24",
            scan_timeout=0.5,
            gen1_poll_interval=60,
            fronius_poll_interval=60,
            supervisor_token=None,
            supervisor_api_base="http://supervisor/core/api",
            arp_table_path=tmp_path / "arp",
            shelly_cloud_server=f"http://127.0.0.1:{port}",
            shelly_cloud_key="secret-cloud-key",
        )
        app = create_app(settings)

        seeded = [
            Device(
                id="c8:2e:18:aa:11:22",
                ip="192.168.178.41",
                mac="c8:2e:18:aa:11:22",
                vendor="Shelly",
                type="shelly_gen2",
                name="Shelly Plus 1PM (41)",
                room="",
                visible=True,
                ws_supported=True,
            ),
            Device(
                id="3c:61:05:aa:33:44",
                ip="192.168.178.42",
                mac="3c:61:05:aa:33:44",
                vendor="Shelly",
                type="shelly_gen1",
                name="Shelly SHSW-1 (42)",
                room="",
                visible=True,
                ws_supported=False,
            ),
            Device(
                id="c8:2e:18:ff:99:88",
                ip="192.168.178.43",
                mac="c8:2e:18:ff:99:88",
                vendor="Shelly",
                type="shelly_gen2",
                name="Werkbank",
                room="Werkstatt",
                visible=True,
                ws_supported=True,
            ),
        ]

        import httpx

        app.state.runtime.store.load_sync()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with patch("app.main.scan_network", new=AsyncMock(return_value=seeded)):
                assert (await client.post("/api/scan")).status_code == 200

            # Lock device 3 room as user-customized
            assert (
                await client.put(
                    "/api/devices/c8:2e:18:ff:99:88",
                    json={"room": "Werkstatt"},
                )
            ).status_code == 200

            resp = await client.post("/api/devices/import-shelly-cloud")
            assert resp.status_code == 200
            body = resp.json()
            assert body["matched_count"] == 3
            assert body["updated_count"] == 2
            by_id = {d["id"]: d for d in body["devices"]}

            assert by_id["c8:2e:18:aa:11:22"]["room"] == "Kellerbar"
            assert by_id["c8:2e:18:aa:11:22"]["name"] == "Kellerbar Zapfanlage"
            # Gen1 matched by 6-hex suffix
            assert by_id["3c:61:05:aa:33:44"]["room"] == "Flur EG"
            # User-customized room strictly preserved!
            assert by_id["c8:2e:18:ff:99:88"]["room"] == "Werkstatt"
    finally:
        await runner.cleanup()


def test_pwa_manifest_service_worker_and_icons(tmp_path: Path) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)

    with TestClient(app) as client:
        index_html = client.get("/").text
        assert './manifest.webmanifest' in index_html
        assert './static/icons/icon-192.png' in index_html
        assert 'apple-touch-icon' in index_html
        assert 'family-mode-btn' in index_html
        assert 'shelly-cloud-btn' in index_html

        manifest_resp = client.get("/manifest.webmanifest")
        assert manifest_resp.status_code == 200
        manifest = manifest_resp.json()
        assert manifest["name"] == "Offline Home"
        assert manifest["short_name"] == "Offline Home"
        assert manifest["display"] == "standalone"
        assert manifest["start_url"] == "./"
        assert manifest["background_color"] == "#0f172a"
        assert manifest["theme_color"] == "#0f172a"

        sw_resp = client.get("/sw.js")
        assert sw_resp.status_code == 200
        assert "/api/" in sw_resp.text
        assert "/ws" in sw_resp.text

        for icon_path in ("/static/icons/icon-192.png", "/static/icons/icon-512.png"):
            icon_resp = client.get(icon_path)
            assert icon_resp.status_code == 200
            assert icon_resp.content.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.asyncio
async def test_shelly_cloud_401_fallbacks_and_error_logging() -> None:
    from app.shelly_cloud import fetch_shelly_cloud_rooms

    seen_calls: list[tuple[str, str, str, str]] = []

    async def handle_device_list(request: web.Request) -> web.Response:
        ct = request.headers.get("Content-Type", "")
        ua = request.headers.get("User-Agent", "")
        auth = request.headers.get("Authorization", "")
        form = await request.post()
        seen_calls.append(("device/list", ct, ua, auth))
        assert "application/x-www-form-urlencoded" in ct
        assert "OfflineHomeControl" in ua
        assert form.get("auth_key") == "my-secret-key"
        return web.json_response(
            {"isok": False, "errors": {"invalid_token": "Endpoint requires get_all_lists"}},
            status=401,
        )

    async def handle_get_all_lists(request: web.Request) -> web.Response:
        ct = request.headers.get("Content-Type", "")
        ua = request.headers.get("User-Agent", "")
        auth = request.headers.get("Authorization", "")
        form = await request.post()
        seen_calls.append(("device/get_all_lists", ct, ua, auth))
        assert "application/x-www-form-urlencoded" in ct
        assert "OfflineHomeControl" in ua
        assert form.get("auth_key") == "my-secret-key"
        # First call (without Bearer) returns 401, second call (with Bearer) succeeds
        if auth != "Bearer my-secret-key":
            return web.json_response(
                {"isok": False, "errors": {"auth": "Bearer header required"}},
                status=401,
            )
        return web.json_response(
            {
                "isok": True,
                "data": {
                    "devices": {
                        "c82e18bb2233": {
                            "id": "c82e18bb2233",
                            "name": "Partykeller Bar",
                            "room_id": 77,
                        }
                    },
                    "rooms": {
                        "77": {"id": 77, "name": "Partykeller"}
                    },
                },
            }
        )

    mock_cloud = web.Application()
    mock_cloud.router.add_post("/interface/device/list", handle_device_list)
    mock_cloud.router.add_post("/interface/device/get_all_lists", handle_get_all_lists)

    runner = web.AppRunner(mock_cloud)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        index = await fetch_shelly_cloud_rooms(
            f"http://127.0.0.1:{port}",
            "  my-secret-key  ",
            request_delay=0.0,
            rate_limit_wait=0.0,
        )
        entry = index.match(mac="c8:2e:18:bb:22:33")
        assert entry is not None
        assert entry.room == "Partykeller"
        assert entry.name == "Partykeller Bar"
        assert [c[0] for c in seen_calls] == [
            "device/list",
            "device/get_all_lists",
            "device/get_all_lists",
        ]
        assert seen_calls[2][3] == "Bearer my-secret-key"
    finally:
        await runner.cleanup()

    # Verify short server response snippet is propagated on hard 401
    async def handle_always_401(_request: web.Request) -> web.Response:
        return web.json_response(
            {"isok": False, "errors": {"invalid_token": "Wrong cloud server"}},
            status=401,
        )

    err_app = web.Application()
    err_app.router.add_post("/interface/device/list", handle_always_401)
    err_app.router.add_post("/interface/device/get_all_lists", handle_always_401)

    err_runner = web.AppRunner(err_app)
    await err_runner.setup()
    err_site = web.TCPSite(err_runner, "127.0.0.1", 0)
    await err_site.start()
    err_port = err_site._server.sockets[0].getsockname()[1]

    try:
        with pytest.raises(RuntimeError) as exc_info:
            await fetch_shelly_cloud_rooms(
                f"http://127.0.0.1:{err_port}",
                "bad-key",
                request_delay=0.0,
                rate_limit_wait=0.0,
            )
        assert "HTTP 401" in str(exc_info.value)
        assert "Wrong cloud server" in str(exc_info.value)
    finally:
        await err_runner.cleanup()


@pytest.mark.asyncio
async def test_shelly_cloud_rate_limit_pacing_and_max_req_retry() -> None:
    from app.shelly_cloud import (
        DEFAULT_RATE_LIMIT_WAIT_S,
        DEFAULT_REQUEST_DELAY_S,
        fetch_shelly_cloud_rooms,
    )

    assert DEFAULT_REQUEST_DELAY_S == 1.5
    assert DEFAULT_RATE_LIMIT_WAIT_S == 2.0

    room_attempts = {"count": 0}

    async def handle_device_list(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "isok": True,
                "data": {
                    "devices": {
                        "c82e18cc4455": {
                            "id": "c82e18cc4455",
                            "name": "Kellerbar Licht",
                            "room_id": 5,
                        }
                    }
                },
            }
        )

    async def handle_room_list(_request: web.Request) -> web.Response:
        room_attempts["count"] += 1
        if room_attempts["count"] == 1:
            return web.json_response(
                {"isok": False, "errors": {"max_req": "Request limit reached!"}},
                status=401,
            )
        return web.json_response(
            {
                "isok": True,
                "data": {"rooms": {"5": {"id": 5, "name": "Kellerbar"}}},
            }
        )

    mock_cloud = web.Application()
    mock_cloud.router.add_post("/interface/device/list", handle_device_list)
    mock_cloud.router.add_post("/interface/room/list", handle_room_list)

    runner = web.AppRunner(mock_cloud)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    try:
        with patch("app.shelly_cloud.asyncio.sleep", side_effect=fake_sleep):
            index = await fetch_shelly_cloud_rooms(
                f"http://127.0.0.1:{port}",
                "valid-key",
            )
        entry = index.match(mac="c8:2e:18:cc:44:55")
        assert entry is not None
        assert entry.room == "Kellerbar"
        assert room_attempts["count"] == 2
        # 1.5s between device/list & room/list, then 2.0s after HTTP 401 max_req!
        assert sleep_calls == [1.5, 2.0]
    finally:
        await runner.cleanup()


def test_favorites_persistence_patch_and_websocket_sync(tmp_path: Path) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)

    seeded = [
        Device(
            id="c8:2e:18:aa:11:11",
            ip="192.168.178.41",
            mac="c8:2e:18:aa:11:11",
            vendor="Shelly",
            type="shelly_gen2",
            name="Kaffeemaschine",
            room="Küche",
            visible=True,
            ws_supported=True,
        ),
        Device(
            id="c8:2e:18:aa:22:22",
            ip="192.168.178.42",
            mac="c8:2e:18:aa:22:22",
            vendor="Shelly",
            type="shelly_gen2",
            name="Stehlampe Sofa",
            room="Wohnzimmer",
            visible=True,
            ws_supported=True,
        ),
    ]

    with TestClient(app) as client:
        with patch("app.main.scan_network", new=AsyncMock(return_value=seeded)):
            scan_res = client.post("/api/scan")
            assert scan_res.status_code == 200
            # Default favorite is False
            assert all(d["favorite"] is False for d in scan_res.json()["devices"])

        # Connect WebSocket client before PATCH to verify live device_update broadcast
        with client.websocket_connect("/ws") as ws:
            init_msg = json.loads(ws.receive_text())
            assert init_msg["type"] == "init"
            assert all("favorite" in d and d["favorite"] is False for d in init_msg["devices"])

            # Mark favorite via PATCH
            patch_res = client.patch(
                "/api/devices/c8:2e:18:aa:11:11",
                json={"favorite": True},
            )
            assert patch_res.status_code == 200
            assert patch_res.json()["device"]["favorite"] is True

            ws_update = json.loads(ws.receive_text())
            assert ws_update["type"] == "device_update"
            assert ws_update["device"]["id"] == "c8:2e:18:aa:11:11"
            assert ws_update["device"]["favorite"] is True

            # Unmark favorite via PUT
            put_res = client.put(
                "/api/devices/c8:2e:18:aa:22:22",
                json={"name": "Stehlampe Sofa", "room": "Wohnzimmer", "visible": True, "favorite": True},
            )
            assert put_res.status_code == 200
            assert put_res.json()["device"]["favorite"] is True

            ws_update2 = json.loads(ws.receive_text())
            assert ws_update2["device"]["id"] == "c8:2e:18:aa:22:22"
            assert ws_update2["device"]["favorite"] is True

        # Re-scan must NOT overwrite favorite=True back to False
        with patch("app.main.scan_network", new=AsyncMock(return_value=seeded)):
            rescan = client.post("/api/scan")
            assert rescan.status_code == 200
            by_id = {d["id"]: d for d in rescan.json()["devices"]}
            assert by_id["c8:2e:18:aa:11:11"]["favorite"] is True
            assert by_id["c8:2e:18:aa:22:22"]["favorite"] is True

    # Reload from /data/devices.json on disk and confirm persistence
    reloaded = DeviceStore(tmp_path / "devices.json")
    reloaded.load_sync()
    persisted_list = asyncio.run(reloaded.list_devices())
    by_id_disk = {d.id: d for d in persisted_list}
    assert by_id_disk["c8:2e:18:aa:11:11"].favorite is True
    assert by_id_disk["c8:2e:18:aa:22:22"].favorite is True


def test_fronius_energy_extractor() -> None:
    from app.controllers import extract_fronius_energy

    payload = {
        "Body": {
            "Data": {
                "Site": {
                    "P_PV": 4280.4,
                    "P_Load": -920.2,
                    "P_Grid": -3360.2,
                    "P_Akku": -500.0,
                },
                "Inverters": {
                    "1": {"SOC": 84.3, "P": 4280}
                },
            }
        }
    }
    energy = extract_fronius_energy(payload, source_ip="192.168.178.50", source_name="Fronius Symo")
    assert energy is not None
    assert energy["pv_w"] == 4280.4
    assert energy["load_w"] == 920.2
    assert energy["grid_w"] == -3360.2
    assert energy["battery_soc"] == 84.0


def test_safety_mode_room_off_and_voice_commands(tmp_path: Path) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)

    seeded = [
        Device(
            id="c8:2e:18:01:01:01",
            ip="192.168.178.41",
            mac="c8:2e:18:01:01:01",
            vendor="Shelly",
            type="shelly_gen2",
            name="Kellerbar Licht",
            room="Kellerbar",
            visible=True,
            is_on=True,
            power_w=24.0,
            ws_supported=True,
            safety_mode="normal",
        ),
        Device(
            id="c8:2e:18:02:02:02",
            ip="192.168.178.42",
            mac="c8:2e:18:02:02:02",
            vendor="Shelly",
            type="shelly_gen2",
            name="Partykeller Deckenlampe",
            room="Partykeller",
            visible=True,
            is_on=True,
            power_w=36.0,
            ws_supported=True,
            safety_mode="normal",
        ),
        Device(
            id="c8:2e:18:03:03:03",
            ip="192.168.178.43",
            mac="c8:2e:18:03:03:03",
            vendor="Shelly",
            type="shelly_gen2",
            name="Gefrierschrank Keller",
            room="Keller / HWR",
            visible=True,
            is_on=True,
            power_w=95.0,
            ws_supported=True,
            safety_mode="readonly",
        ),
        Device(
            id="c8:2e:18:04:04:04",
            ip="192.168.178.44",
            mac="c8:2e:18:04:04:04",
            vendor="Shelly",
            type="shelly_gen2",
            name="3D-Drucker Steckdose",
            room="Büro",
            visible=True,
            is_on=True,
            power_w=180.0,
            ws_supported=True,
            safety_mode="confirm",
        ),
    ]

    with TestClient(app) as client:
        with patch("app.main.scan_network", new=AsyncMock(return_value=seeded)):
            assert client.post("/api/scan").status_code == 200

        # Persist safety_mode on devices 3 and 4 via PATCH
        assert (
            client.patch(
                "/api/devices/c8:2e:18:03:03:03",
                json={"safety_mode": "readonly"},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                "/api/devices/c8:2e:18:04:04:04",
                json={"safety_mode": "confirm"},
            ).status_code
            == 200
        )

        # Readonly device must return HTTP 403 on toggle
        ro_resp = client.post("/api/devices/c8:2e:18:03:03:03/toggle", json={})
        assert ro_resp.status_code == 403

        # Set mock Fronius energy snapshot
        app.state.runtime.controllers.latest_energy = {
            "pv_w": 3850.0,
            "load_w": 750.0,
            "grid_w": -3100.0,
            "battery_soc": 90.0,
        }
        energy_resp = client.get("/api/energy")
        assert energy_resp.status_code == 200
        assert energy_resp.json()["energy"]["pv_w"] == 3850.0

        async def fake_toggle(device: Device, *, on: bool | None = None) -> Device:
            if device.safety_mode == "readonly":
                raise PermissionError("Readonly!")
            new_on = (not bool(device.is_on)) if on is None else on
            updated, _ = await app.state.runtime.store.update_runtime_state(
                device.id, is_on=new_on, online=True, persist=True
            )
            assert updated is not None
            return updated

        with patch.object(
            app.state.runtime.controllers, "toggle_device", side_effect=fake_toggle
        ):
            # Voice PV query
            pv_q = client.post("/api/voice/command", json={"text": "Wie viel Strom erzeugt die PV?"})
            assert pv_q.status_code == 200
            assert pv_q.json()["status"] == "info"
            assert "3,85 kW" in pv_q.json()["reply"]

            # Voice: "Schalte die Lichter im Keller aus" -> switches Kellerbar + Partykeller, skips readonly Gefrierschrank!
            vc = client.post(
                "/api/voice/command",
                json={"text": "Schalte die Lichter im Keller aus"},
            )
            assert vc.status_code == 200
            vc_body = vc.json()
            assert vc_body["status"] == "ok"
            switched_ids = {d["id"] for d in vc_body["executed"]}
            assert switched_ids == {"c8:2e:18:01:01:01", "c8:2e:18:02:02:02"}
            assert len(vc_body["undo_actions"]) == 2

            # Undo restores both lights back to ON!
            undo_resp = client.post(
                "/api/voice/undo",
                json={"actions": vc_body["undo_actions"]},
            )
            assert undo_resp.status_code == 200
            assert undo_resp.json()["restored_count"] == 2

            # Voice on confirm-protected device returns confirm first, then executes with confirmed=True
            vc_conf = client.post(
                "/api/voice/command",
                json={"text": "Schalte die 3D-Drucker Steckdose aus"},
            )
            assert vc_conf.status_code == 200
            assert vc_conf.json()["status"] == "confirm"

            vc_conf_ok = client.post(
                "/api/voice/command",
                json={"text": "Schalte die 3D-Drucker Steckdose aus", "confirmed": True},
            )
            assert vc_conf_ok.status_code == 200
            assert vc_conf_ok.json()["status"] == "ok"
            assert vc_conf_ok.json()["executed"][0]["is_on"] is False

            # Room turn-off turns off Kellerbar
            room_off = client.post(
                "/api/rooms/turn-off",
                json={"room": "Kellerbar"},
            )
            assert room_off.status_code == 200
            assert room_off.json()["switched_count"] == 1
            assert room_off.json()["executed"][0]["id"] == "c8:2e:18:01:01:01"

            # Room turn-off in Keller / HWR skips readonly Gefrierschrank!
            room_off_ro = client.post(
                "/api/rooms/turn-off",
                json={"room": "Keller / HWR"},
            )
            assert room_off_ro.status_code == 200
            assert room_off_ro.json()["switched_count"] == 0
            assert "Gefrierschrank Keller" in room_off_ro.json()["skipped_readonly"]


def test_admin_pin_verification_default_and_custom(tmp_path: Path) -> None:
    default_settings = AppSettings(
        data_dir=tmp_path / "default",
        devices_file=tmp_path / "default" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(default_settings)
    with TestClient(app) as client:
        assert default_settings.admin_pin == "0601"
        ok = client.post("/api/auth/verify-pin", json={"pin": "0601"})
        assert ok.status_code == 200
        assert ok.json()["valid"] is True

        wrong = client.post("/api/auth/verify-pin", json={"pin": "9999"})
        assert wrong.status_code == 401

        empty = client.post("/api/auth/verify-pin", json={"pin": ""})
        assert empty.status_code == 401

        # UI contains PIN modal and Camera/Doorbell modal
        html = client.get("/").text
        assert "pin-modal-backdrop" in html
        assert "camera-modal-backdrop" in html
        assert "camera-doorbell-banner" in html

    custom_settings = AppSettings(
        data_dir=tmp_path / "custom",
        devices_file=tmp_path / "custom" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
        admin_pin="4711",
    )
    app_custom = create_app(custom_settings)
    with TestClient(app_custom) as client:
        assert client.post("/api/auth/verify-pin", json={"pin": "0601"}).status_code == 401
        assert client.post("/api/auth/verify-pin", json={"pin": "4711"}).status_code == 200


def test_supervisor_ws_url_derivation() -> None:
    from app.ha_client import supervisor_ws_urls

    assert supervisor_ws_urls("http://supervisor/core/api") == [
        "ws://supervisor/core/websocket",
        "ws://127.0.0.1:8123/api/websocket",
    ]
    assert supervisor_ws_urls("https://gmeini-ha.duckdns.org/api") == [
        "wss://gmeini-ha.duckdns.org/api/websocket"
    ]
    assert supervisor_ws_urls("http://127.0.0.1:8123/api") == [
        "ws://127.0.0.1:8123/api/websocket"
    ]


@pytest.mark.asyncio
async def test_ha_camera_discovery_and_snapshot_proxy(tmp_path: Path) -> None:
    import httpx

    fake_png = b"\x89PNG\r\n\x1a\nFAKE_SNAPSHOT_BYTES"

    async def handle_template(_request: web.Request) -> web.Response:
        return web.json_response(
            [
                {
                    "entity_id": "camera.haustur_hausture",
                    "friendly_name": "Haustüre",
                    "state": "streaming",
                    "area": "Haustür",
                    "brand": "Google Nest",
                    "model_name": "Doorbell",
                    "supported_features": 2,
                },
                {
                    "entity_id": "camera.garage_garage_camera",
                    "friendly_name": "Garage Camera",
                    "state": "streaming",
                    "area": "Garage",
                    "brand": "Google Nest",
                    "model_name": "Cam",
                    "supported_features": 2,
                },
            ]
        )

    async def handle_snapshot(request: web.Request) -> web.Response:
        assert request.headers.get("Authorization") == "Bearer test-ha-token"
        return web.Response(body=fake_png, content_type="image/png")

    mock_ha = web.Application()
    mock_ha.router.add_post("/api/template", handle_template)
    mock_ha.router.add_get(
        "/api/camera_proxy/camera.haustur_hausture", handle_snapshot
    )

    runner = web.AppRunner(mock_ha)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        settings = AppSettings(
            data_dir=tmp_path,
            devices_file=tmp_path / "devices.json",
            subnet="192.168.178.0/24",
            scan_timeout=0.5,
            gen1_poll_interval=60,
            fronius_poll_interval=60,
            supervisor_token="test-ha-token",
            supervisor_api_base=f"http://127.0.0.1:{port}/api",
            arp_table_path=tmp_path / "arp",
        )
        app = create_app(settings)
        app.state.runtime.store.load_sync()

        async with aiohttp.ClientSession() as session:
            cams = await app.state.runtime.ha_client.fetch_cameras(session)
        assert len(cams) == 2
        assert cams[0].id == "camera.haustur_hausture"
        assert cams[0].type == "ha_camera"
        assert cams[0].room == "Haustür"
        assert cams[0].vendor == "Google Nest"
        assert cams[1].id == "camera.garage_garage_camera"
        assert cams[1].room == "Garage"

        await app.state.runtime.store.merge_scan_results(cams)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            snap = await client.get("/api/cameras/camera.haustur_hausture/snapshot")
            assert snap.status_code == 200
            assert snap.content == fake_png
            assert "image/png" in snap.headers.get("content-type", "")

            missing = await client.get("/api/cameras/camera.unknown/snapshot")
            assert missing.status_code == 404
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_doorbell_event_detection_debounce_and_ws_broadcast(tmp_path: Path) -> None:
    from app.ha_ws import HAEventMonitor, is_doorbell_event

    # 1. Event parser tests
    matched, label = is_doorbell_event(
        "state_changed",
        {
            "entity_id": "event.haustur_hausture_klingeln",
            "old_state": {"state": "2026-12-10T10:00:00+00:00"},
            "new_state": {
                "state": "2026-12-11T17:50:00+00:00",
                "attributes": {
                    "device_class": "doorbell",
                    "friendly_name": "Haustüre Klingeln",
                    "event_type": "ring",
                },
            },
        },
    )
    assert matched is True
    assert "Haustüre" in label

    # Ignore motion events
    motion_matched, _ = is_doorbell_event(
        "state_changed",
        {
            "entity_id": "event.haustur_hausture_bewegung",
            "old_state": {"state": "2026-12-10T10:00:00+00:00"},
            "new_state": {
                "state": "2026-12-11T17:50:00+00:00",
                "attributes": {"device_class": "motion", "event_type": "camera_motion"},
            },
        },
    )
    assert motion_matched is False

    # Ignore initial state sync without old_state
    init_matched, _ = is_doorbell_event(
        "state_changed",
        {
            "entity_id": "event.haustur_hausture_klingeln",
            "old_state": None,
            "new_state": {
                "state": "2026-12-11T17:50:00+00:00",
                "attributes": {"device_class": "doorbell", "event_type": "ring"},
            },
        },
    )
    assert init_matched is False

    # Match nest_event doorbell_chime
    nest_matched, _ = is_doorbell_event("nest_event", {"type": "doorbell_chime"})
    assert nest_matched is True

    # 2. Debounce & broadcast test via HAEventMonitor + /api/doorbell/test
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results(
        [
            Device(
                id="camera.haustur_hausture",
                type="ha_camera",
                name="Haustüre",
                room="Haustür",
                vendor="Google Nest",
                model="Doorbell",
                ha_entity_id="camera.haustur_hausture",
                ws_supported=True,
                visible=True,
            ),
            Device(
                id="c8:2e:18:99:88:77",
                ip="192.168.178.88",
                mac="c8:2e:18:99:88:77",
                type="shelly_gen2",
                name="Haustüre Türöffner",
                room="Haustür",
                visible=True,
                ws_supported=True,
            ),
        ]
    )

    broadcasted: list[dict] = []

    class _FakeBridge:
        async def broadcast(self, msg: dict) -> None:
            broadcasted.append(msg)

    monitor = HAEventMonitor(
        token="dummy",
        api_base="http://supervisor/core/api",
        store=app.state.runtime.store,
        ws_bridge=_FakeBridge(),  # type: ignore[arg-type]
        debounce_seconds=4.0,
    )

    first = await monitor.handle_event("nest_event", {"type": "doorbell_chime"})
    second = await monitor.handle_event(
        "state_changed",
        {
            "entity_id": "event.haustur_hausture_klingeln",
            "old_state": {"state": "2026-12-10T10:00:00+00:00"},
            "new_state": {
                "state": "2026-12-11T17:50:00+00:00",
                "attributes": {"device_class": "doorbell", "event_type": "ring"},
            },
        },
    )
    assert first is True
    assert second is False  # Debounced!
    assert len(broadcasted) == 1
    ev = broadcasted[0]
    assert ev["type"] == "doorbell_ring"
    assert ev["silent"] is True
    assert ev["camera_id"] == "camera.haustur_hausture"
    assert ev["door_opener_id"] == "c8:2e:18:99:88:77"

    # 3. End-to-end /api/doorbell/test -> WebSocket /ws client
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            init_msg = json.loads(ws.receive_text())
            assert init_msg["type"] == "init"
            test_resp = client.post("/api/doorbell/test", json={})
            assert test_resp.status_code == 200
            ws_ring = json.loads(ws.receive_text())
            assert ws_ring["type"] == "doorbell_ring"
            assert ws_ring["silent"] is True
            assert ws_ring["camera_id"] == "camera.haustur_hausture"
            assert ws_ring["door_opener_id"] == "c8:2e:18:99:88:77"

        # 4. Newly opening client within 45s receives recent_doorbell in /api/devices and /ws init!
        dev_resp = client.get("/api/devices").json()
        assert dev_resp["recent_doorbell"] is not None
        assert dev_resp["recent_doorbell"]["camera_id"] == "camera.haustur_hausture"

        with client.websocket_connect("/ws") as ws2:
            init2 = json.loads(ws2.receive_text())
            assert init2["recent_doorbell"] is not None
            assert init2["recent_doorbell"]["camera_id"] == "camera.haustur_hausture"


def test_nest_sdp_sanitizer_and_event_classification() -> None:
    from app.recorder import classify_camera_event, sanitize_nest_sdp

    raw_sdp = (
        "v=0\r\n"
        "m=audio 19305 UDP/TLS/RTP/SAVPF 96\r\n"
        "a=candidate: 1 udp 2113932031 74.125.247.225 19305 typ host generation 0\r\n"
        "a=candidate: 1 ssltcp 2113932029 74.125.247.134 443 typ host generation 0\r\n"
        "a=sendonly\r\n"
    )
    sanitized = sanitize_nest_sdp(raw_sdp)
    assert "a=candidate:nest1 1 udp 2113932031" in sanitized
    assert "ssltcp" not in sanitized

    cams = [
        Device(
            id="camera.haustur_hausture",
            type="ha_camera",
            name="Haustüre",
            room="Haustür",
            ha_entity_id="camera.haustur_hausture",
        ),
        Device(
            id="camera.garage_garage_camera",
            type="ha_camera",
            name="Garage Camera",
            room="Garage",
            ha_entity_id="camera.garage_garage_camera",
        ),
    ]

    # Motion event on Garage camera
    cam_id, trig = classify_camera_event(
        "state_changed",
        {
            "entity_id": "event.garage_garage_camera_bewegung",
            "old_state": {"state": "2026-12-10T10:00:00+00:00"},
            "new_state": {
                "state": "2026-12-11T18:30:00+00:00",
                "attributes": {
                    "device_class": "motion",
                    "event_type": "camera_motion",
                    "friendly_name": "Garage Camera Bewegung",
                },
            },
        },
        cams,
        trigger_mode="all",
    )
    assert cam_id == "camera.garage_garage_camera"
    assert trig == "motion"

    # Filtered out when trigger_mode == person_doorbell
    cam_id_filtered, _ = classify_camera_event(
        "state_changed",
        {
            "entity_id": "event.garage_garage_camera_bewegung",
            "old_state": {"state": "2026-12-10T10:00:00+00:00"},
            "new_state": {
                "state": "2026-12-11T18:30:00+00:00",
                "attributes": {"device_class": "motion", "event_type": "camera_motion"},
            },
        },
        cams,
        trigger_mode="person_doorbell",
    )
    assert cam_id_filtered is None

    # Person event on Haustüre passes person_doorbell
    cam_id_p, trig_p = classify_camera_event(
        "state_changed",
        {
            "entity_id": "event.haustur_hausture_bewegung",
            "old_state": {"state": "2026-12-10T10:00:00+00:00"},
            "new_state": {
                "state": "2026-12-11T18:31:00+00:00",
                "attributes": {"device_class": "motion", "event_type": "camera_person"},
            },
        },
        cams,
        trigger_mode="person_doorbell",
    )
    assert cam_id_p == "camera.haustur_hausture"
    assert trig_p == "person"


def test_recordings_retention_cleanup_and_api_endpoints(tmp_path: Path) -> None:
    import os
    import time

    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir(parents=True, exist_ok=True)

    # Seed one fresh clip and one 35-day-old clip plus a stale .part.mp4
    fresh = rec_dir / "20261211_183000__camera_haustur_hausture__person.mp4"
    fresh.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"A" * 5000)

    old = rec_dir / "20261101_120000__camera_garage_garage_camera__motion.mp4"
    old.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"B" * 5000)
    old_mtime = time.time() - (35 * 86400)
    os.utime(old, (old_mtime, old_mtime))

    stale_part = rec_dir / ".20261211_120000__camera_haustur_hausture__motion.part.mp4"
    stale_part.write_bytes(b"partial")
    part_mtime = time.time() - 1200
    os.utime(stale_part, (part_mtime, part_mtime))

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
        recording_retention_days=30,
        recordings_dir=rec_dir,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        # Startup retention cleanup should have deleted the 35-day-old file & stale .part.mp4
        assert fresh.is_file()
        assert not old.exists()
        assert not stale_part.exists()

        # List recordings API
        res = client.get("/api/recordings")
        assert res.status_code == 200
        body = res.json()
        assert body["count"] == 1
        assert body["retention_days"] == 30
        item = body["recordings"][0]
        assert item["filename"] == fresh.name
        assert item["trigger"] == "person"
        assert item["trigger_label"] == "Person"

        # Stream MP4 file
        vid = client.get(f"/api/recordings/{fresh.name}/video")
        assert vid.status_code == 200
        assert "video/mp4" in vid.headers.get("content-type", "")
        assert vid.content.startswith(b"\x00\x00\x00\x18ftypmp42")

        # Path traversal blocked
        bad = client.get("/api/recordings/..%2Fdevices.json/video")
        assert bad.status_code == 404

        # Delete recording
        del_res = client.delete(f"/api/recordings/{fresh.name}")
        assert del_res.status_code == 200
        assert not fresh.exists()
        assert client.get("/api/recordings").json()["count"] == 0


@pytest.mark.asyncio
async def test_shelly_gen1_rgbw2_and_bulb_http_404_fallback(tmp_path: Path) -> None:
    from app.controllers import ClientWSManager, DeviceControllerManager
    from app.ha_client import HomeAssistantClient

    state_rgbw = {"ison": True}
    state_bulb = {"ison": False}
    seen_paths: list[str] = []

    async def handle_rgbw_status(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "mode": "color",
                "lights": [{"ison": state_rgbw["ison"], "power": 23.6}],
                "meters": [{"power": 23.6}],
            }
        )

    async def handle_rgbw_color(request: web.Request) -> web.Response:
        seen_paths.append(request.path)
        turn = request.query.get("turn", "toggle")
        state_rgbw["ison"] = (not state_rgbw["ison"]) if turn == "toggle" else (turn == "on")
        return web.json_response({"ison": state_rgbw["ison"]})

    async def handle_bulb_light(request: web.Request) -> web.Response:
        seen_paths.append(request.path)
        turn = request.query.get("turn", "toggle")
        state_bulb["ison"] = (not state_bulb["ison"]) if turn == "toggle" else (turn == "on")
        return web.json_response({"ison": state_bulb["ison"]})

    async def handle_404(request: web.Request) -> web.Response:
        seen_paths.append(f"404:{request.path}")
        return web.Response(status=404, text="Not Found")

    # Mock server 1: Shelly RGBW2 (only /color/0 works; /relay/0 and /light/0 return 404)
    rgbw_app = web.Application()
    rgbw_app.router.add_get("/status", handle_rgbw_status)
    rgbw_app.router.add_get("/color/0", handle_rgbw_color)
    rgbw_app.router.add_get("/relay/0", handle_404)
    rgbw_app.router.add_get("/light/0", handle_404)

    # Mock server 2: Shelly Bulb RGBW (only /light/0 works; /relay/0 returns 404)
    bulb_app = web.Application()
    bulb_app.router.add_get("/light/0", handle_bulb_light)
    bulb_app.router.add_get("/relay/0", handle_404)

    r1 = web.AppRunner(rgbw_app)
    r2 = web.AppRunner(bulb_app)
    await r1.setup()
    await r2.setup()
    s1 = web.TCPSite(r1, "127.0.0.1", 0)
    s2 = web.TCPSite(r2, "127.0.0.1", 0)
    await s1.start()
    await s2.start()
    p1 = s1._server.sockets[0].getsockname()[1]
    p2 = s2._server.sockets[0].getsockname()[1]

    try:
        store = DeviceStore(tmp_path / "devices.json")
        store.load_sync()
        rgbw_dev = Device(
            id="aa:bb:cc:11:22:33",
            ip=f"127.0.0.1:{p1}",
            mac="aa:bb:cc:11:22:33",
            type="shelly_gen1",
            name="Bar LED RGBW",
            model="SHRGBW2",
            is_on=True,
        )
        bulb_dev = Device(
            id="aa:bb:cc:44:55:66",
            ip=f"127.0.0.1:{p2}",
            mac="aa:bb:cc:44:55:66",
            type="shelly_gen1",
            name="Licht 2 Partykeller",
            model="SHCB-1",
            is_on=False,
        )
        await store.merge_scan_results([rgbw_dev, bulb_dev])

        ctrl = DeviceControllerManager(
            store=store,
            ws_bridge=ClientWSManager(),
            ha_client=HomeAssistantClient(token=None),
        )
        updated1 = await ctrl.toggle_device(rgbw_dev)
        assert updated1.is_on is False
        assert ctrl._gen1_endpoints[rgbw_dev.id] == "color"

        # Second toggle hits /color/0 directly from cache (no 404)
        updated1b = await ctrl.toggle_device(updated1)
        assert updated1b.is_on is True

        updated2 = await ctrl.toggle_device(bulb_dev)
        assert updated2.is_on is True
        assert ctrl._gen1_endpoints[bulb_dev.id] == "light"
    finally:
        await r1.cleanup()
        await r2.cleanup()


@pytest.mark.asyncio
async def test_govee_lan_udp_discovery_polling_and_turn(tmp_path: Path) -> None:
    import socket

    from app.govee_lan import (
        poll_govee_statuses,
        scan_govee_lan,
        send_govee_turn,
    )
    from app.voice import parse_voice_command_offline

    # Pick three free local UDP ports to simulate 4001 (scan), 4002 (listen), 4003 (control)
    def _free_udp_port() -> int:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    scan_port = _free_udp_port()
    listen_port = _free_udp_port()
    control_port = _free_udp_port()

    strip_state = {"onOff": 0}
    received_turns: list[int] = []

    loop = asyncio.get_running_loop()

    class _MockGoveeScan(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            msg = json.loads(data.decode())
            if msg.get("msg", {}).get("cmd") == "scan":
                reply = json.dumps(
                    {
                        "msg": {
                            "cmd": "scan",
                            "data": {
                                "ip": "127.0.0.1",
                                "device": "1F:80:C5:32:32:36:72:4E",
                                "sku": "H619A",
                                "wifiVersionSoft": "1.02.03",
                            },
                        }
                    }
                ).encode()
                self.transport.sendto(reply, ("127.0.0.1", listen_port))

    class _MockGoveeControl(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            msg = json.loads(data.decode()).get("msg", {})
            cmd = msg.get("cmd")
            if cmd == "turn":
                val = int(msg["data"]["value"])
                received_turns.append(val)
                strip_state["onOff"] = val
            elif cmd == "devStatus":
                reply = json.dumps(
                    {
                        "msg": {
                            "cmd": "devStatus",
                            "data": {"onOff": strip_state["onOff"], "brightness": 100},
                        }
                    }
                ).encode()
                self.transport.sendto(reply, ("127.0.0.1", listen_port))

    t_scan, _ = await loop.create_datagram_endpoint(
        _MockGoveeScan, local_addr=("127.0.0.1", scan_port)
    )
    t_ctrl, _ = await loop.create_datagram_endpoint(
        _MockGoveeControl, local_addr=("127.0.0.1", control_port)
    )

    try:
        found = await scan_govee_lan(
            subnet="127.0.0.1/32",
            timeout=0.7,
            multicast_addr="127.0.0.1",
            scan_port=scan_port,
            listen_port=listen_port,
            control_port=control_port,
        )
        assert len(found) == 1
        assert found[0].sku == "H619A"
        assert found[0].ip == "127.0.0.1"
        assert found[0].is_on is False

        await send_govee_turn("127.0.0.1", True, control_port=control_port)
        await asyncio.sleep(0.05)
        assert received_turns == [1]

        statuses = await poll_govee_statuses(
            ["127.0.0.1"],
            timeout=0.5,
            listen_port=listen_port,
            control_port=control_port,
        )
        assert statuses == {"127.0.0.1": True}

        # Voice command recognizes govee_lan as a light in Partykeller
        govee_dev = Device(
            id="govee:1f:80:c5:32:32:36:72:4e",
            ip="127.0.0.1",
            vendor="Govee",
            type="govee_lan",
            name="Wandbeleuchtung",
            room="Partykeller",
            visible=True,
            is_on=True,
        )
        plan = parse_voice_command_offline("Schalte die Lichter im Partykeller aus", [govee_dev])
        assert plan.intent == "switch"
        assert len(plan.actions) == 1
        assert plan.actions[0].device_id == govee_dev.id
        assert plan.actions[0].on is False
    finally:
        t_scan.close()
        t_ctrl.close()


@pytest.mark.asyncio
async def test_voice_audio_gemini_transcription_and_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64
    from app import main as main_mod
    from app.voice import _normalize_audio_mime_type

    assert _normalize_audio_mime_type("audio/webm;codecs=opus") == "audio/webm"
    assert _normalize_audio_mime_type("audio/m4a") == "audio/mp4"
    assert _normalize_audio_mime_type("unknown/format") == "audio/webm"

    # 1. Without gemini_api_key -> HTTP 400 with clear German detail
    settings_no_key = AppSettings(
        data_dir=tmp_path / "nokey",
        devices_file=tmp_path / "nokey" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
        gemini_api_key=None,
    )
    app_no_key = create_app(settings_no_key)
    with TestClient(app_no_key) as client:
        resp = client.post(
            "/api/voice/audio",
            json={
                "audio_base64": base64.b64encode(b"RIFFfakeaudio").decode("ascii"),
                "mime_type": "audio/webm;codecs=opus",
            },
        )
        assert resp.status_code == 400
        assert "Gemini API-Key" in resp.json()["detail"]

    # 2. With gemini_api_key -> transcribes audio and executes local switch
    settings_with_key = AppSettings(
        data_dir=tmp_path / "withkey",
        devices_file=tmp_path / "withkey" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
        gemini_api_key="test-gemini-key",
    )
    app_with_key = create_app(settings_with_key)
    app_with_key.state.runtime.store.load_sync()
    await app_with_key.state.runtime.store.merge_scan_results(
        [
            Device(
                id="60:74:f4:b1:7f:d2",
                ip="192.168.178.70",
                mac="60:74:f4:b1:7f:d2",
                vendor="Govee",
                type="govee_lan",
                name="Wandbeleuchtung",
                room="Partykeller",
                visible=True,
                is_on=False,
            )
        ]
    )

    toggled: list[tuple[str, bool | None]] = []

    async def _fake_toggle(device: Device, on: bool | None = None) -> Device:
        toggled.append((device.id, on))
        updated, _ = await app_with_key.state.runtime.store.update_runtime_state(
            device.id, is_on=True if on is None else on, online=True
        )
        assert updated is not None
        return updated

    async def _fake_transcribe(
        audio_bytes: bytes,
        mime_type: str,
        devices: list[Device],
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        timeout: float = 12.0,
    ) -> str | None:
        assert audio_bytes == b"fake-opus-audio"
        assert mime_type == "audio/webm;codecs=opus"
        assert api_key == "test-gemini-key"
        return "Schalte Wandbeleuchtung im Partykeller ein"

    monkeypatch.setattr(app_with_key.state.runtime.controllers, "toggle_device", _fake_toggle)
    monkeypatch.setattr(main_mod, "transcribe_audio_with_gemini", _fake_transcribe)

    with TestClient(app_with_key) as client:
        resp = client.post(
            "/api/voice/audio",
            json={
                "audio_base64": "data:audio/webm;base64,"
                + base64.b64encode(b"fake-opus-audio").decode("ascii"),
                "mime_type": "audio/webm;codecs=opus",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["transcript"] == "Schalte Wandbeleuchtung im Partykeller ein"
        assert len(body["executed"]) == 1
        assert body["executed"][0]["name"] == "Wandbeleuchtung"
        assert body["executed"][0]["is_on"] is True
        assert toggled == [("60:74:f4:b1:7f:d2", True)]


def test_hamburger_drawer_theme_and_font_size_assets(tmp_path: Path) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        index_resp = client.get("/")
        html = index_resp.text
        assert 'id="menu-btn"' in html
        assert 'id="nav-drawer"' in html
        assert 'id="drawer-views"' in html
        assert 'id="drawer-rooms"' in html
        assert 'data-theme-choice="dark"' in html
        assert 'data-theme-choice="light"' in html
        assert 'data-font-choice="small"' in html
        assert 'data-font-choice="medium"' in html
        assert 'data-font-choice="large"' in html
        assert 'class="filter-bar"' not in html
        assert f'./static/styles.css?v={app.version}"' in html
        assert f'./static/app.js?v={app.version}"' in html

        css_resp = client.get("/static/styles.css")
        css = css_resp.text
        assert "no-cache" in css_resp.headers.get("cache-control", "")
        assert 'html[data-theme="light"]' in css
        assert 'html[data-font-size="small"]' in css
        assert 'html[data-font-size="medium"]' in css
        assert 'html[data-font-size="large"]' in css
        assert 'id="detail-modal-backdrop"' in html


@pytest.mark.asyncio
async def test_phase1_govee_and_shelly_rich_controls_and_telemetry(tmp_path: Path) -> None:
    from aiohttp import web
    from app.controllers import extract_shelly_gen1_rich, extract_shelly_gen2_rich
    from app.govee_lan import parse_govee_full_status_reply

    # 1. Govee full status reply parsing
    raw_govee = json.dumps(
        {
            "msg": {
                "cmd": "devStatus",
                "data": {
                    "onOff": 1,
                    "brightness": 72,
                    "color": {"r": 25, "g": 100, "b": 255},
                    "colorTemInKelvin": 0,
                },
            }
        }
    ).encode("utf-8")
    gst = parse_govee_full_status_reply(raw_govee)
    assert gst is not None
    assert gst.is_on is True
    assert gst.brightness == 72
    assert gst.rgb == [25, 100, 255]

    # 2. Shelly Gen1 RGBW2 & Gen2 rich telemetry extractors
    g1_caps, g1_extra = extract_shelly_gen1_rich(
        {
            "mode": "color",
            "lights": [
                {
                    "ison": True,
                    "red": 255,
                    "green": 40,
                    "blue": 10,
                    "white": 80,
                    "gain": 65,
                    "effect": 2,
                    "timer_remaining": 1200,
                }
            ],
            "meters": [{"power": 18.5, "total": 120000}],
            "tmp": {"tC": 41.2},
            "wifi_sta": {"rssi": -58},
        },
        model="SHRGBW2",
    )
    assert {"brightness", "rgb", "white_channel", "effects", "timer", "energy", "temperature"} <= set(g1_caps)
    assert g1_extra["brightness"] == 65
    assert g1_extra["rgb"] == [255, 40, 10]
    assert g1_extra["white"] == 80
    assert g1_extra["effect"] == 2
    assert g1_extra["timer_remaining"] == 1200
    assert g1_extra["energy_kwh"] == 2.0
    assert g1_extra["temperature_c"] == 41.2

    g2_caps, g2_extra = extract_shelly_gen2_rich(
        {
            "switch:0": {
                "output": True,
                "apower": 42.0,
                "aenergy": {"total": 5432.1},
                "temperature": {"tC": 38.6},
            },
            "wifi": {"rssi": -61},
        }
    )
    assert {"timer", "energy", "temperature"} <= set(g2_caps)
    assert g2_extra["energy_kwh"] == 5.43
    assert g2_extra["temperature_c"] == 38.6

    # 3. Live mock Shelly Gen1 RGBW2 control via POST /api/devices/{id}/control
    received_queries: list[dict[str, str]] = []

    async def handle_color(request: web.Request) -> web.Response:
        received_queries.append(dict(request.query))
        return web.json_response({"ison": True, "timer_remaining": int(request.query.get("timer", 0))})

    mock_web = web.Application()
    mock_web.router.add_get("/color/0", handle_color)
    runner = web.AppRunner(mock_web)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        settings = AppSettings(
            data_dir=tmp_path,
            devices_file=tmp_path / "devices.json",
            subnet="192.168.178.0/24",
            scan_timeout=0.5,
            gen1_poll_interval=60,
            fronius_poll_interval=60,
            supervisor_token=None,
            supervisor_api_base="http://supervisor/core/api",
            arp_table_path=tmp_path / "arp",
        )
        app = create_app(settings)
        app.state.runtime.store.load_sync()
        await app.state.runtime.store.merge_scan_results(
            [
                Device(
                    id="shelly-rgbw2-test",
                    ip=f"127.0.0.1:{port}",
                    type="shelly_gen1",
                    name="Kellerbar LED RGBW",
                    room="Partykeller",
                    model="SHRGBW2",
                    capabilities=["brightness", "rgb", "white_channel", "effects", "timer"],
                    visible=True,
                )
            ]
        )

        import httpx

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            r1 = await client.post(
                "/api/devices/shelly-rgbw2-test/control",
                json={"action": "set_rgb", "rgb": [20, 100, 255], "brightness": 80},
            )
            assert r1.status_code == 200
            assert r1.json()["device"]["extra"]["rgb"] == [20, 100, 255]
            assert r1.json()["device"]["extra"]["brightness"] == 80

            r2 = await client.post(
                "/api/devices/shelly-rgbw2-test/control",
                json={"action": "set_timer", "timer_seconds": 1800},
            )
            assert r2.status_code == 200
            assert r2.json()["device"]["extra"]["timer_remaining"] == 1800
            assert received_queries[0]["red"] == "20"
            assert received_queries[0]["gain"] == "80"
            assert received_queries[1]["timer"] == "1800"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_phase2_and_phase3_ha_rich_discovery_controls_and_voice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ha_rich import build_rich_ha_devices_from_states, build_web_enrichments_from_states
    from app.voice import parse_voice_command_offline

    sample_states = [
        # Wattpilot 1
        {"entity_id": "select.wattpilot_1_charging_mode", "state": "Eco", "attributes": {"options": ["Default", "Eco", "Next Trip"]}},
        {"entity_id": "button.wattpilot_1_start_charging", "state": "unknown", "attributes": {}},
        {"entity_id": "button.wattpilot_1_stop_charging", "state": "unknown", "attributes": {}},
        {"entity_id": "number.wattpilot_1_max_charging_current", "state": "11", "attributes": {"min": 6, "max": 16}},
        {"entity_id": "select.wattpilot_1_phase_switch", "state": "Auto", "attributes": {"options": ["Auto", "1 Phase", "3 Phases"]}},
        {"entity_id": "switch.wattpilot_1_pv_surplus", "state": "on", "attributes": {}},
        {"entity_id": "switch.wattpilot_1_boost", "state": "off", "attributes": {}},
        {"entity_id": "sensor.wattpilot_1_charging_power", "state": "4100", "attributes": {"unit_of_measurement": "W"}},
        {"entity_id": "sensor.wattpilot_1_carstate", "state": "Charging", "attributes": {}},
        {"entity_id": "sensor.wattpilot_33053865_wattpilot_1_energie_heute", "state": "14.5", "attributes": {"unit_of_measurement": "kWh"}},
        # Viessmann Vitocal 16 + Warmwasser
        {"entity_id": "climate.e3_vitocal_heizung", "state": "auto", "attributes": {"friendly_name": "E3 Vitocal 16 Heizung", "current_temperature": 40.5, "temperature": 22, "hvac_modes": ["off", "auto"], "min_temp": 10, "max_temp": 30}},
        {"entity_id": "water_heater.e3_vitocal_warmwasser", "state": "on", "attributes": {"current_temperature": 43, "temperature": 48}},
        {"entity_id": "button.e3_vitocal_einmalige_aufladung_aktivieren", "state": "unknown", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_aussentemperatur", "state": "2.8", "attributes": {}},
        # Shelly BLU TRV Partykeller
        {"entity_id": "climate.shellyblutrv_f844773a2763", "state": "heat", "attributes": {"friendly_name": "Heizkörper Partykeller", "current_temperature": 19.7, "temperature": 20.0, "hvac_modes": ["heat"], "min_temp": 4, "max_temp": 30}},
        {"entity_id": "sensor.shellyblutrv_f844773a2763_valve_position", "state": "15", "attributes": {}},
        {"entity_id": "sensor.shellyblutrv_f844773a2763_battery", "state": "67", "attributes": {}},
        # Bluetti Elite 200 V2
        {"entity_id": "switch.elite_200_v22517001688174_ac", "state": "on", "attributes": {}},
        {"entity_id": "switch.elite_200_v22517001688174_dc", "state": "off", "attributes": {}},
        {"entity_id": "sensor.elite_200_v22517001688174_battery_level", "state": "83", "attributes": {}},
        {"entity_id": "sensor.elite_200_v22517001688174_alternating_current_out_power", "state": "73", "attributes": {}},
        {"entity_id": "select.elite_200_v22517001688174_working_mode", "state": "Time Control UPS", "attributes": {"options": ["PV Priority UPS", "Time Control UPS"]}},
        # Epson ET-3750
        {"entity_id": "sensor.epson25ff23_ink_level_black", "state": "96", "attributes": {}},
        {"entity_id": "sensor.epson25ff23_ink_level_cyan", "state": "94", "attributes": {}},
        {"entity_id": "sensor.epson25ff23_ink_level_magenta", "state": "60", "attributes": {}},
        {"entity_id": "sensor.epson25ff23_ink_level_yellow", "state": "62", "attributes": {}},
        {"entity_id": "sensor.epson25ff23_printer_status", "state": "Druckerstatus Verfügbar", "attributes": {}},
        # FRITZ!Box Guest Wi-Fi
        {"entity_id": "switch.fritz_box_6591_cable_vodafone_wi_fi_fritz_box_gastzugang", "state": "off", "attributes": {}},
    ]

    rich_devices = build_rich_ha_devices_from_states(
        sample_states,
        area_by_entity={"climate.shellyblutrv_f844773a2763": "Partykeller"},
    )
    by_type = {d.type: [x for x in rich_devices if x.type == d.type] for d in rich_devices}
    assert len(by_type["ha_wallbox"]) == 1
    wb = by_type["ha_wallbox"][0]
    assert wb.is_on is True
    assert wb.power_w == 4100.0
    assert wb.extra["mode"] == "Eco"
    assert wb.extra["day_kwh"] == 14.5

    assert len(by_type["ha_climate"]) == 2
    vitocal = next(d for d in by_type["ha_climate"] if "vitocal" in d.id)
    assert "water_heater" in vitocal.capabilities
    assert vitocal.extra["ww_current_temp"] == 43.0
    assert vitocal.extra["outdoor_temp"] == 2.8

    trv = next(d for d in by_type["ha_climate"] if "shellyblutrv" in d.id)
    assert trv.room == "Partykeller"
    assert trv.extra["valve_pct"] == 15
    assert trv.extra["battery_pct"] == 67

    assert len(by_type["ha_powerstation"]) == 1
    ps = by_type["ha_powerstation"][0]
    assert ps.extra["soc_pct"] == 83
    assert ps.extra["ac_on"] is True

    # Web enrichments for Epson + FRITZ!Box
    epson_dev = Device(id="epson-1", ip="192.168.178.77", type="http_web", name="EPSON ET-3750", room="Partykeller")
    fritz_dev = Device(id="fritz-1", ip="192.168.178.1", type="http_web", name="FRITZ!Box", room="Heizungskeller")
    enrich = build_web_enrichments_from_states(sample_states, [epson_dev, fritz_dev])
    assert enrich["epson-1"][0] == ["printer_ink"]
    assert enrich["epson-1"][1]["ink_black"] == 96
    assert enrich["fritz-1"][0] == ["router_guest_wifi"]
    assert enrich["fritz-1"][1]["guest_wifi_on"] is False

    # Apply web enrichments onto devices for voice tests
    fritz_dev.capabilities = enrich["fritz-1"][0]
    fritz_dev.extra = enrich["fritz-1"][1]
    govee_dev = Device(
        id="govee-1", ip="192.168.178.70", type="govee_lan",
        name="Partykeller Wandbeleuchtung", room="Partykeller",
        capabilities=["brightness", "rgb", "color_temp"], visible=True,
    )
    plug_dev = Device(
        id="plug-1", ip="192.168.178.92", type="shelly_gen1",
        name="Schuhtrockner", room="Eingang / Flur",
        capabilities=["timer"], visible=True,
    )
    all_devs = rich_devices + [epson_dev, fritz_dev, govee_dev, plug_dev]

    # Voice tests for Phase 1, 2 & 3
    p_color = parse_voice_command_offline("Mach die Wandbeleuchtung im Partykeller blau auf 50 Prozent", all_devs)
    assert p_color.intent == "switch"
    assert p_color.actions[0].device_id == "govee-1"
    assert p_color.actions[0].control == {"action": "set_rgb", "rgb": [20, 100, 255], "brightness": 50}

    p_timer = parse_voice_command_offline("Schuhtrockner für 60 Minuten einschalten", all_devs)
    assert p_timer.intent == "switch"
    assert p_timer.actions[0].device_id == "plug-1"
    assert p_timer.actions[0].control == {"action": "set_timer", "timer_seconds": 3600}

    p_temp = parse_voice_command_offline("Heizung im Partykeller auf 21,5 Grad stellen", all_devs)
    assert p_temp.intent == "switch"
    assert p_temp.actions[0].device_id == trv.id
    assert p_temp.actions[0].control == {"action": "climate_temperature", "temperature": 21.5}

    p_boost = parse_voice_command_offline("Warmwasser Boost aktivieren", all_devs)
    assert p_boost.intent == "switch"
    assert p_boost.actions[0].control == {"action": "water_heater_boost"}

    p_wb = parse_voice_command_offline("Wattpilot auf Eco stellen", all_devs)
    assert p_wb.intent == "switch"
    assert p_wb.actions[0].control == {"action": "wallbox_mode", "mode": "Eco"}

    p_wifi = parse_voice_command_offline("Gast-WLAN einschalten", all_devs)
    assert p_wifi.intent == "switch"
    assert p_wifi.actions[0].control == {"action": "router_guest_wifi", "on": True}

    # Test /api/devices/{id}/control dispatching HA service calls
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results(all_devs)

    service_calls: list[tuple[str, str, dict]] = []

    async def _fake_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        service_calls.append((domain, service, data))
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _fake_call_service)

    with TestClient(app) as client:
        r_wb = client.post(
            f"/api/devices/{wb.id}/control",
            json={"action": "wallbox_current", "current_a": 10},
        )
        assert r_wb.status_code == 200
        assert r_wb.json()["device"]["extra"]["max_current_a"] == 10

        r_trv = client.post(
            f"/api/devices/{trv.id}/control",
            json={"action": "climate_temperature", "temperature": 21.5},
        )
        assert r_trv.status_code == 200
        assert r_trv.json()["device"]["extra"]["target_temp"] == 21.5

        r_ww = client.post(
            f"/api/devices/{vitocal.id}/control",
            json={"action": "water_heater_boost"},
        )
        assert r_ww.status_code == 200

        r_ps = client.post(
            f"/api/devices/{ps.id}/control",
            json={"action": "powerstation_dc", "on": True},
        )
        assert r_ps.status_code == 200
        assert r_ps.json()["device"]["extra"]["dc_on"] is True

        r_wifi = client.post(
            "/api/devices/fritz-1/control",
            json={"action": "router_guest_wifi", "on": True},
        )
        assert r_wifi.status_code == 200
        assert r_wifi.json()["device"]["extra"]["guest_wifi_on"] is True

    assert service_calls == [
        ("number", "set_value", {"entity_id": "number.wattpilot_1_max_charging_current", "value": 10}),
        ("climate", "set_temperature", {"entity_id": "climate.shellyblutrv_f844773a2763", "temperature": 21.5}),
        ("button", "press", {"entity_id": "button.e3_vitocal_einmalige_aufladung_aktivieren"}),
        ("switch", "turn_on", {"entity_id": "switch.elite_200_v22517001688174_dc"}),
        ("switch", "turn_on", {"entity_id": "switch.fritz_box_6591_cable_vodafone_wi_fi_fritz_box_gastzugang"}),
    ]


@pytest.mark.asyncio
async def test_device_reorder_persistence_and_subset_isolation(tmp_path: Path) -> None:
    devices_file = tmp_path / "devices.json"
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=devices_file,
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results(
        [
            Device(id="k-a", ip="192.168.178.10", type="shelly_gen2", name="Alpha", room="Keller", favorite=True),
            Device(id="k-b", ip="192.168.178.11", type="shelly_gen2", name="Beta", room="Keller", favorite=True),
            Device(id="w-c", ip="192.168.178.12", type="shelly_gen2", name="Gamma", room="Wohnzimmer", favorite=False),
            Device(id="w-d", ip="192.168.178.13", type="shelly_gen2", name="Delta", room="Wohnzimmer", favorite=False),
        ]
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            init_msg = json.loads(ws.receive_text())
            assert init_msg["type"] == "init"
            initial_ids = [d["id"] for d in init_msg["devices"]]
            assert initial_ids == ["k-a", "k-b", "w-d", "w-c"]  # Keller: Alpha, Beta; Wohnzimmer: Delta, Gamma

            # Reorder only the Keller subset (e.g. inside Favoriten or room Keller)
            resp = client.put("/api/devices/reorder", json={"ordered_ids": ["k-b", "k-a"]})
            assert resp.status_code == 200
            body = resp.json()
            assert [d["id"] for d in body["devices"]] == ["k-b", "k-a", "w-d", "w-c"]

            # WebSocket clients receive devices_sync with updated sort_order
            sync_msg = json.loads(ws.receive_text())
            assert sync_msg["type"] == "devices_sync"
            assert [d["id"] for d in sync_msg["devices"]] == ["k-b", "k-a", "w-d", "w-c"]

        # Reorder only Wohnzimmer subset — Keller order must remain untouched!
        resp2 = client.put("/api/devices/reorder", json={"ordered_ids": ["w-c", "w-d"]})
        assert resp2.status_code == 200
        assert [d["id"] for d in resp2.json()["devices"]] == ["k-b", "k-a", "w-c", "w-d"]

        # Empty / invalid reorder list returns 400
        bad = client.put("/api/devices/reorder", json={"ordered_ids": []})
        assert bad.status_code == 400

    # Verify sort_order persists across reload from disk
    reloaded = DeviceStore(devices_file)
    reloaded.load_sync()
    reloaded_devices = await reloaded.list_devices()
    assert [d.id for d in reloaded_devices] == ["k-b", "k-a", "w-c", "w-d"]
    assert [d.sort_order for d in reloaded_devices] == [0, 1, 2, 3]


@pytest.mark.asyncio
async def test_shelly_addon_external_temperature_and_humidity_separation(tmp_path: Path) -> None:
    from app.controllers import extract_shelly_gen1_rich, extract_shelly_gen2_rich

    # Gen2 Shelly Plus 1 + Plus Add-On (like Garagentor 2: internal PCB 38.2°C vs Add-On 7.8°C & 63.4% RH)
    gen2_full = {
        "switch:0": {"output": False, "temperature": {"tC": 38.2, "tF": 100.8}},
        "temperature:100": {"id": 100, "tC": 7.8, "tF": 46.0},
        "humidity:100": {"id": 100, "rh": 63.4},
        "wifi": {"rssi": -68},
    }
    caps2, extra2 = extract_shelly_gen2_rich(gen2_full)
    assert "ext_temperature" in caps2
    assert "humidity" in caps2
    assert extra2["sensor_temp_c"] == 7.8
    assert extra2["sensor_humidity_pct"] == 63.4
    assert extra2["temperature_c"] == 38.2  # Internal chip temp stays separate

    # Partial NotifyStatus with ONLY switch:0 must NOT overwrite sensor_temp_c when merged in DeviceStore
    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    await store.merge_scan_results(
        [Device(id="cc:7b:5c:0b:de:44", ip="192.168.178.75", type="shelly_gen2", name="Garagentor 2", room="Garage")]
    )
    await store.update_runtime_state("cc:7b:5c:0b:de:44", is_on=False, online=True, capabilities=caps2, extra=extra2)

    partial_caps, partial_extra = extract_shelly_gen2_rich(
        {"switch:0": {"output": False, "temperature": {"tC": 39.1}}}
    )
    dev, _ = await store.update_runtime_state(
        "cc:7b:5c:0b:de:44", online=True, capabilities=partial_caps, extra=partial_extra
    )
    assert dev is not None
    assert dev.extra["sensor_temp_c"] == 7.8
    assert dev.extra["sensor_humidity_pct"] == 63.4
    assert dev.extra["temperature_c"] == 39.1

    # Partial NotifyStatus with ONLY temperature:100 updates sensor_temp_c live
    temp_caps, temp_extra = extract_shelly_gen2_rich({"temperature:100": {"id": 100, "tC": 8.1}})
    dev2, changed2 = await store.update_runtime_state(
        "cc:7b:5c:0b:de:44", online=True, capabilities=temp_caps, extra=temp_extra
    )
    assert changed2 is True
    assert dev2 is not None and dev2.extra["sensor_temp_c"] == 8.1

    # Gen1 Temperature/Humidity Add-On
    gen1_payload = {
        "relays": [{"ison": False}],
        "tmp": {"tC": 41.5},
        "ext_temperature": {"0": {"hwID": "abc", "tC": 7.4}},
        "ext_humidity": {"0": {"hwID": "abc", "hum": 58.2}},
    }
    caps1, extra1 = extract_shelly_gen1_rich(gen1_payload)
    assert "ext_temperature" in caps1
    assert "humidity" in caps1
    assert extra1["sensor_temp_c"] == 7.4
    assert extra1["sensor_humidity_pct"] == 58.2
    assert extra1["temperature_c"] == 41.5


def test_android_apk_download_endpoint(tmp_path: Path) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "./download/OfflineHome.apk" in index_resp.text

        apk_resp = client.get("/download/OfflineHome.apk")
        assert apk_resp.status_code == 200
        assert "application/vnd.android.package-archive" in apk_resp.headers["content-type"]
        assert apk_resp.content[:4] == b"PK\x03\x04"
        assert len(apk_resp.content) > 50_000


def test_windows_exe_download_endpoint(tmp_path: Path) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "./download/OfflineHome.exe" in index_resp.text

        exe_resp = client.get("/download/OfflineHome.exe")
        assert exe_resp.status_code == 200
        assert "application/vnd.microsoft.portable-executable" in exe_resp.headers["content-type"]
        assert exe_resp.content[:2] == b"MZ"
        assert len(exe_resp.content) > 500_000


@pytest.mark.asyncio
async def test_voice_digit_matching_temp_queries_and_gemini_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.voice import parse_voice_command_gemini, parse_voice_command_offline

    devs = [
        Device(id="g1", ip="192.168.178.123", type="shelly_gen2", name="Garagentor 1", room="Garage", safety_mode="confirm"),
        Device(
            id="g2",
            ip="192.168.178.75",
            type="shelly_gen2",
            name="Garagentor2",
            room="Garage",
            safety_mode="confirm",
            extra={"sensor_temp_c": 7.8, "sensor_humidity_pct": 63.4},
        ),
        Device(
            id="vitocal",
            type="ha_climate",
            name="E3 Vitocal 16 Heizung",
            room="Heizungskeller",
            capabilities=["climate", "water_heater", "water_heater_boost"],
            extra={"outdoor_temp": 2.3, "ww_current_temp": 49.0, "ww_target_temp": 50.0},
        ),
    ]

    # 1) "Mach Garagentor 2 auf" must match ONLY Garagentor2 (never Garagentor 1!)
    p_g2 = parse_voice_command_offline("Mach Garagentor 2 auf", devs)
    assert p_g2.intent == "switch"
    assert [a.device_id for a in p_g2.actions] == ["g2"]
    assert p_g2.actions[0].on is True
    assert p_g2.require_confirm is True

    # 2) Offline temperature queries
    p_out = parse_voice_command_offline("Wie kalt ist es draußen?", devs)
    assert p_out.intent == "query"
    assert "2,3 °C" in p_out.reply

    p_gar = parse_voice_command_offline("Wie warm ist es in der Garage?", devs)
    assert p_gar.intent == "query"
    assert "7,8 °C" in p_gar.reply
    assert "63 %" in p_gar.reply

    # 3) Invalid model ("gemini-4-hydrogen") automatically falls back to "gemini-2.5-flash" and supports rich controls
    called_urls: list[str] = []

    class _FakeResp:
        def __init__(self, status: int, body: dict | str) -> None:
            self.status = status
            self._body = body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def text(self) -> str:
            return self._body if isinstance(self._body, str) else json.dumps(self._body)

        async def json(self, content_type=None):
            return self._body

    class _FakeSession:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, url: str, **kwargs):
            called_urls.append(url)
            if "gemini-4-hydrogen" in url:
                return _FakeResp(404, '{"error":{"message":"models/gemini-4-hydrogen is not found"}}')
            return _FakeResp(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "intent": "switch",
                                                "reply": "Warmwasser Boost wird aktiviert.",
                                                "actions": [
                                                    {
                                                        "id": "vitocal",
                                                        "on": True,
                                                        "control": {"action": "water_heater_boost"},
                                                    }
                                                ],
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr("app.voice.aiohttp.ClientSession", _FakeSession)

    plan = await parse_voice_command_gemini(
        "Mach mal bitte das Warmwasser extra heiß",
        devs,
        api_key="dummy-key",
        model="gemini-4-hydrogen",
    )
    assert plan is not None
    assert plan.source == "gemini"
    assert plan.intent == "switch"
    assert len(plan.actions) == 1
    assert plan.actions[0].device_id == "vitocal"
    assert plan.actions[0].control == {"action": "water_heater_boost"}
    assert len(called_urls) == 2
    assert "gemini-4-hydrogen" in called_urls[0]
    assert "gemini-3.5-flash-lite" in called_urls[1]


@pytest.mark.asyncio
async def test_slow_ble_trv_background_delivery_no_false_502(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    trv = Device(
        id="ha_climate:climate.shellyblutrv_f844773a2763",
        type="ha_climate",
        name="Heizkörper Partykeller",
        room="Partykeller",
        ha_entity_id="climate.shellyblutrv_f844773a2763",
        capabilities=["climate"],
        extra={"current_temp": 18.0, "target_temp": 18.0, "entities": {"climate": "climate.shellyblutrv_f844773a2763"}},
    )
    await app.state.runtime.store.merge_scan_results([trv])

    finished_event = asyncio.Event()
    recorded_timeout: list[float] = []

    async def _slow_ble_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        recorded_timeout.append(timeout)
        await asyncio.sleep(2.8)  # Simulates slow Bluetooth wake-up > 2.5s shield window
        finished_event.set()
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _slow_ble_call_service)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post(
            f"/api/devices/{trv.id}/control",
            json={"action": "climate_temperature", "temperature": 21.0},
        )
        assert resp.status_code == 200
        assert resp.json()["device"]["extra"]["target_temp"] == 21.0
        assert recorded_timeout == [30.0]

        # Background task must continue uninterrupted and finish cleanly
        await asyncio.wait_for(finished_event.wait(), timeout=2.0)
        assert finished_event.is_set()


def test_vitocal_flow_temp_not_reported_as_room_temp() -> None:
    from app.ha_rich import build_rich_ha_devices_from_states

    states = [
        {
            "entity_id": "climate.e3_vitocal_heizung",
            "state": "auto",
            "attributes": {
                "friendly_name": "E3 Vitocal 16 Heizung",
                "hvac_modes": ["off", "auto"],
                "current_temperature": 32.3,
                "temperature": 18,
                "min_temp": 3,
                "max_temp": 60,
                "target_temp_step": 1,
                "preset_mode": "sleep",
                "active_vicare_program": "reducedHeating",
            },
        },
        {
            "entity_id": "sensor.e3_vitocal_16_kesselvorlauftemperatur",
            "state": "34.2",
            "attributes": {"friendly_name": "E3 Vitocal 16 Kesselvorlauftemperatur"},
        },
        {
            "entity_id": "sensor.e3_vitocal_primarkreis_vorlauftemperatur",
            "state": "3.4",
            "attributes": {"friendly_name": "E3 Vitocal 16 Primärkreis-Vorlauftemperatur"},
        },
        {
            "entity_id": "sensor.e3_vitocal_vorlauftemperatur",
            "state": "32.3",
            "attributes": {"friendly_name": "E3 Vitocal 16 Vorlauftemperatur"},
        },
        {
            "entity_id": "sensor.e3_vitocal_rucklauftemperatur",
            "state": "35.4",
            "attributes": {"friendly_name": "E3 Vitocal 16 Rücklauftemperatur"},
        },
        {
            "entity_id": "sensor.e3_vitocal_aussentemperatur",
            "state": "2.6",
            "attributes": {"friendly_name": "E3 Vitocal 16 Außentemperatur"},
        },
        {
            "entity_id": "water_heater.e3_vitocal_warmwasser",
            "state": "on",
            "attributes": {
                "friendly_name": "E3 Vitocal 16 Warmwasser",
                "current_temperature": 43.3,
                "temperature": 48,
            },
        },
    ]

    devices = build_rich_ha_devices_from_states(states)
    assert len(devices) == 1
    vitocal = devices[0]
    assert vitocal.extra["current_temp"] is None
    assert vitocal.extra["current_temp_is_flow"] is True
    assert vitocal.extra["flow_temp"] == 32.3
    assert vitocal.extra["return_temp"] == 35.4
    assert vitocal.extra["outdoor_temp"] == 2.6
    assert vitocal.extra["temp_step"] == 1.0
    assert vitocal.extra["active_program"] == "reducedHeating"


@pytest.mark.asyncio
async def test_wattpilot_hardware_energy_and_next_trip_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from app.ha_rich import build_rich_ha_devices_from_states

    states = [
        {
            "entity_id": "select.wattpilot_1_charging_mode",
            "state": "Default",
            "attributes": {"options": ["Default", "Eco", "Next Trip"]},
        },
        {"entity_id": "sensor.wattpilot_1_charging_power", "state": "10780", "attributes": {"unit_of_measurement": "W"}},
        {"entity_id": "sensor.wattpilot_1_carstate", "state": "Charging", "attributes": {}},
        {"entity_id": "sensor.wattpilot_1_carconnected", "state": "charging", "attributes": {}},
        {
            "entity_id": "sensor.wattpilot_1_connection_charged",
            "state": "3127.8",
            "attributes": {"unit_of_measurement": "Wh"},
        },
        {
            "entity_id": "sensor.wattpilot_33053865_wattpilot_1_energie_heute",
            "state": "17.14",
            "attributes": {"unit_of_measurement": "kWh"},
        },
        {
            "entity_id": "sensor.wattpilot_1_totally_charged",
            "state": "19833288",
            "attributes": {"unit_of_measurement": "Wh"},
        },
        {
            "entity_id": "sensor.wattpilot_33053865_wattpilot_1_energie_gesamt",
            "state": "3773.33",
            "attributes": {"unit_of_measurement": "kWh"},
        },
        {
            "entity_id": "number.wattpilot_1_next_trip_charging",
            "state": "30000",
            "attributes": {"unit_of_measurement": "Wh"},
        },
    ]

    devices = build_rich_ha_devices_from_states(states)
    assert len(devices) == 1
    wb = devices[0]
    # Must prefer hardware connection_charged (3.13 kWh) over drifted utility meter (17.14 kWh)
    assert wb.extra["session_kwh"] == 3.13
    assert wb.extra["day_kwh"] == 3.13
    assert wb.extra["total_kwh"] == 19833.29
    assert wb.extra["next_trip_kwh"] == 30.0
    assert wb.extra["car_connected_bool"] is True

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results([wb])

    calls: list[tuple[str, str, dict]] = []

    async def _fake_get_device_id(session, entity_id: str, *, timeout: float = 5.0) -> str | None:
        return "4d4b0bcdb834eee1cc7ac7fb87b9c112"

    async def _fake_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        calls.append((domain, service, data))
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "get_device_id_for_entity", _fake_get_device_id)
    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _fake_call_service)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r_time = await client.post(
            f"/api/devices/{wb.id}/control",
            json={"action": "wallbox_next_trip_time", "trigger_time": "06:45"},
        )
        assert r_time.status_code == 200
        assert r_time.json()["device"]["extra"]["next_trip_time"] == "06:45"
        assert calls[-1] == (
            "wattpilot",
            "set_next_trip",
            {"device_id": "4d4b0bcdb834eee1cc7ac7fb87b9c112", "trigger_time": "06:45:00"},
        )

        r_kwh = await client.post(
            f"/api/devices/{wb.id}/control",
            json={"action": "wallbox_next_trip_kwh", "energy_kwh": 35},
        )
        assert r_kwh.status_code == 200
        assert r_kwh.json()["device"]["extra"]["next_trip_kwh"] == 35.0
        assert calls[-1] == (
            "number",
            "set_value",
            {"entity_id": "number.wattpilot_1_next_trip_charging", "value": 35000},
        )


@pytest.mark.asyncio
async def test_bluetti_ac_dc_independent_safety_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    bluetti = Device(
        id="ha_powerstation:bluetti_elite_200",
        type="ha_powerstation",
        name="Bluetti Elite 200",
        room="Technik",
        capabilities=["powerstation"],
        is_on=True,
        extra={
            "ac_on": True,
            "dc_on": False,
            "ac_power_w": 70.0,
            "dc_power_w": 0.0,
            "entities": {
                "ac": "switch.bluetti_ac_output",
                "dc": "switch.bluetti_dc_output",
            },
        },
    )
    await app.state.runtime.store.merge_scan_results([bluetti])

    calls: list[tuple[str, str, dict]] = []

    async def _fake_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        calls.append((domain, service, data))
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _fake_call_service)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Configure AC=readonly (UPS protection) and DC=normal
        upd = await client.put(
            f"/api/devices/{bluetti.id}",
            json={"ac_safety_mode": "readonly", "dc_safety_mode": "normal", "safety_mode": "confirm"},
        )
        assert upd.status_code == 200
        assert upd.json()["device"]["ac_safety_mode"] == "readonly"
        assert upd.json()["device"]["dc_safety_mode"] == "normal"

        # AC toggle must be blocked with HTTP 403
        r_ac = await client.post(
            f"/api/devices/{bluetti.id}/control",
            json={"action": "powerstation_ac", "on": False},
        )
        assert r_ac.status_code == 403
        assert len(calls) == 0

        # DC toggle must still succeed
        r_dc = await client.post(
            f"/api/devices/{bluetti.id}/control",
            json={"action": "powerstation_dc", "on": True},
        )
        assert r_dc.status_code == 200
        assert calls[-1] == ("switch", "turn_on", {"entity_id": "switch.bluetti_dc_output"})

        # Flip to AC=normal, DC=readonly
        upd2 = await client.put(
            f"/api/devices/{bluetti.id}",
            json={"ac_safety_mode": "normal", "dc_safety_mode": "readonly"},
        )
        assert upd2.status_code == 200
        r_dc2 = await client.post(
            f"/api/devices/{bluetti.id}/control",
            json={"action": "powerstation_dc", "on": False},
        )
        assert r_dc2.status_code == 403
        r_ac2 = await client.post(
            f"/api/devices/{bluetti.id}/control",
            json={"action": "powerstation_ac", "on": False},
        )
        assert r_ac2.status_code == 200
        assert calls[-1] == ("switch", "turn_off", {"entity_id": "switch.bluetti_ac_output"})


@pytest.mark.asyncio
async def test_slow_bluetti_background_delivery_and_voice_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    bluetti = Device(
        id="ha_powerstation:elite_200_v22517001688174",
        type="ha_powerstation",
        name="Bluetti Elite 200 V2",
        room="Heizungskeller",
        capabilities=["powerstation"],
        is_on=True,
        extra={
            "ac_on": True,
            "dc_on": False,
            "entities": {
                "ac": "switch.elite_200_v22517001688174_ac",
                "dc": "switch.elite_200_v22517001688174_dc",
            },
        },
    )
    await app.state.runtime.store.merge_scan_results([bluetti])

    finished_event = asyncio.Event()
    recorded_timeout: list[float] = []

    async def _slow_bluetti_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        recorded_timeout.append(timeout)
        await asyncio.sleep(2.8)  # Exceeds 2.5s shield window — must continue in background
        finished_event.set()
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _slow_bluetti_call_service)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Voice command with truncated STT ("luetti DC einschalten") must work without false unreachable error
        r_voice = await client.post("/api/voice/command", json={"text": "luetti DC einschalten"})
        assert r_voice.status_code == 200
        body = r_voice.json()
        assert body["status"] == "ok"
        assert body["failed"] == []
        assert body["executed"][0]["extra"]["dc_on"] is True
        assert recorded_timeout == [30.0]

        await asyncio.wait_for(finished_event.wait(), timeout=2.0)
        assert finished_event.is_set()


@pytest.mark.asyncio
async def test_keller_pc_discovery_controls_and_voice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from app.ha_rich import build_rich_ha_devices_from_states

    states = [
        {
            "entity_id": "switch.keller_pc",
            "state": "on",
            "attributes": {"friendly_name": "Keller-PC"},
        },
        {
            "entity_id": "button.keller_pc_standby",
            "state": "2026-12-11T02:56:36+00:00",
            "attributes": {"friendly_name": "Keller PC Standby"},
        },
    ]

    # Case 1: Only standby button present (no shutdown service yet)
    devs = build_rich_ha_devices_from_states(states)
    assert len(devs) == 1
    pc = devs[0]
    assert pc.id == "ha_pc:keller_pc"
    assert pc.name == "Keller PC"
    assert pc.room == "Partykeller"
    assert pc.is_on is True
    assert pc.extra["has_standby"] is True
    assert pc.extra["has_shutdown"] is False

    # Case 2: With rest_command.keller_pc_shutdown available -> auto-detected!
    devs2 = build_rich_ha_devices_from_states(
        states, services_by_domain={"rest_command": {"keller_pc_standby", "keller_pc_shutdown"}}
    )
    pc2 = devs2[0]
    assert pc2.extra["has_shutdown"] is True
    assert pc2.extra["entities"]["shutdown_service"] == "rest_command.keller_pc_shutdown"

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results([pc2])

    calls: list[tuple[str, str, dict]] = []

    async def _fake_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        calls.append((domain, service, data))
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _fake_call_service)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r_wake = await client.post(f"/api/devices/{pc2.id}/control", json={"action": "pc_wake"})
        assert r_wake.status_code == 200
        assert calls[-1] == ("switch", "turn_on", {"entity_id": "switch.keller_pc"})

        r_sb = await client.post(f"/api/devices/{pc2.id}/control", json={"action": "pc_standby"})
        assert r_sb.status_code == 200
        assert calls[-1] == ("button", "press", {"entity_id": "button.keller_pc_standby"})

        r_sd = await client.post(f"/api/devices/{pc2.id}/control", json={"action": "pc_shutdown"})
        assert r_sd.status_code == 200
        assert calls[-1] == ("rest_command", "keller_pc_shutdown", {})

        # Offline voice command: Standby
        r_v = await client.post("/api/voice/command", json={"text": "Keller PC in Standby"})
        assert r_v.status_code == 200
        assert r_v.json()["status"] == "ok"
        assert calls[-1] == ("button", "press", {"entity_id": "button.keller_pc_standby"})


def test_keller_pc_three_state_standby_vs_off_detection() -> None:
    from app.ha_rich import build_rich_ha_devices_from_states

    # 1. Standby pressed 13s before switch went off -> pc_state == "standby"
    states_standby = [
        {
            "entity_id": "switch.keller_pc",
            "state": "off",
            "last_changed": "2026-12-12T12:32:00+00:00",
            "attributes": {"friendly_name": "Keller-PC"},
        },
        {
            "entity_id": "button.keller_pc_standby",
            "state": "2026-12-12T12:31:47+00:00",
            "attributes": {"friendly_name": "Keller PC Standby"},
        },
        {
            "entity_id": "button.keller_pc_herunterfahren",
            "state": "unknown",
            "attributes": {"friendly_name": "Keller PC Herunterfahren"},
        },
    ]
    pc_sb = build_rich_ha_devices_from_states(states_standby)[0]
    assert pc_sb.is_on is False
    assert pc_sb.extra["pc_state"] == "standby"

    # 2. Shutdown pressed more recently than standby -> pc_state == "off"
    states_off = [
        {
            "entity_id": "switch.keller_pc",
            "state": "off",
            "last_changed": "2026-12-12T13:05:15+00:00",
            "attributes": {"friendly_name": "Keller-PC"},
        },
        {
            "entity_id": "button.keller_pc_standby",
            "state": "2026-12-12T12:31:47+00:00",
            "attributes": {"friendly_name": "Keller PC Standby"},
        },
        {
            "entity_id": "button.keller_pc_herunterfahren",
            "state": "2026-12-12T13:05:00+00:00",
            "attributes": {"friendly_name": "Keller PC Herunterfahren"},
        },
    ]
    pc_off = build_rich_ha_devices_from_states(states_off)[0]
    assert pc_off.is_on is False
    assert pc_off.extra["pc_state"] == "off"

    # 3. Explicit sensor.keller_pc_status overrides cleanly
    states_sensor = states_off + [
        {
            "entity_id": "sensor.keller_pc_status",
            "state": "Standby",
            "attributes": {"friendly_name": "Keller PC Status"},
        }
    ]
    pc_sens = build_rich_ha_devices_from_states(states_sensor)[0]
    assert pc_sens.extra["pc_state"] == "standby"


@pytest.mark.asyncio
async def test_fronius_solar_api_extractors_and_polling_offline_tolerant(
    tmp_path: Path,
) -> None:
    from app.controllers import (
        extract_fronius_inverter_data,
        extract_fronius_storage_data,
    )

    # 1. CommonInverterData extractor (full payload)
    inv_payload = {
        "Body": {
            "Data": {
                "UDC": {"Unit": "V", "Value": 520.4},
                "IDC": {"Unit": "A", "Value": 4.5},
                "UDC_2": {"Unit": "V", "Value": 310.0},
                "IDC_2": {"Unit": "A", "Value": 2.0},
                "FAC": {"Unit": "Hz", "Value": 50.01},
                "DeviceStatus": {"StatusCode": 7, "ErrorCode": 0},
            }
        }
    }
    inv_data = extract_fronius_inverter_data(inv_payload)
    assert inv_data["mppt"] == {
        "s1_v": 520.4,
        "s1_a": 4.5,
        "s1_w": 2341.8,
        "s2_v": 310.0,
        "s2_a": 2.0,
        "s2_w": 620.0,
    }
    assert inv_data["ac_freq_hz"] == 50.01
    assert inv_data["inverter_status_code"] == 7
    assert inv_data["inverter_status_label"] == "Betrieb"
    assert inv_data["inverter_error_code"] == 0

    # Missing/partial fields must never crash
    assert extract_fronius_inverter_data({}) == {}
    partial_inv = extract_fronius_inverter_data(
        {"Body": {"Data": {"UDC": {"Value": 400.0}, "DeviceStatus": {"StatusCode": 11}}}}
    )
    assert partial_inv["mppt"] == {"s1_v": 400.0}
    assert partial_inv["inverter_status_label"] == "Nacht / Standby"

    # 2. StorageRealtimeData extractor (full + missing)
    sto_payload = {
        "Body": {
            "Data": {
                "0": {
                    "Controller": {
                        "Voltage_DC": 423.3,
                        "Current_DC": 7.1,
                        "Temperature_Cell": 22.8,
                        "Status_BatteryCell": 3.0,
                        "Enable": 1,
                        "Details": {"Manufacturer": "BYD", "Model": "Battery-Box Premium HVS"},
                    }
                }
            }
        }
    }
    sto_data = extract_fronius_storage_data(sto_payload, battery_w=-3005.0)
    assert sto_data["storage_dc_v"] == 423.3
    assert sto_data["storage_temp_c"] == 22.8
    assert sto_data["storage_cell_status"] == 3
    assert sto_data["storage_cell_status_label"] == "Normal"
    assert sto_data["storage_enabled"] is True
    assert sto_data["storage_charge_state"] == "Lädt"
    assert "BYD" in sto_data["storage_model"]
    assert extract_fronius_storage_data({}) == {}

    # 3. Live _poll_single_fronius against mock Fronius server (both full & fault-tolerant partial)
    fail_optional = False

    async def handle_powerflow(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "Body": {
                    "Data": {
                        "Site": {
                            "P_PV": 2960.0,
                            "P_Load": -850.0,
                            "P_Grid": -110.0,
                            "P_Akku": -2000.0,
                            "rel_Autonomy": 100.0,
                            "E_Day": 12450.0,
                            "E_Total": 38719700.0,
                        },
                        "Inverters": {"1": {"SOC": 42.4}},
                    }
                }
            }
        )

    async def handle_inv(_request: web.Request) -> web.Response:
        if fail_optional:
            return web.Response(status=500, text="error")
        return web.json_response(inv_payload)

    async def handle_sto(_request: web.Request) -> web.Response:
        if fail_optional:
            return web.Response(status=404, text="not found")
        return web.json_response(sto_payload)

    mock_web = web.Application()
    mock_web.router.add_get("/solar_api/v1/GetPowerFlowRealtimeData.fcgi", handle_powerflow)
    mock_web.router.add_get("/solar_api/v1/GetInverterRealtimeData.fcgi", handle_inv)
    mock_web.router.add_get("/solar_api/v1/GetStorageRealtimeData.cgi", handle_sto)
    runner = web.AppRunner(mock_web)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        settings = AppSettings(
            data_dir=tmp_path,
            devices_file=tmp_path / "devices.json",
            subnet="192.168.178.0/24",
            scan_timeout=0.5,
            gen1_poll_interval=60,
            fronius_poll_interval=60,
            supervisor_token=None,  # Pure offline mode (no HA)
            supervisor_api_base="http://supervisor/core/api",
            arp_table_path=tmp_path / "arp",
        )
        app = create_app(settings)
        rt = app.state.runtime
        rt.store.load_sync()
        dev = Device(
            id="fronius-gen24-1",
            ip=f"127.0.0.1:{port}",
            type="fronius",
            name="Fronius GEN24",
            room="Heizungskeller",
            web_url=f"http://127.0.0.1:{port}",
            visible=True,
        )
        await rt.store.merge_scan_results([dev])

        async with aiohttp.ClientSession() as sess:
            rt.controllers._http_session = sess
            await rt.controllers._poll_single_fronius(dev)
            updated = await rt.store.get_device(dev.id)
            assert updated is not None
            # Existing PowerFlow keys preserved
            assert updated.extra["pv_w"] == 2960.0
            assert updated.extra["load_w"] == 850.0
            assert updated.extra["grid_w"] == -110.0
            assert updated.extra["battery_w"] == -2000.0
            assert updated.extra["battery_soc"] == 42.0
            assert updated.extra["autonomy_pct"] == 100.0
            assert updated.extra["day_kwh"] == 12.45
            assert updated.extra["total_kwh"] == 38719.7
            # Extended local diagnostics added
            assert updated.extra["mppt"]["s1_w"] == 2341.8
            assert updated.extra["mppt"]["s2_w"] == 620.0
            assert updated.extra["ac_freq_hz"] == 50.01
            assert updated.extra["inverter_status_code"] == 7
            assert updated.extra["storage_dc_v"] == 423.3
            assert updated.extra["storage_temp_c"] == 22.8
            assert "byd" not in updated.extra  # Offline mode without HA

            # Now simulate failing optional endpoints -> PowerFlow still succeeds cleanly
            fail_optional = True
            await rt.controllers._poll_single_fronius(dev)
            updated2 = await rt.store.get_device(dev.id)
            assert updated2 is not None
            assert updated2.extra["pv_w"] == 2960.0
            rt.controllers._http_session = None

        # Offline control call returns clean HTTP 502 without crashing
        with TestClient(app) as client:
            r_off = client.post(
                f"/api/devices/{dev.id}/control",
                json={"action": "fronius_min_reserve", "value": 20},
            )
            assert r_off.status_code == 502
            assert "Offline" in r_off.json()["detail"] or "nicht verfügbar" in r_off.json()["detail"]
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_fronius_byd_ha_enrichment_and_control_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ha_rich import build_web_enrichments_from_states, extract_byd_fronius_enrichment

    # Graceful None when no BYD/Fronius entities exist in HA
    assert extract_byd_fronius_enrichment([]) is None
    assert extract_byd_fronius_enrichment([{"entity_id": "sensor.other", "state": "1"}]) is None

    byd_states = [
        {"entity_id": "sensor.byd_tower_1_state_of_health", "state": "92", "attributes": {}},
        {"entity_id": "sensor.byd_tower_2_state_of_health", "state": "95", "attributes": {}},
        {"entity_id": "sensor.byd_tower_1_soc_diagnosis", "state": "60.1", "attributes": {}},
        {"entity_id": "sensor.byd_tower_2_soc_diagnosis", "state": "23.3", "attributes": {}},
        {"entity_id": "sensor.byd_tower_1_max_cell_voltage_mv", "state": "3314", "attributes": {}},
        {"entity_id": "sensor.byd_tower_1_min_cell_voltage_mv", "state": "3295", "attributes": {}},
        {"entity_id": "sensor.byd_tower_2_max_cell_voltage_mv", "state": "3304", "attributes": {}},
        {"entity_id": "sensor.byd_tower_2_min_cell_voltage_mv", "state": "3292", "attributes": {}},
        {"entity_id": "sensor.byd_tower_1_balancing_count", "state": "0", "attributes": {}},
        {"entity_id": "sensor.byd_tower_2_balancing_count", "state": "2", "attributes": {}},
        {"entity_id": "sensor.byd_t1_modul_1_spannungs_delta", "state": "11", "attributes": {}},
        {"entity_id": "sensor.byd_t1_modul_2_spannungs_delta", "state": "7", "attributes": {}},
        {"entity_id": "sensor.byd_t1_modul_3_spannungs_delta", "state": "6", "attributes": {}},
        {"entity_id": "sensor.byd_t1_modul_4_spannungs_delta", "state": "14", "attributes": {}},
        {"entity_id": "sensor.byd_t2_modul_1_spannungs_delta", "state": "2", "attributes": {}},
        {"entity_id": "sensor.byd_t2_modul_2_spannungs_delta", "state": "11", "attributes": {}},
        {"entity_id": "sensor.byd_t2_modul_3_spannungs_delta", "state": "4", "attributes": {}},
        {"entity_id": "sensor.byd_t2_modul_4_spannungs_delta", "state": "2", "attributes": {}},
        {"entity_id": "sensor.byd_error_number", "state": "0", "attributes": {}},
        {"entity_id": "sensor.byd_error_string", "state": "No Error", "attributes": {}},
        {"entity_id": "input_boolean.byd_kalibrierung_aktiv", "state": "on", "attributes": {}},
        {"entity_id": "input_boolean.byd_kalibrierung_auto_monatlich", "state": "on", "attributes": {}},
        {"entity_id": "input_select.byd_kalibrierung_status", "state": "Phase 1: Hauptladung (~3000 W)", "attributes": {}},
        {"entity_id": "input_datetime.byd_kalibrierung_letzte", "state": "2026-11-23 12:00:00", "attributes": {}},
        {"entity_id": "input_number.byd_kalibrierung_intervall_tage", "state": "30.0", "attributes": {}},
        {"entity_id": "switch.heizungskeller_gemeinholzer_begrenzung_der_entladeleistung_der_batterie", "state": "on", "attributes": {}},
        {"entity_id": "number.heizungskeller_gemeinholzer_grenzwert_fur_die_entladeleistung_der_batterie", "state": "-15.0", "attributes": {}},
        {"entity_id": "number.heizungskeller_gemeinholzer_mindestreserve_der_batterie", "state": "5.0", "attributes": {}},
    ]

    fronius_dev = Device(
        id="fronius-gen24-ha",
        ip="192.168.178.40",
        type="fronius",
        name="Fronius GEN24",
        room="Heizungskeller",
        web_url="http://192.168.178.40",
        visible=True,
    )
    enrichments = build_web_enrichments_from_states(byd_states, [fronius_dev])
    assert fronius_dev.id in enrichments
    caps, extra = enrichments[fronius_dev.id]
    assert "byd_diag" in caps
    byd = extra["byd"]
    assert len(byd["towers"]) == 2
    assert byd["towers"][0]["soh_pct"] == 92
    assert byd["towers"][0]["cell_delta_mv"] == 19
    assert byd["towers"][0]["module_deltas_mv"] == {"m1": 11, "m2": 7, "m3": 6, "m4": 14}
    assert byd["towers"][1]["balancing_count"] == 2
    assert byd["error_number"] == 0
    assert byd["calibration"]["active"] is True
    assert byd["calibration"]["auto_monthly"] is True
    assert byd["calibration"]["interval_days"] == 30
    # -15 % during calibration is forced grid charge, NOT Entladesperre (0 %)
    assert byd["controls"]["discharge_block_active"] is False
    assert byd["controls"]["min_reserve_pct"] == 5

    fronius_dev.capabilities = caps
    fronius_dev.extra = extra

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results([fronius_dev])

    service_calls: list[tuple[str, str, dict]] = []

    async def _fake_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        service_calls.append((domain, service, data))
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _fake_call_service)

    with TestClient(app) as client:
        # 1. Entladesperre must be blocked (HTTP 403) while calibration is active
        r_blocked = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_discharge_block", "on": True},
        )
        assert r_blocked.status_code == 403
        assert service_calls == []

        # 2. Stop calibration
        r_stop = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_calibration_active", "on": False},
        )
        assert r_stop.status_code == 200
        assert r_stop.json()["device"]["extra"]["byd"]["calibration"]["active"] is False

        # 3. Now activate Entladesperre -> sets number=0 and switch=on
        r_block_on = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_discharge_block", "on": True},
        )
        assert r_block_on.status_code == 200
        assert r_block_on.json()["device"]["extra"]["byd"]["controls"]["discharge_block_active"] is True

        # 4. Deactivate Entladesperre -> sets switch=off
        r_block_off = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_discharge_block", "on": False},
        )
        assert r_block_off.status_code == 200
        assert r_block_off.json()["device"]["extra"]["byd"]["controls"]["discharge_block_active"] is False

        # 5. Min reserve preset 20 %
        r_res = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_min_reserve", "value": 20},
        )
        assert r_res.status_code == 200
        assert r_res.json()["device"]["extra"]["byd"]["controls"]["min_reserve_pct"] == 20

        # 6. Toggle monthly auto off & start calibration
        r_auto = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_calibration_auto", "on": False},
        )
        assert r_auto.status_code == 200
        assert r_auto.json()["device"]["extra"]["byd"]["calibration"]["auto_monthly"] is False

        r_start = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_calibration_active", "on": True},
        )
        assert r_start.status_code == 200
        assert r_start.json()["device"]["extra"]["byd"]["calibration"]["active"] is True

        # 7. Invalid min reserve -> HTTP 400
        r_bad = client.post(
            f"/api/devices/{fronius_dev.id}/control",
            json={"action": "fronius_min_reserve", "value": 150},
        )
        assert r_bad.status_code == 400

    assert service_calls == [
        ("input_boolean", "turn_off", {"entity_id": "input_boolean.byd_kalibrierung_aktiv"}),
        (
            "number",
            "set_value",
            {
                "entity_id": "number.heizungskeller_gemeinholzer_grenzwert_fur_die_entladeleistung_der_batterie",
                "value": 0,
            },
        ),
        (
            "switch",
            "turn_on",
            {"entity_id": "switch.heizungskeller_gemeinholzer_begrenzung_der_entladeleistung_der_batterie"},
        ),
        (
            "switch",
            "turn_off",
            {"entity_id": "switch.heizungskeller_gemeinholzer_begrenzung_der_entladeleistung_der_batterie"},
        ),
        (
            "number",
            "set_value",
            {
                "entity_id": "number.heizungskeller_gemeinholzer_mindestreserve_der_batterie",
                "value": 20,
            },
        ),
        ("input_boolean", "turn_off", {"entity_id": "input_boolean.byd_kalibrierung_auto_monatlich"}),
        ("input_boolean", "turn_on", {"entity_id": "input_boolean.byd_kalibrierung_aktiv"}),
    ]


@pytest.mark.asyncio
async def test_vitocal_extended_telemetry_and_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ha_rich import build_rich_ha_devices_from_states

    vitocal_states = [
        {
            "entity_id": "climate.e3_vitocal_heizung",
            "state": "auto",
            "attributes": {
                "friendly_name": "E3 Vitocal 16 Heizung",
                "current_temperature": 42.0,
                "temperature": 22,
                "hvac_modes": ["off", "auto"],
                "preset_modes": ["comfort", "home", "sleep"],
                "preset_mode": "comfort",
                "active_vicare_program": "comfortHeating",
                "min_temp": 3,
                "max_temp": 37,
                "target_temp_step": 1,
            },
        },
        {"entity_id": "water_heater.e3_vitocal_warmwasser", "state": "on", "attributes": {"current_temperature": 43.5, "temperature": 48}},
        {"entity_id": "button.e3_vitocal_einmalige_aufladung_aktivieren", "state": "unknown", "attributes": {}},
        {"entity_id": "button.e3_vitocal_16_einmalige_ladung_deaktivieren", "state": "unknown", "attributes": {}},
        {"entity_id": "binary_sensor.e3_vitocal_einmalige_ladung", "state": "off", "attributes": {}},
        {"entity_id": "binary_sensor.e3_vitocal_kompressor", "state": "on", "attributes": {}},
        {"entity_id": "binary_sensor.e3_vitocal_heizkreisumwalzpumpe", "state": "on", "attributes": {}},
        {"entity_id": "binary_sensor.e3_vitocal_frostschutz", "state": "off", "attributes": {}},
        {"entity_id": "select.e3_vitocal_16_warmwasser_betriebsart", "state": "efficient", "attributes": {"options": ["efficient_with_min_comfort", "efficient", "off"]}},
        {"entity_id": "select.heizungskeller_e3_vitocal_16_betriebsart", "state": "heating", "attributes": {"options": ["heating", "standby"]}},
        {"entity_id": "number.e3_vitocal_komfort_heiztemperatur", "state": "22", "attributes": {"min": 3, "max": 37}},
        {"entity_id": "number.e3_vitocal_normale_heiztemperatur", "state": "20", "attributes": {"min": 3, "max": 37}},
        {"entity_id": "number.e3_vitocal_reduzierte_heiztemperatur", "state": "18", "attributes": {"min": 3, "max": 37}},
        {"entity_id": "number.e3_vitocal_steigung_der_heizkurve", "state": "0.9", "attributes": {"min": 0.2, "max": 3.5}},
        {"entity_id": "number.e3_vitocal_verschiebung_der_heizkurve", "state": "0", "attributes": {"min": -13, "max": 40}},
        {"entity_id": "sensor.e3_vitocal_aussentemperatur", "state": "1.9", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_vorlauftemperatur", "state": "42", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_rucklauftemperatur", "state": "41.4", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_puffertemperatur", "state": "42.5", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_vorlaufdruck", "state": "1.7", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_volumenstrom", "state": "1.95", "attributes": {}},
        {"entity_id": "sensor.heizungskeller_e3_vitocal_16_modulation_der_internen_pumpe", "state": "100.0", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_vitocal_leistung_positiv", "state": "3232", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_vitocal_thermische_leistung", "state": "4072", "attributes": {}},
        {"entity_id": "sensor.vitocal_tages_cop", "state": "3.4", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_saisonale_arbeitszahl", "state": "3.4", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_saisonale_arbeitszahl_heizung", "state": "3.3", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_saisonale_arbeitszahl_warmwasser", "state": "4.3", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_stromverbrauch_heute", "state": "17.6", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_heizung_stromverbrauch_heute", "state": "12.9", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_ww_stromverbrauch_heute", "state": "4.7", "attributes": {}},
        {"entity_id": "sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_heizung_heute", "state": "49.0", "attributes": {}},
        {"entity_id": "sensor.heizungskeller_e3_vitocal_16_warmeerzeugung_fur_warmwasser_heute", "state": "16.6", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_kompressorbetriebsstunden", "state": "3948", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_kompressorstarts", "state": "2024", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_heizstab_stunden", "state": "18", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_heizstab_starts", "state": "90", "attributes": {}},
    ]

    devs = build_rich_ha_devices_from_states(vitocal_states)
    assert len(devs) == 1
    vc = devs[0]
    assert vc.power_w == 3232.0
    assert vc.extra["compressor_on"] is True
    assert vc.extra["cop_day"] == 3.4
    assert vc.extra["system_pressure_bar"] == 1.7
    assert vc.extra["flow_rate_m3h"] == 1.95
    assert vc.extra["heat_day_kwh"] == 65.6
    assert vc.extra["temp_comfort"] == 22
    assert vc.extra["temp_normal"] == 20
    assert vc.extra["temp_reduced"] == 18
    assert vc.extra["curve_slope"] == 0.9
    assert vc.extra["curve_shift"] == 0
    assert vc.extra["rod_hours"] == 18
    assert vc.extra["elec_day_kwh"] == 17.6

    # Local Smart Meter daily counter takes precedence over stale ViCare 0 kWh
    # and must never accidentally match thermal warmeerzeugung/warmeenergie_heute
    vitocal_states_local = [
        (dict(s, state="0") if s["entity_id"] == "sensor.e3_vitocal_stromverbrauch_heute" else s)
        for s in vitocal_states
    ] + [
        {"entity_id": "sensor.e3_vitocal_16_vitocal_warmeenergie_heute", "state": "65.10", "attributes": {}},
        {"entity_id": "sensor.e3_vitocal_16_vitocal_energie_heute", "state": "25.36", "attributes": {}},
    ]
    vc_local = build_rich_ha_devices_from_states(vitocal_states_local)[0]
    assert vc_local.extra["elec_day_kwh"] == 25.4

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results([vc])

    calls: list[tuple[str, str, dict]] = []

    async def _fake_call(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        calls.append((domain, service, data))
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _fake_call)

    with TestClient(app) as client:
        assert client.post(f"/api/devices/{vc.id}/control", json={"action": "climate_preset", "mode": "home"}).status_code == 200
        assert client.post(f"/api/devices/{vc.id}/control", json={"action": "climate_operating_mode", "mode": "standby"}).status_code == 200
        assert client.post(f"/api/devices/{vc.id}/control", json={"action": "climate_level_temp", "mode": "comfort", "temperature": 23}).status_code == 200
        assert client.post(f"/api/devices/{vc.id}/control", json={"action": "climate_curve_slope", "value": 1.0}).status_code == 200
        assert client.post(f"/api/devices/{vc.id}/control", json={"action": "climate_curve_shift", "value": 2}).status_code == 200
        assert client.post(f"/api/devices/{vc.id}/control", json={"action": "water_heater_boost_stop"}).status_code == 200

    assert calls == [
        ("climate", "set_preset_mode", {"entity_id": "climate.e3_vitocal_heizung", "preset_mode": "home"}),
        ("select", "select_option", {"entity_id": "select.heizungskeller_e3_vitocal_16_betriebsart", "option": "standby"}),
        ("number", "set_value", {"entity_id": "number.e3_vitocal_komfort_heiztemperatur", "value": 23}),
        ("number", "set_value", {"entity_id": "number.e3_vitocal_steigung_der_heizkurve", "value": 1.0}),
        ("number", "set_value", {"entity_id": "number.e3_vitocal_verschiebung_der_heizkurve", "value": 2}),
        ("button", "press", {"entity_id": "button.e3_vitocal_16_einmalige_ladung_deaktivieren"}),
    ]


@pytest.mark.asyncio
async def test_fritzbox_extended_telemetry_controls_and_qr_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ha_rich import build_web_enrichments_from_states

    fritz_states = [
        {"entity_id": "binary_sensor.fritz_box_6591_cable_vodafone_wan_status", "state": "on", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_download_durchsatz", "state": "13.9", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_upload_durchsatz", "state": "88.7", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_link_download_durchsatz", "state": "1150000.0", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_link_upload_durchsatz", "state": "56710.0", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_cpu_temperatur", "state": "57", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_gb_empfangen", "state": "8.7", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_gb_gesendet", "state": "6.8", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_externe_ip", "state": "91.65.162.248", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_vodafone_letzter_neustart", "state": "2026-12-12T05:40:07+00:00", "attributes": {}},
        {"entity_id": "update.fritz_box_6591_cable_vodafone_fritz_os", "state": "off", "attributes": {}},
        {"entity_id": "image.fritz_box_6591_cable_vodafone_fritz_box_gastzugang", "state": "2026-12-12T14:30:44+00:00", "attributes": {}},
        {"entity_id": "switch.fritz_box_6591_cable_vodafone_wi_fi_fritz_box_gastzugang", "state": "on", "attributes": {}},
        {"entity_id": "switch.fritz_box_6591_cable_vodafone_wi_fi_fritz_box_6591_cable_ot_2_4ghz", "state": "on", "attributes": {}},
        {"entity_id": "switch.fritz_box_6591_cable_vodafone_wi_fi_fritz_box_6591_cable_ot_5ghz", "state": "on", "attributes": {}},
        {"entity_id": "button.fritz_box_6591_cable_vodafone_neu_verbinden", "state": "unknown", "attributes": {}},
        {"entity_id": "button.fritz_box_6591_cable_vodafone_neu_starten", "state": "unknown", "attributes": {}},
        {"entity_id": "switch.fritz_box_6591_cable_vodafone_call_deflection_0", "state": "on", "attributes": {}},
        {"entity_id": "switch.heizungskeller_fritz_box_6591_cable_vodafone_port_forward_https_server", "state": "on", "attributes": {}},
    ]

    fritz = Device(
        id="fritz-6591",
        ip="192.168.178.1",
        type="http_web",
        name="FRITZ!Box 6591",
        room="Heizungskeller",
        web_url="http://192.168.178.1",
        visible=True,
    )
    enrich = build_web_enrichments_from_states(fritz_states, [fritz])
    caps, extra = enrich["fritz-6591"]
    assert "router_guest_wifi" in caps
    assert "router_diag" in caps
    assert extra["wan_connected"] is True
    assert extra["link_down_mbit"] == 1150.0
    assert extra["link_up_mbit"] == 56.7
    assert extra["cpu_temp_c"] == 57
    assert extra["external_ip"] == "91.65.162.248"
    assert extra["guest_wifi_qr_available"] is True
    assert extra["entities"]["guest_wifi_qr"] == "image.fritz_box_6591_cable_vodafone_fritz_box_gastzugang"

    fritz.capabilities = caps
    fritz.extra = extra

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-ha-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    await app.state.runtime.store.merge_scan_results([fritz])

    calls: list[tuple[str, str, dict]] = []

    async def _fake_call(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        calls.append((domain, service, data))
        return True

    async def _fake_img(session, entity_id: str, *, timeout: float = 6.0):
        assert entity_id == "image.fritz_box_6591_cable_vodafone_fritz_box_gastzugang"
        return b"\x89PNG\r\n\x1a\nFAKEQR", "image/png"

    monkeypatch.setattr(app.state.runtime.ha_client, "call_service", _fake_call)
    monkeypatch.setattr(app.state.runtime.ha_client, "fetch_image_entity", _fake_img)

    with TestClient(app) as client:
        r_qr = client.get("/api/devices/fritz-6591/guest-wifi-qr")
        assert r_qr.status_code == 200
        assert r_qr.headers["content-type"].startswith("image/png")
        assert r_qr.content.startswith(b"\x89PNG")

        assert client.post("/api/devices/fritz-6591/control", json={"action": "router_wifi_5", "on": False}).status_code == 200
        assert client.post("/api/devices/fritz-6591/control", json={"action": "router_reconnect"}).status_code == 200
        assert client.post("/api/devices/fritz-6591/control", json={"action": "router_reboot"}).status_code == 200
        assert client.post("/api/devices/fritz-6591/control", json={"action": "router_call_deflection_0", "on": False}).status_code == 200
        assert client.post("/api/devices/fritz-6591/control", json={"action": "router_port_forward_https", "on": False}).status_code == 200

    assert calls == [
        ("switch", "turn_off", {"entity_id": "switch.fritz_box_6591_cable_vodafone_wi_fi_fritz_box_6591_cable_ot_5ghz"}),
        ("button", "press", {"entity_id": "button.fritz_box_6591_cable_vodafone_neu_verbinden"}),
        ("button", "press", {"entity_id": "button.fritz_box_6591_cable_vodafone_neu_starten"}),
        ("switch", "turn_off", {"entity_id": "switch.fritz_box_6591_cable_vodafone_call_deflection_0"}),
        ("switch", "turn_off", {"entity_id": "switch.heizungskeller_fritz_box_6591_cable_vodafone_port_forward_https_server"}),
    ]


@pytest.mark.asyncio
async def test_shelly_gen1_effect_model_limits(tmp_path: Path) -> None:
    received_queries: list[dict[str, str]] = []

    async def handle_light_0(request: web.Request) -> web.Response:
        received_queries.append(dict(request.query))
        return web.json_response({"ison": True, "effect": int(request.query.get("effect", "0"))})

    mock_app = web.Application()
    mock_app.router.add_get("/light/0", handle_light_0)
    runner = web.AppRunner(mock_app)
    await runner.setup()
    site1 = web.TCPSite(runner, "127.0.0.1", 0)
    site2 = web.TCPSite(runner, "127.0.0.1", 0)
    await site1.start()
    await site2.start()
    port1 = site1._server.sockets[0].getsockname()[1]
    port2 = site2._server.sockets[0].getsockname()[1]

    try:
        settings = AppSettings(
            data_dir=tmp_path,
            devices_file=tmp_path / "devices.json",
            subnet="192.168.178.0/24",
            scan_timeout=0.5,
            gen1_poll_interval=60,
            fronius_poll_interval=60,
            supervisor_token=None,
            supervisor_api_base="http://supervisor/core/api",
            arp_table_path=tmp_path / "arp",
        )
        app = create_app(settings)
        app.state.runtime.store.load_sync()
        await app.state.runtime.store.merge_scan_results(
            [
                Device(
                    id="shelly-shcb1-test",
                    ip=f"127.0.0.1:{port1}",
                    type="shelly_gen1",
                    name="Shelly Color Bulb",
                    room="Partykeller",
                    model="SHCB-1",
                    capabilities=["brightness", "rgb", "color_temp", "effects", "timer"],
                    visible=True,
                ),
                Device(
                    id="shelly-shblb1-test",
                    ip=f"127.0.0.1:{port2}",
                    type="shelly_gen1",
                    name="Shelly Bulb Legacy",
                    room="Partykeller",
                    model="SHBLB-1",
                    capabilities=["brightness", "rgb", "color_temp", "effects", "timer"],
                    visible=True,
                ),
            ]
        )

        import httpx

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # SHCB-1 supports effects 0..3 and switches to color mode when activating
            r_ok = await client.post(
                "/api/devices/shelly-shcb1-test/control",
                json={"action": "set_effect", "effect": 3},
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["device"]["extra"]["effect"] == 3
            assert r_ok.json()["device"]["extra"]["mode"] == "color"
            assert received_queries[-1]["effect"] == "3"
            assert received_queries[-1]["mode"] == "color"

            # SHCB-1 rejects effect 4 ("Atem") locally before contacting the bulb
            before_count = len(received_queries)
            r_bad = await client.post(
                "/api/devices/shelly-shcb1-test/control",
                json={"action": "set_effect", "effect": 4},
            )
            assert r_bad.status_code == 400
            assert "SHCB-1" in r_bad.json()["detail"]
            assert len(received_queries) == before_count

            # Legacy SHBLB-1 still allows effect 4
            r_legacy = await client.post(
                "/api/devices/shelly-shblb1-test/control",
                json={"action": "set_effect", "effect": 4},
            )
            assert r_legacy.status_code == 200
            assert r_legacy.json()["device"]["extra"]["effect"] == 4
            assert received_queries[-1]["effect"] == "4"
    finally:
        await runner.cleanup()


def test_fritzbox_mesh_topology_and_https_host_metadata() -> None:
    from app.ha_rich import build_web_enrichments_from_states

    devices = [
        Device(
            id="fritz-6591",
            ip="192.168.178.1",
            type="http_web",
            name="FRITZ!Box 6591 Cable",
            room="Heizungskeller",
            web_url="http://192.168.178.1",
            visible=True,
        ),
        Device(
            id="shelly-garage1",
            ip="192.168.178.123",
            mac="34:94:54:70:B3:3D",
            type="shelly_gen1",
            name="Garagentor Links",
            room="Garage",
            visible=True,
        ),
        Device(
            id="fronius-gen24",
            ip="192.168.178.67",
            type="fronius",
            name="PV GEN24",
            room="Heizungskeller",
            visible=True,
        ),
        Device(
            id="vitocal-16",
            ip="",
            type="ha_climate",
            name="Vitocal Wärmepumpe",
            room="Heizungskeller",
            capabilities=["climate", "water_heater"],
            visible=True,
        ),
        Device(
            id="cam-haustuer",
            ip="",
            type="ha_camera",
            name="Haustüre Klingel",
            room="Eingang",
            visible=True,
        ),
    ]

    states = [
        {"entity_id": "switch.fritz_box_6591_cable_gastzugang", "state": "off", "attributes": {}},
        {"entity_id": "sensor.fritz_box_6591_cable_cpu_temperatur", "state": "57", "attributes": {}},
        {"entity_id": "sensor.fritz_repeater_2400_cpu_temperatur", "state": "29", "attributes": {}},
        {
            "entity_id": "switch.fritz_box_6591_cable_call_deflection_1",
            "state": "on",
            "attributes": {"type": "fromAnonymous", "mode": "NoSignal"},
        },
        {
            "entity_id": "switch.fritz_box_6591_cable_port_forward_https_server",
            "state": "on",
            "attributes": {
                "internal_ip": "192.168.178.195",
                "internal_port": 8123,
                "external_port": 443,
            },
        },
        # Master LAN/WLAN client matching Fronius by IP
        {
            "entity_id": "device_tracker.gen24",
            "state": "home",
            "attributes": {
                "source_type": "router",
                "ip": "192.168.178.67",
                "mac": "78:C4:0E:86:F2:B5",
                "host_name": "Gen24Gemeinholzer",
                "connected_to": "fritz.box",
                "connection_type": "WLAN",
                "ssid": "FRITZ!Box 6591 Cable OT",
            },
        },
        # Repeater Garage client matching Shelly by IP + MAC
        {
            "entity_id": "device_tracker.garagentor1",
            "state": "home",
            "attributes": {
                "source_type": "router",
                "ip": "192.168.178.123",
                "mac": "34:94:54:70:B3:3D",
                "host_name": "Garagentor1",
                "connected_to": "fritz-repeater2400garage",
                "connection_type": "WLAN",
                "ssid": "FRITZ!Box 6591 Cable OT",
            },
        },
        # Duplicate MAC tracker without connected_to (must be deduplicated away)
        {
            "entity_id": "device_tracker.34_94_54_70_b3_3d",
            "state": "home",
            "attributes": {
                "source_type": "router",
                "ip": "192.168.178.123",
                "mac": "34:94:54:70:B3:3D",
                "host_name": "34:94:54:70:B3:3D",
                "connected_to": None,
                "connection_type": None,
            },
        },
        # Nest Doorbell semantic match on Garage Repeater
        {
            "entity_id": "device_tracker.nest_doorbell",
            "state": "home",
            "attributes": {
                "source_type": "router",
                "ip": "192.168.178.164",
                "mac": "1C:53:F9:CF:DF:C6",
                "host_name": "Nest-Doorbell-Battery",
                "connected_to": "fritz-repeater2400garage",
                "connection_type": "WLAN",
                "ssid": "FRITZ!Box 6591 Cable OT",
            },
        },
        # Unassigned client matching Vitocal semantically
        {
            "entity_id": "device_tracker.viessmann",
            "state": "home",
            "attributes": {
                "source_type": "router",
                "ip": "192.168.178.31",
                "mac": "E0:91:53:B2:9F:D3",
                "host_name": "Viessmann-7736172052674229",
                "connected_to": None,
                "connection_type": None,
            },
        },
        # Offline client (must be ignored)
        {
            "entity_id": "device_tracker.away_phone",
            "state": "not_home",
            "attributes": {
                "source_type": "router",
                "ip": "192.168.178.200",
                "mac": "AA:BB:CC:DD:EE:FF",
                "host_name": "Away-Phone",
                "connected_to": "fritz.box",
            },
        },
    ]

    enrich = build_web_enrichments_from_states(
        states, devices, external_host="gmeini-ha.duckdns.org"
    )
    _, extra = enrich["fritz-6591"]

    assert extra["call_deflection_1_is_anonymous"] is True
    assert extra["port_forward_https_host"] == "gmeini-ha.duckdns.org"
    assert extra["port_forward_https_target"] == "192.168.178.195:8123"
    assert extra["port_forward_https_ext_port"] == 443

    mesh = extra["mesh"]
    assert mesh["total_clients"] == 4
    assert mesh["matched_clients"] == 4
    assert mesh["node_count"] == 2  # Master + Repeater Garage (excluding __other__)

    nodes_by_id = {n["id"]: n for n in mesh["nodes"]}
    assert mesh["nodes"][0]["role"] == "master"
    assert mesh["nodes"][0]["name"] == "FRITZ!Box 6591 Cable"
    assert mesh["nodes"][0]["cpu_temp_c"] == 57
    assert nodes_by_id["fritz.box"]["clients"][0]["name"] == "PV GEN24"

    rep = nodes_by_id["fritz-repeater2400garage"]
    assert rep["name"] == "FRITZ!Repeater 2400 Garage"
    assert rep["cpu_temp_c"] == 29
    rep_names = {c["name"] for c in rep["clients"]}
    assert rep_names == {"Garagentor Links", "Haustüre Klingel"}

    other = nodes_by_id["__other__"]
    assert other["clients"][0]["name"] == "Vitocal Wärmepumpe"
    assert other["clients"][0]["device_id"] == "vitocal-16"


@pytest.mark.asyncio
async def test_fronius_gen24_local_soc_limits_digest_and_control(tmp_path: Path) -> None:
    import hashlib
    from app.fronius_web import parse_digest_challenge

    realm = "Webinterface area"
    nonce = "abc123def456"
    expected_user = "technician"
    expected_pass = "secret-tech-pw"
    bat_state = {
        "BAT_M0_SOC_MODE": "manual",
        "BAT_M0_SOC_MIN": 40,
        "BAT_M0_SOC_MAX": 100,
        "HYB_BACKUP_RESERVED": 5,
    }

    def _verify_digest(request: web.Request) -> bool:
        auth = request.headers.get("Authorization", "")
        if not auth.lower().startswith("digest "):
            return False
        parsed = parse_digest_challenge(auth)
        if parsed.get("username") != expected_user or parsed.get("realm") != realm:
            return False
        ha1 = hashlib.sha256(f"{expected_user}:{realm}:{expected_pass}".encode()).hexdigest()
        ha2 = hashlib.sha256(f"{request.method.upper()}:{request.path_qs}".encode()).hexdigest()
        expected_resp = hashlib.sha256(
            f"{ha1}:{parsed['nonce']}:{parsed['nc']}:{parsed['cnonce']}:{parsed['qop']}:{ha2}".encode()
        ).hexdigest()
        return parsed.get("response") == expected_resp

    async def handle_common(_request: web.Request) -> web.Response:
        return web.json_response(
            {"authenticationOptions": {"digest": {"technicianHashingVersion": 2}}}
        )

    async def handle_batteries(request: web.Request) -> web.Response:
        if not _verify_digest(request):
            return web.Response(
                status=401,
                headers={
                    "X-WWW-Authenticate": f'Digest realm="{realm}", nonce="{nonce}", qop="auth"'
                },
            )
        if request.method == "POST":
            body = await request.json()
            bat_state.update(body)
        return web.json_response(bat_state)

    async def handle_powerflow(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "Body": {
                    "Data": {
                        "Inverters": {"1": {"SOC": 42.0, "E_Day": 5000, "E_Total": 100000}},
                        "Site": {
                            "P_PV": 2500.0,
                            "P_Load": -800.0,
                            "P_Grid": -200.0,
                            "P_Akku": -1500.0,
                            "rel_Autonomy": 100.0,
                        },
                    }
                }
            }
        )

    mock_app = web.Application()
    mock_app.router.add_get("/api/status/common", handle_common)
    mock_app.router.add_get("/api/config/batteries", handle_batteries)
    mock_app.router.add_post("/api/config/batteries", handle_batteries)
    mock_app.router.add_get("/solar_api/v1/GetPowerFlowRealtimeData.fcgi", handle_powerflow)
    runner = web.AppRunner(mock_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        # Pure offline settings (supervisor_token=None!)
        settings = AppSettings(
            data_dir=tmp_path,
            devices_file=tmp_path / "devices.json",
            subnet="192.168.178.0/24",
            scan_timeout=0.5,
            gen1_poll_interval=60,
            fronius_poll_interval=60,
            supervisor_token=None,
            supervisor_api_base="http://supervisor/core/api",
            arp_table_path=tmp_path / "arp",
            fronius_web_user=expected_user,
            fronius_web_password=expected_pass,
        )
        app = create_app(settings)
        app.state.runtime.store.load_sync()
        gen24 = Device(
            id="fronius-gen24-test",
            ip=f"127.0.0.1:{port}",
            type="fronius",
            name="Symo GEN24 10.0",
            room="Heizungskeller",
            visible=True,
        )
        await app.state.runtime.store.merge_scan_results([gen24])

        # Poll once -> must pull local PowerFlow + authenticated /api/config/batteries
        async with aiohttp.ClientSession() as sess:
            app.state.runtime.controllers._http_session = sess
            await app.state.runtime.controllers._poll_single_fronius(gen24)
            polled = await app.state.runtime.store.get_device("fronius-gen24-test")
            assert polled is not None
            assert polled.extra["soc_limits"]["configured"] is True
            assert polled.extra["soc_limits"]["mode"] == "manual"
            assert polled.extra["soc_limits"]["soc_min"] == 40
            assert polled.extra["soc_limits"]["soc_max"] == 100
            app.state.runtime.controllers._http_session = None

        import httpx

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Update Min/Max SoC locally (100% offline!)
            r_set = await client.post(
                "/api/devices/fronius-gen24-test/control",
                json={"action": "fronius_soc_limits", "mode": "manual", "soc_min": 20, "soc_max": 85},
            )
            assert r_set.status_code == 200
            lim = r_set.json()["device"]["extra"]["soc_limits"]
            assert lim["mode"] == "manual"
            assert lim["soc_min"] == 20
            assert lim["soc_max"] == 85
            assert bat_state["BAT_M0_SOC_MIN"] == 20
            assert bat_state["BAT_M0_SOC_MAX"] == 85

            # Invalid: min > max -> HTTP 400
            r_inv = await client.post(
                "/api/devices/fronius-gen24-test/control",
                json={"action": "fronius_soc_limits", "mode": "manual", "soc_min": 90, "soc_max": 80},
            )
            assert r_inv.status_code == 400

            # Calibration safety lock: cannot lower max SoC below 100 % during active calibration
            await app.state.runtime.store.update_runtime_state(
                "fronius-gen24-test",
                extra={"byd": {"calibration": {"active": True}}},
                persist=True,
            )
            r_lock = await client.post(
                "/api/devices/fronius-gen24-test/control",
                json={"action": "fronius_soc_limits", "mode": "manual", "soc_min": 20, "soc_max": 80},
            )
            assert r_lock.status_code == 403

            # Switch to Auto mode
            r_auto = await client.post(
                "/api/devices/fronius-gen24-test/control",
                json={"action": "fronius_soc_limits", "mode": "auto"},
            )
            assert r_auto.status_code == 200
            assert r_auto.json()["device"]["extra"]["soc_limits"]["mode"] == "auto"
            assert bat_state["BAT_M0_SOC_MODE"] == "auto"
            assert bat_state["BAT_M0_SOC_MIN"] == 5
            assert bat_state["BAT_M0_SOC_MAX"] == 100
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_pv_reserve_automation_formula_and_flash_safe_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.soc_automation import (
        SocAutoConfig,
        active_schedule_slot,
        compute_target_min_soc,
        extract_ha_pv_forecast_and_load,
    )

    sample_states = [
        {"entity_id": "sensor.energy_production_today", "state": "0.0", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_today_2", "state": "2.569", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_today_3", "state": "2.997", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_today_4", "state": "1.368", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_today_5", "state": "2.693", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_today_remaining_2", "state": "2.12", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_tomorrow_2", "state": "2.538", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_tomorrow_3", "state": "2.960", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_tomorrow_4", "state": "1.354", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.energy_production_tomorrow_5", "state": "2.657", "attributes": {"unit_of_measurement": "kWh"}},
        {"entity_id": "sensor.e3_vitocal_16_vitocal_energie_heute", "state": "11.24", "attributes": {"unit_of_measurement": "kWh"}},
    ]

    extracted = extract_ha_pv_forecast_and_load(sample_states, vitocal_3d_avg_kwh=20.0)
    assert extracted["forecast_today_kwh"] == 9.6
    assert extracted["forecast_tomorrow_kwh"] == 9.5
    assert extracted["base_load_kwh"] == 30.0  # 20.0 Vitocal + 10.0 household

    # Real seasonal test points (20.48 kWh BYD, 70% winter cap)
    dark_dec = compute_target_min_soc(
        forecast_today_kwh=1.4, forecast_tomorrow_kwh=1.4, base_load_kwh=35.0, winter_reserve_pct=70
    )
    assert dark_dec["target_min_soc"] == 70

    sunny_dec = compute_target_min_soc(
        forecast_today_kwh=20.3, forecast_tomorrow_kwh=20.3, base_load_kwh=26.0, winter_reserve_pct=70
    )
    assert sunny_dec["target_min_soc"] == 60

    nov_20 = compute_target_min_soc(
        forecast_today_kwh=22.5, forecast_tomorrow_kwh=22.5, base_load_kwh=26.0, winter_reserve_pct=70
    )
    assert nov_20["target_min_soc"] == 50

    mild_nov = compute_target_min_soc(
        forecast_today_kwh=25.0, forecast_tomorrow_kwh=25.0, base_load_kwh=18.0, winter_reserve_pct=70
    )
    assert mild_nov["target_min_soc"] == 15

    top_nov = compute_target_min_soc(
        forecast_today_kwh=36.0, forecast_tomorrow_kwh=36.0, base_load_kwh=26.0, winter_reserve_pct=70
    )
    assert top_nov["target_min_soc"] == 5

    # Schedule slots (06:00 morning, 17:00 evening, mid-day None)
    cfg = SocAutoConfig()
    tz = ZoneInfo("Europe/Berlin")
    assert active_schedule_slot(cfg, datetime(2026, 12, 13, 6, 15, tzinfo=tz)) == ("2026-12-13-morning", "morning")
    assert active_schedule_slot(cfg, datetime(2026, 12, 13, 17, 5, tzinfo=tz)) == ("2026-12-13-evening", "evening")
    assert active_schedule_slot(cfg, datetime(2026, 12, 13, 12, 0, tzinfo=tz)) is None

    # End-to-end API test with flash-write counting (must skip 2nd identical write!)
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
        fronius_web_user="technician",
        fronius_web_password="pw",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    gen24 = Device(
        id="fronius-gen24-auto",
        ip="192.168.178.67",
        type="fronius",
        name="Symo GEN24 10.0",
        room="Heizungskeller",
        extra={
            "battery_soc": 42.0,
            "soc_limits": {"configured": True, "mode": "manual", "soc_min": 40, "soc_max": 100},
        },
        visible=True,
    )
    await app.state.runtime.store.merge_scan_results([gen24])

    write_calls: list[tuple[str, int | None, int | None]] = []

    async def _fake_set_soc(session, ip, *, username, password, mode, soc_min=None, soc_max=None, timeout=5.0):
        write_calls.append((mode, soc_min, soc_max))
        return {"configured": True, "mode": mode, "soc_min": soc_min, "soc_max": soc_max}

    async def _fake_states(session, *, timeout=6.0):
        return sample_states

    async def _fake_vitocal_avg(*, statistic_id="", timeout=5.0):
        return 20.0

    monkeypatch.setattr(app.state.runtime.controllers._fronius_web, "set_battery_soc_config", _fake_set_soc)
    monkeypatch.setattr(app.state.runtime.ha_client, "fetch_all_states", _fake_states)
    monkeypatch.setattr(app.state.runtime.ha_client, "fetch_vitocal_3d_avg_kwh", _fake_vitocal_avg)

    import httpx

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Update winter reserve to 60% and verify persistence
        r_cfg = await client.post(
            "/api/devices/fronius-gen24-auto/control",
            json={"action": "fronius_soc_auto_config", "value": 60, "on": True},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["device"]["extra"]["soc_auto"]["winter_reserve_pct"] == 60
        assert (tmp_path / "soc_automation.json").is_file()

        # First run: GEN24 is at 40%, target is 60% -> writes ONCE
        r_run1 = await client.post(
            "/api/devices/fronius-gen24-auto/control",
            json={"action": "fronius_soc_auto_run"},
        )
        assert r_run1.status_code == 200
        assert len(write_calls) == 1
        assert write_calls[0] == ("manual", 60, 100)
        assert r_run1.json()["device"]["extra"]["soc_limits"]["soc_min"] == 60

        # Second run immediately after: GEN24 is already at 60% -> MUST NOT write to flash!
        r_run2 = await client.post(
            "/api/devices/fronius-gen24-auto/control",
            json={"action": "fronius_soc_auto_run"},
        )
        assert r_run2.status_code == 200
        assert len(write_calls) == 1
        assert "Flash geschont" in r_run2.json()["device"]["extra"]["soc_auto"]["last_action"]


@pytest.mark.asyncio
async def test_vitocal_vicare_history_archive_and_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.vitocal_history import (
        VitocalHistoryStore,
        build_vitocal_history_payload,
        parse_vicare_diagnostics,
    )

    berlin = ZoneInfo("Europe/Berlin")

    # 1) Realistic Dec 2026 ViCare diagnostics snapshot (13 months back to Dec 2025)
    diag_dec_2026 = {
        "data": {
            "devices": [
                {
                    "features": [
                        {
                            "feature": "heating.power.consumption.heating",
                            "properties": {
                                "month": {
                                    "value": [
                                        270.3, 416.6, 111.7, 10.5, 0, 0, 0,
                                        56.6, 182.8, 490.4, 712.0, 1229.8, 948.3,
                                    ]
                                },
                                "monthValueReadAt": {"value": "2026-12-12T05:43:24.333Z"},
                                "year": {"value": [3489.4, 4263.6]},
                                "yearValueReadAt": {"value": "2026-12-12T05:43:24.333Z"},
                            },
                        },
                        {
                            "feature": "heating.power.consumption.dhw",
                            "properties": {
                                "month": {
                                    "value": [
                                        84.9, 166.8, 94.1, 32.0, 41.9, 22.2, 36.4,
                                        60.0, 85.7, 59.3, 55.0, 10.6, 18.5,
                                    ]
                                },
                                "monthValueReadAt": {"value": "2026-12-12T05:43:24.333Z"},
                                "year": {"value": [751.4, 804.8]},
                                "yearValueReadAt": {"value": "2026-12-12T05:43:24.333Z"},
                            },
                        },
                        {
                            "feature": "heating.power.consumption.total",
                            "properties": {
                                "month": {
                                    "value": [
                                        355.2, 583.4, 205.8, 42.5, 41.9, 22.2, 36.4,
                                        116.6, 268.5, 549.7, 767.0, 1240.4, 966.8,
                                    ]
                                },
                                "monthValueReadAt": {"value": "2026-12-12T05:43:24.318Z"},
                                "year": {"value": [4240.8, 5068.4]},
                                "yearValueReadAt": {"value": "2026-12-12T05:43:24.318Z"},
                            },
                        },
                        {
                            "feature": "heating.heat.production.summary.heating",
                            "properties": {
                                "currentMonth": {"value": 957.5},
                                "lastMonth": {"value": 1497.9},
                                "currentYear": {"value": 11788.7},
                                "lastYear": {"value": 15023.1},
                            },
                        },
                        {
                            "feature": "heating.heat.production.summary.dhw",
                            "properties": {
                                "currentMonth": {"value": 301.7},
                                "lastMonth": {"value": 617.6},
                                "currentYear": {"value": 3188.3},
                                "lastYear": {"value": 3236.1},
                            },
                        },
                        {
                            "feature": "heating.heatingRod.power.consumption.summary.heating",
                            "properties": {
                                "currentMonth": {"value": 0.1},
                                "lastMonth": {"value": 0.0},
                                "currentYear": {"value": 0.6},
                                "lastYear": {"value": 58.1},
                            },
                        },
                        {
                            "feature": "heating.heatingRod.power.consumption.summary.dhw",
                            "properties": {
                                "currentMonth": {"value": 0.0},
                                "lastMonth": {"value": 0.0},
                                "currentYear": {"value": 0.3},
                                "lastYear": {"value": 3.0},
                            },
                        },
                        {"feature": "heating.scop.total", "properties": {"value": {"value": 3.4}}},
                        {"feature": "heating.scop.heating", "properties": {"value": {"value": 3.3}}},
                        {"feature": "heating.scop.dhw", "properties": {"value": {"value": 4.3}}},
                    ]
                }
            ]
        }
    }

    parsed = parse_vicare_diagnostics(
        diag_dec_2026, now=datetime(2026, 12, 13, 10, 0, tzinfo=berlin)
    )
    assert parsed is not None
    assert len(parsed["months"]) == 13
    assert parsed["months"]["2025-12"]["elec_total"] == 966.8
    assert parsed["months"]["2026-11"]["heat_total"] == 2115.5
    assert parsed["months"]["2026-11"]["cop"] == 3.63
    assert parsed["months"]["2026-12"]["cop"] == 3.55
    assert parsed["years"]["2025"]["rod_heating"] == 58.1
    assert parsed["years"]["2026"]["rod_heating"] == 0.6
    assert parsed["years"]["2025"]["jaz"] == 3.6
    assert parsed["years"]["2026"]["jaz"] == 3.53

    # 2) Store persists and preserves 2025-12 + 2026-11 heat/COP when Jan 2027 rolls in!
    store = VitocalHistoryStore(tmp_path / "vitocal_history.json")
    assert store.merge_snapshot(parsed, now=datetime(2026, 12, 13, 10, 0, tzinfo=berlin)) is True

    payload_dec = build_vitocal_history_payload(
        store.data, now=datetime(2026, 12, 13, 10, 0, tzinfo=berlin)
    )
    wc = payload_dec["winter_comparison"]
    assert wc["prev_season"] == "25/26"
    assert wc["curr_season"] == "26/27"
    assert wc["prev_total_kwh"] == 3523.9
    assert wc["rows"][0]["month"] == "Dez"
    assert wc["rows"][0]["prev_elec"] == 966.8
    assert wc["rows"][0]["curr_elec"] == 355.2
    assert wc["rows"][0]["is_partial"] is True
    assert wc["rows"][0]["delta_pct"] is None  # ongoing month not falsely compared as full month

    # Simulate Jan 2027 rollover (Dec 2025 dropped from ViCare, Dec 2026 finished at 820 kWh)
    diag_jan_2027 = {
        "features": [
            {
                "feature": "heating.power.consumption.total",
                "properties": {
                    "month": {"value": [400.0, 820.0, 583.4]},
                    "monthValueReadAt": {"value": "2027-01-15T06:00:00Z"},
                    "year": {"value": [400.0, 4705.6]},
                    "yearValueReadAt": {"value": "2027-01-15T06:00:00Z"},
                },
            },
            {
                "feature": "heating.heat.production.summary.heating",
                "properties": {
                    "currentMonth": {"value": 1200.0},
                    "lastMonth": {"value": 2500.0},
                    "currentYear": {"value": 1200.0},
                    "lastYear": {"value": 13331.2},
                },
            },
            {
                "feature": "heating.heat.production.summary.dhw",
                "properties": {
                    "currentMonth": {"value": 240.0},
                    "lastMonth": {"value": 450.0},
                    "currentYear": {"value": 240.0},
                    "lastYear": {"value": 3336.6},
                },
            },
        ]
    }
    parsed_jan = parse_vicare_diagnostics(
        diag_jan_2027, now=datetime(2027, 1, 15, 8, 0, tzinfo=berlin)
    )
    assert parsed_jan is not None
    assert store.merge_snapshot(parsed_jan, now=datetime(2027, 1, 15, 8, 0, tzinfo=berlin)) is True

    # Reload from disk and verify non-destructive retention!
    reloaded = VitocalHistoryStore(tmp_path / "vitocal_history.json")
    assert "2025-12" in reloaded.data["months"]
    assert reloaded.data["months"]["2025-12"]["elec_total"] == 966.8
    assert reloaded.data["months"]["2026-11"]["heat_total"] == 2115.5
    assert reloaded.data["months"]["2026-11"]["cop"] == 3.63
    assert reloaded.data["months"]["2026-12"]["elec_total"] == 820.0
    assert reloaded.data["months"]["2027-01"]["elec_total"] == 400.0

    payload_jan = build_vitocal_history_payload(
        reloaded.data, now=datetime(2027, 1, 15, 8, 0, tzinfo=berlin)
    )
    wc_jan = payload_jan["winter_comparison"]
    assert wc_jan["rows"][0]["is_partial"] is False
    assert wc_jan["rows"][0]["delta_pct"] == -15.2  # (820 - 966.8) / 966.8
    assert wc_jan["rows"][1]["is_partial"] is True  # Jan 2027 ongoing
    assert wc_jan["comparable_months"] == 1
    assert wc_jan["comparable_delta_pct"] == -15.2

    # Verify dynamic rollover to Winter 27/28 vs. 26/27 as soon as Dec 2027 begins
    payload_dec_2027 = build_vitocal_history_payload(
        reloaded.data, now=datetime(2027, 12, 5, 10, 0, tzinfo=berlin)
    )
    wc_27 = payload_dec_2027["winter_comparison"]
    assert wc_27["prev_season"] == "26/27"
    assert wc_27["curr_season"] == "27/28"
    assert wc_27["rows"][0]["prev_ym"] == "2026-12"
    assert wc_27["rows"][0]["curr_ym"] == "2027-12"
    assert wc_27["rows"][0]["prev_elec"] == 820.0

    # 3) End-to-end API, Vitocal device attachment & HA sensor publishing
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-token",
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    await app.state.runtime.store.merge_scan_results(
        [
            Device(
                id="ha-vitocal-16",
                type="ha_climate",
                ha_entity_id="climate.e3_vitocal_heizung",
                name="Vitocal 250-A",
                room="Heizungskeller",
                capabilities=["climate", "water_heater"],
                extra={"target_temp": 21.0},
            )
        ]
    )

    published_sensors: list[tuple[str, Any, dict]] = []

    async def _fake_diag(session, entry_id=None, *, timeout=8.0):
        return diag_dec_2026

    async def _fake_publish(session, entity_id, state, attributes, *, timeout=5.0):
        published_sensors.append((entity_id, state, attributes))
        return True

    monkeypatch.setattr(app.state.runtime.ha_client, "fetch_vicare_diagnostics", _fake_diag)
    monkeypatch.setattr(app.state.runtime.ha_client, "publish_sensor_state", _fake_publish)

    import httpx

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r_sync = await client.post("/api/vitocal/history/sync")
        assert r_sync.status_code == 200
        hist = r_sync.json()["history"]
        assert hist["month_count"] >= 13

        r_get = await client.get("/api/vitocal/history")
        assert r_get.status_code == 200
        assert r_get.json()["history"]["winter_comparison"]["prev_season"] == "25/26"

        # Verify HA sensor was published and Vitocal device has extra.vitocal_history
        assert len(published_sensors) == 1
        assert published_sensors[0][0] == "sensor.vitocal_vicare_archiv"
        assert published_sensors[0][2]["month_count"] >= 13

        r_ctrl = await client.post(
            "/api/devices/ha-vitocal-16/control",
            json={"action": "vitocal_history_sync"},
        )
        assert r_ctrl.status_code == 200
        assert r_ctrl.json()["device"]["extra"]["vitocal_history"]["month_count"] >= 13


@pytest.mark.asyncio
async def test_ha_byd_control_event_bridge_and_sensor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token="test-token",
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
        fronius_web_user="technician",
        fronius_web_password="secret",
    )
    app = create_app(settings)
    rt = app.state.runtime
    await rt.store.merge_scan_results(
        [
            Device(
                id="fronius-gen24-bridge",
                ip="192.168.178.10",
                type="fronius",
                name="Fronius GEN24",
                room="Heizungskeller",
                extra={
                    "battery_soc": 42,
                    "soc_limits": {"configured": True, "mode": "manual", "soc_min": 40, "soc_max": 100},
                },
            ),
            Device(
                id="fronius-symo-string",
                ip="192.168.178.11",
                type="fronius",
                name="SymoGemeinholzer",
                room="Heizungskeller",
                extra={"soc_limits": {"configured": True}},
            ),
        ]
    )

    published: list[tuple[str, Any, dict]] = []
    writes: list[tuple[str, int | None, int | None]] = []

    async def _fake_publish(session, entity_id, state, attributes, *, timeout=5.0):
        published.append((entity_id, state, attributes))
        return True

    async def _fake_set_soc(session, ip, *, username, password, mode, soc_min, soc_max, timeout=6.0):
        writes.append((mode, soc_min, soc_max))
        return {"configured": True, "mode": mode, "soc_min": soc_min, "soc_max": soc_max}

    monkeypatch.setattr(rt.ha_client, "publish_sensor_state", _fake_publish)
    monkeypatch.setattr(rt.controllers._fronius_web, "set_battery_soc_config", _fake_set_soc)

    # 1) Fire HA event to save GEN24 Min/Max SoC
    ok1 = await rt.ha_events.handle_event(
        "offline_home_control",
        {"action": "fronius_soc_limits", "mode": "manual", "soc_min": 65, "soc_max": 100},
    )
    assert ok1 is True
    assert writes == [("manual", 65, 100)]
    assert any(eid == "sensor.fronius_gen24_byd_steuerung" and st == "65–100 %" for eid, st, _ in published)

    # 2) Fire HA event to toggle PV-Reserve-Automatik and set winter reserve to 75 %
    ok2 = await rt.ha_events.handle_event(
        "offline_home_control",
        {"action": "fronius_soc_auto_config", "on": True, "value": 75},
    )
    assert ok2 is True
    assert rt.controllers.soc_auto.config.enabled is True
    assert rt.controllers.soc_auto.config.winter_reserve_pct == 75
    assert published[-1][0] == "sensor.fronius_gen24_byd_steuerung"
    assert published[-1][2]["soc_auto"]["enabled"] is True
    assert published[-1][2]["soc_auto"]["winter_reserve_pct"] == 75
    assert published[-1][2]["last_feedback_ok"] is True


@pytest.mark.asyncio
async def test_blu_gateway_offline_trv_rpc_and_shelly_firmware_center(
    tmp_path: Path,
) -> None:
    from aiohttp import web
    from app.shelly_blu import extract_ha_blu_sensors

    # 1) BTHome sensor grouping & low-battery detection
    ha_states = {
        "sensor.bthome_sensor_cec8_temperatur": {
            "state": "20.4",
            "attributes": {"friendly_name": "Blue HT Kellerbar Temperatur", "device_class": "temperature"},
        },
        "sensor.bthome_sensor_cec8_luftfeuchtigkeit": {
            "state": "45",
            "attributes": {"friendly_name": "Blue HT Kellerbar Luftfeuchtigkeit", "device_class": "humidity"},
        },
        "sensor.bthome_sensor_cec8_batterie": {
            "state": "6",
            "attributes": {"friendly_name": "Blue HT Kellerbar Batterie", "device_class": "battery"},
        },
        "binary_sensor.bthome_sensor_019d_fenster": {
            "state": "on",
            "attributes": {"friendly_name": "Tür Fenster Sensor Toilette Fenster", "device_class": "window"},
        },
        "sensor.bthome_sensor_019d_batterie": {
            "state": "43",
            "attributes": {"friendly_name": "Tür Fenster Sensor Toilette Batterie", "device_class": "battery"},
        },
        "sensor.bthome_sensor_019d_lichtstarke": {
            "state": "0",
            "attributes": {"friendly_name": "Tür Fenster Sensor Toilette Lichtstärke"},
        },
    }
    blu_sensors = extract_ha_blu_sensors(ha_states)
    assert len(blu_sensors) == 2
    assert blu_sensors[0]["name"] == "Blue HT Kellerbar"
    assert blu_sensors[0]["low_battery"] is True
    assert blu_sensors[0]["battery_pct"] == 6
    assert blu_sensors[0]["temp_c"] == 20.4
    assert blu_sensors[1]["name"] == "Tür Fenster Sensor Toilette"
    assert blu_sensors[1]["window_open"] is True
    assert blu_sensors[1]["lux"] == 0

    # 2) Mock local Shelly BLU Gateway Gen3 + Gen2 + Gen1 HTTP servers
    rpc_log: list[tuple[str, Any]] = []
    update_order: list[str] = []

    async def gw_info(_req):
        return web.json_response({"ver": "2.2.0", "model": "S3GW-1DBT001"})

    async def gw_components(_req):
        return web.json_response(
            {
                "components": [
                    {"key": "sys", "config": {}, "status": {"uptime": 3600}},
                    {"key": "wifi", "config": {}, "status": {"rssi": -58, "ssid": "FRITZ"}},
                    {
                        "key": "blutrv:200",
                        "config": {"id": 200, "addr": "f8:44:77:3a:27:63", "name": "TRV Party"},
                        "status": {
                            "id": 200,
                            "target_C": 22.0,
                            "current_C": 21.5,
                            "pos": 80,
                            "battery": 66,
                            "rssi": -72,
                            "fw_ver": "v1.5.2",
                        },
                    },
                ]
            }
        )

    async def gw_check_upd(_req):
        return web.json_response({"stable": {"version": "2.2.5"}})

    async def gw_update(_req):
        update_order.append("blu_gw")
        return web.json_response({"ok": True})

    async def gw_trv_call(req):
        body = await req.json()
        rpc_log.append(("BluTrv.Call", body))
        return web.json_response({"ok": True})

    async def gw_trv_check(_req):
        return web.json_response({"stable": {"version": "v1.6.0"}})

    async def gw_trv_upd(_req):
        update_order.append("blu_trv")
        return web.json_response({"ok": True})

    gw_app = web.Application()
    gw_app.router.add_get("/rpc/Shelly.GetDeviceInfo", gw_info)
    gw_app.router.add_post("/rpc/Shelly.GetComponents", gw_components)
    gw_app.router.add_get("/rpc/Shelly.CheckForUpdate", gw_check_upd)
    gw_app.router.add_post("/rpc/Shelly.Update", gw_update)
    gw_app.router.add_post("/rpc/BluTrv.Call", gw_trv_call)
    gw_app.router.add_post("/rpc/BluTrv.CheckForUpdates", gw_trv_check)
    gw_app.router.add_post("/rpc/BluTrv.UpdateFirmware", gw_trv_upd)

    async def g1_ota_check(_req):
        return web.json_response({"status": "ok"})

    async def g1_status(_req):
        return web.json_response(
            {
                "update": {
                    "old_version": "20230913-112003/v1.14.0-gcb84623",
                    "new_version": "20240101-120000/v1.14.1-gabcdef0",
                    "has_update": True,
                    "status": "pending",
                }
            }
        )

    async def g1_ota(req):
        update_order.append("gen1")
        return web.json_response({"status": "updating"})

    g1_app = web.Application()
    g1_app.router.add_get("/ota/check", g1_ota_check)
    g1_app.router.add_get("/status", g1_status)
    g1_app.router.add_get("/ota", g1_ota)

    r_gw = web.AppRunner(gw_app)
    r_g1 = web.AppRunner(g1_app)
    await r_gw.setup()
    await r_g1.setup()
    s_gw = web.TCPSite(r_gw, "127.0.0.1", 0)
    s_g1 = web.TCPSite(r_g1, "127.0.0.1", 0)
    await s_gw.start()
    await s_g1.start()
    gw_port = s_gw._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    g1_port = s_g1._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        # HA is completely OFFLINE (supervisor_token=None) -> proves 100% offline BLU TRV RPC & OTA!
        settings = AppSettings(
            data_dir=tmp_path,
            devices_file=tmp_path / "devices.json",
            subnet="192.168.178.0/24",
            scan_timeout=0.5,
            gen1_poll_interval=60,
            fronius_poll_interval=60,
            supervisor_token=None,
            supervisor_api_base="http://supervisor/core/api",
            arp_table_path=tmp_path / "arp",
        )
        app = create_app(settings)
        rt = app.state.runtime
        await rt.store.merge_scan_results(
            [
                Device(
                    id="8c:bf:ea:a6:7b:a8",
                    ip=f"127.0.0.1:{gw_port}",
                    type="shelly_gen2",
                    name="Shelly BLU Gateway",
                    room="Partykeller",
                    model="S3GW-1DBT001",
                ),
                Device(
                    id="ha-climate-partykeller",
                    type="ha_climate",
                    ha_entity_id="climate.shellyblutrv_f844773a2763",
                    name="Heizkörper Partykeller",
                    room="Partykeller",
                    model="Shelly BLU TRV",
                ),
                Device(
                    id="08:3a:8d:c1:48:09",
                    ip=f"127.0.0.1:{g1_port}",
                    type="shelly_gen1",
                    name="Schuhtrockner",
                    room="Kellerflur",
                    model="SHPLG-S",
                ),
            ]
        )

        # Poll BLU Gateway locally -> enriches Gateway & links BLU TRV for offline RPC
        gw_payload = await rt.controllers.poll_blu_gateway_once()
        assert gw_payload is not None
        assert gw_payload["fw_ver"] == "2.2.0"
        assert len(gw_payload["trvs"]) == 1
        assert gw_payload["trvs"][0]["device_id"] == "ha-climate-partykeller"

        trv_dev = await rt.store.get_device("ha-climate-partykeller")
        assert trv_dev is not None
        assert trv_dev.extra["local_rpc"] is True
        assert trv_dev.extra["blu_trv_id"] == 200

        import httpx

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 3) Control BLU TRV target temperature 100% OFFLINE (HA disabled!)
            r_temp = await client.post(
                "/api/devices/ha-climate-partykeller/control",
                json={"action": "climate_temperature", "temperature": 19.5},
            )
            assert r_temp.status_code == 200
            assert r_temp.json()["device"]["extra"]["target_temp"] == 19.5
            assert r_temp.json()["device"]["extra"]["last_control_path"] == "local_rpc"
            assert any(
                call[0] == "BluTrv.Call"
                and call[1]["method"] == "TRV.SetTarget"
                and call[1]["params"]["target_C"] == 19.5
                for call in rpc_log
            )

            # 4) Check all Shelly firmwares via /api/shelly/firmware/check
            r_fw = await client.post("/api/shelly/firmware/check")
            assert r_fw.status_code == 200
            fw = r_fw.json()["firmware"]
            assert fw["updates_available"] == 3
            by_id = {item["device_id"]: item for item in fw["items"]}
            assert by_id["08:3a:8d:c1:48:09"]["installed_version"] == "v1.14.0"
            assert by_id["08:3a:8d:c1:48:09"]["latest_version"] == "v1.14.1"
            assert by_id["8c:bf:ea:a6:7b:a8"]["latest_version"] == "2.2.5"
            assert by_id["ha-climate-partykeller"]["latest_version"] == "v1.6.0"

            # 5) Batch update ALL 3 -> BLU TRV must run BEFORE BLU Gateway!
            r_batch = await client.post(
                "/api/shelly/firmware/update",
                json={
                    "device_ids": [
                        "8c:bf:ea:a6:7b:a8",
                        "08:3a:8d:c1:48:09",
                        "ha-climate-partykeller",
                    ]
                },
            )
            assert r_batch.status_code == 200
            assert r_batch.json()["started"] == 3
            assert r_batch.json()["failed"] == 0
            assert update_order.index("blu_trv") < update_order.index("blu_gw")
    finally:
        await r_gw.cleanup()
        await r_g1.cleanup()


@pytest.mark.asyncio
async def test_blu_trv_boost_flags_ui_and_linked_sensors(tmp_path: Path) -> None:
    """Verify BLU TRV remote status/config parsing, local boost/flag/UI RPC calls, and HA linked sensors/automations."""
    from app.ha_rich import build_rich_ha_devices_from_states
    from app.shelly_blu import (
        _apply_remote_config,
        _apply_remote_status,
        clear_blu_trv_boost_local,
        set_blu_trv_boost_local,
        set_blu_trv_flag_local,
        set_blu_trv_ui_local,
    )

    # 1) Remote status & config helpers
    trv: dict[str, Any] = {"trv_id": 200}
    _apply_remote_status(
        trv,
        {
            "status": {
                "trv:0": {
                    "pos": 100,
                    "current_C": 21.4,
                    "target_C": 22.0,
                    "errors": ["ext_temp_missing"],
                    "boost": {"started_at": 1765650000, "duration": 1800},
                }
            }
        },
    )
    assert trv["boost_active"] is True
    assert trv["boost_ends_at"] == 1765651800
    assert trv["valve_pct"] == 100
    assert trv["errors"] == ["ext_temp_missing"]

    _apply_remote_config(
        trv,
        {
            "config": {
                "sys": {"ui": {"lock": True, "flip": True, "brightness": 5}},
                "trv:0": {
                    "flags": ["power_save", "silent_mode", "anticlog"],
                    "default_boost_duration": 1800,
                },
            }
        },
    )
    assert trv["child_lock"] is True
    assert trv["display_flip"] is True
    assert trv["display_brightness"] == 5
    assert trv["trv_flags"]["silent_mode"] is True
    assert trv["trv_flags"]["power_save"] is True
    assert trv["trv_flags"]["anticlog"] is True
    assert trv["trv_flags"]["auto_calibrate"] is False

    # 2) HA rich extraction links room sensors & automations for both BLU TRVs
    ha_states = [
        {
            "entity_id": "climate.shellyblutrv_f844773a2763",
            "state": "heat",
            "attributes": {
                "friendly_name": "Heizkörper Partykeller",
                "current_temperature": 22.8,
                "temperature": 22.0,
                "hvac_modes": ["heat"],
            },
        },
        {"entity_id": "sensor.shellyblutrv_f844773a2763_valve_position", "state": "35", "attributes": {}},
        {"entity_id": "sensor.shellyblutrv_f844773a2763_battery", "state": "66", "attributes": {}},
        {"entity_id": "number.shellyblutrv_f844773a2763_external_temperature", "state": "22.5", "attributes": {}},
        {
            "entity_id": "sensor.bthome_sensor_cec8_temperatur",
            "state": "22.8",
            "attributes": {"friendly_name": "Blue HT Kellerbar Temperatur", "device_class": "temperature"},
        },
        {
            "entity_id": "sensor.bthome_sensor_cec8_luftfeuchtigkeit",
            "state": "49",
            "attributes": {"friendly_name": "Blue HT Kellerbar Luftfeuchtigkeit", "device_class": "humidity"},
        },
        {
            "entity_id": "sensor.bthome_sensor_cec8_batterie",
            "state": "100",
            "attributes": {"friendly_name": "Blue HT Kellerbar Batterie", "device_class": "battery"},
        },
        {
            "entity_id": "automation.partykeller_blue_ht_raumtemperatur_heizkorper_trv",
            "state": "on",
            "attributes": {"friendly_name": "Partykeller: Blue HT Raumtemperatur → TRV"},
        },
        {
            "entity_id": "climate.shellyblutrv_f844771c7d37",
            "state": "heat",
            "attributes": {
                "friendly_name": "Heizkörper Toilette EG",
                "current_temperature": 19.2,
                "temperature": 18.0,
                "hvac_modes": ["heat"],
            },
        },
        {
            "entity_id": "binary_sensor.bthome_sensor_260f_fenster",
            "state": "on",
            "attributes": {"friendly_name": "Fenster WC EG Fenster", "device_class": "window"},
        },
        {
            "entity_id": "sensor.bthome_sensor_260f_lichtstarke",
            "state": "12",
            "attributes": {"friendly_name": "Fenster WC EG Lichtstärke"},
        },
        {
            "entity_id": "sensor.bthome_sensor_260f_batterie",
            "state": "93",
            "attributes": {"friendly_name": "Fenster WC EG Batterie", "device_class": "battery"},
        },
        {
            "entity_id": "automation.toilette_eg_fenster_offen_heizkorper_runter",
            "state": "on",
            "attributes": {"friendly_name": "Toilette EG: Fenster offen → Heizkörper runter"},
        },
    ]
    rich_devs = build_rich_ha_devices_from_states(ha_states)
    by_eid = {d.ha_entity_id: d for d in rich_devs}
    party = by_eid["climate.shellyblutrv_f844773a2763"]
    wc = by_eid["climate.shellyblutrv_f844771c7d37"]
    assert party.extra["is_blu_trv"] is True
    assert party.extra["external_temp_c"] == 22.5
    assert party.extra["linked_temp_c"] == 22.8
    assert party.extra["linked_humidity_pct"] == 49
    assert len(party.extra["linked_automations"]) == 1
    assert party.extra["linked_automations"][0]["enabled"] is True

    assert wc.extra["window_open"] is True
    assert wc.extra["window_sensor_name"] == "Fenster WC EG"
    assert wc.extra["linked_sensors"][0]["lux"] == 12
    assert len(wc.extra["linked_automations"]) == 1

    # 3) Local RPC mock server for Boost, Flags, and UI Config
    calls: list[dict[str, Any]] = []

    async def handle_call(req: web.Request) -> web.Response:
        body = await req.json()
        calls.append(body)
        return web.json_response({"ok": True})

    mock_app = web.Application()
    mock_app.router.add_post("/rpc/BluTrv.Call", handle_call)
    runner = web.AppRunner(mock_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    gw_host = f"127.0.0.1:{port}"
    try:
        async with aiohttp.ClientSession() as sess:
            assert await set_blu_trv_boost_local(sess, gw_host, 200, 900) is True
            assert await clear_blu_trv_boost_local(sess, gw_host, 200) is True
            assert await set_blu_trv_flag_local(sess, gw_host, 200, "silent_mode", True) is True
            assert await set_blu_trv_flag_local(sess, gw_host, 200, "power_save", False) is True
            assert await set_blu_trv_ui_local(sess, gw_host, 200, child_lock=True) is True
            assert await set_blu_trv_ui_local(sess, gw_host, 200, display_flip=True) is True

        assert calls[0] == {"id": 200, "method": "TRV.SetBoost", "params": {"id": 0, "duration": 900}}
        assert calls[1] == {"id": 200, "method": "TRV.ClearBoost", "params": {"id": 0}}
        assert calls[2] == {"id": 200, "method": "TRV.SetFlag", "params": {"id": 0, "flag": "silent_mode"}}
        assert calls[3] == {"id": 200, "method": "TRV.ClearFlag", "params": {"id": 0, "flag": "power_save"}}
        assert calls[4] == {"id": 200, "method": "Sys.SetConfig", "params": {"id": 0, "config": {"ui": {"lock": True}}}}
        assert calls[5] == {"id": 200, "method": "Sys.SetConfig", "params": {"id": 0, "config": {"ui": {"flip": True}}}}
    finally:
        await runner.cleanup()


def test_device_category_override_and_search_ui(tmp_path: Path) -> None:
    """Verify optional device category override persistence & reset plus search/grouping UI markup."""
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    store = DeviceStore(settings.devices_file)
    store.load_sync()
    asyncio.run(
        store.merge_scan_results(
            [
                Device(
                    id="aa:bb:cc:dd:ee:01",
                    ip="192.168.178.55",
                    mac="aa:bb:cc:dd:ee:01",
                    type="shelly_gen2",
                    name="Test Relais",
                    room="Partykeller",
                )
            ]
        )
    )
    app = create_app(settings)
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        for marker in (
            'id="search-toggle-btn"',
            'id="device-search-input"',
            'id="drawer-categories"',
            'id="category-chip-bar"',
            'id="group-by-cat-btn"',
            'id="edit-category"',
            'id="drawer-settings-toggle"',
            'id="drawer-settings-body"',
            'id="drawer-settings-fw-badge"',
        ):
            assert marker in index_resp.text

        # Set manual category override
        r_set = client.put(
            "/api/devices/aa:bb:cc:dd:ee:01",
            json={"name": "Test Relais", "room": "Partykeller", "category": "light"},
        )
        assert r_set.status_code == 200
        assert r_set.json()["device"]["category"] == "light"

        # Reset back to automatic (empty string -> None)
        r_reset = client.put(
            "/api/devices/aa:bb:cc:dd:ee:01",
            json={"category": ""},
        )
        assert r_reset.status_code == 200
        assert r_reset.json()["device"]["category"] is None


def test_nest_preroll_clip_and_multi_camera_nest_event(tmp_path: Path) -> None:
    """Verify multi-camera nest_event device_id matching and Nest Pre-Roll MP4 archiving."""
    from app.controllers import ClientWSManager
    from app.recorder import (
        CameraRecorderManager,
        classify_camera_event,
        extract_nest_event_meta,
    )

    doorbell = Device(
        id="camera.haustur_hausture",
        ip="",
        type="ha_camera",
        name="Haustüre",
        room="Haustür",
        ha_entity_id="camera.haustur_hausture",
        extra={"ha_device_id": "dev-haustuer-1"},
    )
    garage = Device(
        id="camera.garage_garage_camera",
        ip="",
        type="ha_camera",
        name="Garage Camera",
        room="Garage",
        ha_entity_id="camera.garage_garage_camera",
        extra={"ha_device_id": "dev-garage-2"},
    )
    devices = [doorbell, garage]

    # Multi-camera nest_event must match BOTH cameras via device_id
    cam_g, trig_g = classify_camera_event(
        "nest_event",
        {
            "device_id": "dev-garage-2",
            "type": "camera_motion",
            "nest_event_id": "ev-g-1",
        },
        devices,
    )
    assert (cam_g, trig_g) == ("camera.garage_garage_camera", "motion")

    cam_d, dev_d, ev_d, trig_d = extract_nest_event_meta(
        "nest_event",
        {
            "device_id": "dev-haustuer-1",
            "type": "camera_person",
            "nest_event_id": "ev-h-42",
        },
        devices,
    )
    assert (cam_d, dev_d, ev_d, trig_d) == (
        "camera.haustur_hausture",
        "dev-haustuer-1",
        "ev-h-42",
        "person",
    )

    # Also extracts nest_event_id from state_changed on event.* entity
    cam_s, dev_s, ev_s, trig_s = extract_nest_event_meta(
        "state_changed",
        {
            "entity_id": "event.haustur_hausture_bewegung",
            "old_state": {"state": "2026-12-13T10:00:00+00:00", "attributes": {}},
            "new_state": {
                "state": "2026-12-13T10:05:00+00:00",
                "attributes": {
                    "device_class": "motion",
                    "event_type": "camera_person",
                    "nest_event_id": "ev-h-42",
                    "friendly_name": "Haustüre Bewegung",
                },
            },
        },
        devices,
    )
    assert (cam_s, dev_s, ev_s, trig_s) == (
        "camera.haustur_hausture",
        "dev-haustuer-1",
        "ev-h-42",
        "person",
    )

    async def _run() -> None:
        store = DeviceStore(tmp_path / "devices.json")
        await store.merge_scan_results(devices)

        broadcasts: list[dict] = []

        class _DummyWS(ClientWSManager):
            async def broadcast(self, message: dict) -> None:  # type: ignore[override]
                broadcasts.append(message)

        rec = CameraRecorderManager(
            recordings_dir=tmp_path / "recordings",
            token="test-token",
            api_base="http://supervisor/core/api",
            store=store,
            ws_bridge=_DummyWS(),
        )

        # Stub WebRTC recording & Nest event media download
        fake_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00" + b"\x11" * 6000
        download_calls: list[tuple[str, str]] = []

        async def _fake_download(dev_id: str, ev_id: str) -> tuple[int, bytes, str]:
            download_calls.append((dev_id, ev_id))
            if dev_id == "dev-haustuer-1":
                return 200, fake_mp4, "video/mp4"
            return 404, b"", ""

        async def _fake_webrtc(*, camera_id: str, output_path: Path, duration_seconds: int) -> bool:
            output_path.write_bytes(fake_mp4)
            return True

        rec._download_nest_event_media = _fake_download  # type: ignore[method-assign]
        rec._record_webrtc_clip = _fake_webrtc  # type: ignore[method-assign]

        # Test direct Pre-Roll clip saving without real retry sleep
        rec._stop_event.clear()
        orig_wait_for = asyncio.wait_for

        async def _fast_wait_for(aw, timeout=None):
            if timeout and timeout >= 2.0:
                return await orig_wait_for(aw, timeout=0.01)
            return await orig_wait_for(aw, timeout=timeout)

        # Deduplication: nest_event + matching state_changed with same nest_event_id
        # schedules only ONE Pre-Roll download
        ok1 = await rec.on_ha_event(
            "nest_event",
            {
                "device_id": "dev-haustuer-1",
                "type": "camera_person",
                "nest_event_id": "ev-h-99",
            },
        )
        ok2 = await rec.on_ha_event(
            "state_changed",
            {
                "entity_id": "event.haustur_hausture_bewegung",
                "old_state": {"state": "2026-12-13T10:00:00+00:00", "attributes": {}},
                "new_state": {
                    "state": "2026-12-13T10:05:00+00:00",
                    "attributes": {
                        "device_class": "motion",
                        "event_type": "camera_person",
                        "nest_event_id": "ev-h-99",
                    },
                },
            },
        )
        assert ok1 is True
        assert ok2 is False  # Already recording & nest_event_id deduplicated

        # Wait briefly for tasks to settle (WebRTC finishes immediately; wait for preroll)
        for t in list(rec._tasks):
            if t.get_name().startswith("preroll-"):
                t.cancel()
        await asyncio.gather(*list(rec._tasks), return_exceptions=True)

        # Now run _fetch_and_save_nest_preroll_clip directly with monkeypatched wait_for
        import app.recorder as rec_mod

        prev_wf = rec_mod.asyncio.wait_for
        rec_mod.asyncio.wait_for = _fast_wait_for  # type: ignore[assignment]
        try:
            saved_ok = await rec._fetch_and_save_nest_preroll_clip(
                camera_id="camera.haustur_hausture",
                ha_device_id="dev-haustuer-1",
                nest_event_id="ev-h-100",
                trigger="person",
            )
            assert saved_ok is True

            # Garage 404 returns False gracefully and increments streak
            garage_ok = await rec._fetch_and_save_nest_preroll_clip(
                camera_id="camera.garage_garage_camera",
                ha_device_id="dev-garage-2",
                nest_event_id="ev-g-101",
                trigger="motion",
            )
            assert garage_ok is False
            assert rec._preroll_404_streak["dev-garage-2"] == 1
        finally:
            rec_mod.asyncio.wait_for = prev_wf  # type: ignore[assignment]

        listing = await rec.list_recordings()
        triggers = {item["trigger"]: item["trigger_label"] for item in listing["recordings"]}
        assert triggers.get("preroll_person") == "Person · Vorlauf"
        assert triggers.get("person") == "Person"
        assert any(
            (b.get("completed") or {}).get("trigger") == "preroll_person"
            for b in broadcasts
        )

    asyncio.run(_run())


def test_vitocal_winter_comparison_dynamic_rollover() -> None:
    """Verify Wintervergleich rolls forward automatically for future winters (26/27 vs 27/28, etc.)."""
    from datetime import datetime, timezone
    from app.vitocal_history import build_vitocal_history_payload

    store_2027 = {
        "anchor_ym": "2027-12",
        "months": {
            "2026-12": {"elec_total": 900.0, "heat_total": 3100.0, "cop": 3.44},
            "2027-01": {"elec_total": 1100.0, "heat_total": 3600.0, "cop": 3.27},
            "2027-12": {"elec_total": 420.0, "heat_total": 1500.0, "cop": 3.57},
        },
    }
    p27 = build_vitocal_history_payload(
        store_2027,
        now=datetime(2027, 12, 15, 12, 0, tzinfo=timezone.utc),
    )
    wc27 = p27["winter_comparison"]
    assert wc27["prev_season"] == "26/27"
    assert wc27["curr_season"] == "27/28"
    assert wc27["rows"][0]["prev_ym"] == "2026-12"
    assert wc27["rows"][0]["curr_ym"] == "2027-12"

    # Next year December 2028 rolls automatically to 27/28 vs 28/29
    store_2028 = {
        "anchor_ym": "2028-12",
        "months": {
            "2027-12": {"elec_total": 850.0},
            "2028-12": {"elec_total": 300.0},
        },
    }
    p28 = build_vitocal_history_payload(
        store_2028,
        now=datetime(2028, 12, 10, 12, 0, tzinfo=timezone.utc),
    )
    assert p28["winter_comparison"]["prev_season"] == "27/28"
    assert p28["winter_comparison"]["curr_season"] == "28/29"


def test_pv_reserve_push_notification_and_toggle(tmp_path: Path) -> None:
    """Verify PV-Reserve push toggle persistence, message text, and HA notify dispatch."""
    from app.controllers import ClientWSManager, DeviceControllerManager
    from app.ha_client import HomeAssistantClient
    from app.soc_automation import SocAutomationStore, build_soc_auto_notification

    # 1. Message formatting (changed vs unchanged)
    t_chg, m_chg = build_soc_auto_notification(
        {
            "target_min_soc": 50,
            "reserve_kwh": 10.2,
            "relevant_pv_kwh": 22.5,
            "basis_label": "Morgen",
            "stage_label": "Leicht geöffnet",
        },
        base_load_kwh=20.0,
        changed=True,
        prev_min_soc=70,
        slot_kind="evening",
    )
    assert "50 %" in t_chg
    assert "von 70 % auf 50 %" in m_chg
    assert "22,5 kWh" in m_chg
    assert "Abendlauf" in m_chg

    t_same, m_same = build_soc_auto_notification(
        {
            "target_min_soc": 70,
            "reserve_kwh": 14.3,
            "relevant_pv_kwh": 3.8,
            "basis_label": "Heute",
            "stage_label": "Winter-Notstromreserve",
        },
        base_load_kwh=24.0,
        changed=False,
        prev_min_soc=70,
    )
    assert "bleibt bei 70 %" in t_same
    assert "3,8 kWh" in m_same

    # 2. Persistence & Controller dispatch
    async def _run() -> None:
        store = DeviceStore(tmp_path / "devices.json")
        gen24 = Device(
            id="fronius-gen24",
            ip="192.168.178.10",
            type="fronius",
            name="Fronius GEN24",
            room="Heizungskeller",
            model="Symo GEN24 10.0 Plus",
            extra={
                "soc_limits": {
                    "configured": True,
                    "mode": "manual",
                    "soc_min": 70,
                    "soc_max": 100,
                }
            },
        )
        await store.merge_scan_results([gen24])

        ha_client = HomeAssistantClient(api_base="http://supervisor/core/api", token="tok")
        notify_calls: list[tuple[str, str, dict]] = []

        async def _fake_call_service(session, domain, service, service_data, *, timeout=5.0):
            notify_calls.append((domain, service, service_data))
            return True

        async def _fake_publish_state(*args, **kwargs):
            return True

        ha_client.call_service = _fake_call_service  # type: ignore[method-assign]
        ha_client.publish_sensor_state = _fake_publish_state  # type: ignore[method-assign]

        ctrl = DeviceControllerManager(
            store,
            ClientWSManager(),
            ha_client=ha_client,
            fronius_web_user="technician",
            fronius_web_password="secret",
        )

        async def _fake_set_soc(session, ip, **kwargs):
            return {
                "configured": True,
                "mode": kwargs["mode"],
                "soc_min": kwargs["soc_min"],
                "soc_max": kwargs["soc_max"],
            }

        ctrl._fronius_web.set_battery_soc_config = _fake_set_soc  # type: ignore[method-assign]

        # Default notify_enabled is True
        assert ctrl.soc_auto.config.notify_enabled is True

        # High forecast -> changes Min SoC from 70% down -> scheduled run MUST notify
        pv_sunny = {
            "forecast_today_kwh": 26.0,
            "forecast_tomorrow_kwh": 26.0,
            "base_load_kwh": 20.0,
            "load_source": "Haus + WP",
        }
        updated = await ctrl._apply_soc_automation_to_device(
            gen24,
            pv_sunny,
            slot_key="2026-12-13-evening",
            slot_kind="evening",
        )
        assert len(notify_calls) == 1
        assert notify_calls[0][0] == "notify"
        assert notify_calls[0][1] == "mobile_app_z_fold_8_ralf"
        assert "gestellt" in notify_calls[0][2]["title"]
        assert "weil die PV-Prognose" in notify_calls[0][2]["message"]

        # Same forecast again on scheduled run -> unchanged -> must NOT spam
        await ctrl._apply_soc_automation_to_device(
            updated,
            pv_sunny,
            slot_key="2026-12-14-morning",
            slot_kind="morning",
        )
        assert len(notify_calls) == 1

        # Toggle notify_enabled OFF via HA Lovelace control event
        ok_ev = await ctrl.handle_ha_control_event(
            {"action": "fronius_soc_auto_config", "notify_enabled": False}
        )
        assert ok_ev is True
        assert ctrl.soc_auto.config.notify_enabled is False
        reloaded_auto = SocAutomationStore(tmp_path / "soc_automation.json")
        assert reloaded_auto.config.notify_enabled is False

        # Manual run while notify_enabled=False -> must NOT notify
        await ctrl._apply_soc_automation_to_device(updated, pv_sunny, slot_key=None)
        assert len(notify_calls) == 1

        # Toggle back ON -> manual run DOES notify (even if unchanged)
        await ctrl.handle_ha_control_event(
            {"action": "fronius_soc_auto_config", "notify_enabled": True}
        )
        assert ctrl.soc_auto.config.notify_enabled is True
        await ctrl._apply_soc_automation_to_device(updated, pv_sunny, slot_key=None)
        assert len(notify_calls) == 2
        assert "bleibt bei" in notify_calls[1][2]["title"]

    asyncio.run(_run())


def test_shelly_gen1_dual_mode_and_rgbw_presets(tmp_path: Path) -> None:
    """Verify separate gain/white_brightness extraction, set_mode, RGBW2 gain=0, and atomic white+gain presets."""
    from aiohttp import web
    from app.controllers import (
        ClientWSManager,
        DeviceControllerManager,
        extract_shelly_gen1_rich,
    )
    from app.storage import DeviceControlRequest

    # 1. Dual-mode Shelly Color Bulb (SHCB-1) extraction
    caps_bulb, ex_bulb = extract_shelly_gen1_rich(
        {
            "mode": "color",
            "lights": [
                {
                    "ison": True,
                    "mode": "color",
                    "red": 255,
                    "green": 0,
                    "blue": 0,
                    "gain": 35,
                    "brightness": 80,
                    "temp": 3400,
                    "effect": 0,
                }
            ],
        },
        model="SHCB-1",
    )
    assert "rgb" in caps_bulb and "color_temp" in caps_bulb
    assert ex_bulb["gain"] == 35
    assert ex_bulb["white_brightness"] == 80
    assert ex_bulb["brightness"] == 35

    # 2. Shelly RGBW2 extraction
    caps_rgbw, ex_rgbw = extract_shelly_gen1_rich(
        {
            "mode": "color",
            "lights": [
                {
                    "ison": True,
                    "mode": "color",
                    "red": 255,
                    "green": 0,
                    "blue": 0,
                    "gain": 7,
                    "white": 128,
                    "effect": 0,
                }
            ],
        },
        model="SHRGBW2",
    )
    assert "rgb" in caps_rgbw and "white_channel" in caps_rgbw and "color_temp" not in caps_rgbw
    assert ex_rgbw["gain"] == 7
    assert ex_rgbw["white"] == 128

    # 3. Live mock HTTP server verifying exact Gen1 query parameters
    async def _run() -> None:
        recorded_queries: list[tuple[str, dict[str, str]]] = []

        async def _handle(request: web.Request) -> web.Response:
            recorded_queries.append((request.path, dict(request.query)))
            return web.json_response({"ison": True})

        app = web.Application()
        app.router.add_get("/light/0", _handle)
        app.router.add_get("/color/0", _handle)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            store = DeviceStore(tmp_path / "devices.json")
            bulb = Device(
                id="bulb-1",
                ip=f"127.0.0.1:{port}",
                mac="aa:bb:cc:00:00:01",
                type="shelly_gen1",
                name="Licht 2",
                room="Partykeller",
                model="SHCB-1",
                is_on=True,
                capabilities=["brightness", "rgb", "color_temp", "effects"],
                extra={"mode": "color", "gain": 35, "white_brightness": 85},
            )
            rgbw = Device(
                id="rgbw-1",
                ip=f"127.0.0.1:{port}",
                mac="aa:bb:cc:00:00:02",
                type="shelly_gen1",
                name="Bar LED RGBW",
                room="Partykeller",
                model="SHRGBW2",
                is_on=True,
                capabilities=["brightness", "rgb", "white_channel", "effects"],
                extra={"mode": "color", "gain": 25, "white": 0},
            )
            from app.ha_client import HomeAssistantClient

            await store.merge_scan_results([bulb, rgbw])
            ctrl = DeviceControllerManager(
                store,
                ClientWSManager(),
                ha_client=HomeAssistantClient(api_base="http://127.0.0.1:1/api", token=None),
            )

            # Switch Color Bulb to WHITE mode -> mode=white & restores white_brightness
            upd_bulb = await ctrl.control_device(
                bulb, DeviceControlRequest(action="set_mode", mode="white", on=True)
            )
            assert recorded_queries[-1][1]["mode"] == "white"
            assert recorded_queries[-1][1]["turn"] == "on"
            assert upd_bulb.extra["mode"] == "white"
            assert upd_bulb.extra["brightness"] == 85

            # RGBW2: allow gain=0% via set_brightness
            upd_rgbw0 = await ctrl.control_device(
                rgbw, DeviceControlRequest(action="set_brightness", brightness=0)
            )
            assert recorded_queries[-1][1]["gain"] == "0"
            assert upd_rgbw0.extra["gain"] == 0
            assert upd_rgbw0.extra["brightness"] == 0

            # RGBW2 atomic "Nur Weiß" preset -> white=255 & gain=0 in one request
            upd_only_w = await ctrl.control_device(
                rgbw, DeviceControlRequest(action="set_white", white=255, brightness=0)
            )
            assert recorded_queries[-1][1]["white"] == "255"
            assert recorded_queries[-1][1]["gain"] == "0"
            assert upd_only_w.extra["white"] == 255
            assert upd_only_w.extra["gain"] == 0
        finally:
            await runner.cleanup()

    asyncio.run(_run())


def test_shelly_cloud_battery_status_parser() -> None:
    from app.shelly_cloud import (
        ShellyCloudEntry,
        ShellyCloudIndex,
        parse_shelly_cloud_battery_status,
    )

    cloud_idx = ShellyCloudIndex(
        by_mac={
            "a0a3b3e6c73c": ShellyCloudEntry(room="Kellerflur", name="Rauchmelder Kellerflur"),
            "349454772d7f": ShellyCloudEntry(room="Partykeller", name="Button Partykeller"),
        },
        by_suffix={},
        by_ip={},
        cloud_device_count=2,
        cloud_room_count=2,
        names_by_mac={"a0a3b3e6c73c": "Rauchmelder Kellerflur"},
    )
    payload = {
        "isok": True,
        "data": {
            "devices_status": {
                "a0a3b3e6c73c": {
                    "_dev_info": {"gen": "G2", "id": "a0a3b3e6c73c", "code": "SNSN-0031Z", "online": False},
                    "_updated": "2026-12-14 07:09:31",
                    "smoke:0": {"id": 0, "alarm": False, "mute": False},
                    "devicepower:0": {"id": 0, "battery": {"V": 3.01, "percent": 94}},
                    "wifi": {"sta_ip": "192.168.178.64", "rssi": -66},
                    "sys": {"mac": "A0A3B3E6C73C", "ver": "1.4.4"},
                },
                "349454772d7f": {
                    "_dev_info": {"gen": "G1", "id": "349454772d7f", "code": "SHBTN-1", "online": False},
                    "_updated": "2026-12-14 06:15:00",
                    "wifi_sta": {"connected": True, "ip": "192.168.178.175", "rssi": -61},
                    "bat": {"value": 16, "voltage": 3.61},
                    "charger": False,
                    "inputs": [{"input": 0, "event": "SS", "event_cnt": 42}],
                    "update": {"old_version": "20230913-112234/v1.14.0"},
                },
                "d96397": {
                    "_updated": "2026-12-14 12:00:07",
                    "wifi_sta": {"connected": True, "ip": "192.168.178.61", "rssi": -68},
                    "bat": {"value": 87, "voltage": 4.05},
                    "charger": False,
                    "inputs": [{"input": 0, "event": "S", "event_cnt": 9}],
                    "act_reasons": ["button"],
                },
            }
        },
    }

    parsed = parse_shelly_cloud_battery_status(payload, cloud_index=cloud_idx)
    assert len(parsed["smoke_detectors"]) == 1
    sm = parsed["smoke_detectors"][0]
    assert sm["id"] == "a0a3b3e6c73c"
    assert sm["name"] == "Rauchmelder Kellerflur"
    assert sm["room"] == "Kellerflur"
    assert sm["battery_pct"] == 94
    assert sm["battery_v"] == 3.01
    assert sm["alarm"] is False
    assert sm["ip"] == "192.168.178.64"

    assert len(parsed["buttons"]) == 2
    btns_by_id = {b["id"]: b for b in parsed["buttons"]}
    btn = btns_by_id["349454772d7f"]
    assert btn["battery_pct"] == 16
    assert btn["last_event"] == "SS"
    assert btn["event_cnt"] == 42
    assert btn["charger"] is False
    btn_black = btns_by_id["d96397"]
    assert btn_black["battery_pct"] == 87
    assert btn_black["ip"] == "192.168.178.61"
    assert btn_black["last_event"] == "S"


def test_build_smoke_and_button_devices_hybrid_merge() -> None:
    from app.ha_rich import build_smoke_and_button_devices

    ha_states = [
        {
            "entity_id": "device_tracker.shellyplussmoke_a0a3b3e6c73c",
            "state": "not_home",
            "last_changed": "2026-12-14T07:09:31+00:00",
            "attributes": {"ip": "192.168.178.64", "mac": "A0:A3:B3:E6:C7:3C"},
        },
        {
            "entity_id": "device_tracker.shellyplussmoke_a0a3b3b830fc",
            "state": "not_home",
            "attributes": {"ip": "192.168.178.57", "mac": "A0:A3:B3:B8:30:FC"},
        },
        {
            "entity_id": "device_tracker.shellyplussmoke_a0a3b3b98b3c",
            "state": "not_home",
            "attributes": {"ip": "192.168.178.59", "mac": "A0:A3:B3:B9:8B:3C"},
        },
        {
            "entity_id": "device_tracker.shellyplussmoke_a0a3b3b85f80",
            "state": "home",
            "attributes": {"ip": "192.168.178.121", "mac": "A0:A3:B3:B8:5F:80"},
        },
        {
            "entity_id": "device_tracker.shellyplussmoke_a0a3b3b83894",
            "state": "home",
            "attributes": {"ip": "192.168.178.122", "mac": "A0:A3:B3:B8:38:94"},
        },
        {
            "entity_id": "device_tracker.shellyplussmoke_a0a3b3b987e8",
            "state": "unavailable",
            "attributes": {},
        },
        {
            "entity_id": "sensor.shellybutton1_349454772d7f_batterie",
            "state": "14",
            "last_changed": "2026-12-14T08:00:00+00:00",
            "attributes": {"device_class": "battery", "unit_of_measurement": "%"},
        },
        {
            "entity_id": "device_tracker.shellybutton1_485519d96397",
            "state": "not_home",
            "last_changed": "2026-12-13T18:00:00+00:00",
            "attributes": {"ip": "192.168.178.61", "mac": "48:55:19:D9:63:97"},
        },
    ]

    cloud_battery = {
        "smoke_detectors": [
            {
                "id": "a0a3b3e6c73c",
                "mac": "A0:A3:B3:E6:C7:3C",
                "name": "Rauchmelder Kellerflur",
                "room": "Kellerflur",
                "ip": "192.168.178.64",
                "alarm": False,
                "mute": False,
                "battery_pct": 88,
                "rssi": -65,
                "online": False,
                "last_seen": "2026-12-14 07:09:31",
                "source": "cloud",
            },
        ],
        "buttons": [
            {
                "id": "349454772d7f",
                "mac": "34:94:54:77:2D:7F",
                "name": "Button Party",
                "room": "Partykeller",
                "ip": "192.168.178.175",
                "battery_pct": 18,
                "last_event": "S",
                "event_cnt": 5,
                "charger": False,
                "online": False,
                "source": "cloud",
            }
        ],
        "updated_at": "2026-12-14T11:00:00+00:00",
    }

    devices = build_smoke_and_button_devices(ha_states, cloud_battery=cloud_battery)
    by_id = {d.id: d for d in devices}

    assert "shelly_smoke_group" in by_id
    smoke = by_id["shelly_smoke_group"]
    assert smoke.type == "ha_smoke"
    assert smoke.favorite is True
    assert smoke.category == "safety"
    assert smoke.extra["total_count"] == 6
    assert smoke.extra["offline_count"] == 1
    assert smoke.extra["ok_count"] == 5
    assert smoke.extra["min_battery_pct"] == 88
    assert smoke.extra["cloud_synced"] is True
    # Unavailable detector should sort before OK detectors
    assert smoke.extra["detectors"][0]["id"] == "a0a3b3b987e8"
    assert smoke.extra["detectors"][0]["status"] == "offline"

    assert "shelly_button:349454772d7f" in by_id
    btn_white = by_id["shelly_button:349454772d7f"]
    assert btn_white.type == "shelly_button"
    assert btn_white.name == "Shelly Button Weiß"
    assert btn_white.room == "Partykeller"
    assert btn_white.ip == "192.168.178.175"
    assert btn_white.category == "safety"
    # Live HA battery (14 %) takes priority over Cloud (18 %)
    assert btn_white.extra["battery_pct"] == 14
    assert btn_white.extra["battery_source"] == "ha"
    assert btn_white.extra["low_battery"] is True
    assert btn_white.extra["last_event_label"] == "1× Kurz"
    assert btn_white.web_url == "http://192.168.178.175"

    assert "shelly_button:485519d96397" in by_id
    btn_black = by_id["shelly_button:485519d96397"]
    assert btn_black.name == "Shelly Button Schwarz"
    assert btn_black.room == "Garage"
    assert btn_black.ip == "192.168.178.61"
    assert btn_black.category == "safety"
    assert btn_black.extra["sleeping"] is True


def test_safety_category_in_ui_and_store_preservation(tmp_path: Path) -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert 'value="safety"' in index_html
    assert 'id: "safety"' in app_js
    assert 'device.type === "ha_smoke"' in app_js
    assert 'device.type === "shelly_button"' in app_js
    # Collapsible drawer sections: Ansichten open by default, Kategorien/Räume/App-Einstellungen closed
    assert 'id="drawer-views-section"' in index_html
    assert 'class="drawer-section drawer-collapsible open" id="drawer-views-section"' in index_html
    assert 'id="drawer-categories-toggle"' in index_html
    assert 'class="drawer-nav-list hidden" id="drawer-categories"' in index_html
    assert 'id="drawer-rooms-toggle"' in index_html
    assert 'class="drawer-nav-list hidden" id="drawer-rooms"' in index_html
    assert "resetDrawerSectionsToDefault" in app_js

    async def _run() -> None:
        store = DeviceStore(tmp_path / "devices.json")
        store.load_sync()
        smoke = Device(
            id="shelly_smoke_group",
            ip="",
            type="ha_smoke",
            name="Rauchmelder",
            room="Haus",
            category="safety",
            favorite=True,
            extra={"total_count": 6},
        )
        btn = Device(
            id="shelly_button:349454772d7f",
            ip="192.168.178.175",
            mac="34:94:54:77:2D:7F",
            type="shelly_button",
            name="Shelly Button Weiß",
            room="Partykeller",
            category="safety",
        )
        await store.merge_scan_results([smoke, btn])
        # Simulate LAN scan that doesn't see sleepy devices — rich safety devices must be preserved!
        await store.merge_scan_results([])
        loaded_smoke = await store.get_device("shelly_smoke_group")
        loaded_btn = await store.get_device("shelly_button:349454772d7f")
        assert loaded_smoke is not None and loaded_smoke.favorite is True and loaded_smoke.category == "safety"
        assert loaded_btn is not None and loaded_btn.room == "Partykeller"

    asyncio.run(_run())


def test_contextual_help_system_markup_and_coverage() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")

    # 1) HTML markup: help buttons & panels present, accessible in all modes (not admin-only)
    for required_id in (
        'id="detail-help-btn"',
        'id="detail-help-panel"',
        'id="camera-help-btn"',
        'id="camera-help-panel"',
    ):
        assert required_id in index_html

    for line in index_html.splitlines():
        if 'id="detail-help-btn"' in line or 'id="camera-help-btn"' in line:
            assert "admin-only" not in line

    # 2) JS module coverage & cleanup of legacy Fronius bottom guide
    for token in (
        "function renderHelpPanelHtml(",
        "function getDeviceHelpContent(",
        "function getCameraHelpContent(",
        "function setDetailHelpOpen(",
        "function setCameraHelpOpen(",
        "Fronius GEN24 & BYD HVS Speicher",
        "Viessmann Vitocal Wärmepumpe",
        "Shelly BLU TRV Heizkörper-Thermostat",
        "FRITZ!Box 6591 Router & Heimnetz",
        "Fronius Wattpilot Wallbox",
        "Bluetti Powerstation",
        "RGBW2 Farb- & Weißkanal-Steuerung",
        "RGB- & Weißlicht-Steuerung",
        "Shelly BLU Gateway (Lokale Brücke)",
        "Rauchmelder-Übersicht (6× Shelly Plus Smoke)",
        "Shelly Button1 (Funk-Taster)",
        "Keller PC (Wake-on-LAN)",
        "Kamera-Hilfe:",
    ):
        assert token in app_js

    assert "fronius-help-details" not in app_js
    assert "froniusHelpOpen" not in app_js

    # 3) CSS coverage: dark/light styles + fullscreen suppression + legacy cleanup
    for css_token in (
        ".modal-help-btn",
        ".detail-help-panel",
        ".help-block",
        ".help-warn-box",
        "#camera-modal-backdrop.is-fullscreen .modal-help-btn",
        'html[data-theme="light"] .detail-help-panel',
        'html[data-theme="light"] .help-warn-box',
    ):
        assert css_token in styles_css

    assert ".fronius-help-block" not in styles_css


def test_full_shelly_update_center_inventory() -> None:
    """Verify full ~34 Shelly inventory: Cloud fw extraction, Plus Smoke, Button1, BLU sensors, HA-only Plugs, dedup, and modal UI."""
    import socket
    from app.shelly_cloud import (
        ShellyCloudEntry,
        ShellyCloudIndex,
        parse_shelly_cloud_battery_status,
    )
    from app.shelly_ota import check_all_shelly_firmware

    # 1) parse_shelly_cloud_battery_status: Gen2 getinfo/available_updates.stable, Gen1 fw_by_mac, BLU sensor detection
    cloud_idx = ShellyCloudIndex(
        by_mac={
            "a0a3b3e6c73c": ShellyCloudEntry(room="Kellerflur", name="Rauchmelder Kellerflur"),
            "349454772d7f": ShellyCloudEntry(room="Partykeller", name="Button Weiß"),
            "485519d96397": ShellyCloudEntry(room="Garage", name="Button Schwarz"),
            "b0c7de112233": ShellyCloudEntry(room="WC", name="BLU Door WC"),
            "aabbcc112203": ShellyCloudEntry(room="Partykeller", name="Shelly Duo RGBW GU10 - 1"),
        },
        by_suffix={},
        by_ip={},
        cloud_device_count=5,
        cloud_room_count=4,
        names_by_mac={
            "a0a3b3e6c73c": "Rauchmelder Kellerflur",
            "349454772d7f": "Button Weiß",
            "485519d96397": "Button Schwarz",
            "b0c7de112233": "BLU Door WC",
            "aabbcc112203": "Shelly Duo RGBW GU10 - 1",
        },
        fw_by_mac={"349454772d7f": "20230913-112234/v1.14.0"},
    )
    cloud_payload = {
        "isok": True,
        "data": {
            "devices_status": {
                "a0a3b3e6c73c": {
                    "_dev_info": {"gen": "G2", "id": "a0a3b3e6c73c", "code": "SNSN-0031Z", "online": False},
                    "smoke:0": {"alarm": False, "mute": False},
                    "devicepower:0": {"battery": {"V": 3.0, "percent": 92}},
                    "wifi": {"sta_ip": "192.168.178.64"},
                    "getinfo": {"fw_info": {"ver": "1.4.4"}},
                    "sys": {
                        "mac": "A0A3B3E6C73C",
                        "available_updates": {"stable": {"version": "1.5.1"}},
                    },
                },
                "349454772d7f": {
                    "_dev_info": {"gen": "G1", "id": "349454772d7f", "code": "SHBTN-1", "online": False},
                    "bat": {"value": 65, "voltage": 3.9},
                    "charger": False,
                    "inputs": [{"input": 0, "event": "S", "event_cnt": 5}],
                },
                "b0c7de112233": {
                    "_dev_info": {"gen": "GBLE", "id": "b0c7de112233", "code": "SBDW-002C", "online": True},
                    "battery": 88,
                    "sys": {"mac": "B0C7DE112233", "ver": "1.0.16"},
                },
                "aabbcc112203": {
                    "_dev_info": {"gen": "G1", "id": "aabbcc112203", "code": "SHCB-1", "online": False},
                    "update": {
                        "old_version": "20230913-112234/v1.14.0",
                        "new_version": "20231107-162800/v1.14.1",
                        "has_update": True,
                    },
                },
            }
        },
    }
    parsed = parse_shelly_cloud_battery_status(cloud_payload, cloud_index=cloud_idx)
    all_fw = parsed["all_firmware"]
    assert all_fw["a0a3b3e6c73c"]["fw"] == "1.4.4"
    assert all_fw["a0a3b3e6c73c"]["latest_fw"] == "1.5.1"
    assert all_fw["a0a3b3e6c73c"]["has_update"] is True
    assert all_fw["349454772d7f"]["fw"] == "20230913-112234/v1.14.0"
    assert all_fw["b0c7de112233"]["is_blu_sensor"] is True
    assert all_fw["b0c7de112233"]["fw"] == "1.0.16"
    assert parsed["smoke_detectors"][0]["fw"] == "1.4.4"
    assert parsed["smoke_detectors"][0]["latest_fw"] == "1.5.1"
    assert parsed["smoke_detectors"][0]["has_update"] is True
    assert parsed["buttons"][0]["fw"] == "20230913-112234/v1.14.0"

    # 2) check_all_shelly_firmware across all Shelly classes + dedup
    async def _run() -> None:
        # Allocate a closed localhost port for instant ECONNREFUSED on offline/sleeping devices
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()

        async def _rpc_handler(request: web.Request) -> web.Response:
            path = request.path
            host = request.host or ""
            if path == "/rpc/Shelly.GetDeviceInfo":
                if f":{port_gw}" in host:
                    return web.json_response({"mac": "AABBCC112204", "ver": "1.4.4"})
                return web.json_response({"mac": "AABBCC112201", "ver": "1.4.4"})
            if path == "/rpc/Shelly.CheckForUpdate":
                return web.json_response({"stable": {"version": "1.5.1"}})
            if path == "/rpc/Shelly.GetStatus":
                return web.json_response(
                    {
                        "sys": {
                            "available_updates": {"stable": {"version": "1.5.1"}},
                        }
                    }
                )
            if path == "/rpc/BluTrv.GetStatus":
                return web.json_response({"id": 200, "current_C": 21.0, "target_C": 21.5})
            if path == "/rpc/BluTrv.GetRemoteDeviceInfo":
                return web.json_response({"fw_ver": "v1.2.10", "latest_ver": "v1.2.12"})
            if path == "/rpc/BluTrv.CheckForUpdates":
                return web.json_response({"stable": {"version": "v1.2.12"}})
            if path == "/ota/check":
                return web.json_response({"status": "ok"})
            if path == "/status":
                return web.json_response(
                    {
                        "mac": "AABBCC112202",
                        "update": {
                            "status": "idle",
                            "has_update": False,
                            "old_version": "20230913-112234/v1.14.0",
                            "new_version": "20230913-112234/v1.14.0",
                        },
                    }
                )
            if path == "/ota":
                return web.json_response(
                    {
                        "status": "idle",
                        "has_update": False,
                        "old_version": "20230913-112234/v1.14.0",
                        "new_version": "20230913-112234/v1.14.0",
                    }
                )
            if path == "/settings":
                return web.json_response({"fw": "20230913-112234/v1.14.0"})
            return web.json_response({}, status=404)

        app = web.Application()
        app.router.add_get("/rpc/{method}", _rpc_handler)
        app.router.add_post("/rpc/{method}", _rpc_handler)
        app.router.add_get("/ota/check", _rpc_handler)
        app.router.add_get("/status", _rpc_handler)
        app.router.add_get("/ota", _rpc_handler)
        app.router.add_get("/settings", _rpc_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site_gen2 = web.TCPSite(runner, "127.0.0.1", 0)
        site_gen1 = web.TCPSite(runner, "127.0.0.1", 0)
        site_gw = web.TCPSite(runner, "127.0.0.1", 0)
        await site_gen2.start()
        await site_gen1.start()
        await site_gw.start()
        port_gen2 = site_gen2._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        port_gen1 = site_gen1._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        port_gw = site_gw._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            gen2_dev = Device(
                id="shelly-gen2-1",
                ip=f"127.0.0.1:{port_gen2}",
                mac="aa:bb:cc:11:22:01",
                type="shelly_gen2",
                name="Plus Plug Küche",
                room="Küche",
            )
            gen1_dev = Device(
                id="shelly-gen1-1",
                ip=f"127.0.0.1:{port_gen1}",
                mac="aa:bb:cc:11:22:02",
                type="shelly_gen1",
                name="Schalter Flur",
                room="Flur",
            )
            offline_bulb = Device(
                id="shelly-bulb-off",
                ip=f"127.0.0.10:{closed_port}",
                mac="aa:bb:cc:11:22:03",
                type="shelly_gen1",
                name="Shelly Duo RGBW GU10 - 1",
                room="Partykeller",
            )
            blu_gw = Device(
                id="shelly-blu-gw",
                ip=f"127.0.0.1:{port_gw}",
                mac="aa:bb:cc:11:22:04",
                type="shelly_gen2",
                name="BLU Gateway",
                room="Heizungskeller",
                extra={
                    "blu_gateway": {
                        "sensors": [
                            {"id": "bthome_sensor_2233", "name": "BLU Door WC", "room": "WC", "battery_pct": 88},
                            {"id": "bthome_sensor_2234", "address": "b0:c7:de:11:22:34", "name": "BLU Door Eingang", "room": "Flur", "battery": 95},
                            {"id": "bthome_sensor_2235", "address": "b0:c7:de:11:22:35", "name": "BLU Motion Bar", "room": "Partykeller", "battery": 90},
                            {"id": "bthome_sensor_2236", "address": "b0:c7:de:11:22:36", "name": "BLU HT Eingang", "room": "Flur", "battery": 84},
                            {"id": "bthome_sensor_2237", "address": "b0:c7:de:11:22:37", "name": "BLU HT Keller", "room": "Kellerflur", "battery": 100},
                        ]
                    }
                },
            )
            blu_trv = Device(
                id="climate.shellyblutrv_aabbcc112205",
                ip="127.0.0.20",
                mac="aa:bb:cc:11:22:05",
                type="ha_climate",
                model="Shelly BLU TRV",
                name="Heizkörper Partykeller",
                room="Partykeller",
                extra={"blu_gw_ip": f"127.0.0.1:{port_gw}", "blu_trv_id": 200, "fw_ver": "v1.2.10"},
            )
            smoke_group = Device(
                id="ha_smoke_group",
                ip="",
                type="ha_smoke",
                name="Rauchmelder (6)",
                room="Haus",
                extra={
                    "detectors": [
                        {"id": "a0a3b3e6c73c", "mac": "A0:A3:B3:E6:C7:3C", "name": "Rauchmelder Kellerflur", "room": "Kellerflur", "ip": f"127.0.0.11:{closed_port}", "battery_pct": 92, "fw": "1.4.4", "latest_fw": "1.5.1", "has_update": True},
                        {"id": "a0a3b3b830fc", "mac": "A0:A3:B3:B8:30:FC", "name": "Rauchmelder Schlafzimmer", "room": "Schlafzimmer", "ip": f"127.0.0.12:{closed_port}", "battery_pct": 95, "fw": "1.4.4"},
                        {"id": "a0a3b3b98b3c", "mac": "A0:A3:B3:B9:8B:3C", "name": "Rauchmelder Flur OG", "room": "Flur OG", "ip": f"127.0.0.13:{closed_port}", "battery_pct": 98, "fw": "1.4.4"},
                        {"id": "a0a3b3b85f80", "mac": "A0:A3:B3:B8:5F:80", "name": "Rauchmelder Marcus", "room": "Marcus", "ip": f"127.0.0.14:{closed_port}", "battery_pct": 97, "fw": "1.4.4"},
                        {"id": "a0a3b3b83894", "mac": "A0:A3:B3:B8:38:94", "name": "Rauchmelder Partykeller", "room": "Partykeller", "ip": f"127.0.0.15:{closed_port}", "battery_pct": 91, "fw": "1.4.4"},
                        {"id": "a0a3b3b987e8", "mac": "A0:A3:B3:B9:87:E8", "name": "Rauchmelder Heizungskeller", "room": "Heizungskeller", "ip": f"127.0.0.16:{closed_port}", "battery_pct": 90, "fw": "1.4.4"},
                    ]
                },
            )
            btn_white = Device(
                id="button_white",
                ip=f"127.0.0.17:{closed_port}",
                mac="34:94:54:77:2d:7f",
                type="shelly_button",
                name="Shelly Button Weiß",
                room="Partykeller",
                extra={"battery_pct": 65, "fw": "v1.14.0"},
            )
            btn_black = Device(
                id="button_black",
                ip=f"127.0.0.18:{closed_port}",
                mac="48:55:19:d9:63:97",
                type="shelly_button",
                name="Shelly Button Schwarz",
                room="Garage",
                extra={"battery_pct": 87, "fw": "v1.14.0"},
            )

            ha_states = {
                # HA-only unplugged Plus Plug S
                "update.shellyplusplugs_b0b21cec9acc_firmware": {
                    "entity_id": "update.shellyplusplugs_b0b21cec9acc_firmware",
                    "state": "unavailable",
                    "attributes": {
                        "friendly_name": "Shelly Plus Plug S Reserve Firmware",
                        "installed_version": "1.7.5",
                        "latest_version": "1.7.5",
                    },
                },
                # Duplicate update entity for gen2_dev -> must be deduplicated
                "update.shellyplusplugs_aabbcc112201_firmware": {
                    "entity_id": "update.shellyplusplugs_aabbcc112201_firmware",
                    "state": "on",
                    "attributes": {
                        "friendly_name": "Plus Plug Küche Firmware",
                        "installed_version": "1.4.4",
                        "latest_version": "1.5.1",
                    },
                },
            }

            async with aiohttp.ClientSession() as sess:
                items = await check_all_shelly_firmware(
                    sess,
                    [gen2_dev, gen1_dev, offline_bulb, blu_gw, blu_trv, smoke_group, btn_white, btn_black],
                    ha_states=ha_states,
                    cloud_firmware=all_fw,
                    timeout=1.5,
                )
        finally:
            await runner.cleanup()

        gens = [i.get("generation") for i in items]
        assert gens.count("plus_smoke") == 6
        assert gens.count("button") == 2
        assert gens.count("blu_sensor") == 5
        assert "gen1" in gens
        assert "gen2" in gens
        assert "blu_trv" in gens

        # Deduplication check: no duplicate device_id or duplicate compact MACs
        ids = [i["device_id"] for i in items]
        assert len(ids) == len(set(ids))
        assert ids.count("shelly_ha:b0b21cec9acc") == 1
        assert "shelly_ha:aabbcc112201" not in ids

        by_id = {i["device_id"]: i for i in items}
        # Offline Gen1 bulb inherits last-known FW from Cloud
        assert by_id["shelly-bulb-off"]["online"] is False
        assert by_id["shelly-bulb-off"]["installed_version"] == "v1.14.0"
        assert by_id["shelly-bulb-off"]["latest_version"] == "v1.14.1"
        assert by_id["shelly-bulb-off"]["has_update"] is True
        # Plus Smoke & Button1 flagged sleeping (not offline/active)
        assert by_id["shelly_smoke:a0a3b3e6c73c"]["sleeping"] is True
        assert by_id["shelly_smoke:a0a3b3e6c73c"]["has_update"] is True
        assert by_id["button_white"]["sleeping"] is True
        assert by_id["button_white"]["installed_version"] == "v1.14.0"
        # BLU sensors flagged is_ble_only + ota_supported=False
        assert by_id["shelly_blu:b0c7de112233"]["is_ble_only"] is True
        assert by_id["shelly_blu:b0c7de112233"]["ota_supported"] is False
        assert by_id["shelly_blu:b0c7de112233"]["installed_version"] == "1.0.16"
        # HA-only unplugged Plug S keeps 1.7.5
        assert by_id["shelly_ha:b0b21cec9acc"]["installed_version"] == "1.7.5"
        assert by_id["shelly-gen1-1"]["online"] is True
        assert by_id["shelly-gen1-1"]["installed_version"] == "v1.14.0"

    asyncio.run(_run())

    # 3) Frontend JS & CSS markers for sleeping, BLE sensors, and gen badges
    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")

    for js_token in (
        "bleSensors",
        "sleeping",
        "fw-pill-sleep",
        "fw-pill-ble",
        "fw-pill-upd-sleep",
        '"Plus Smoke"',
        '"Button1"',
        '"BLU Sensor"',
    ):
        assert js_token in app_js

    for css_token in (
        ".fw-pill-sleep",
        ".fw-pill-ble",
        ".fw-pill-upd-sleep",
        'html[data-theme="light"] .fw-pill-sleep',
        'html[data-theme="light"] .fw-pill-ble',
    ):
        assert css_token in styles_css


def test_byd_balancing_nachlauf_countdown() -> None:
    """Verify Balancing-Nachlauf countdown metadata in extract_byd_fronius_enrichment and UI/CSS markers."""
    from datetime import datetime, timedelta, timezone
    from app.ha_rich import extract_byd_fronius_enrichment

    twelve_min_ago = (datetime.now(tz=timezone.utc) - timedelta(minutes=12)).isoformat()

    # 1) Active Balancing-Nachlauf (12 min elapsed -> ~18 min / 1080 s remaining)
    byd_active = extract_byd_fronius_enrichment(
        [
            {"entity_id": "input_boolean.byd_kalibrierung_aktiv", "state": "on"},
            {
                "entity_id": "input_select.byd_kalibrierung_status",
                "state": "Balancing-Nachlauf (Entladesperre)",
                "last_changed": twelve_min_ago,
            },
            {
                "entity_id": "switch.heizungskeller_gemeinholzer_begrenzung_der_entladeleistung_der_batterie",
                "state": "on",
            },
            {
                "entity_id": "number.heizungskeller_gemeinholzer_grenzwert_fur_die_entladeleistung_der_batterie",
                "state": "0",
            },
        ]
    )
    assert byd_active is not None
    cal_on = byd_active["calibration"]
    assert cal_on["active"] is True
    assert cal_on["balancing_nachlauf"] is True
    assert cal_on["balancing_duration_s"] == 1800
    assert cal_on["balancing_ends_at"]
    assert 1050 <= cal_on["balancing_remaining_s"] <= 1110
    assert cal_on["status_changed_at"] == twelve_min_ago

    # 2) Phase 1 (active, but not Balancing-Nachlauf) -> balancing_nachlauf False, no balancing_ends_at
    byd_phase1 = extract_byd_fronius_enrichment(
        [
            {"entity_id": "input_boolean.byd_kalibrierung_aktiv", "state": "on"},
            {
                "entity_id": "input_select.byd_kalibrierung_status",
                "state": "Phase 1: Hauptladung (~3000 W)",
                "last_changed": twelve_min_ago,
            },
        ]
    )
    assert byd_phase1 is not None
    cal_p1 = byd_phase1["calibration"]
    assert cal_p1["active"] is True
    assert cal_p1["balancing_nachlauf"] is False
    assert "balancing_ends_at" not in cal_p1

    # 3) Completed / idle state -> balancing_nachlauf False, no balancing_ends_at
    byd_idle = extract_byd_fronius_enrichment(
        [
            {"entity_id": "input_boolean.byd_kalibrierung_aktiv", "state": "off"},
            {
                "entity_id": "input_select.byd_kalibrierung_status",
                "state": "Abgeschlossen",
                "last_changed": twelve_min_ago,
            },
        ]
    )
    assert byd_idle is not None
    cal_idle = byd_idle["calibration"]
    assert cal_idle["active"] is False
    assert cal_idle["balancing_nachlauf"] is False
    assert "balancing_ends_at" not in cal_idle

    # 4) Frontend JS & CSS markers
    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")

    for js_token in (
        "getBydBalancingInfo",
        "fronius-tile-badge is-balancing",
        "fronius-nachlauf-banner",
        "fronius-nachlauf-fill",
        "Entladesperre",
        "30-Min.-Balancing-Nachlauf",
    ):
        assert js_token in app_js

    for css_token in (
        ".fronius-tile-badge.is-balancing",
        ".fronius-nachlauf-banner",
        ".fronius-nachlauf-pill",
        ".fronius-nachlauf-fill",
        'html[data-theme="light"] .fronius-tile-badge.is-balancing',
        'html[data-theme="light"] .fronius-nachlauf-banner',
    ):
        assert css_token in styles_css


@pytest.mark.asyncio
async def test_shelly_garage_door_addon_sensors(tmp_path: Path) -> None:
    from app.caretaker import compute_door_open
    from app.controllers import (
        _enrich_door_sensor_extra,
        extract_shelly_gen1_rich,
        extract_shelly_gen2_rich,
    )
    from app.storage import Device, DeviceStore

    # Gen1 Add-On ext_switch (raw=False -> door closed, raw=True -> door open)
    caps1, ex1 = extract_shelly_gen1_rich(
        {"ext_switch": {"0": {"input": 0}}}, model="SHSW-1", switch_id=0
    )
    assert "door_sensor" in caps1
    assert ex1["door_sensor_present"] is True
    assert ex1["door_sensor_raw"] is False

    # Gen2 Plus Add-On input:100
    caps2, ex2 = extract_shelly_gen2_rich(
        {"input:100": {"id": 100, "state": True}}, switch_id=0
    )
    assert "door_sensor" in caps2
    assert ex2["door_sensor_present"] is True
    assert ex2["door_sensor_raw"] is True

    assert compute_door_open(False, invert=False) is False
    assert compute_door_open(True, invert=False) is True
    assert compute_door_open(False, invert=True) is True
    assert compute_door_open(True, invert=True) is False

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    door = Device(
        id="tor-1",
        ip="192.168.178.123",
        type="shelly_gen1",
        name="Garagentor 1",
        room="Garage",
        visible=True,
        extra={"door_sensor_present": True, "door_open": False, "door_state_changed_at": "2026-12-14T10:00:00Z"},
    )
    await store.merge_scan_results([door])

    patch_same = {"door_sensor_present": True, "door_sensor_raw": False}
    await _enrich_door_sensor_extra(store, "tor-1", patch_same, lambda _did: False)
    assert patch_same["door_open"] is False
    assert "door_state_changed_at" not in patch_same

    patch_flipped = {"door_sensor_present": True, "door_sensor_raw": False}
    await _enrich_door_sensor_extra(store, "tor-1", patch_flipped, lambda _did: True)
    assert patch_flipped["door_open"] is True
    assert "door_state_changed_at" in patch_flipped


@pytest.mark.asyncio
async def test_caretaker_presence_lights_and_heating_restore(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import CaretakerEngine
    from app.storage import Device, DeviceControlRequest, DeviceStore

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()

    light_wz = Device(
        id="light-wz",
        ip="192.168.178.51",
        type="shelly_gen2",
        name="Licht Wohnzimmer",
        room="Wohnzimmer",
        visible=True,
        online=True,
        is_on=True,
    )
    light_excl = Device(
        id="light-kueche",
        ip="192.168.178.52",
        type="shelly_gen2",
        name="Licht Küche",
        room="Küche",
        visible=True,
        online=True,
        is_on=True,
    )
    freezer = Device(
        id="plug-freezer",
        ip="192.168.178.53",
        type="shelly_gen2",
        name="Gefriertruhe",
        room="Keller",
        visible=True,
        online=True,
        is_on=True,
        power_w=45.0,
    )
    trv = Device(
        id="ha_climate_blutrv_1",
        ip="",
        type="ha_climate",
        name="Heizkörper Partykeller",
        room="Partykeller",
        model="Shelly BLU TRV",
        ha_entity_id="climate.shellyblutrv_partykeller",
        visible=True,
        online=True,
        extra={"is_blu_trv": True, "target_temp": 21.5, "blu_trv_id": 200},
    )
    await store.merge_scan_results([light_wz, light_excl, freezer, trv])

    ha_calls: list[tuple[str, str, dict]] = []
    dev_calls: list[tuple[str, DeviceControlRequest]] = []
    trv_calls: list[tuple[str, float]] = []

    class _FakeHa:
        enabled = True

        async def call_service(self, session, domain, service, data, *, timeout=5.0):
            ha_calls.append((domain, service, data))
            return True

    async def _fake_ctrl(dev: Device, req: DeviceControlRequest) -> Device:
        dev_calls.append((dev.id, req))
        if req.action == "turn":
            updated, _ = await store.update_runtime_state(dev.id, is_on=req.on, persist=True)
            return updated or dev
        return dev

    async def _fake_trv(dev: Device, *, target_temp: float) -> Device:
        trv_calls.append((dev.id, target_temp))
        updated, _ = await store.update_runtime_state(
            dev.id, extra={"target_temp": target_temp}, persist=True
        )
        return updated or dev

    engine = CaretakerEngine(
        store_path=tmp_path / "caretaker.json",
        device_store=store,
        ha_client=_FakeHa(),
        control_device_fn=_fake_ctrl,
        control_blu_trv_fn=_fake_trv,
    )
    engine.persistence.config["quiet_hours_enabled"] = False
    engine.persistence.config["presence"]["lights_excluded_ids"] = ["light-kueche"]

    away_20m = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    engine.persistence.runtime["all_away_since"] = away_20m

    ha_away = {
        "device_tracker.s23_von_ivonne": {"entity_id": "device_tracker.s23_von_ivonne", "state": "not_home"},
        "device_tracker.galaxy_s24": {"entity_id": "device_tracker.galaxy_s24", "state": "not_home"},
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "not_home"},
        "device_tracker.a56_von_simon_2": {"entity_id": "device_tracker.a56_von_simon_2", "state": "home"},
        "climate.e3_vitocal_heizung": {
            "entity_id": "climate.e3_vitocal_heizung",
            "state": "heat",
            "attributes": {"preset_mode": "comfort"},
        },
    }

    await engine.run_check(allow_actions=True, ha_states=ha_away)
    assert any(d == "light-wz" and r.action == "turn" and r.on is False for d, r in dev_calls)
    assert not any(d == "light-kueche" for d, _ in dev_calls)
    assert not any(d == "plug-freezer" for d, _ in dev_calls)
    assert engine.persistence.runtime["heating_away_acted"] is False

    # Now advance away duration past 60 min -> heating setback triggers
    engine.persistence.runtime["all_away_since"] = (
        datetime.now(timezone.utc) - timedelta(minutes=65)
    ).isoformat()
    await engine.run_check(allow_actions=True, ha_states=ha_away)
    assert engine.persistence.runtime["heating_away_acted"] is True
    assert ("climate", "set_preset_mode", {"entity_id": "climate.e3_vitocal_heizung", "preset_mode": "sleep"}) in ha_calls
    assert ("ha_climate_blutrv_1", 16.0) in trv_calls

    # Family member returns home -> immediate restore of Vitocal & BLU TRV
    ha_home = dict(ha_away)
    ha_home["device_tracker.galaxy_z_fold8"] = {"entity_id": "device_tracker.galaxy_z_fold8", "state": "home"}
    await engine.run_check(allow_actions=True, ha_states=ha_home)
    assert engine.persistence.runtime["heating_away_acted"] is False
    assert ("climate", "set_preset_mode", {"entity_id": "climate.e3_vitocal_heizung", "preset_mode": "comfort"}) in ha_calls
    assert ("ha_climate_blutrv_1", 21.5) in trv_calls


@pytest.mark.asyncio
async def test_caretaker_garage_door_auto_close_tts_and_obstacle_verify(
    tmp_path: Path, monkeypatch
) -> None:
    import asyncio
    import json
    from datetime import datetime, timedelta, timezone
    from app import caretaker as ct_mod
    from app.caretaker import CaretakerEngine
    from app.storage import Device, DeviceControlRequest, DeviceStore

    orig_sleep = asyncio.sleep

    async def _fast_sleep(_secs: float) -> None:
        await orig_sleep(0)

    monkeypatch.setattr(ct_mod.asyncio, "sleep", _fast_sleep)

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    open_since = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    door1 = Device(
        id="tor-1",
        ip="192.168.178.123",
        type="shelly_gen1",
        name="Garagentor 1",
        room="Garage",
        visible=True,
        online=True,
        is_on=False,
        extra={
            "door_sensor_present": True,
            "door_sensor_raw": True,
            "door_open": True,
            "door_state_changed_at": open_since,
        },
    )
    await store.merge_scan_results([door1])

    calls_ctrl: list[DeviceControlRequest] = []
    calls_svc: list[tuple[str, str, dict]] = []
    cam_motion_reply = {"state": "2026-12-14T18:00:00Z"}

    class _FakeHa:
        enabled = True

        async def call_service(self, session, domain, service, data, *, timeout=5.0):
            calls_svc.append((domain, service, data))
            return True

        async def _request(self, session, method, path, *, timeout=5.0):
            if "event.garage_garage_camera_bewegung" in path:
                return (200, json.dumps(cam_motion_reply))
            return (404, "{}")

    async def _fake_ctrl(dev: Device, req: DeviceControlRequest) -> Device:
        calls_ctrl.append(req)
        return dev

    engine = CaretakerEngine(
        store_path=tmp_path / "caretaker.json",
        device_store=store,
        ha_client=_FakeHa(),
        control_device_fn=_fake_ctrl,
    )
    engine.persistence.config["garage"].update(
        {
            "action_mode": "push_and_close",
            "inactivity_minutes": 20,
            "tts_enabled": True,
            "tts_players": ["media_player.nestmini6152"],
            "tts_delay_s": 8,
            "verify_delay_s": 60,
        }
    )

    # Case 1: Motion arrives during TTS pre-warning -> close MUST abort
    ha_states = {
        "event.garage_garage_camera_bewegung": {
            "entity_id": "event.garage_garage_camera_bewegung",
            "state": "2026-12-14T17:00:00Z",
            "last_changed": open_since,
        },
        "tts.google_translate_de_de": {"entity_id": "tts.google_translate_de_de", "state": "ok"},
    }
    await engine.run_check(allow_actions=True, ha_states=ha_states)
    assert any(d == "tts" and s == "speak" for d, s, _ in calls_svc)
    assert len(calls_ctrl) == 0
    assert any("abgebrochen" in e["message"].lower() for e in engine.persistence.event_log)

    # Case 2: No new motion -> sends single turn/on impulse, then verifies still open -> obstacle emergency
    engine.persistence.runtime["garage_close_attempted"] = {}
    cam_motion_reply["state"] = "2026-12-14T17:00:00Z"
    calls_svc.clear()
    await engine.run_check(allow_actions=True, ha_states=ha_states)
    assert len(calls_ctrl) == 1
    assert calls_ctrl[0].action == "turn" and calls_ctrl[0].on is True

    # Drain background verification task
    for t in list(engine._verify_tasks):
        await t
    assert len(calls_ctrl) == 1  # Never sends blind 2nd impulse
    assert any("hindernis" in e["message"].lower() for e in engine.persistence.event_log)


@pytest.mark.asyncio
async def test_caretaker_all_watchers_byd_120mv_quiet_hours_and_report(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from app.caretaker import (
        WATCHER_CATALOG,
        CaretakerEngine,
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
        is_in_quiet_hours,
    )
    from app.storage import Device, DeviceControlRequest, DeviceStore

    cfg = default_caretaker_config()
    rt = default_caretaker_runtime()

    # Quiet hours check (22:00 - 07:00)
    assert is_in_quiet_hours(datetime(2026, 12, 14, 23, 30, tzinfo=ZoneInfo("Europe/Berlin")), "22:00", "07:00") is True
    assert is_in_quiet_hours(datetime(2026, 12, 14, 12, 0, tzinfo=ZoneInfo("Europe/Berlin")), "22:00", "07:00") is False

    gen24_12mv = Device(
        id="gen24-1",
        ip="192.168.178.10",
        type="fronius",
        name="Fronius GEN24",
        visible=True,
        online=True,
        extra={
            "battery_soc": 55,
            "day_kwh": 14.2,
            "byd": {"error_number": 0, "towers": [{"tower": 1, "cell_delta_mv": 12}]},
        },
    )
    ha_base = {
        "sensor.vitocal_tages_cop": {"entity_id": "sensor.vitocal_tages_cop", "state": "3.4"},
        "sensor.heizungskeller_e3_vitocal_16_vitocal_waerme_tag_lokal": {"entity_id": "sensor.heizungskeller_e3_vitocal_16_vitocal_waerme_tag_lokal", "state": "18.5"},
        "sensor.heizungskeller_e3_vitocal_16_vitocal_strom_tag_lokal": {"entity_id": "sensor.heizungskeller_e3_vitocal_16_vitocal_strom_tag_lokal", "state": "5.4"},
    }
    res_12mv = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=[gen24_12mv],
        ha_states=ha_base,
        now_utc=datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc),
    )
    assert len(res_12mv["findings"]) == len(WATCHER_CATALOG) == 19
    byd_ok = next(f for f in res_12mv["findings"] if f["watcher_id"] == "byd_health")
    assert byd_ok["severity"] == "ok"

    # Now simulate 150 mV drift persisted > 5 min -> triggers warning
    now_test = datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc)
    rt2 = default_caretaker_runtime()
    rt2["condition_since"]["byd_drift"] = (now_test - timedelta(minutes=8)).isoformat()
    gen24_150mv = gen24_12mv.model_copy(
        update={"extra": {"battery_soc": 55, "day_kwh": 14.2, "byd": {"error_number": 0, "towers": [{"tower": 1, "cell_delta_mv": 150}]}}}
    )
    smoke_alarm = Device(
        id="smoke-grp",
        ip="",
        type="ha_smoke",
        name="Rauchmelder",
        visible=True,
        online=True,
        extra={"total_count": 6, "alarm_count": 1, "min_battery_pct": 90},
    )
    res_warn = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt2,
        devices=[gen24_150mv, smoke_alarm],
        ha_states=ha_base,
        now_utc=now_test,
    )
    assert next(f for f in res_warn["findings"] if f["watcher_id"] == "byd_health")["severity"] == "warning"
    assert next(f for f in res_warn["findings"] if f["watcher_id"] == "smoke_detectors")["severity"] == "critical"

    # Quiet hours push dispatch: skips BYD non-emergency, sends Smoke emergency with high priority
    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    await store.merge_scan_results([gen24_150mv, smoke_alarm])
    pushed: list[dict] = []

    class _FakeHa:
        enabled = True

        async def call_service(self, session, domain, service, data, *, timeout=5.0):
            if domain == "notify":
                pushed.append(data)
            return True

    async def _noop_ctrl(dev: Device, req: DeviceControlRequest) -> Device:
        return dev

    engine = CaretakerEngine(
        store_path=tmp_path / "caretaker.json",
        device_store=store,
        ha_client=_FakeHa(),
        control_device_fn=_noop_ctrl,
    )
    engine.persistence.runtime["condition_since"]["byd_drift"] = (
        datetime.now(timezone.utc) - timedelta(minutes=8)
    ).isoformat()
    res_warn["in_quiet_hours"] = True
    async with __import__("aiohttp").ClientSession() as sess:
        await engine._dispatch_notifications(sess, res_warn)

    assert len(pushed) == 1
    assert pushed[0]["data"]["tag"] == "hausmeister_smoke_detectors"
    assert pushed[0]["data"]["importance"] == "high"

    # Deterministic daily report generation
    rep = await engine.generate_daily_report(send_push=False, ha_states=ha_base)
    assert rep["source"] == "offline"
    assert rep["kpis"]["pv_day_kwh"] == 14.2
    assert rep["kpis"]["byd_soc_pct"] == 55
    assert rep["kpis"]["vitocal_cop"] == 3.4


@pytest.mark.asyncio
async def test_caretaker_api_and_admin_only_ui_markers(tmp_path: Path) -> None:
    from app.config import AppSettings
    from app.main import create_app

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    app.state.runtime.controllers._last_ha_states = [
        {
            "entity_id": "media_player.nestmini6152",
            "state": "idle",
            "attributes": {"friendly_name": "Nest Mini Garage"},
        },
        {
            "entity_id": "device_tracker.08_3a_8d_c1_48_09",
            "state": "not_home",
            "attributes": {"friendly_name": "08:3A:8D:C1:48:09"},
        },
        {
            "entity_id": "device_tracker.galaxy_z_fold8",
            "state": "home",
            "attributes": {"friendly_name": "Galaxy Z Fold8"},
        },
        {
            "entity_id": "number.e3_vitocal_reduzierte_heiztemperatur",
            "state": "18",
            "attributes": {},
        },
    ]

    with TestClient(app) as client:
        r_get = client.get("/api/caretaker")
        assert r_get.status_code == 200
        body = r_get.json()
        assert body["status"] == "ok"
        assert len(body["findings"]) == 19
        assert body["config"]["watchers"]["byd_health"]["params"]["max_cell_delta_mv"] == 120
        assert any(m["entity_id"] == "media_player.nestmini6152" for m in body["media_players"])
        tracker_ids = [t["entity_id"] for t in body["candidate_trackers"]]
        assert tracker_ids == [
            "device_tracker.galaxy_z_fold8",
            "device_tracker.s23_von_ivonne",
            "device_tracker.galaxy_s24",
            "device_tracker.a56_von_simon_2",
        ]
        assert "device_tracker.08_3a_8d_c1_48_09" not in tracker_ids
        assert body["vitocal_reduced_temp_c"] == 18.0

        r_put = client.put(
            "/api/caretaker/config",
            json={
                "config": {
                    "garage": {"door_invert": {"tor-1": True}, "action_mode": "push", "inactivity_minutes": 10},
                    "watchers": {
                        "byd_health": {"params": {"max_cell_delta_mv": 135}},
                        "garage_doors": {"params": {"inactivity_minutes": 20}},
                    },
                }
            },
        )
        assert r_put.status_code == 200
        upd = r_put.json()
        assert upd["config"]["watchers"]["byd_health"]["params"]["max_cell_delta_mv"] == 135
        assert upd["config"]["garage"]["door_invert"]["tor-1"] is True
        assert upd["config"]["garage"]["inactivity_minutes"] == 10
        assert upd["config"]["watchers"]["garage_doors"]["params"]["inactivity_minutes"] == 10

        # Updating from watcher params while garage holds previous value also syncs both
        r_put2 = client.put(
            "/api/caretaker/config",
            json={
                "config": {
                    "garage": {"inactivity_minutes": 10},
                    "watchers": {"garage_doors": {"params": {"inactivity_minutes": 7}}},
                }
            },
        )
        assert r_put2.status_code == 200
        upd2 = r_put2.json()
        assert upd2["config"]["garage"]["inactivity_minutes"] == 7
        assert upd2["config"]["watchers"]["garage_doors"]["params"]["inactivity_minutes"] == 7

        r_chk = client.post("/api/caretaker/check", json={"allow_actions": False})
        assert r_chk.status_code == 200

        r_rep = client.post("/api/caretaker/report", json={"send_push": False})
        assert r_rep.status_code == 200
        assert r_rep.json()["report"]["text"]

        r_tp = client.post("/api/caretaker/test-push")
        assert r_tp.status_code == 200 and r_tp.json()["sent"] == 0

        r_tts = client.post("/api/caretaker/test-tts", json={"message": "Test", "players": ["media_player.nestmini6152"]})
        assert r_tts.status_code == 200 and r_tts.json()["spoken"] == 0

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")

    assert 'id="caretaker-open-btn"' in index_html
    assert 'id="caretaker-modal-backdrop"' in index_html
    assert 'id="caretaker-help-panel"' in index_html
    assert 'data-ct-tab="settings"' in app_js and "caretaker-tab-btn admin-only" in app_js
    assert "state.familyMode" in app_js and "Nur im Bearbeitungsmodus" in app_js
    assert 'data-ct-action="test-tts"' in app_js
    assert ".device-tile.type-caretaker" in styles_css
    assert ".device-tile.is-door-open" in styles_css
    assert 'html[data-theme="light"] .device-tile.type-caretaker' in styles_css


def test_caretaker_evening_garage_camera_veto_and_gen24_night_status() -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import default_caretaker_config, default_caretaker_runtime, evaluate_caretaker_snapshot

    cfg = default_caretaker_config()
    cfg["garage"]["action_mode"] = "push_and_close"
    cfg["garage"]["inactivity_minutes"] = 20
    cfg["garage"]["evening_check_time"] = "20:00"
    cfg["watchers"]["garage_doors"]["params"]["inactivity_minutes"] = 20
    cfg["watchers"]["garage_doors"]["params"]["evening_check_time"] = "20:00"

    # 20:30 CET (= 19:30 UTC in December) -> evening window active
    now_utc = datetime(2026, 12, 14, 19, 30, 0, tzinfo=timezone.utc)
    door_opened = (now_utc - timedelta(minutes=8)).isoformat()
    recent_motion = (now_utc - timedelta(minutes=1)).isoformat()

    tor2 = Device(
        id="tor-2",
        ip="192.168.178.75",
        type="shelly_gen2",
        name="Garagentor2",
        room="Garage",
        online=True,
        extra={
            "door_sensor_present": True,
            "door_sensor_raw": True,
            "door_open": True,
            "door_state_changed_at": door_opened,
        },
    )
    gen24 = Device(
        id="fronius_gen24",
        ip="192.168.178.50",
        type="fronius",
        name="Fronius GEN24",
        room="Heizungskeller",
        online=True,
        extra={"pv_w": 0.0, "day_kwh": 6.4, "inverter_error_code": 307},
    )

    # 1) Recent camera motion (1 min ago) MUST hold off evening auto-close even when door open 8 min
    ha_states = {
        "event.garage_garage_camera_bewegung": {"state": recent_motion, "attributes": {}},
        "sensor.gemeinholzer_fehlermeldung": {
            "state": "too_little_dc_power_for_feed_in_operation",
            "attributes": {},
        },
    }
    rt = default_caretaker_runtime()
    res1 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=[tor2, gen24],
        ha_states=ha_states,
        now_utc=now_utc,
    )
    assert res1["pending_actions"]["close_garage_doors"] == []
    gf1 = next(f for f in res1["findings"] if f["watcher_id"] == "garage_doors")
    assert gf1["severity"] == "info"
    assert "Kamera-Bewegung vor 1 Min." in gf1["message"]

    # GEN24 night standby status & code 307 must NOT trigger a warning
    pv1 = next(f for f in res1["findings"] if f["watcher_id"] == "pv_inverter_health")
    assert pv1["severity"] == "ok"

    # 2) Once camera has been quiet >= 5 min in evening window, auto-close triggers
    ha_states["event.garage_garage_camera_bewegung"]["state"] = (now_utc - timedelta(minutes=6)).isoformat()
    res2 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=[tor2, gen24],
        ha_states=ha_states,
        now_utc=now_utc,
    )
    assert [d.id for d in res2["pending_actions"]["close_garage_doors"]] == ["tor-2"]
    gf2 = next(f for f in res2["findings"] if f["watcher_id"] == "garage_doors")
    assert gf2["severity"] == "critical"



# ---------------------------------------------------------------------------------------
# v1.22.0 – Google Home Freigaben & Sicherheits-PIN
# ---------------------------------------------------------------------------------------


def _ga_fake_ha_config(tmp_path: Path) -> Path:
    ha_dir = tmp_path / "homeassistant"
    storage = ha_dir / ".storage"
    storage.mkdir(parents=True)
    (ha_dir / "configuration.yaml").write_text("homeassistant:\n", encoding="utf-8")
    entity_registry = {
        "data": {
            "entities": [
                {"entity_id": "switch.hausture", "device_id": "dev_haus", "platform": "shelly",
                 "unique_id": "shellyplus1-441793aac5cc-switch:0"},
                {"entity_id": "switch.garagentor_1", "device_id": "dev_g1", "platform": "shelly",
                 "unique_id": "shelly1-34945470b33d"},
                {"entity_id": "switch.shellyplus1_cc7b5c0bde44", "device_id": "dev_g2", "platform": "shelly",
                 "unique_id": "shellyplus1-cc7b5c0bde44-switch:0"},
                {"entity_id": "switch.shellyplusplugs_d4d4daec9a30_gefrierschrank", "device_id": "dev_gt",
                 "platform": "shelly", "unique_id": "shellyplusplugs-d4d4daec9a30-switch:0"},
                {"entity_id": "switch.marcus_s24_internetzugang", "device_id": "dev_gt",
                 "platform": "fritz", "unique_id": "d4d4daec9a30-internet_access"},
                {"entity_id": "light.gaestezimmer_lampe", "device_id": None, "platform": "hue",
                 "area_id": "bedroom", "unique_id": "hue-1"},
                {"entity_id": "climate.shellyblutrv_abc", "device_id": None, "platform": "shelly",
                 "unique_id": "trv-1"},
            ]
        }
    }
    device_registry = {
        "data": {
            "devices": [
                {"id": "dev_haus", "connections": [["mac", "44:17:93:AA:C5:CC"]], "identifiers": [], "area_id": "haustur"},
                {"id": "dev_g1", "connections": [["mac", "34:94:54:70:b3:3d"]], "identifiers": [], "area_id": "garage"},
                {"id": "dev_g2", "connections": [["mac", "cc:7b:5c:0b:de:44"]], "identifiers": [], "area_id": "garage"},
                {"id": "dev_gt", "connections": [["mac", "d4:d4:da:ec:9a:30"]], "identifiers": [], "area_id": None},
            ]
        }
    }
    area_registry = {
        "data": {"areas": [
            {"id": "garage", "name": "Garage"},
            {"id": "haustur", "name": "Haustür"},
            {"id": "bedroom", "name": "Gästezimmer"},
        ]}
    }
    (storage / "core.entity_registry").write_text(json.dumps(entity_registry), encoding="utf-8")
    (storage / "core.device_registry").write_text(json.dumps(device_registry), encoding="utf-8")
    (storage / "core.area_registry").write_text(json.dumps(area_registry), encoding="utf-8")
    (storage / "google_assistant").write_text(
        json.dumps({"data": {"agent_user_ids": {"agent-123": {}}}}), encoding="utf-8"
    )
    (ha_dir / "google_assistant_entities.yaml").write_text(
        "sensor.byd_state_of_charge:\n"
        "  name: BYD Speicher Ladezustand\n"
        "  room: Technikraum\n"
        "  expose: true\n"
        "  aliases:\n"
        "    - BYD Batterie\n"
        "    - Hausakku\n",
        encoding="utf-8",
    )
    return ha_dir


def _ga_devices() -> list[Device]:
    return [
        Device(id="44:17:93:aa:c5:cc", mac="44:17:93:aa:c5:cc", type="shelly_gen2", name="Haustüre", room="Haustür"),
        Device(id="34:94:54:70:b3:3d", mac="34:94:54:70:b3:3d", type="shelly_gen1", name="Garagentor 1", room="Garage"),
        Device(id="cc:7b:5c:0b:de:44", mac="cc:7b:5c:0b:de:44", type="shelly_gen2", name="Garagentor2", room="Garage"),
        Device(id="d4:d4:da:ec:9a:30", mac="d4:d4:da:ec:9a:30", type="shelly_gen2", name="Gefriertruhe", room="Keller"),
        Device(id="ha_climate:trv", type="ha_climate", name="Heizung Bad", room="Bad",
               ha_entity_id="climate.shellyblutrv_abc"),
    ]


def _ga_states() -> list[dict]:
    names = {
        "switch.hausture": "Haustür Relais",
        "switch.garagentor_1": "Garagentor 1",
        "switch.shellyplus1_cc7b5c0bde44": "shellyplus1",
        "switch.shellyplusplugs_d4d4daec9a30_gefrierschrank": "Gefrierschrank",
        "switch.marcus_s24_internetzugang": "Marcus S24 Internetzugang",
        "light.gaestezimmer_lampe": "Gästezimmer Lampe",
        "climate.shellyblutrv_abc": "TRV",
        "cover.haustuer": "Haustür",
        "cover.garagentor_1": "Garagentor 1",
        "cover.garagentor_2": "Garagentor 2",
        "cover.rollladen_bad": "Rollladen Bad",
        "lock.briefkasten": "Briefkasten",
        "sensor.byd_state_of_charge": "BYD SoC",
        "sensor.irrelevant": "Irgendwas",
    }
    device_classes = {
        "cover.haustuer": "door",
        "cover.garagentor_1": "garage",
        "cover.garagentor_2": "garage",
        "cover.rollladen_bad": "shutter",
    }
    out = []
    for eid, name in names.items():
        attrs = {"friendly_name": name}
        if eid in device_classes:
            attrs["device_class"] = device_classes[eid]
        state = "locked" if eid.startswith("lock.") else ("closed" if eid.startswith("cover.") else "off")
        out.append({"entity_id": eid, "state": state, "attributes": attrs})
    return out


def test_google_assistant_pin_validation_and_roundtrip(tmp_path: Path) -> None:
    from app.google_assistant import (
        GoogleAssistantConfigError,
        read_google_pin,
        validate_pin,
        write_google_pin,
    )

    assert validate_pin("0601") == "0601"
    assert validate_pin(" 123456 ") == "123456"
    for bad in ("12a4", "123", "1234567", "", None, "12 34"):
        with pytest.raises(GoogleAssistantConfigError):
            validate_pin(bad)

    write_google_pin(tmp_path, "0601")
    raw = (tmp_path / "google_assistant_pin.yaml").read_text(encoding="utf-8")
    assert '"0601"' in raw  # always quoted -> leading zero survives YAML parsing
    assert read_google_pin(tmp_path) == "0601"
    import yaml as _yaml
    assert _yaml.safe_load(raw) == "0601"


def test_google_assistant_payload_maps_app_names_and_blocks_relays(tmp_path: Path) -> None:
    from app.google_assistant import build_entity_config_entries, build_google_assistant_payload

    ha_dir = _ga_fake_ha_config(tmp_path)
    payload = build_google_assistant_payload(
        ha_config_dir=ha_dir, ha_states=_ga_states(), devices=_ga_devices()
    )
    by_id = {e["entity_id"]: e for e in payload["entities"]}

    assert "sensor.irrelevant" not in by_id
    assert by_id["sensor.byd_state_of_charge"]["exposed"] is True
    assert by_id["sensor.byd_state_of_charge"]["effective_name"] == "BYD Speicher Ladezustand"
    assert by_id["sensor.byd_state_of_charge"]["name_source"] == "yaml"
    assert by_id["sensor.byd_state_of_charge"]["category"] == "sensor_other"

    # Door/garage covers adopt name & room from the Offline Home Shelly device and are
    # PIN-protected on OPEN only (Google OpenClose 2FA for door/garage/gate)
    assert by_id["cover.haustuer"]["effective_name"] == "Haustüre"
    assert by_id["cover.haustuer"]["room"] == "Haustür"
    assert by_id["cover.haustuer"]["pin_protected"] is True
    assert by_id["cover.haustuer"]["pin_mode"] == "open"
    assert by_id["cover.haustuer"]["category"] == "lock"
    assert by_id["cover.garagentor_2"]["effective_name"] == "Garagentor2"
    assert by_id["cover.garagentor_2"]["name_source"] == "offline_home"
    assert by_id["cover.garagentor_1"]["pin_mode"] == "open"
    # A real lock always needs the PIN; a shutter cover never does
    assert by_id["lock.briefkasten"]["pin_mode"] == "always"
    assert by_id["cover.rollladen_bad"]["pin_protected"] is False
    assert by_id["cover.rollladen_bad"]["category"] == "switch"
    assert payload["entities"][0]["category"] == "lock"

    # Raw relays: name via MAC mapping, but hard-blocked
    for eid, repl in (
        ("switch.hausture", "cover.haustuer"),
        ("switch.garagentor_1", "cover.garagentor_1"),
        ("switch.shellyplus1_cc7b5c0bde44", "cover.garagentor_2"),
    ):
        assert by_id[eid]["blocked"] is True
        assert by_id[eid]["replacement_entity_id"] == repl
        assert by_id[eid]["exposed"] is False
    assert by_id["switch.shellyplus1_cc7b5c0bde44"]["effective_name"] == "Garagentor2"

    # MAC mapping + caution; FRITZ switch on the same HA device is system and NOT renamed
    gt = by_id["switch.shellyplusplugs_d4d4daec9a30_gefrierschrank"]
    assert gt["effective_name"] == "Gefriertruhe"
    assert gt["caution_reason"]
    fritz = by_id["switch.marcus_s24_internetzugang"]
    assert fritz["is_system"] is True
    assert fritz["name_source"] == "ha"

    # ha_entity_id mapping + HA area fallback
    assert by_id["climate.shellyblutrv_abc"]["effective_name"] == "Heizung Bad"
    assert by_id["climate.shellyblutrv_abc"]["category"] == "climate"
    assert by_id["light.gaestezimmer_lampe"]["room"] == "Gästezimmer"
    assert by_id["light.gaestezimmer_lampe"]["name_source"] == "ha"

    entries, warnings = build_entity_config_entries(
        [
            "cover.haustuer",
            "switch.hausture",
            "switch.garagentor_1",
            "sensor.byd_state_of_charge",
            "light.gaestezimmer_lampe",
            "sensor.does_not_exist",
        ],
        payload["entities"],
        {"sensor.byd_state_of_charge": {"aliases": ["BYD Batterie", "Hausakku"]}},
    )
    assert list(entries)[0] == "cover.haustuer"
    assert entries["cover.haustuer"] == {"name": "Haustüre", "room": "Haustür", "expose": True}
    assert entries["sensor.byd_state_of_charge"]["aliases"] == ["BYD Batterie", "Hausakku"]
    assert entries["light.gaestezimmer_lampe"]["name"] == "Gästezimmer Lampe"
    # Blocked relays never exposed – only written as expose: false
    for eid in ("switch.hausture", "switch.garagentor_1", "switch.shellyplus1_cc7b5c0bde44"):
        assert entries[eid] == {"expose": False}
    assert "sensor.does_not_exist" not in entries
    assert len(warnings) == 3


def test_google_assistant_api_save_check_reload_sync_and_rollback(tmp_path: Path) -> None:
    import yaml as _yaml

    ha_dir = _ga_fake_ha_config(tmp_path)
    settings = AppSettings(
        data_dir=tmp_path / "data",
        devices_file=tmp_path / "data" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
        ha_config_dir=ha_dir,
    )
    app = create_app(settings)
    runtime = app.state.runtime
    with TestClient(app) as client:
        for dev in _ga_devices():
            runtime.store._devices[dev.id] = dev

        # Standalone (no HA token): GET works, POST writes files but cannot reload
        data = client.get("/api/google-assistant/config").json()
        assert data["ha_config_available"] is True
        assert data["pin"] is None and data["pin_is_placeholder"] is True
        assert data["exposed_count"] == 1

        bad = client.post("/api/google-assistant/config", json={"pin": "12ab", "exposed_entity_ids": []})
        assert bad.status_code == 422
        assert not (ha_dir / "google_assistant_pin.yaml").exists()

        # Connected HA: verify call order check_config -> reload -> request_sync
        calls: list[str] = []
        check_result = {"result": "valid", "errors": None}

        async def fake_request(session, method, path, *, json_body=None, timeout=4.0):
            calls.append(f"{method} {path}")
            if path == "/config/core/check_config":
                return 200, json.dumps(check_result)
            return 404, ""

        async def fake_service(session, domain, service, data, *, timeout=5.0):
            calls.append(f"{domain}.{service}:{json.dumps(data, sort_keys=True)}")
            return True

        async def fake_states(session, *, timeout=5.0):
            return _ga_states()

        runtime.ha_client.token = "test-token"
        with patch.object(runtime.ha_client, "_request", side_effect=fake_request), \
             patch.object(runtime.ha_client, "call_service", side_effect=fake_service), \
             patch.object(runtime.ha_client, "fetch_all_states", side_effect=fake_states):
            resp = client.post(
                "/api/google-assistant/config",
                json={
                    "pin": "0601",
                    "exposed_entity_ids": [
                        "cover.haustuer", "cover.garagentor_1", "cover.garagentor_2",
                        "switch.hausture", "switch.shellyplus1_cc7b5c0bde44",
                        "sensor.byd_state_of_charge",
                    ],
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["checked"] and body["reloaded"] and body["synced"]
            assert body["exposed_count"] == 4
            assert calls == [
                "POST /config/core/check_config",
                "google_assistant.reload:{}",
                'google_assistant.request_sync:{"agent_user_id": "agent-123"}',
            ]
            assert (ha_dir / "google_assistant_pin.yaml").read_text(encoding="utf-8").strip().endswith('"0601"')
            written = _yaml.safe_load((ha_dir / "google_assistant_entities.yaml").read_text(encoding="utf-8"))
            assert written["cover.garagentor_2"] == {"name": "Garagentor2", "room": "Garage", "expose": True}
            assert list(written)[:3] == ["cover.garagentor_1", "cover.garagentor_2", "cover.haustuer"]
            assert written["switch.hausture"] == {"expose": False}
            assert written["switch.shellyplus1_cc7b5c0bde44"] == {"expose": False}
            assert written["sensor.byd_state_of_charge"]["aliases"] == ["BYD Batterie", "Hausakku"]
            assert body["config"]["pin"] == "0601"
            assert body["config"]["pin_is_placeholder"] is False

            # Invalid HA config -> rollback to previous files, no reload
            before_entities = (ha_dir / "google_assistant_entities.yaml").read_text(encoding="utf-8")
            before_pin = (ha_dir / "google_assistant_pin.yaml").read_text(encoding="utf-8")
            check_result.update({"result": "invalid", "errors": "Invalid config for google_assistant"})
            calls.clear()
            resp = client.post(
                "/api/google-assistant/config",
                json={"pin": "9876", "exposed_entity_ids": ["light.gaestezimmer_lampe"]},
            )
            assert resp.status_code == 400
            assert "zurückgerollt" in resp.json()["detail"]
            assert calls == ["POST /config/core/check_config"]
            assert (ha_dir / "google_assistant_entities.yaml").read_text(encoding="utf-8") == before_entities
            assert (ha_dir / "google_assistant_pin.yaml").read_text(encoding="utf-8") == before_pin
        runtime.ha_client.token = None


def test_google_assistant_ui_is_edit_mode_only() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert 'id="ga-open-btn"' in html
    btn_start = html.index('id="ga-open-btn"')
    assert "admin-only" in html[btn_start - 120 : btn_start + 200]
    assert 'id="ga-modal-backdrop"' in html
    assert "PIN-geschützt" in js
    assert "Gesperrt (PIN-Pflicht über Tor/Tür-Gerät)" in js
    assert "PIN beim Öffnen" in js
    assert "Dauerverbraucher" in js
    assert "Name aus App" in js
    assert "System-Schalter anzeigen" in js
    open_fn = js[js.index("async function openGoogleAssistantModal"):]
    assert open_fn.index("state.familyMode") < 200
    save_fn = js[js.index("async function saveGoogleAssistantConfig"):]
    assert save_fn.index("state.familyMode") < 200


# ---------------------------------------------------------------------------------------
# v1.23.0 – Anwesenheit mit „Lebenszeichen“ (FRITZ + devolo, Watch Ultra, TV/Licht/Events)
# ---------------------------------------------------------------------------------------


def test_caretaker_lebenszeichen_mac_merge_tv_lights_pc_watch_gps() -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import (
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
        sanitize_caretaker_config,
    )
    from app.storage import Device

    cfg = sanitize_caretaker_config(
        {
            "presence": {
                "signal_hold_minutes": 60,
                "merge_mac_trackers": True,
                "signals": {"ralf_watch": True, "marcus_lights": True},
            }
        },
        base=default_caretaker_config(),
    )
    assert cfg["presence"]["signal_hold_minutes"] == 60
    t0 = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)

    marcus_bulb = Device(
        id="34:94:54:6b:6b:bb",
        ip="192.168.178.88",
        type="shelly_gen1",
        name="Shelly Duo RGBW GU10 - 1",
        room="Marcus",
        category="light",
        visible=True,
        online=True,
        is_on=False,
    )

    # 1) All FRITZ trackers say not_home, EXCEPT Ivonne's S23 is home via devolo MAC match
    rt = default_caretaker_runtime()
    ha_states = {
        "device_tracker.s23_von_ivonne": {"entity_id": "device_tracker.s23_von_ivonne", "state": "not_home"},
        "device_tracker.8a_94_e3_10_00_a3_3": {
            "entity_id": "device_tracker.8a_94_e3_10_00_a3_3",
            "state": "home",
            "attributes": {"mac": "8A:94:E3:10:00:A3"},
        },
        "device_tracker.galaxy_s24": {"entity_id": "device_tracker.galaxy_s24", "state": "not_home"},
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "not_home"},
        # mgpc already home at boot -> MUST NOT spuriously mark Marcus home
        "device_tracker.mgpc": {"entity_id": "device_tracker.mgpc", "state": "home"},
    }
    res1 = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt, devices=[marcus_bulb], ha_states=ha_states, now_utc=t0
    )
    rt = res1["next_runtime"]
    by_eid = {t["entity_id"]: t for t in res1["presence"]["trackers"]}
    assert by_eid["device_tracker.s23_von_ivonne"]["state"] == "home"
    assert by_eid["device_tracker.s23_von_ivonne"]["via"] == "devolo"
    assert by_eid["device_tracker.galaxy_s24"]["state"] == "away"
    assert res1["presence"]["all_away"] is False

    # 2) Devolo drops, Watch Ultra was reachable 20m ago + Living Room TV turns playing -> Ralf + Ivonne home!
    ha_states["device_tracker.8a_94_e3_10_00_a3_3"]["state"] = "not_home"
    ha_states["media_player.fernseher_im_wohnzimmer_3"] = {
        "entity_id": "media_player.fernseher_im_wohnzimmer_3",
        "state": "playing",
        "attributes": {"friendly_name": "Fernseher im Wohnzimmer"},
    }
    ha_states["device_tracker.sm_l705f"] = {
        "entity_id": "device_tracker.sm_l705f",
        "state": "not_home",
        "attributes": {"last_time_reachable": (t0 - timedelta(minutes=20)).isoformat()},
    }
    res2 = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt, devices=[marcus_bulb], ha_states=ha_states, now_utc=t0
    )
    rt = res2["next_runtime"]
    by_eid2 = {t["entity_id"]: t for t in res2["presence"]["trackers"]}
    assert by_eid2["device_tracker.s23_von_ivonne"]["state"] == "home"
    assert by_eid2["device_tracker.s23_von_ivonne"]["via"] == "signal"
    assert "Wohnzimmer-TV" in by_eid2["device_tracker.s23_von_ivonne"]["reason"]
    assert by_eid2["device_tracker.galaxy_z_fold8"]["state"] == "home"
    assert "Watch Ultra" in by_eid2["device_tracker.galaxy_z_fold8"]["reason"]

    # 3) 45 min later after Watch Ultra expired (>60m since 20m ago = 65m) and TV turned off:
    #    TV holds within 60m hold window; Marcus room light on keeps Marcus home; mgpc away -> stays home;
    #    after 65m from TV off and Marcus light off -> finally all_away!
    ha_states["media_player.fernseher_im_wohnzimmer_3"]["state"] = "off"
    marcus_bulb_on = marcus_bulb.model_copy(update={"is_on": True})
    t45 = t0 + timedelta(minutes=45)
    res3 = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt, devices=[marcus_bulb_on], ha_states=ha_states, now_utc=t45
    )
    rt = res3["next_runtime"]
    by_eid3 = {t["entity_id"]: t for t in res3["presence"]["trackers"]}
    assert by_eid3["device_tracker.galaxy_z_fold8"]["state"] == "away"  # Watch 65m old -> expired
    assert by_eid3["device_tracker.s23_von_ivonne"]["state"] == "home"   # TV turned off 45m ago < 60m
    assert by_eid3["device_tracker.galaxy_s24"]["state"] == "home"     # Light on now

    # Turn off Marcus light and advance past 60m hold window -> all_away triggers
    marcus_bulb_off = marcus_bulb.model_copy(update={"is_on": False})
    res4 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=[marcus_bulb_off],
        ha_states=ha_states,
        now_utc=t45 + timedelta(minutes=65),
    )
    assert res4["presence"]["all_away"] is True
    assert res4["presence"]["home_count"] == 0

    # 4) Bügelzimmer / Gästezimmer Stick waking (unavailable -> off -> held) & Ralf GPS Dahoam (direct)
    rt4 = res4["next_runtime"]
    ha_states["media_player.bugelzimmer_tv"] = {"entity_id": "media_player.bugelzimmer_tv", "state": "unavailable"}
    res_bg0 = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt4, devices=[marcus_bulb_off], ha_states=ha_states, now_utc=t45 + timedelta(minutes=66)
    )
    rt4 = res_bg0["next_runtime"]
    assert res_bg0["presence"]["all_away"] is True
    ha_states["media_player.bugelzimmer_tv"]["state"] = "off"
    res_bg1 = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt4, devices=[marcus_bulb_off], ha_states=ha_states, now_utc=t45 + timedelta(minutes=67)
    )
    assert {t["entity_id"]: t for t in res_bg1["presence"]["trackers"]}["device_tracker.s23_von_ivonne"]["state"] == "home"

    # Ralf GPS Dahoam -> home immediately, and drops immediately without 60m hold when GPS goes not_home
    ha_gps = dict(ha_states)
    ha_gps.pop("device_tracker.sm_l705f", None)
    ha_gps["media_player.bugelzimmer_tv"] = {"entity_id": "media_player.bugelzimmer_tv", "state": "unavailable"}
    rt_gps = default_caretaker_runtime()
    ha_gps["device_tracker.z_fold_8_ralf"] = {"entity_id": "device_tracker.z_fold_8_ralf", "state": "Dahoam"}
    res_g1 = evaluate_caretaker_snapshot(config=cfg, runtime_state=rt_gps, devices=[], ha_states=ha_gps, now_utc=t0)
    assert {t["entity_id"]: t for t in res_g1["presence"]["trackers"]}["device_tracker.galaxy_z_fold8"]["via"] == "gps"
    ha_gps["device_tracker.z_fold_8_ralf"]["state"] = "not_home"
    res_g2 = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=res_g1["next_runtime"], devices=[], ha_states=ha_gps, now_utc=t0 + timedelta(minutes=1)
    )
    assert res_g2["presence"]["all_away"] is True


@pytest.mark.asyncio
async def test_caretaker_lebenszeichen_ha_events_and_suppression(tmp_path: Path) -> None:
    from app.caretaker import CaretakerEngine, evaluate_caretaker_snapshot
    from app.ha_ws import ClientWSManager, HAEventMonitor
    from app.storage import Device, DeviceStore

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()

    class _FakeControllers:
        def __init__(self, caretaker):
            self.caretaker = caretaker

    class _DummyHa:
        enabled = False

    async def _noop(dev, req):
        return dev

    engine = CaretakerEngine(
        store_path=tmp_path / "caretaker.json",
        device_store=store,
        ha_client=_DummyHa(),
        control_device_fn=_noop,
    )
    controllers = _FakeControllers(engine)
    monitor = HAEventMonitor(
        token=None, api_base="", store=store, ws_bridge=ClientWSManager(), controllers=controllers
    )

    # 1) Automated Caretaker target MUST NOT self-trigger manual control signal
    bulb_dev = Device(
        id="34:94:54:6b:6b:bb",
        ip="192.168.178.88",
        type="shelly_gen1",
        name="Shelly Duo 1",
        room="Marcus",
        visible=True,
        online=True,
        is_on=False,
    )
    engine.mark_automated_device(bulb_dev)
    assert await monitor.handle_event(
        "state_changed",
        {
            "entity_id": "light.marcus_zimmer_shellycolorbulb_3494546b6bbb",
            "old_state": {"state": "on"},
            "new_state": {"state": "off", "attributes": {"friendly_name": "Marcus Lampe"}},
        },
        context={"id": "ctx-auto"},
    ) is False

    # 2) HA automation (parent_id set) MUST NOT trigger house_manual_control
    assert await monitor.handle_event(
        "state_changed",
        {
            "entity_id": "light.gaestezimmer_lampe",
            "old_state": {"state": "off"},
            "new_state": {"state": "on", "attributes": {"friendly_name": "Gästezimmer Lampe"}},
        },
        context={"id": "ctx-sub", "parent_id": "ctx-automation"},
    ) is False
    assert "house_manual_control" not in engine.persistence.runtime["presence_signals"]

    # 3) Google Assistant command triggers house_google_assistant and suppresses duplicate manual signal on same ctx
    assert await monitor.handle_event(
        "google_assistant_command",
        {"entity_id": ["cover.haustuer"]},
        context={"id": "ctx-ga-1"},
    ) is True
    assert "house_google_assistant" in engine.persistence.runtime["presence_signals"]
    await monitor.handle_event(
        "state_changed",
        {
            "entity_id": "cover.haustuer",
            "old_state": {"state": "closed"},
            "new_state": {"state": "open", "attributes": {"friendly_name": "Haustür"}},
        },
        context={"id": "ctx-ga-1"},
    )
    assert "house_manual_control" not in engine.persistence.runtime["presence_signals"]

    # With all phones away, house_veto pauses all_away
    ha_away = {
        "device_tracker.s23_von_ivonne": {"entity_id": "device_tracker.s23_von_ivonne", "state": "not_home"},
        "device_tracker.galaxy_s24": {"entity_id": "device_tracker.galaxy_s24", "state": "not_home"},
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "not_home"},
    }
    snap = evaluate_caretaker_snapshot(
        config=engine.persistence.config,
        runtime_state=engine.persistence.runtime,
        devices=[],
        ha_states=ha_away,
    )
    assert snap["presence"]["raw_all_away"] is True
    assert snap["presence"]["house_veto"] is True
    assert snap["presence"]["all_away"] is False

    # 4) Non-automated state_changed (wall switch / HA UI) triggers house_manual_control, and mgpc edge triggers marcus_pc
    assert await monitor.handle_event(
        "state_changed",
        {
            "entity_id": "light.flur_eg",
            "old_state": {"state": "off"},
            "new_state": {"state": "on", "attributes": {"friendly_name": "Flur EG"}},
        },
        context={"id": "ctx-manual"},
    ) is True
    assert engine.persistence.runtime["presence_signals"]["house_manual_control"]["detail"] == "Flur EG"

    assert await monitor.handle_event(
        "state_changed",
        {
            "entity_id": "device_tracker.mgpc",
            "old_state": {"state": "not_home"},
            "new_state": {"state": "home", "attributes": {"friendly_name": "DESKTOP-Marcus"}},
        },
    ) is True
    assert "marcus_pc" in engine.persistence.runtime["presence_signals"]

    # UI markers sanity check for Lebenszeichen / Anwesenheits-Indikatoren
    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "Anwesenheits-Indikatoren" in app_js and "Lebenszeichen" in app_js
    assert "data-ct-pr-signal" in app_js
    assert "caretaker-veto-banner" in app_js


@pytest.mark.asyncio
async def test_caretaker_finding_suppression_modes_and_fingerprints(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import (
        CARETAKER_DEVICE_ID,
        CaretakerEngine,
        _build_deterministic_report,
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
    )
    from app.storage import Device, DeviceControlRequest, DeviceStore

    t0 = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)
    cfg = default_caretaker_config()
    cfg["watchers"]["forgotten_loads"]["params"]["max_on_minutes"] = 60

    smoker = Device(
        id="smoker-1",
        ip="192.168.178.77",
        type="shelly_gen2",
        name="Heizung Räucherkammer",
        room="Außen",
        visible=True,
        online=True,
        is_on=True,
    )
    smoke_offline = Device(
        id="smoke-grp",
        ip="",
        type="ha_smoke",
        name="Rauchmelder",
        visible=True,
        online=True,
        extra={
            "total_count": 6,
            "alarm_count": 0,
            "offline_count": 1,
            "offline_names": ["Rauchmelder 87E8"],
            "min_battery_pct": 92,
        },
    )
    ha_states = {
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "home"},
        "update.ai_trading_sim_update": {
            "entity_id": "update.ai_trading_sim_update",
            "state": "on",
            "attributes": {"friendly_name": "AI Trading Sim Update", "latest_version": "1.4.0"},
        },
    }

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    await store.merge_scan_results([smoker, smoke_offline])

    pushed: list[dict] = []

    class _FakeHa:
        enabled = True

        async def fetch_all_states(self, sess, *, timeout=5.0):
            return ha_states

        async def call_service(self, session, domain, service, data, *, timeout=5.0):
            if domain == "notify":
                pushed.append(data)
            return True

    async def _noop_ctrl(dev: Device, req: DeviceControlRequest) -> Device:
        return dev

    engine = CaretakerEngine(
        store_path=tmp_path / "caretaker.json",
        device_store=store,
        ha_client=_FakeHa(),
        control_device_fn=_noop_ctrl,
    )
    engine.persistence.config = cfg
    engine.persistence.runtime["condition_since"]["load_on:smoker-1"] = (
        t0 - timedelta(minutes=317)
    ).isoformat(timespec="seconds")

    # 1) Initial run finds forgotten_loads (warning), smoke_detectors (warning), updates_available (info)
    ev1 = await engine.run_check(allow_actions=False, ha_states=ha_states, now_utc=t0)
    assert any(f["id"] == "forgotten_loads" and "seit 317 Min." in f["message"] for f in ev1["findings"])
    assert any(f["id"] == "smoke_detectors" and f["severity"] == "warning" for f in ev1["findings"])
    assert any(f["id"] == "updates_available" and "1.4.0" in f["message"] for f in ev1["findings"])

    # 2) mute_24h suppresses finding, decrements badge/tile, skips push & daily report, expires after 24h
    ev_muted = await engine.suppress_finding("forgotten_loads", mode="mute_24h", ha_states=ha_states, now_utc=t0)
    assert not any(f["id"] == "forgotten_loads" for f in ev_muted["findings"])
    assert len(ev_muted["suppressed_findings"]) == 1
    assert ev_muted["suppressed_findings"][0]["mode"] == "mute_24h"
    assert ev_muted["summary"]["warning"] == 1  # only smoke_detectors remains
    tile = await store.get_device(CARETAKER_DEVICE_ID)
    assert tile is not None and tile.extra["warning_count"] == 1

    async with __import__("aiohttp").ClientSession() as sess:
        await engine._dispatch_notifications(sess, ev_muted)
    assert not any("Räucherkammer" in p["message"] for p in pushed)
    rep_muted = _build_deterministic_report(
        now_local=t0,
        eval_res=ev_muted,
        devices=[smoker, smoke_offline],
        ha_states=ha_states,
        recordings_today=0,
        events_today=[],
    )
    assert not any("Räucherkammer" in a["message"] for a in rep_muted["alerts"])

    # +12h: still muted
    ev_12h = await engine.run_check(allow_actions=False, ha_states=ha_states, now_utc=t0 + timedelta(hours=12))
    assert not any(f["id"] == "forgotten_loads" for f in ev_12h["findings"])
    # +24h + 1m: expired -> returns cleanly
    ev_24h = await engine.run_check(allow_actions=False, ha_states=ha_states, now_utc=t0 + timedelta(hours=24, minutes=1))
    assert any(f["id"] == "forgotten_loads" for f in ev_24h["findings"])
    assert ev_24h["suppressed_findings"] == []

    # 3) until_resolved stays suppressed across incrementing minutes and clears once watcher hits ok
    await engine.suppress_finding("forgotten_loads", mode="until_resolved", ha_states=ha_states, now_utc=t0 + timedelta(hours=24, minutes=2))
    smoker_off = smoker.model_copy(update={"is_on": False})
    res_off = evaluate_caretaker_snapshot(
        config=engine.persistence.config,
        runtime_state=engine.persistence.runtime,
        devices=[smoker_off, smoke_offline],
        ha_states=ha_states,
        now_utc=t0 + timedelta(hours=24, minutes=10),
    )
    assert any(f["id"] == "forgotten_loads" and f["severity"] == "ok" for f in res_off["findings"])
    assert res_off["suppressed_findings"] == []  # auto-cleared on ok!
    # Re-triggering forgotten_loads later wakes up normally
    smoker_on = smoker.model_copy(update={"is_on": True})
    rt_after_ok = res_off["next_runtime"]
    rt_after_ok["condition_since"]["load_on:smoker-1"] = (t0 + timedelta(hours=24, minutes=11)).isoformat(timespec="seconds")
    res_re = evaluate_caretaker_snapshot(
        config=engine.persistence.config,
        runtime_state=rt_after_ok,
        devices=[smoker_on, smoke_offline],
        ha_states=ha_states,
        now_utc=t0 + timedelta(hours=25, minutes=20),
    )
    assert any(f["id"] == "forgotten_loads" and f["severity"] == "warning" for f in res_re["findings"])

    # 4) archive fingerprint normalizes ticking minutes & wakes up on new version or 2nd offline detector
    engine.persistence.runtime = res_re["next_runtime"]
    await store.merge_scan_results([smoker_on])
    await engine.run_check(allow_actions=False, ha_states=ha_states, now_utc=t0 + timedelta(hours=25, minutes=24))
    await engine.suppress_finding("forgotten_loads", mode="archive", ha_states=ha_states, now_utc=t0 + timedelta(hours=25, minutes=25))
    ev_tick = await engine.run_check(allow_actions=False, ha_states=ha_states, now_utc=t0 + timedelta(hours=25, minutes=40))
    assert not any(f["id"] == "forgotten_loads" for f in ev_tick["findings"])  # still archived despite +15 min counter!

    await engine.suppress_finding("updates_available", mode="archive", ha_states=ha_states, now_utc=t0 + timedelta(hours=25, minutes=41))
    await engine.suppress_finding("smoke_detectors", mode="archive", ha_states=ha_states, now_utc=t0 + timedelta(hours=25, minutes=42))
    ev_quiet = await engine.run_check(allow_actions=False, ha_states=ha_states, now_utc=t0 + timedelta(hours=25, minutes=43))
    assert ev_quiet["summary"]["warning"] == 0
    assert not any(f["id"] == "updates_available" for f in ev_quiet["findings"])
    assert not any(f["id"] == "smoke_detectors" for f in ev_quiet["findings"])

    # New update version (1.5.0) changes fingerprint -> updates_available wakes up!
    ha_new_ver = dict(ha_states)
    ha_new_ver["update.ai_trading_sim_update"] = {
        "entity_id": "update.ai_trading_sim_update",
        "state": "on",
        "attributes": {"friendly_name": "AI Trading Sim Update", "latest_version": "1.5.0"},
    }
    res_ver = evaluate_caretaker_snapshot(
        config=engine.persistence.config,
        runtime_state=engine.persistence.runtime,
        devices=[smoker_on, smoke_offline],
        ha_states=ha_new_ver,
        now_utc=t0 + timedelta(hours=26),
    )
    assert any(f["id"] == "updates_available" and "1.5.0" in f["message"] for f in res_ver["findings"])

    # Second offline smoke detector changes 1/6 -> 2/6 -> wakes up!
    smoke_2 = smoke_offline.model_copy(
        update={
            "extra": {
                "total_count": 6,
                "alarm_count": 0,
                "offline_count": 2,
                "offline_names": ["Rauchmelder 87E8", "Rauchmelder Keller"],
                "min_battery_pct": 92,
            }
        }
    )
    res_smoke2 = evaluate_caretaker_snapshot(
        config=engine.persistence.config,
        runtime_state=engine.persistence.runtime,
        devices=[smoker_on, smoke_2],
        ha_states=ha_states,
        now_utc=t0 + timedelta(hours=26),
    )
    assert any(f["id"] == "smoke_detectors" and "2/6" in f["message"] for f in res_smoke2["findings"])


@pytest.mark.asyncio
async def test_caretaker_suppression_guardrails_escalation_and_api(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import evaluate_caretaker_snapshot
    from app.config import AppSettings
    from app.main import create_app
    from app.storage import Device

    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=tmp_path / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()

    # Seed devices: smoke detector alarm (critical) + open garage door + forgotten load
    smoke_crit = Device(
        id="smoke-crit",
        ip="",
        type="ha_smoke",
        name="Rauchmelder",
        visible=True,
        online=True,
        extra={"total_count": 6, "alarm_count": 1, "min_battery_pct": 95},
    )
    garage1 = Device(
        id="gd1",
        ip="192.168.178.41",
        type="shelly_gen2",
        name="Garagentor 1",
        room="Garage",
        visible=True,
        online=True,
        extra={"door_sensor_present": True, "door_sensor_raw": True, "door_open": True},
    )
    await app.state.runtime.store.merge_scan_results([smoke_crit, garage1])

    engine = app.state.runtime.controllers.caretaker
    engine.persistence.config["garage"]["action_mode"] = "push_and_close"
    engine.persistence.config["garage"]["evening_check_time"] = "00:00"
    engine.persistence.config["garage"]["inactivity_minutes"] = 5
    engine.persistence.runtime["condition_since"]["garage_open:gd1"] = (
        datetime.now(timezone.utc) - timedelta(minutes=60)
    ).isoformat(timespec="seconds")
    app.state.runtime.controllers._last_ha_states = [
        {
            "entity_id": "event.garage_garage_camera_bewegung",
            "state": (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(timespec="seconds"),
            "attributes": {},
        },
        {"entity_id": "device_tracker.galaxy_z_fold8", "state": "home", "attributes": {}},
    ]

    with TestClient(app) as client:
        r_init = client.get("/api/caretaker")
        assert r_init.status_code == 200
        findings = r_init.json()["findings"]
        assert any(f["id"] == "smoke_detectors" and f["severity"] == "critical" for f in findings)
        assert any(f["id"] == "garage:gd1" and f["severity"] == "critical" for f in findings)

        # 1) Ongoing smoke alarm CANNOT be suppressed in any mode -> HTTP 400
        for mode in ("mute_24h", "until_resolved", "archive"):
            r_smoke = client.post(
                "/api/caretaker/findings/suppress",
                json={"finding_id": "smoke_detectors", "mode": mode},
            )
            assert r_smoke.status_code == 400

        # 2) Non-smoke critical finding (garage:gd1) rejects until_resolved/archive -> HTTP 400
        for bad_mode in ("until_resolved", "archive"):
            r_bad = client.post(
                "/api/caretaker/findings/suppress",
                json={"finding_id": "garage:gd1", "mode": bad_mode},
            )
            assert r_bad.status_code == 400

        # 3) Non-smoke critical allows mute_24h, hides card, keeps safety pending_actions intact!
        r_ok = client.post(
            "/api/caretaker/findings/suppress",
            json={"finding_id": "garage:gd1", "mode": "mute_24h"},
        )
        assert r_ok.status_code == 200
        b_ok = r_ok.json()
        assert not any(f["id"] == "garage:gd1" for f in b_ok["findings"])
        assert any(s["finding_id"] == "garage:gd1" and s["mode"] == "mute_24h" for s in b_ok["suppressed_findings"])

        snap = evaluate_caretaker_snapshot(
            config=engine.persistence.config,
            runtime_state=engine.persistence.runtime,
            devices=[garage1],
            ha_states=app.state.runtime.controllers._last_ha_states,
        )
        assert any(d.id == "gd1" for d in snap["pending_actions"]["close_garage_doors"])

        # 4) DELETE /api/caretaker/findings/suppress/garage:gd1 reactivates finding cleanly
        r_del = client.delete("/api/caretaker/findings/suppress/garage:gd1")
        assert r_del.status_code == 200
        b_del = r_del.json()
        assert any(f["id"] == "garage:gd1" for f in b_del["findings"])
        assert b_del["suppressed_findings"] == []

    # 5) Escalation breakthrough: a warning muted via archive wakes up immediately when escalating to critical
    engine.persistence.runtime["suppressed_findings"]["freezer_guard"] = {
        "finding_id": "freezer_guard",
        "watcher_id": "freezer_guard",
        "severity": "warning",
        "mode": "archive",
        "fingerprint": "deadbeef",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    freezer_off = Device(
        id="freezer-1",
        ip="192.168.178.99",
        type="shelly_gen2",
        name="Gefriertruhe",
        visible=True,
        online=True,
        is_on=False,
    )
    res_esc = evaluate_caretaker_snapshot(
        config=engine.persistence.config,
        runtime_state=engine.persistence.runtime,
        devices=[freezer_off],
        ha_states={},
    )
    assert any(f["id"] == "freezer_guard" and f["severity"] == "critical" for f in res_esc["findings"])
    assert not any(s["finding_id"] == "freezer_guard" for s in res_esc["suppressed_findings"])

    # 6) UI & CSS markers check
    root = Path(__file__).resolve().parents[1]
    app_js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    styles_css = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    for marker in (
        "caretaker-finding-swipe-wrap",
        "data-ct-swipe-toggle",
        "data-ct-suppress-mode",
        "data-ct-unsuppress",
        "data-ct-unsuppress-delete",
        "Stumm &amp; Archiviert",
        "caretaker-finding-actions admin-only",
    ):
        assert marker in app_js
    assert ".caretaker-finding-swipe-wrap" in styles_css
    assert ".caretaker-archive-row" in styles_css
    assert 'html[data-theme="light"] .caretaker-finding-card.sev-warning' in styles_css


# ---------------------------------------------------------------------------------------
# v1.25.0 – Variable Anwesenheits-Indikatoren pro Person & Geräte-Stummschaltung
# ---------------------------------------------------------------------------------------


def test_caretaker_v125_catalog_filtering_and_sanitization() -> None:
    from app.caretaker import (
        DEFAULT_PERSON_SIGNALS,
        build_presence_indicator_catalog,
        default_caretaker_config,
        sanitize_caretaker_config,
    )

    assert DEFAULT_PERSON_SIGNALS == {
        "device_tracker.galaxy_z_fold8": ["ralf_watch", "ralf_gps"],
        "device_tracker.s23_von_ivonne": ["ivonne_tv_wohnzimmer", "ivonne_tv_gaestezimmer"],
        "device_tracker.galaxy_s24": ["marcus_lights", "marcus_capsule", "marcus_pc"],
        "device_tracker.a56_von_simon_2": [],
    }

    devices = [
        Device(
            id="pc-keller",
            ip="192.168.178.90",
            type="ha_pc",
            name="Keller PC",
            room="Partykeller",
            ha_entity_id="switch.keller_pc",
            online=True,
        ),
        Device(
            id="44:17:93:a9:85:f0",
            ip="192.168.178.41",
            type="shelly_gen1",
            name="Gästezimmer Licht",
            room="Gästezimmer",
            category="lights",
            ha_entity_id="device_tracker.gaestezimmerlicht",
            online=True,
        ),
        Device(
            id="kellerbar-spuele",
            ip="192.168.178.42",
            type="shelly_gen2",
            name="Kellerbar Licht Spüle",
            room="Partykeller",
            category="lights",
            online=True,
        ),
        Device(
            id="marcus-licht-1",
            ip="192.168.178.43",
            type="shelly_gen2",
            name="Marcus Licht 1",
            room="Marcus",
            category="lights",
            online=True,
        ),
        # Verbotene Sicherheits-, Infrastruktur-, Geräte- & Schalter-Kandidaten:
        Device(id="freezer-1", ip="192.168.178.51", type="shelly_gen2", name="Gefriertruhe", category="appliances"),
        Device(id="smoke-1", ip="192.168.178.52", type="shelly_gen2", name="Heizung Räucherkammer", category="appliances"),
        Device(id="shoe-1", ip="192.168.178.53", type="shelly_gen2", name="Schuhtrockner", category="appliances"),
        Device(id="door-1", ip="192.168.178.54", type="shelly_gen1", name="Haustüre", ha_entity_id="switch.hausture"),
        Device(id="tor-1", ip="192.168.178.55", type="shelly_gen1", name="Garagentor 1"),
        Device(id="tor-2", ip="192.168.178.56", type="shelly_gen2", name="Garagentor 2"),
        Device(id="rauch-1", ip="", type="ha_smoke", name="Rauchmelder Flur", ha_entity_id="binary_sensor.rauchmelder_flur"),
        Device(id="cam-1", ip="", type="ha_camera", name="Kamera Garage", ha_entity_id="camera.garage"),
        Device(id="fritz-1", ip="192.168.178.1", type="http_web", name="FRITZ!Box 7590"),
        Device(id="rep-1", ip="192.168.178.2", type="http_web", name="FRITZ!Repeater 2400"),
        Device(id="vitocal-1", ip="", type="ha_climate", name="Vitocal Wärmepumpe", ha_entity_id="climate.e3_vitocal_heizung"),
        Device(id="fronius-1", ip="192.168.178.60", type="fronius", name="Fronius Symo"),
        Device(id="bluetti-1", ip="", type="ha_powerstation", name="Bluetti AC200"),
        Device(id="kiosk-1", ip="192.168.178.70", type="http_web", name="Kiosk-Tablet Wand"),
        Device(id="switch-flur", ip="192.168.178.71", type="shelly_gen1", name="Lichtschalter Flur", category="lights"),
        Device(id="epson-1", ip="192.168.178.80", type="http_web", name="EPSON ET-2850"),
    ]
    ha_states = {
        "device_tracker.lenovo_yoga_x1_ralf": {
            "entity_id": "device_tracker.lenovo_yoga_x1_ralf",
            "state": "not_home",
            "attributes": {"friendly_name": "Lenovo Yoga X1 Ralf"},
        },
        "device_tracker.galaxy_tab_a_sim_ralf": {
            "entity_id": "device_tracker.galaxy_tab_a_sim_ralf",
            "state": "not_home",
            "attributes": {"friendly_name": "Galaxy Tab A Ralf"},
        },
        "media_player.google_tv_partykeller": {
            "entity_id": "media_player.google_tv_partykeller",
            "state": "off",
            "attributes": {"friendly_name": "Google TV Partykeller"},
        },
        "media_player.flur_hub_2": {
            "entity_id": "media_player.flur_hub_2",
            "state": "idle",
            "attributes": {"friendly_name": "Flur Hub"},
        },
        "media_player.partykeller_hub": {
            "entity_id": "media_player.partykeller_hub",
            "state": "idle",
            "attributes": {"friendly_name": "Partykeller Hub"},
        },
        "switch.gastezimmer_licht": {
            "entity_id": "switch.gastezimmer_licht",
            "state": "off",
            "attributes": {"friendly_name": "Gästezimmer Licht"},
        },
    }

    catalog = build_presence_indicator_catalog(devices, ha_states)
    assert isinstance(catalog, dict)
    ids = set(catalog.keys())
    labels = " | ".join(str(entry.get("label") or "") for entry in catalog.values())

    assert "ralf_watch" in ids
    assert "marcus_lights" in ids
    assert "ivonne_tv_wohnzimmer" in ids
    assert "sig:tracker:device_tracker.lenovo_yoga_x1_ralf" in ids
    assert "sig:tracker:device_tracker.galaxy_tab_a_sim_ralf" in ids
    assert "sig:media:media_player.google_tv_partykeller" in ids
    assert "sig:media:media_player.flur_hub_2" in ids
    assert "sig:media:media_player.partykeller_hub" in ids
    assert any(sid.startswith("sig:dev:") and "Keller PC" in (entry.get("label") or "") for sid, entry in catalog.items())
    assert any(sid.startswith("sig:dev:") and "Gästezimmer Licht" in (entry.get("label") or "") for sid, entry in catalog.items())
    assert any(sid.startswith("sig:dev:") and "Kellerbar Licht Spüle" in (entry.get("label") or "") for sid, entry in catalog.items())

    for forbidden in (
        "Gefriertruhe",
        "Räucherkammer",
        "Schuhtrockner",
        "Haustüre",
        "Garagentor",
        "Rauchmelder",
        "Kamera Garage",
        "FRITZ!Box",
        "Repeater",
        "Vitocal",
        "Fronius",
        "Bluetti",
        "Kiosk",
        "Lichtschalter",
        "EPSON",
    ):
        assert forbidden not in labels, f"Verbotener Indikator im Katalog aufgetaucht: {forbidden}"

    # Legacy migration without person_signals
    legacy = default_caretaker_config()
    legacy["presence"].pop("person_signals", None)
    legacy["presence"]["signals"] = {
        "ralf_watch": False,
        "ralf_gps": True,
        "ivonne_tv_wohnzimmer": True,
        "ivonne_tv_gaestezimmer": False,
        "marcus_lights": True,
        "marcus_capsule": False,
        "marcus_pc": True,
        "house_google_assistant": True,
        "house_manual_control": False,
    }
    migrated = sanitize_caretaker_config(legacy)
    ps = migrated["presence"]["person_signals"]
    assert ps["device_tracker.galaxy_z_fold8"] == ["ralf_gps"]
    assert ps["device_tracker.s23_von_ivonne"] == ["ivonne_tv_wohnzimmer"]
    assert ps["device_tracker.galaxy_s24"] == ["marcus_lights", "marcus_pc"]
    assert migrated["presence"]["signals"]["house_manual_control"] is False

    # Updating person_signals syncs core global flags automatically
    migrated["presence"]["person_signals"]["device_tracker.galaxy_s24"] = ["marcus_pc"]
    migrated["presence"]["person_signals"]["device_tracker.a56_von_simon_2"] = [
        "sig:media:media_player.google_tv_partykeller",
        "sig:media:media_player.google_tv_partykeller",
        "",
    ]
    resynced = sanitize_caretaker_config(migrated)
    assert resynced["presence"]["person_signals"]["device_tracker.a56_von_simon_2"] == ["sig:media:media_player.google_tv_partykeller"]
    assert resynced["presence"]["signals"]["marcus_lights"] is False
    assert resynced["presence"]["signals"]["marcus_pc"] is True
    assert resynced["presence"]["signals"]["house_google_assistant"] is True


def test_caretaker_v125_variable_person_indicators_and_60m_pulse() -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import (
        build_presence_indicator_catalog,
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
    )

    guest_light = Device(
        id="44:17:93:a9:85:f0",
        ip="192.168.178.41",
        type="shelly_gen1",
        name="Gästezimmer Licht",
        room="Gästezimmer",
        category="lights",
        ha_entity_id="device_tracker.gaestezimmerlicht",
        is_on=False,
        online=True,
    )
    marcus_light = Device(
        id="marcus-licht-1",
        ip="192.168.178.43",
        type="shelly_gen2",
        name="Marcus Licht 1",
        room="Marcus",
        category="lights",
        is_on=False,
        online=True,
    )
    hall_light = Device(
        id="flur-licht",
        ip="192.168.178.44",
        type="shelly_gen2",
        name="Flur Licht",
        room="Flur",
        category="lights",
        is_on=True,
        online=True,
    )
    devices = [guest_light, marcus_light, hall_light]

    def _ha(*, hub_state: str = "idle", tv_state: str = "off", guest_sw: str = "off", yoga: str = "not_home") -> dict:
        return {
            "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "not_home"},
            "device_tracker.s23_von_ivonne": {"entity_id": "device_tracker.s23_von_ivonne", "state": "not_home"},
            "device_tracker.galaxy_s24": {"entity_id": "device_tracker.galaxy_s24", "state": "not_home"},
            "device_tracker.a56_von_simon_2": {"entity_id": "device_tracker.a56_von_simon_2", "state": "not_home"},
            "device_tracker.lenovo_yoga_x1_ralf": {
                "entity_id": "device_tracker.lenovo_yoga_x1_ralf",
                "state": yoga,
                "attributes": {"friendly_name": "Lenovo Yoga X1 Ralf"},
            },
            "media_player.partykeller_hub": {
                "entity_id": "media_player.partykeller_hub",
                "state": hub_state,
                "attributes": {"friendly_name": "Partykeller Hub"},
            },
            "media_player.google_tv_partykeller": {
                "entity_id": "media_player.google_tv_partykeller",
                "state": tv_state,
                "attributes": {"friendly_name": "Google TV Partykeller"},
            },
            "switch.gastezimmer_licht": {
                "entity_id": "switch.gastezimmer_licht",
                "state": guest_sw,
                "attributes": {"friendly_name": "Gästezimmer Licht"},
            },
        }

    catalog = build_presence_indicator_catalog(devices, _ha())
    guest_sig = next(sid for sid, entry in catalog.items() if sid.startswith("sig:dev:") and "Gästezimmer Licht" in entry["label"])

    cfg = default_caretaker_config()
    cfg["quiet_hours_enabled"] = False
    cfg["presence"]["signal_hold_minutes"] = 60
    cfg["presence"]["lights_away_minutes"] = 0
    for tr in cfg["presence"]["trackers"]:
        tr["enabled"] = True
    cfg["presence"]["person_signals"] = {
        "device_tracker.galaxy_z_fold8": ["sig:tracker:device_tracker.lenovo_yoga_x1_ralf"],
        "device_tracker.s23_von_ivonne": [guest_sig],
        "device_tracker.galaxy_s24": ["marcus_lights"],
        "device_tracker.a56_von_simon_2": ["sig:media:media_player.partykeller_hub", "sig:media:media_player.google_tv_partykeller"],
    }

    t0 = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    rt = default_caretaker_runtime()

    # Step 1: initial all away, hub is idle (strict media state ignores idle!)
    res0 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=devices,
        ha_states=_ha(hub_state="idle"),
        now_utc=t0,
    )
    rt = res0["next_runtime"]
    assert res0["presence"]["all_away"] is True
    assert {d.id for d in res0["pending_actions"]["turn_off_lights"]} == {"flur-licht"}

    # Step 2: Marcus light turns ON -> 60m pulse makes Marcus home; hub idle still ignores
    marcus_light.is_on = True
    res1 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=devices,
        ha_states=_ha(hub_state="idle"),
        now_utc=t0 + timedelta(minutes=5),
    )
    rt = res1["next_runtime"]
    assert res1["presence"]["all_away"] is False
    marcus_row = next(p for p in res1["presence"]["trackers"] if p["entity_id"] == "device_tracker.galaxy_s24")
    simon_row = next(p for p in res1["presence"]["trackers"] if p["entity_id"] == "device_tracker.a56_von_simon_2")
    assert marcus_row["state"] == "home"
    assert simon_row["state"] == "away"

    # Step 3: +45m later Marcus light STILL ON -> 60m hold still holds Marcus home; hub playing makes Simon home
    res2 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=devices,
        ha_states=_ha(hub_state="playing"),
        now_utc=t0 + timedelta(minutes=50),
    )
    rt = res2["next_runtime"]
    assert next(p for p in res2["presence"]["trackers"] if p["entity_id"] == "device_tracker.galaxy_s24")["state"] == "home"
    assert next(p for p in res2["presence"]["trackers"] if p["entity_id"] == "device_tracker.a56_von_simon_2")["state"] == "home"

    # Step 4: +65m after both light pulse & hub playback stop -> Marcus & Simon away, ONLY Flur Licht flagged!
    res3 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=devices,
        ha_states=_ha(hub_state="idle"),
        now_utc=t0 + timedelta(minutes=115),
    )
    rt = res3["next_runtime"]
    assert res3["presence"]["all_away"] is True
    assert {d.id for d in res3["pending_actions"]["turn_off_lights"]} == {"flur-licht"}

    # Step 5: Dynamic guest light turns ON for Ivonne -> triggers 60m pulse, then expires if forgotten ON >60m, NEVER flagged by presence_lights
    guest_light.is_on = True
    res4 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=devices,
        ha_states=_ha(guest_sw="on"),
        now_utc=t0 + timedelta(minutes=116),
    )
    rt = res4["next_runtime"]
    ivonne_row = next(p for p in res4["presence"]["trackers"] if p["entity_id"] == "device_tracker.s23_von_ivonne")
    assert ivonne_row["state"] == "home"

    res5 = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=devices,
        ha_states=_ha(guest_sw="on"),
        now_utc=t0 + timedelta(minutes=181),
    )
    assert res5["presence"]["all_away"] is True
    assert {d.id for d in res5["pending_actions"]["turn_off_lights"]} == {"flur-licht"}


def test_caretaker_v125_complete_device_silencing_except_safety() -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import (
        _collect_silenced_indicator_targets,
        _is_update_silenced,
        build_presence_indicator_catalog,
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
    )

    now_utc = datetime(2026, 12, 15, 11, 0, 0, tzinfo=timezone.utc)
    two_hours_ago = (now_utc - timedelta(hours=3)).isoformat()
    four_hours_ago = (now_utc - timedelta(hours=4)).isoformat()

    guest_light = Device(
        id="44:17:93:a9:85:f0",
        ip="192.168.178.41",
        type="shelly_gen1",
        name="Gästezimmer Licht",
        room="Gästezimmer",
        category="lights",
        ha_entity_id="device_tracker.gaestezimmerlicht",
        is_on=True,
        online=True,
    )
    hall_light = Device(
        id="flur-licht",
        ip="192.168.178.44",
        type="shelly_gen2",
        name="Flur Licht",
        room="Flur",
        category="lights",
        is_on=True,
        online=True,
    )
    keller_pc = Device(
        id="pc-keller",
        ip="192.168.178.90",
        type="ha_pc",
        name="Keller PC",
        room="Partykeller",
        ha_entity_id="switch.keller_pc",
        is_on=True,
        power_w=120.0,
        online=True,
    )
    smoker = Device(
        id="smoker-1",
        ip="192.168.178.92",
        type="shelly_gen2",
        name="Heizung Räucherkammer",
        room="Werkstatt",
        is_on=True,
        online=True,
    )
    btn_flur = Device(
        id="btn-flur",
        ip="",
        type="shelly_button",
        name="Flur Button",
        online=True,
        extra={"battery_pct": 5},
    )
    devices = [guest_light, hall_light, keller_pc, smoker, btn_flur]

    ha_states = {
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "not_home"},
        "device_tracker.s23_von_ivonne": {"entity_id": "device_tracker.s23_von_ivonne", "state": "not_home"},
        "device_tracker.galaxy_s24": {"entity_id": "device_tracker.galaxy_s24", "state": "not_home"},
        "switch.gastezimmer_licht": {
            "entity_id": "switch.gastezimmer_licht",
            "state": "on",
            "last_changed": two_hours_ago,
            "attributes": {"friendly_name": "Gästezimmer Licht"},
        },
        "switch.keller_pc": {
            "entity_id": "switch.keller_pc",
            "state": "on",
            "last_changed": two_hours_ago,
            "attributes": {"friendly_name": "Keller PC"},
        },
        "update.gastezimmer_licht_firmware": {
            "entity_id": "update.gastezimmer_licht_firmware",
            "state": "on",
            "attributes": {"friendly_name": "Gästezimmer Licht Firmware", "installed_version": "1.0", "latest_version": "1.1"},
        },
        "update.flur_licht_firmware": {
            "entity_id": "update.flur_licht_firmware",
            "state": "on",
            "attributes": {"friendly_name": "Flur Licht Firmware", "installed_version": "1.0", "latest_version": "1.1"},
        },
        "binary_sensor.gastezimmer_licht_overheating": {
            "entity_id": "binary_sensor.gastezimmer_licht_overheating",
            "state": "on",
            "attributes": {"device_class": "heat", "friendly_name": "Gästezimmer Licht Überhitzung"},
        },
        "binary_sensor.gastezimmer_licht_overpowering": {
            "entity_id": "binary_sensor.gastezimmer_licht_overpowering",
            "state": "on",
            "attributes": {"device_class": "power", "friendly_name": "Gästezimmer Licht Überlast"},
        },
    }

    catalog = build_presence_indicator_catalog(devices, ha_states)
    guest_sig = next(sid for sid, entry in catalog.items() if sid.startswith("sig:dev:") and "Gästezimmer Licht" in entry["label"])
    pc_sig = next(sid for sid, entry in catalog.items() if sid.startswith("sig:dev:") and "Keller PC" in entry["label"])

    cfg = default_caretaker_config()
    cfg["quiet_hours_enabled"] = False
    cfg["presence"]["lights_away_minutes"] = 5
    cfg["presence"]["person_signals"]["device_tracker.s23_von_ivonne"] = [guest_sig]
    cfg["presence"]["person_signals"]["device_tracker.galaxy_s24"] = [pc_sig]
    cfg["watchers"]["forgotten_loads"]["enabled"] = True
    cfg["watchers"]["updates_available"]["enabled"] = True
    cfg["watchers"]["low_batteries"]["enabled"] = True
    cfg["watchers"]["shelly_safety"]["enabled"] = True

    rt = default_caretaker_runtime()
    rt["all_away_since"] = (now_utc - timedelta(minutes=25)).isoformat()
    rt["condition_since"]["load_on:smoker-1"] = four_hours_ago

    shelly_fw = {
        "items": [
            {"device_id": "44:17:93:a9:85:f0", "name": "Gästezimmer Licht", "has_update": True, "current_version": "1.0", "latest_version": "1.1"},
            {"device_id": "flur-licht", "name": "Flur Licht", "has_update": True, "current_version": "1.0", "latest_version": "1.1"},
        ]
    }

    res = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=devices,
        ha_states=ha_states,
        shelly_firmware=shelly_fw,
        now_utc=now_utc,
    )
    findings = {f["id"]: f for f in res["findings"]}

    assert "44:17:93:a9:85:f0" in res["presence"]["silenced_device_ids"]
    assert "pc-keller" in res["presence"]["silenced_device_ids"]

    # Helper checks exact entity & update silencing target sets
    silenced = _collect_silenced_indicator_targets(
        pr_cfg=cfg["presence"], devices=devices, state_map=ha_states, catalog=catalog
    )
    assert "44:17:93:a9:85:f0" in silenced["device_ids"]
    assert "switch.gastezimmer_licht" in silenced["entity_ids"]
    assert _is_update_silenced(silenced=silenced, device_id="44:17:93:a9:85:f0", name="Gästezimmer Licht") is True
    assert _is_update_silenced(silenced=silenced, entity_id="update.gastezimmer_licht_firmware", name="Gästezimmer Licht Firmware") is True
    assert _is_update_silenced(silenced=silenced, device_id="flur-licht", entity_id="update.flur_licht_firmware", name="Flur Licht") is False

    # 1) presence_lights: only unassigned Flur Licht
    assert {d.id for d in res["pending_actions"]["turn_off_lights"]} == {"flur-licht"}

    # 2) updates_available: Gästezimmer silenced (both Shelly FW and HA update.*), Flur remains
    upd_msg = str(findings["updates_available"]["message"]).lower()
    assert "flur licht" in upd_msg
    assert "gästezimmer" not in upd_msg

    # 3) Unassigned watchers still fire normally
    assert "räucherkammer" in str(findings["forgotten_loads"]["message"]).lower()
    assert "flur button" in str(findings["low_batteries"]["message"]).lower()

    # 4) shelly_safety MUST STILL FIRE critical even on an assigned indicator device!
    safety = findings.get("shelly_safety")
    assert safety is not None and safety["severity"] == "critical"
    assert "gästezimmer" in str(safety["message"]).lower()


@pytest.mark.asyncio
async def test_caretaker_v125_engine_events_api_and_ui(tmp_path: Path) -> None:
    ha_states = {
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "not_home"},
        "device_tracker.s23_von_ivonne": {"entity_id": "device_tracker.s23_von_ivonne", "state": "not_home"},
        "device_tracker.galaxy_s24": {"entity_id": "device_tracker.galaxy_s24", "state": "not_home"},
        "device_tracker.a56_von_simon_2": {"entity_id": "device_tracker.a56_von_simon_2", "state": "not_home"},
        "device_tracker.lenovo_yoga_x1_ralf": {
            "entity_id": "device_tracker.lenovo_yoga_x1_ralf",
            "state": "not_home",
            "attributes": {"friendly_name": "Lenovo Yoga X1 Ralf"},
        },
        "media_player.partykeller_hub": {
            "entity_id": "media_player.partykeller_hub",
            "state": "idle",
            "attributes": {"friendly_name": "Partykeller Hub"},
        },
        "switch.gastezimmer_licht": {
            "entity_id": "switch.gastezimmer_licht",
            "state": "off",
            "attributes": {"friendly_name": "Gästezimmer Licht"},
        },
    }

    settings = AppSettings(
        data_dir=tmp_path / "data",
        devices_file=tmp_path / "data" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    runtime = app.state.runtime

    guest_light = Device(
        id="44:17:93:a9:85:f0",
        ip="192.168.178.41",
        type="shelly_gen1",
        name="Gästezimmer Licht",
        room="Gästezimmer",
        category="lights",
        ha_entity_id="device_tracker.gaestezimmerlicht",
        is_on=False,
        online=True,
    )
    hall_light = Device(
        id="flur-licht",
        ip="192.168.178.44",
        type="shelly_gen2",
        name="Flur Licht",
        room="Flur",
        category="lights",
        is_on=False,
        online=True,
    )
    await runtime.store.merge_scan_results([guest_light, hall_light])

    with TestClient(app) as client:
        runtime.controllers._last_ha_states = dict(ha_states)
        r_get = client.get("/api/caretaker")
        assert r_get.status_code == 200
        data = r_get.json()
        catalog = data["presence_signal_catalog"]
        assert isinstance(catalog, dict)
        guest_sig = next(sid for sid, entry in catalog.items() if sid.startswith("sig:dev:") and "Gästezimmer Licht" in entry["label"])
        assert "person_signals" in data["config"]["presence"]
        assert isinstance(data["silenced_indicator_device_ids"], list)
        assert any(c["id"] == "44:17:93:a9:85:f0" and c["silenced_by_indicator"] is False for c in data["candidate_lights"])

        # Assign Gästezimmer Licht to Ivonne + Lenovo Yoga to Ralf + Partykeller Hub to Marcus via PUT API
        new_ps = dict(data["config"]["presence"]["person_signals"])
        new_ps["device_tracker.s23_von_ivonne"] = [guest_sig]
        new_ps["device_tracker.galaxy_z_fold8"] = ["ralf_watch", "sig:tracker:device_tracker.lenovo_yoga_x1_ralf"]
        new_ps["device_tracker.galaxy_s24"] = ["marcus_pc", "sig:media:media_player.partykeller_hub"]
        r_put = client.put("/api/caretaker/config", json={"config": {"presence": {"person_signals": new_ps}}})
        assert r_put.status_code == 200
        upd = r_put.json()
        assert "44:17:93:a9:85:f0" in upd["silenced_indicator_device_ids"]
        assert any(c["id"] == "44:17:93:a9:85:f0" and c["silenced_by_indicator"] is True for c in upd["candidate_lights"])

        # Engine signal queries & live events
        engine = runtime.controllers.caretaker
        engine._last_indicator_catalog = dict(catalog)
        assert engine.is_presence_signal_enabled(guest_sig) is True
        assert engine.is_presence_signal_enabled("sig:tracker:device_tracker.lenovo_yoga_x1_ralf") is True
        assert engine.is_presence_signal_enabled("sig:media:media_player.partykeller_hub") is True
        assert engine.is_presence_signal_enabled("marcus_lights") is False

        assert engine.on_local_switch_toggle(guest_light, new_is_on=True) is True
        assert guest_sig in engine.persistence.runtime.get("presence_signals", {})

        assert engine.process_ha_event(
            "state_changed",
            {
                "entity_id": "media_player.partykeller_hub",
                "old_state": {"state": "idle"},
                "new_state": {"state": "playing", "attributes": {"friendly_name": "Partykeller Hub"}},
            },
        ) is True
        assert engine.process_ha_event(
            "state_changed",
            {
                "entity_id": "device_tracker.lenovo_yoga_x1_ralf",
                "old_state": {"state": "not_home"},
                "new_state": {"state": "home", "attributes": {"friendly_name": "Lenovo Yoga X1 Ralf"}},
            },
        ) is True
        sigs = engine.persistence.runtime.get("presence_signals", {})
        assert "sig:media:media_player.partykeller_hub" in sigs
        assert "sig:tracker:device_tracker.lenovo_yoga_x1_ralf" in sigs

    # UI & CSS markers check
    root = Path(__file__).resolve().parents[1]
    app_js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    styles_css = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    for marker in (
        "caretaker-person-cards",
        "caretaker-person-card",
        "caretaker-ind-chip",
        "caretaker-person-picker",
        "data-ct-person-sig",
        "data-ct-remove-person-sig",
        "data-ct-picker-eid",
        "Präsenz-Indikator",
        "presence_signal_catalog",
    ):
        assert marker in app_js, f"UI marker missing in app.js: {marker}"
    for css_marker in (
        ".caretaker-person-card",
        ".caretaker-ind-chip",
        ".caretaker-person-picker",
        ".caretaker-check-row.is-ind-protected",
        'html[data-theme="light"] .caretaker-person-card',
    ):
        assert css_marker in styles_css, f"CSS marker missing in styles.css: {css_marker}"


# ---------------------------------------------------------------------------------------
# v1.26.0 – Vitocal 16 Warmwasser-Hysterese (+ 2 K Puffer) & Aufheiz-Erkennung
# ---------------------------------------------------------------------------------------


def test_caretaker_v126_vitocal_ww_hysteresis_and_active_recovery() -> None:
    from datetime import datetime, timedelta, timezone
    from app.caretaker import (
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
        vitocal_ww_status,
    )

    def _ha(*, tank: float = 41.5, wh_cur: float = 40.5, target: float = 48.0, hyst: float = 5.0, op_mode: str = "efficient") -> dict:
        return {
            "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "home"},
            "sensor.e3_vitocal_ww_speichertemperatur": {"entity_id": "sensor.e3_vitocal_ww_speichertemperatur", "state": str(tank)},
            "number.e3_vitocal_ww_temperatur": {"entity_id": "number.e3_vitocal_ww_temperatur", "state": str(target)},
            "number.e3_vitocal_ww_hystereseschalter_ein": {"entity_id": "number.e3_vitocal_ww_hystereseschalter_ein", "state": str(hyst)},
            "select.e3_vitocal_16_warmwasser_betriebsart": {"entity_id": "select.e3_vitocal_16_warmwasser_betriebsart", "state": op_mode},
            "water_heater.e3_vitocal_warmwasser": {
                "entity_id": "water_heater.e3_vitocal_warmwasser",
                "state": "on",
                "attributes": {"current_temperature": wh_cur, "temperature": target},
            },
        }

    cfg = default_caretaker_config()
    st = vitocal_ww_status(_ha(), params=cfg["watchers"]["vitocal_health"]["params"])
    assert st["current_c"] == 41.5  # fresher tank sensor wins over 40.5
    assert st["target_c"] == 48.0
    assert st["hysteresis_ein_k"] == 5.0
    assert st["switch_on_c"] == 43.0
    assert st["buffer_k"] == 2.0
    assert st["effective_min_c"] == 41.0
    assert st["threshold_source"] == "ha"

    # Fallback when HA target/hysteresis absent
    fb = vitocal_ww_status({"sensor.warmwasser_temperatur_status": {"state": "39.5"}}, params={"min_ww_temp_c": 40.0})
    assert fb["effective_min_c"] == 40.0
    assert fb["threshold_source"] == "fallback"

    # 1) Normal hysteresis swing (41.5 °C >= 41.0 °C) stays OK even across 90 min
    t0 = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    rt = default_caretaker_runtime()
    for mins in (0, 50, 90):
        res = evaluate_caretaker_snapshot(config=cfg, runtime_state=rt, devices=[], ha_states=_ha(tank=41.5), now_utc=t0 + timedelta(minutes=mins))
        rt = res["next_runtime"]
        vh = next(f for f in res["findings"] if f["id"] == "vitocal_health")
        assert vh["severity"] == "ok"

    # 2) Lowering HA WW-Soll to 45 °C shifts threshold dynamically to 38.0 °C -> 39.5 °C stays OK
    res_low_set = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt, devices=[], ha_states=_ha(tank=39.5, wh_cur=39.5, target=45.0, hyst=5.0), now_utc=t0 + timedelta(minutes=150)
    )
    rt = res_low_set["next_runtime"]
    assert next(f for f in res_low_set["findings"] if f["id"] == "vitocal_health")["severity"] == "ok"

    # 3) Deep dip (35.0 °C) recovering in +1.0 K steps every 15 min never false-warns over 75 min
    rt_rec = default_caretaker_runtime()
    for mins, temp in ((0, 35.0), (20, 35.0), (35, 36.0), (50, 37.0), (65, 38.0), (80, 39.0)):
        r = evaluate_caretaker_snapshot(
            config=cfg, runtime_state=rt_rec, devices=[], ha_states=_ha(tank=temp, wh_cur=temp), now_utc=t0 + timedelta(minutes=mins)
        )
        rt_rec = r["next_runtime"]
        vh = next(f for f in r["findings"] if f["id"] == "vitocal_health")
        assert vh["severity"] == "ok"
        if mins >= 35:
            assert "lädt Warmwasser nach" in vh["message"]

    # 4) Stagnant WW below 41.0 °C (no rise >= 0.8 K in 45 min) triggers warning with hysteresis details
    rt_stuck = default_caretaker_runtime()
    r1 = evaluate_caretaker_snapshot(config=cfg, runtime_state=rt_stuck, devices=[], ha_states=_ha(tank=35.0, wh_cur=35.0), now_utc=t0)
    rt_stuck = r1["next_runtime"]
    assert next(f for f in r1["findings"] if f["id"] == "vitocal_health")["severity"] == "ok"
    r2 = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt_stuck, devices=[], ha_states=_ha(tank=35.2, wh_cur=35.2), now_utc=t0 + timedelta(minutes=50)
    )
    vh2 = next(f for f in r2["findings"] if f["id"] == "vitocal_health")
    assert vh2["severity"] == "warning"
    assert "41.0 °C" in vh2["message"]
    assert "keine Nachladung" in vh2["message"]
    assert "48 °C − Hysterese 5.0 K − Puffer 2.0 K" in vh2["detail"]

    # 5) WW mode off -> no warning even at 28 °C
    r_off = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=default_caretaker_runtime(), devices=[], ha_states=_ha(tank=28.0, wh_cur=28.0, op_mode="off"), now_utc=t0 + timedelta(hours=2)
    )
    assert next(f for f in r_off["findings"] if f["id"] == "vitocal_health")["severity"] == "ok"


@pytest.mark.asyncio
async def test_caretaker_v126_vitocal_ww_api_sanitization_and_ui(tmp_path: Path) -> None:
    from app.caretaker import default_caretaker_config, sanitize_caretaker_config

    # Legacy config containing only min_ww_temp_c gets new buffer/delay defaults cleanly
    legacy = default_caretaker_config()
    legacy["watchers"]["vitocal_health"]["params"] = {"min_ww_temp_c": 39.0}
    san = sanitize_caretaker_config(legacy)
    vp = san["watchers"]["vitocal_health"]["params"]
    assert vp["ww_hyst_buffer_k"] == 2.0
    assert vp["ww_cold_delay_min"] == 45
    assert vp["min_ww_temp_c"] == 39.0

    ha_states = {
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "home"},
        "sensor.e3_vitocal_ww_speichertemperatur": {"entity_id": "sensor.e3_vitocal_ww_speichertemperatur", "state": "44.5"},
        "number.e3_vitocal_ww_temperatur": {"entity_id": "number.e3_vitocal_ww_temperatur", "state": "48"},
        "number.e3_vitocal_ww_hystereseschalter_ein": {"entity_id": "number.e3_vitocal_ww_hystereseschalter_ein", "state": "5.0"},
        "water_heater.e3_vitocal_warmwasser": {"entity_id": "water_heater.e3_vitocal_warmwasser", "state": "on", "attributes": {"current_temperature": 44.0, "temperature": 48}},
    }

    settings = AppSettings(
        data_dir=tmp_path / "data",
        devices_file=tmp_path / "data" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://supervisor/core/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    runtime = app.state.runtime
    with TestClient(app) as client:
        runtime.controllers._last_ha_states = dict(ha_states)
        r_get = client.get("/api/caretaker")
        assert r_get.status_code == 200
        d1 = r_get.json()
        assert d1["vitocal_ww_info"]["effective_min_c"] == 41.0
        assert d1["vitocal_ww_info"]["switch_on_c"] == 43.0

        r_put = client.put(
            "/api/caretaker/config",
            json={"config": {"watchers": {"vitocal_health": {"params": {"ww_hyst_buffer_k": 3.0, "ww_cold_delay_min": 60}}}}},
        )
        assert r_put.status_code == 200
        d2 = r_put.json()
        assert d2["vitocal_ww_info"]["effective_min_c"] == 40.0
        assert d2["vitocal_ww_info"]["buffer_k"] == 3.0
        assert d2["vitocal_ww_info"]["delay_min"] == 60

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in ("ww_hyst_buffer_k", "ww_cold_delay_min", "ct-vitocal-ww-live", "Fallback-Min. ohne HA-Soll"):
        assert token in app_js




def test_caretaker_v127_deep_link_helpers() -> None:
    from app.caretaker import build_push_deep_link, panel_slug_from_hostname

    assert panel_slug_from_hostname("302d3751-offline-home") == "302d3751_offline_home"
    assert panel_slug_from_hostname("local-offline-home") == "local_offline_home"
    assert panel_slug_from_hostname("devbox") is None
    assert panel_slug_from_hostname("") is None
    assert build_push_deep_link("302d3751_offline_home", "abc123def0") == "/302d3751_offline_home/ct/abc123def0"
    assert build_push_deep_link(None, "abc123") is None
    assert build_push_deep_link("302d3751_offline_home", "") is None
    # Unsafe characters are stripped from the push id
    assert build_push_deep_link("302d3751_offline_home", "ab/../c?d") == "/302d3751_offline_home/ct/abcd"


@pytest.mark.asyncio
async def test_caretaker_v127_push_payload_has_click_action_and_push_log(tmp_path: Path, monkeypatch) -> None:
    from app.caretaker import CaretakerEngine, CaretakerStore

    monkeypatch.setenv("OFFLINE_HOME_PANEL_SLUG", "302d3751_offline_home")
    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    calls: list[tuple[str, str, dict]] = []

    class _FakeHa:
        enabled = True
        token = None

        async def call_service(self, session, domain, service, data, *, timeout=5.0):
            calls.append((domain, service, data))
            return True

    async def _ctrl(dev, req):
        return dev

    engine = CaretakerEngine(
        store_path=tmp_path / "caretaker.json",
        device_store=store,
        ha_client=_FakeHa(),
        control_device_fn=_ctrl,
    )
    engine.persistence.config["notify_services"] = ["notify.mobile_app_z_fold_8_ralf"]
    async with aiohttp.ClientSession() as sess:
        sent = await engine.send_push(
            sess,
            title="⚠️ Hausmeister: Gefriertruhe",
            message="Leistung 0 W seit 30 Min.",
            tag="hausmeister_freezer_guard",
            severity="warning",
            watcher_id="freezer_guard",
            finding_id="freezer_guard:plug-freezer",
            device_id="plug-freezer",
        )
    assert sent == 1
    domain, service, payload = calls[0]
    assert (domain, service) == ("notify", "mobile_app_z_fold_8_ralf")
    rec = engine.persistence.runtime["push_log"][0]
    link = f"/302d3751_offline_home/ct/{rec['id']}"
    assert payload["data"]["clickAction"] == link
    assert payload["data"]["url"] == link
    assert payload["data"]["tag"] == "hausmeister_freezer_guard"
    assert rec["finding_id"] == "freezer_guard:plug-freezer"
    assert rec["device_id"] == "plug-freezer"
    assert rec["severity"] == "warning"
    assert rec["sent"] == 1 and rec["link"] == link

    # Persisted & reloaded (bounded history)
    for i in range(70):
        engine.record_push(title=f"t{i}", message="m")
    engine.persistence.save_sync()
    reloaded = CaretakerStore(tmp_path / "caretaker.json")
    assert 0 < len(reloaded.runtime["push_log"]) <= 60

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in (
        "home-assistant/subscribe-properties",
        "home-assistant/properties",
        "initCaretakerDeepLinks",
        "is-deeplink-focus",
        "data-ct-push-focus",
        "Angetippte Meldung",
    ):
        assert token in app_js


def _bl_hour_rows(days: int, tz_name: str = "Europe/Berlin"):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(tz_name)
    start = datetime(2026, 11, 10, 0, 0, tzinfo=tz)
    rows = []
    for d in range(days):
        for h in range(24):
            dt = start + timedelta(days=d, hours=h)
            val = 31.0 + (d % 3) * 0.5 if h in (2, 3, 4) else 43.0 + (d % 2) * 0.5
            rows.append({"start": int(dt.timestamp() * 1000), "min": val, "mean": val + 0.5})
    return rows


def test_caretaker_v128_baseline_ww_profile_and_cop_model() -> None:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from app.baseline import build_cop_model, build_ww_hour_profile, cop_expected, ww_baseline_verdict

    tz = ZoneInfo("Europe/Berlin")
    prof = build_ww_hour_profile(_bl_hour_rows(20), tz)
    assert prof and prof["days"] == 20
    assert 30.9 <= prof["hours"]["3"]["p10"] <= 31.2
    assert prof["hours"]["12"]["p10"] >= 42.9
    # Too few days → no profile
    assert build_ww_hour_profile(_bl_hour_rows(5), tz) is None

    v_night = ww_baseline_verdict(prof, hour=3, temp_c=30.5, margin_k=1.0)
    assert v_night["usual"] is True
    v_day = ww_baseline_verdict(prof, hour=12, temp_c=35.0, margin_k=1.0)
    assert v_day["usual"] is False
    # Absolute floor always wins
    assert ww_baseline_verdict(prof, hour=3, temp_c=24.0, margin_k=10.0, abs_floor_c=25.0)["usual"] is False

    # COP model: COP = 2.0 + 0.15·T (+ small noise), today excluded
    start = datetime(2026, 11, 20, 0, 0, tzinfo=tz)
    heat, elec, temp = [], [], []
    for d in range(12):
        dt = start + timedelta(days=d)
        t = -2.0 + d * 0.7
        cop = 2.0 + 0.15 * t + (0.05 if d % 2 else -0.05)
        ms = int(dt.timestamp() * 1000)
        heat.append({"start": ms, "change": 60.0})
        elec.append({"start": ms, "change": 60.0 / cop})
        temp.append({"start": ms, "mean": t})
    model = build_cop_model(heat, elec, temp, tz, today=(start + timedelta(days=11)).date())
    assert model and model["n"] == 11
    assert abs(model["b"] - 0.15) < 0.03 and abs(model["a"] - 2.0) < 0.1
    exp = cop_expected(model, 0.0)
    assert abs(exp["expected"] - 2.0) < 0.1 and exp["band"] >= 0.4
    # Extrapolation is clamped to learned range ±3 K
    far = cop_expected(model, 30.0)
    assert far["expected"] < 2.0 + 0.15 * (model["t_max"] + 3.0) + 0.05


def test_caretaker_v128_evaluate_uses_baselines_to_silence_and_flag() -> None:
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    from app.baseline import build_ww_hour_profile
    from app.caretaker import default_caretaker_config, default_caretaker_runtime, evaluate_caretaker_snapshot

    tz = ZoneInfo("Europe/Berlin")
    prof = build_ww_hour_profile(_bl_hour_rows(20), tz)
    cfg = default_caretaker_config()
    cfg["quiet_hours_enabled"] = False

    def _ha(tank: float):
        return {
            "sensor.e3_vitocal_ww_speichertemperatur": {"entity_id": "sensor.e3_vitocal_ww_speichertemperatur", "state": str(tank)},
            "number.e3_vitocal_ww_temperatur": {"entity_id": "number.e3_vitocal_ww_temperatur", "state": "48"},
            "number.e3_vitocal_ww_hystereseschalter_ein": {"entity_id": "number.e3_vitocal_ww_hystereseschalter_ein", "state": "5"},
            "select.e3_vitocal_16_warmwasser_betriebsart": {"entity_id": "select.e3_vitocal_16_warmwasser_betriebsart", "state": "eco"},
        }

    def _run(local_hour: int, tank: float, baselines):
        t_local = datetime(2026, 12, 14, local_hour, 0, tzinfo=tz)
        t0 = t_local.astimezone(timezone.utc) - timedelta(minutes=60)
        rt = default_caretaker_runtime()
        rt["baselines"] = baselines
        r1 = evaluate_caretaker_snapshot(config=cfg, runtime_state=rt, devices=[], ha_states=_ha(tank), now_utc=t0)
        r2 = evaluate_caretaker_snapshot(
            config=cfg, runtime_state=r1["next_runtime"], devices=[], ha_states=_ha(tank), now_utc=t0 + timedelta(minutes=60)
        )
        return next(f for f in r2["findings"] if f["watcher_id"] == "vitocal_health")

    # 03 Uhr, 31 °C: hard rule would warn (< 41 °C for 60 min) – baseline says usual → OK
    f_night = _run(3, 31.0, {"ww_profile": prof})
    assert f_night["severity"] == "ok" and "üblich" in f_night["message"]
    # Without baselines the hard rule still warns (fail-safe)
    assert _run(3, 31.0, {})["severity"] == "warning"
    # 12 Uhr, 31 °C: unusual for midday → warning incl. baseline detail
    f_day = _run(12, 31.0, {"ww_profile": prof})
    assert f_day["severity"] == "warning" and "Untergrenze" in f_day["detail"]
    # Disabled baseline usage → hard rule only
    cfg["watchers"]["vitocal_health"]["params"]["use_baseline"] = False
    assert _run(3, 31.0, {"ww_profile": prof})["severity"] == "warning"
    cfg["watchers"]["vitocal_health"]["params"]["use_baseline"] = True

    # COP: 1.8 at ~0 °C is normal for this house (model 2.0 ± 0.4) → OK although < static 2.3
    cop_model = {"a": 2.0, "b": 0.15, "sigma": 0.1, "n": 14, "t_min": -2.0, "t_max": 6.0}

    def _cop(heat: float, elec: float, outdoor: float):
        st = {
            "sensor.heizungskeller_e3_vitocal_16_vitocal_waerme_tag_lokal": {"entity_id": "x", "state": str(heat)},
            "sensor.heizungskeller_e3_vitocal_16_vitocal_strom_tag_lokal": {"entity_id": "y", "state": str(elec)},
            "sensor.e3_vitocal_aussentemperatur": {"entity_id": "sensor.e3_vitocal_aussentemperatur", "state": str(outdoor)},
        }
        rt = default_caretaker_runtime()
        rt["baselines"] = {"cop_model": cop_model}
        res = evaluate_caretaker_snapshot(config=cfg, runtime_state=rt, devices=[], ha_states=st)
        return next(f for f in res["findings"] if f["watcher_id"] == "vitocal_cop")

    f_ok = _cop(36.0, 20.0, 0.5)  # COP 1.8, expected ≈ 2.08 → within band
    assert f_ok["severity"] == "ok" and "normal" in f_ok["message"]
    f_bad = _cop(30.0, 20.0, 6.0)  # COP 1.5 at 6 °C, expected ≈ 2.9 → unusual
    assert f_bad["severity"] == "warning" and "auffällig" in f_bad["message"]


@pytest.mark.asyncio
async def test_caretaker_v128_refresh_baselines_from_recorder(tmp_path: Path) -> None:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from app.baseline import ELEC_DAY_STAT_ID, HEAT_DAY_STAT_ID, OUTDOOR_STAT_ID, WW_STAT_ID
    from app.caretaker import CaretakerEngine

    tz = ZoneInfo("Europe/Berlin")
    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    calls: list[tuple] = []
    day0 = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=12)
    daily_rows = {
        HEAT_DAY_STAT_ID: [{"start": int((day0 + timedelta(days=d)).timestamp() * 1000), "change": 50.0} for d in range(12)],
        ELEC_DAY_STAT_ID: [{"start": int((day0 + timedelta(days=d)).timestamp() * 1000), "change": 20.0 + d * 0.3} for d in range(12)],
        OUTDOOR_STAT_ID: [{"start": int((day0 + timedelta(days=d)).timestamp() * 1000), "mean": 3.0 - d * 0.3} for d in range(12)],
    }

    class _FakeHa:
        enabled = True
        token = None

        async def fetch_statistics(self, ids, *, start, end, period="hour", types=None, timeout=8.0):
            calls.append((tuple(ids), period))
            if period == "hour":
                return {WW_STAT_ID: _bl_hour_rows(15)}
            return daily_rows

        async def call_service(self, *a, **k):
            return True

    async def _ctrl(dev, req):
        return dev

    engine = CaretakerEngine(store_path=tmp_path / "ct.json", device_store=store, ha_client=_FakeHa(), control_device_fn=_ctrl)
    bl = await engine.refresh_baselines()
    assert bl["ww_profile"]["days"] == 15
    assert bl["cop_model"]["n"] >= 7
    assert bl["error"] is None and bl["refreshed_at"]
    n_calls = len(calls)
    await engine.refresh_baselines()  # cached (< 6 h)
    assert len(calls) == n_calls
    await engine.refresh_baselines(force=True)
    assert len(calls) == n_calls + 2

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in ("renderCaretakerBaselineHint", "baseline-refresh", "ww_baseline_margin_k", "ct-bl-chart"):
        assert token in app_js


def test_caretaker_v129_ai_judge_helpers() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.ai_judge import (
        build_ai_judge_facts,
        build_ai_judge_payload,
        cached_verdict,
        finding_fingerprint,
        finding_is_ai_eligible,
        parse_ai_verdict,
    )
    from app.caretaker import default_caretaker_config, default_caretaker_runtime, sanitize_caretaker_config

    warn = {"id": "vitocal_health", "watcher_id": "vitocal_health", "severity": "warning", "title": "WW kühl", "message": "38 °C"}
    assert finding_is_ai_eligible(warn)
    # Stufe 1 safety: never to the AI
    assert not finding_is_ai_eligible({**warn, "severity": "critical"})
    assert not finding_is_ai_eligible({**warn, "emergency": True})
    for wid in ("smoke_detectors", "shelly_safety", "freezer_guard", "garage_doors"):
        assert not finding_is_ai_eligible({**warn, "watcher_id": wid})

    payload = build_ai_judge_payload({"x": 1})
    gc = payload["generationConfig"]
    assert gc["temperature"] == 0 and gc["responseMimeType"] == "application/json"
    assert gc["responseSchema"]["properties"]["verdict"]["enum"] == ["push", "digest_only", "known_pattern"]

    def _resp(text):
        return {"candidates": [{"content": {"parts": [{"text": text}]}}]}

    ok = parse_ai_verdict(_resp('{"verdict": "known_pattern", "confidence": 1.7, "reason": "Nachts üblich"}'))
    assert ok == {"verdict": "known_pattern", "confidence": 1.0, "reason": "Nachts üblich"}
    assert parse_ai_verdict(_resp('{"verdict": "mute_forever"}')) is None
    assert parse_ai_verdict(_resp("kein json")) is None
    assert parse_ai_verdict({}) is None

    tz = ZoneInfo("Europe/Berlin")
    rt = default_caretaker_runtime()
    rt["push_log"] = [{"id": "p1", "ts": datetime.now(tz).isoformat(), "local": "x", "title": "WW kühl", "watcher_id": "vitocal_health"}]
    facts = build_ai_judge_facts(warn, runtime=rt, event_log=[], now_local=datetime.now(tz), baseline_context={"a": 1})
    assert facts["verlauf_7_tage"]["pushes_gleicher_waechter"] == 1 and facts["normalwerte"] == {"a": 1}

    fp = finding_fingerprint(warn)
    rt["ai_judgments"] = [{"fingerprint": fp, "verdict": "push", "ts": datetime.now(tz).isoformat()}]
    assert cached_verdict(rt, fp, datetime.now(tz).timestamp())["verdict"] == "push"
    assert cached_verdict(rt, fp, datetime.now(tz).timestamp() + 7 * 3600) is None

    cfg = sanitize_caretaker_config({"ai_judge_model": "evil-model", "ai_judge_daily_limit": 9999, "ai_judge_mode": "live"})
    assert cfg["ai_judge_model"] == "gemini-3.5-flash-lite"
    assert cfg["ai_judge_daily_limit"] == 200 and cfg["ai_judge_mode"] == "shadow"
    assert default_caretaker_config()["ai_judge_enabled"] is True


@pytest.mark.asyncio
async def test_caretaker_v129_ai_shadow_never_blocks_push(tmp_path: Path) -> None:
    from app.caretaker import CaretakerEngine

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    pushed: list[dict] = []

    class _FakeHa:
        enabled = True
        token = None

        async def call_service(self, session, domain, service, payload, timeout=8.0):
            pushed.append(payload)
            return True

    async def _ctrl(dev, req):
        return dev

    engine = CaretakerEngine(
        store_path=tmp_path / "ct.json", device_store=store, ha_client=_FakeHa(), control_device_fn=_ctrl,
        gemini_api_key="k",
    )
    engine._panel_slug = "x_offline_home"
    finding = {"id": "vitocal_cop", "watcher_id": "vitocal_cop", "severity": "warning", "title": "COP niedrig",
               "message": "1,6", "notify_mode": "push", "cooldown_min": 60}
    calls = {"n": 0}

    async def _fake_gemini(payload, **kw):
        calls["n"] += 1
        return {"candidates": [{"content": {"parts": [{"text": '{"verdict":"digest_only","confidence":0.8,"reason":"leicht"}'}]}}]}

    with patch("app.caretaker._gemini_generate_content", side_effect=_fake_gemini), \
         patch.object(CaretakerEngine, "resolve_panel_slug", AsyncMock(return_value=None)):
        async with aiohttp.ClientSession() as sess:
            await engine._dispatch_notifications(sess, {"findings": [finding], "in_quiet_hours": False})
        assert len(pushed) == 1  # push went out regardless of the AI (shadow)
        await asyncio.gather(*list(engine._ai_tasks))
        rt = engine.persistence.runtime
        assert rt["ai_judgments"][0]["verdict"] == "digest_only"
        assert rt["push_log"][0]["ai"]["verdict"] == "digest_only"
        assert any(e["kind"] == "ai" for e in engine.persistence.event_log)
        # Cached: second judgment within 6 h makes no new API call
        rec = await engine.judge_finding_ai(finding)
        assert rec["cached"] and calls["n"] == 1
        # Critical findings are never judged
        crit = await engine.judge_finding_ai({**finding, "severity": "critical"}, force=True)
        assert crit["verdict"] is None and calls["n"] == 1

    # Fail-safe: AI offline → error recorded, no verdict
    with patch("app.caretaker._gemini_generate_content", AsyncMock(return_value=None)):
        rec = await engine.judge_finding_ai(finding, force=True)
        assert rec["verdict"] is None and "Algorithmus" in rec["error"]

    # Daily limit
    engine.persistence.config["ai_judge_daily_limit"] = 0
    rec = await engine.judge_finding_ai(finding, force=True)
    assert "Tageslimit" in rec["error"]

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in ("renderCaretakerAiJudgeSection", "ai-judge-test", "ai_judge_model", "renderCaretakerAiBadge"):
        assert token in app_js


def test_caretaker_v1291_pv_day_kwh_and_symo_overnight_stale() -> None:
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    from app.caretaker import (
        HA_BYD_CHARGE_DAY_ENTITY,
        HA_BYD_DISCHARGE_DAY_ENTITY,
        HA_PV_DAY_ENTITY,
        _build_deterministic_report,
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
        is_before_today_sunrise,
        resolve_pv_day_kwh,
    )
    from app.controllers import sanitize_fronius_day_kwh

    tz = ZoneInfo("Europe/Berlin")
    symo = Device(
        id="symo-1",
        ip="192.168.178.62",
        type="fronius",
        name="Fronius Symo 12.5-3-m",
        visible=True,
        online=True,
        power_w=0.0,
        extra={"pv_w": 0.0, "day_kwh": 3.24},
    )
    gen24 = Device(
        id="gen24-1",
        ip="192.168.178.67",
        type="fronius",
        name="Fronius Gen 24",
        visible=True,
        online=True,
        power_w=0.0,
        extra={"pv_w": 0.0, "battery_soc": 69, "byd": {"error_number": 0, "towers": [{"tower": 1, "cell_delta_mv": 10}]}},
    )
    devices = [gen24, symo]

    t_0615 = datetime(2026, 12, 15, 6, 15, tzinfo=tz)
    t_2000 = datetime(2026, 12, 15, 20, 0, tzinfo=tz)
    sun_pre_dawn = {
        "entity_id": "sun.sun",
        "state": "below_horizon",
        "attributes": {"elevation": -14.2, "next_rising": "2026-12-15T07:02:33+00:00"},
    }
    sun_evening = {
        "entity_id": "sun.sun",
        "state": "below_horizon",
        "attributes": {"elevation": -28.0, "next_rising": "2026-12-16T07:03:10+00:00"},
    }

    assert is_before_today_sunrise(t_0615, {"sun.sun": sun_pre_dawn}) is True
    assert is_before_today_sunrise(t_2000, {"sun.sun": sun_evening}) is False
    assert is_before_today_sunrise(t_0615, {}) is False

    # 1) resolve_pv_day_kwh prefers HA combined PV utility meter (even when Symo stale == 3.24 or GEN24 day_kwh == None)
    assert resolve_pv_day_kwh(
        devices,
        {HA_PV_DAY_ENTITY: {"entity_id": HA_PV_DAY_ENTITY, "state": "0", "attributes": {"unit_of_measurement": "kWh"}}, "sun.sun": sun_pre_dawn},
        t_0615,
    ) == 0.0
    assert resolve_pv_day_kwh(
        devices,
        {HA_PV_DAY_ENTITY: {"entity_id": HA_PV_DAY_ENTITY, "state": "5.62", "attributes": {"unit_of_measurement": "kWh"}}, "sun.sun": sun_evening},
        t_2000,
    ) == 5.6
    # Wh conversion
    assert resolve_pv_day_kwh(
        devices,
        {HA_PV_DAY_ENTITY: {"entity_id": HA_PV_DAY_ENTITY, "state": "2450", "attributes": {"unit_of_measurement": "Wh"}}},
        t_2000,
    ) == 2.5

    # Without HA PV meter: sun.sun pre-dawn + 0 W suppresses stale 3.24 -> 0.0
    assert resolve_pv_day_kwh(devices, {"sun.sun": sun_pre_dawn}, t_0615) == 0.0
    # After sunset (next_rising is tomorrow): keeps 3.2!
    assert resolve_pv_day_kwh(devices, {"sun.sun": sun_evening}, t_2000) == 3.2
    # Completely offline (no HA sensors at all): falls back to sum(day_kwh)
    assert resolve_pv_day_kwh(devices, {}, t_0615) == 3.2

    # 2) evaluate_caretaker_snapshot + _build_deterministic_report at 06:15
    ha_0615 = {
        "sun.sun": sun_pre_dawn,
        HA_PV_DAY_ENTITY: {"entity_id": HA_PV_DAY_ENTITY, "state": "0", "attributes": {"unit_of_measurement": "kWh"}},
        HA_BYD_DISCHARGE_DAY_ENTITY: {"entity_id": HA_BYD_DISCHARGE_DAY_ENTITY, "state": "2.4"},
        HA_BYD_CHARGE_DAY_ENTITY: {"entity_id": HA_BYD_CHARGE_DAY_ENTITY, "state": "0"},
    }
    cfg = default_caretaker_config()
    rt = default_caretaker_runtime()
    eval_res = evaluate_caretaker_snapshot(
        config=cfg, runtime_state=rt, devices=devices, ha_states=ha_0615, now_utc=t_0615.astimezone(timezone.utc)
    )
    pv_f = next(f for f in eval_res["findings"] if f["watcher_id"] == "pv_inverter_health")
    assert pv_f["severity"] == "ok"
    assert "3.2" not in pv_f["message"]
    assert "0,0 kWh" in pv_f["message"] and "Nacht/Standby" in pv_f["message"]

    rep = _build_deterministic_report(
        now_local=t_0615,
        eval_res=eval_res,
        devices=devices,
        ha_states=ha_0615,
        recordings_today=0,
        events_today=[],
    )
    assert rep["kpis"]["pv_day_kwh"] == 0.0
    assert rep["kpis"]["byd_discharge_day_kwh"] == 2.4
    assert rep["kpis"]["byd_charge_day_kwh"] == 0.0
    assert "3.2 kWh" not in rep["text"] and "3,2 kWh" not in rep["text"]
    assert "2.4 kWh entladen" in rep["text"]

    # 3) sanitize_fronius_day_kwh: midnight rollover, startup race & evening preservation
    tracker: dict[str, dict] = {}
    # Day 1 evening -> 3.24 preserved
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=datetime(2026, 12, 14, 23, 55, tzinfo=tz), tracker=tracker, ha_states={}) == 3.24
    # Midnight rollover 00:05 with pv_w=0 -> stale 3.24 suppressed -> 0.0
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=datetime(2026, 12, 15, 0, 5, tzinfo=tz), tracker=tracker, ha_states={}) == 0.0
    # 09:00 overcast, still hasn't reset -> stays 0.0
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=datetime(2026, 12, 15, 9, 0, tzinfo=tz), tracker=tracker, ha_states={}) == 0.0
    # Symo wakes up and resets to 0.0 -> reset_seen = True
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=0.0, pv_w=120.0, now_local=datetime(2026, 12, 15, 9, 5, tzinfo=tz), tracker=tracker, ha_states={}) == 0.0
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=0.45, pv_w=350.0, now_local=datetime(2026, 12, 15, 9, 30, tzinfo=tz), tracker=tracker, ha_states={}) == 0.45

    # Alternative reset: Symo jumps directly from stale 3.24 to new lower yield 0.12
    tracker_drop: dict[str, dict] = {}
    sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=datetime(2026, 12, 14, 23, 59, tzinfo=tz), tracker=tracker_drop, ha_states={})
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=datetime(2026, 12, 15, 6, 15, tzinfo=tz), tracker=tracker_drop, ha_states={}) == 0.0
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=0.12, pv_w=150.0, now_local=datetime(2026, 12, 15, 8, 20, tzinfo=tz), tracker=tracker_drop, ha_states={}) == 0.12

    # Startup race: boot at 06:15 before _last_ha_states arrives, then sun.sun arrives on poll 2 -> retroactively 0.0
    tracker_race: dict[str, dict] = {}
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=t_0615, tracker=tracker_race, ha_states={}) == 3.24
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=t_0615, tracker=tracker_race, ha_states={"sun.sun": sun_pre_dawn}) == 0.0
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=datetime(2026, 12, 15, 6, 16, tzinfo=tz), tracker=tracker_race, ha_states={"sun.sun": sun_pre_dawn}) == 0.0

    # Evening restart at 20:00 with sun.sun next_rising tomorrow -> preserves today's 3.24!
    tracker_eve: dict[str, dict] = {}
    assert sanitize_fronius_day_kwh("symo-1", raw_day_kwh=3.24, pv_w=0.0, now_local=t_2000, tracker=tracker_eve, ha_states={"sun.sun": sun_evening}) == 3.24

    app_js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "byd_discharge_day_kwh" in app_js


@pytest.mark.asyncio
async def test_caretaker_v1292_sleeping_symo_day_kwh_cleared(tmp_path: Path) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.caretaker import is_timestamp_before_today, resolve_pv_day_kwh
    from app.controllers import ClientWSManager, DeviceControllerManager, sanitize_fronius_day_kwh

    tz = ZoneInfo("Europe/Berlin")
    t_0615 = datetime(2026, 12, 15, 6, 15, tzinfo=tz)

    assert is_timestamp_before_today("2026-12-14T15:01:30+00:00", t_0615) is True
    assert is_timestamp_before_today("2026-12-15T05:39:07+00:00", t_0615) is False
    assert is_timestamp_before_today(None, t_0615) is False

    # resolve_pv_day_kwh offline ignores sleeping Symo with yesterday's last_seen
    symo = Device(
        id="symo-1",
        ip="192.168.178.62",
        type="fronius",
        name="Fronius Symo 12.5-3-m",
        visible=True,
        online=True,
        last_seen="2026-12-14T15:01:30+00:00",
        power_w=0.0,
        extra={"pv_w": 0.0, "day_kwh": 3.24},
    )
    assert resolve_pv_day_kwh([symo], {}, t_0615) == 0.0

    # DeviceControllerManager._clear_stale_sleeping_fronius_day_kwh clears persisted day_kwh
    # without altering last_seen / online and seeds _fronius_day_tracker against sunrise stale value
    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    await store.merge_scan_results([symo])
    saved_symo = await store.get_device("symo-1")
    assert saved_symo is not None
    saved_symo.last_seen = "2026-12-14T15:01:30+00:00"
    await store.update_runtime_state(
        "symo-1",
        online=True,
        power_w=0.0,
        extra={"day_kwh": 3.24, "pv_w": 0.0},
        persist=True,
    )
    # Restore yesterday's last_seen after update_runtime_state(online=True) stamped now
    async with store._lock:
        store._devices["symo-1"].last_seen = "2026-12-14T15:01:30+00:00"
        store._write_atomic_sync()

    mgr = DeviceControllerManager(
        store=store,
        ws_bridge=ClientWSManager(),
        ha_client=HomeAssistantClient(None),
        gen1_poll_interval=60,
        fronius_poll_interval=60,
    )
    cur_symo = await store.get_device("symo-1")
    assert cur_symo is not None
    await mgr._clear_stale_sleeping_fronius_day_kwh(cur_symo, now_local=t_0615)

    after = await store.get_device("symo-1")
    assert after is not None
    assert after.extra["day_kwh"] == 0.0
    assert after.online is True
    assert after.last_seen == "2026-12-14T15:01:30+00:00"

    # First wake-up poll returning stale 3.24 stays 0.0 because _fronius_day_tracker was seeded
    assert (
        sanitize_fronius_day_kwh(
            "symo-1",
            raw_day_kwh=3.24,
            pv_w=10.0,
            now_local=datetime(2026, 12, 15, 8, 5, tzinfo=tz),
            tracker=mgr._fronius_day_tracker,
            ha_states={},
        )
        == 0.0
    )


def test_caretaker_v1293_retention_stats_and_ga_footer_layout(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone

    from app.ai_judge import prune_ai_judgments, summarize_ai_judgments
    from app.caretaker import CaretakerStore, prune_event_log, prune_push_log

    now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    iso_ago = lambda **kw: (now - timedelta(**kw)).isoformat()

    # 1) AI judgments: 14 d normal, 24 h test runs, and test runs excluded from 7-day week_counts
    ai_items = [
        {"id": "t_new", "watcher_id": "ai_judge_test", "verdict": "push", "ts": iso_ago(hours=2)},
        {"id": "t_old", "watcher_id": "ai_judge_test", "verdict": "push", "ts": iso_ago(hours=25)},
        {"id": "r_3d", "watcher_id": "vitocal_cop", "verdict": "digest_only", "ts": iso_ago(days=3)},
        {"id": "r_10d", "watcher_id": "vitocal_cop", "verdict": "known_pattern", "ts": iso_ago(days=10)},
        {"id": "r_15d", "watcher_id": "vitocal_cop", "verdict": "push", "ts": iso_ago(days=15)},
    ]
    pruned_ai = prune_ai_judgments(ai_items, now_ts=now_ts)
    assert [x["id"] for x in pruned_ai] == ["t_new", "r_3d", "r_10d"]

    summary = summarize_ai_judgments({"ai_judgments": ai_items}, "2026-12-15", now_ts=now_ts)
    assert [x["id"] for x in summary["items"]] == ["t_new", "r_3d", "r_10d"]
    # Only r_3d counts in 7-day stats (t_new is synthetic test, r_10d is > 7 d)
    assert summary["week_counts"] == {"push": 0, "digest_only": 1, "known_pattern": 0}

    # 2) Push log: 14 d normal, 24 h test_push
    pushes = [
        {"id": "pt_new", "watcher_id": "test_push", "ts": iso_ago(hours=4)},
        {"id": "pt_old", "watcher_id": "test_push", "ts": iso_ago(hours=30)},
        {"id": "pr_5d", "watcher_id": "vitocal_health", "ts": iso_ago(days=5)},
        {"id": "pr_16d", "watcher_id": "vitocal_health", "ts": iso_ago(days=16)},
    ]
    assert [p["id"] for p in prune_push_log(pushes, now_ts=now_ts)] == ["pt_new", "pr_5d"]

    # 3) Event log: 14 d normal, 24 h test events
    events = [
        {"kind": "notify", "title": "Test-Push gesendet", "message": "1 Ziel", "ts": iso_ago(hours=3)},
        {"kind": "notify", "title": "Test-Push gesendet", "message": "1 Ziel", "ts": iso_ago(hours=26)},
        {"kind": "ai", "title": "KI (Schatten): Push sinnvoll", "message": "Testmeldung: WW 38 °C", "ts": iso_ago(hours=28)},
        {"kind": "report", "title": "Tagesbericht erstellt", "message": "Stand ok", "ts": iso_ago(days=6)},
        {"kind": "report", "title": "Tagesbericht erstellt", "message": "Alt", "ts": iso_ago(days=15)},
    ]
    pruned_ev = prune_event_log(events, now_ts=now_ts)
    assert len(pruned_ev) == 2
    assert pruned_ev[0]["title"] == "Test-Push gesendet"
    assert pruned_ev[1]["message"] == "Stand ok"

    # 4) CaretakerStore prunes expired entries automatically on load
    store_path = tmp_path / "caretaker.json"
    old_ts = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
    fresh_ts = datetime.now(timezone.utc).isoformat()
    store_path.write_text(
        json.dumps(
            {
                "config": {},
                "runtime": {
                    "push_log": [
                        {"id": "fresh", "watcher_id": "vitocal_cop", "ts": fresh_ts},
                        {"id": "expired", "watcher_id": "vitocal_cop", "ts": old_ts},
                    ],
                    "ai_judgments": [
                        {"id": "ai_ok", "watcher_id": "vitocal_cop", "verdict": "push", "ts": fresh_ts},
                        {"id": "ai_old", "watcher_id": "vitocal_cop", "verdict": "push", "ts": old_ts},
                    ],
                },
                "event_log": [
                    {"kind": "info", "title": "Neu", "message": "ok", "ts": fresh_ts},
                    {"kind": "info", "title": "Alt", "message": "weg", "ts": old_ts},
                ],
                "daily_reports": [],
            }
        ),
        encoding="utf-8",
    )
    loaded = CaretakerStore(store_path)
    assert [p["id"] for p in loaded.runtime["push_log"]] == ["fresh"]
    assert [j["id"] for j in loaded.runtime["ai_judgments"]] == ["ai_ok"]
    assert [e["title"] for e in loaded.event_log] == ["Neu"]

    # 5) Static checks: fixed GA modal footer (no sticky) + compact Berichte log archive
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")

    assert 'id="ga-modal-body"></div>' in index_html
    assert index_html.index('id="ga-modal-body"') < index_html.index('id="ga-footer"')
    ga_footer_css = styles_css[styles_css.index(".ga-footer {") : styles_css.index(".ga-footer-status {")]
    assert "position: sticky" not in ga_footer_css
    assert ".ga-sheet {" in styles_css and "overflow: hidden;" in styles_css[styles_css.index(".ga-sheet {") : styles_css.index(".ga-modal-body {")]
    assert "renderCaretakerCollapsibleLog" in app_js
    assert "Ältere anzeigen (" in app_js
    assert "letzte 7 Tage (ohne Tests)" in app_js


def test_help_registry_version_and_completeness() -> None:
    """Guard test: enforces that Help Registry, UI modals, config.yaml and docs stay in sync."""
    import re
    from app import __version__
    from app.help_registry import (
        DEVICE_HELP,
        HELP_VERSION,
        MODAL_HELP,
        REQUIRED_DEVICE_HELP_KEYS,
        REQUIRED_MODAL_HELP_KEYS,
        build_ai_help_index,
        build_help_payload,
    )

    addon_dir = Path(__file__).resolve().parents[1]
    repo_root = addon_dir.parent
    cfg_text = (addon_dir / "config.yaml").read_text(encoding="utf-8")
    m = re.search(r'^version:\s*"([^"]+)"', cfg_text, re.MULTILINE)
    assert m is not None
    assert m.group(1) == __version__ == HELP_VERSION

    payload = build_help_payload()
    assert payload["version"] == __version__
    for key in REQUIRED_MODAL_HELP_KEYS:
        assert key in MODAL_HELP, f"Fehlende Modal-Hilfe: {key}"
        entry = MODAL_HELP[key]
        assert entry.get("title") and entry.get("intro") and entry.get("blocks")
        assert entry.get("keywords"), f"Fehlende Keywords für Modal-Hilfe: {key}"

    for key in REQUIRED_DEVICE_HELP_KEYS:
        assert key in DEVICE_HELP, f"Fehlende Geräte-Hilfe: {key}"
        entry = DEVICE_HELP[key]
        assert entry.get("title") and entry.get("intro") and entry.get("blocks")
        assert entry.get("keywords"), f"Fehlende Keywords für Geräte-Hilfe: {key}"

    ai_index = build_ai_help_index()
    assert f"Stand v{__version__}" in ai_index
    assert "BLU Garage" in ai_index
    assert "Home Assistant Server" in ai_index

    # Verify every modal in index.html has a standardized ? help button and panel
    index_html = (addon_dir / "app" / "static" / "index.html").read_text(encoding="utf-8")
    for btn_id in (
        "voice-help-btn",
        "edit-help-btn",
        "camera-help-btn",
        "recordings-help-btn",
        "detail-help-btn",
        "shelly-fw-help-btn",
        "ga-help-btn",
        "caretaker-help-btn",
        "app-help-open-btn",
    ):
        assert f'id="{btn_id}"' in index_html, f"Hilfe-Button fehlt in index.html: {btn_id}"

    assert (repo_root / "AGENTS.md").is_file()
    docs_text = (addon_dir / "DOCS.md").read_text(encoding="utf-8")
    assert "Smartphone-Hausmeister" in docs_text
    assert "gemini_model" in docs_text


def test_voice_ai_knows_new_sensors_and_app_help() -> None:
    """Guard test: Offline Home AI answers help questions and new device statuses accurately."""
    from app.voice import _GEMINI_EXTRA_KEYS, parse_voice_command_offline

    for required_key in (
        "door_open",
        "door_sensor_present",
        "cpu_percent",
        "memory_percent",
        "updates_count",
        "ok_count",
        "alarm_count",
        "overall_severity",
        "summary",
    ):
        assert required_key in _GEMINI_EXTRA_KEYS

    devices = [
        Device(
            id="garage_1",
            ip="192.168.178.51",
            type="shelly_gen2",
            name="Garagentor 1",
            room="Garage",
            visible=True,
            online=True,
            extra={"door_sensor_present": True, "door_open": False},
        ),
        Device(
            id="garage_2",
            ip="192.168.178.52",
            type="shelly_gen2",
            name="Garagentor2",
            room="Garage",
            visible=True,
            online=True,
            extra={"door_sensor_present": True, "door_open": True},
        ),
        Device(
            id="ha_smoke:all",
            ip="127.0.0.1",
            type="ha_smoke",
            name="Rauchmelder",
            room="Sicherheit",
            visible=True,
            online=True,
            extra={"total_count": 6, "ok_count": 6, "alarm_count": 0, "offline_count": 0},
        ),
        Device(
            id="ha_system:home_assistant",
            ip="127.0.0.1",
            type="ha_system",
            name="Home Assistant",
            room="Heizungskeller",
            visible=True,
            online=True,
            extra={
                "version": "2026.12.2",
                "cpu_percent": 12.0,
                "memory_percent": 41.0,
                "cpu_temp_c": 48.5,
                "updates_count": 0,
                "unavailable_count": 0,
            },
        ),
        Device(
            id="ha_caretaker:main",
            ip="127.0.0.1",
            type="ha_caretaker",
            name="Hausmeister",
            room="System",
            visible=True,
            online=True,
            extra={"enabled": True, "overall_severity": "ok", "summary": "Alles unauffällig"},
        ),
    ]

    # 1) App-Hilfe offline
    help_plan = parse_voice_command_offline("Wie funktioniert die Garagentor-Automatik?", devices)
    assert help_plan.intent == "query"
    assert "BLU Garage" in help_plan.reply or "Garagentor" in help_plan.reply

    # 2) Garagentor-Statusabfrage vs. Öffnen-Befehl
    q_garage = parse_voice_command_offline("Sind die Garagentore geschlossen?", devices)
    assert q_garage.intent == "query"
    assert "geschlossen" in q_garage.reply and "OFFEN" in q_garage.reply

    cmd_garage = parse_voice_command_offline("Öffne Garagentor 1", devices)
    assert cmd_garage.intent == "switch"
    assert len(cmd_garage.actions) == 1 and cmd_garage.actions[0].device_id == "garage_1"

    # 3) Rauchmelder, Home Assistant & Hausmeister
    assert "6 von 6 OK" in parse_voice_command_offline("Wie geht es den Rauchmeldern?", devices).reply
    assert "2026.12.2" in parse_voice_command_offline("Wie ist der Status von Home Assistant?", devices).reply
    assert "Alles unauffällig" in parse_voice_command_offline("Was meldet der Hausmeister?", devices).reply


@pytest.mark.asyncio
async def test_recorder_dynamic_extension_and_garage_door_motion_upgrade(tmp_path: Path) -> None:
    """v1.33.0: Active garage_door clip extends on BLU Garage motion (+20s, cap 60s) and upgrades label."""
    from typing import Any

    from app.controllers import ClientWSManager
    from app.recorder import (
        RECORDING_EXTENSION_SECONDS,
        RECORDING_MAX_DURATION_SECONDS,
        TRIGGER_LABELS,
        CameraRecorder,
    )

    assert TRIGGER_LABELS["garage_door_motion"] == "Tor + Bewegung"

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    await store.merge_scan_results(
        [
            Device(
                id="camera.garage_garage_camera",
                ip="127.0.0.1",
                type="ha_camera",
                name="Garage Camera",
                room="Garage",
                ha_entity_id="camera.garage_garage_camera",
                visible=True,
                online=True,
            )
        ]
    )

    rec = CameraRecorder(
        recordings_dir=tmp_path / "recordings",
        token="test-token",
        api_base="http://supervisor/core/api",
        store=store,
        ws_bridge=ClientWSManager(),
        enabled=True,
        duration_seconds=25,
        cooldown_seconds=30,
    )

    started_evt = asyncio.Event()
    release_evt = asyncio.Event()
    captured_sessions: list[Any] = []

    async def fake_record_webrtc_clip(*, camera_id: str, output_path: Path, duration_seconds: int, session: Any = None) -> bool:
        captured_sessions.append(session)
        output_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"X" * 6000)
        started_evt.set()
        await release_evt.wait()
        return True

    rec._record_webrtc_clip = fake_record_webrtc_clip  # type: ignore[method-assign]

    # 1) Garage door opens -> starts garage_door clip
    ok_door = await rec.on_ha_event(
        "state_changed",
        {
            "entity_id": "binary_sensor.garagentor_1_kontakt",
            "old_state": {"state": "off"},
            "new_state": {"state": "on"},
        },
    )
    assert ok_door is True
    await asyncio.wait_for(started_evt.wait(), timeout=2.0)
    session = captured_sessions[0]
    assert session.trigger == "garage_door"
    initial_deadline = session.deadline_mono

    # 2) BLU Garage fires at t+18s -> extends deadline by +20s (capped at 60s) and upgrades trigger
    later = session.started_mono + 18.0
    extended = rec._extend_active_recording(
        "camera.garage_garage_camera",
        trigger="blu_motion",
        now_mono=later,
    )
    assert extended is True
    assert session.trigger == "garage_door_motion"
    assert session.extended_count == 1
    assert session.deadline_mono == min(session.max_deadline_mono, later + RECORDING_EXTENSION_SECONDS)
    assert session.deadline_mono > initial_deadline

    # 3) Repeated BLU motion near cap cannot exceed 60s max duration
    very_late = session.started_mono + 55.0
    rec._extend_active_recording(
        "camera.garage_garage_camera",
        trigger="blu_motion",
        now_mono=very_late,
    )
    assert session.deadline_mono == session.started_mono + RECORDING_MAX_DURATION_SECONDS

    # 4) Release clip -> saved filename uses upgraded garage_door_motion trigger
    release_evt.set()
    await asyncio.gather(*list(rec._tasks))
    files = list((tmp_path / "recordings").glob("*.mp4"))
    assert len(files) == 1
    assert files[0].name.endswith("__garage_door_motion.mp4")


@pytest.mark.asyncio
async def test_recorder_blu_motion_bypasses_garage_door_cooldown(tmp_path: Path) -> None:
    """v1.33.0: BLU Garage immediately starts after an empty garage_door clip even within 30s cooldown."""
    from typing import Any

    from app.controllers import ClientWSManager
    from app.recorder import CameraRecorder

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    await store.merge_scan_results(
        [
            Device(
                id="camera.garage_garage_camera",
                ip="127.0.0.1",
                type="ha_camera",
                name="Garage Camera",
                room="Garage",
                ha_entity_id="camera.garage_garage_camera",
                visible=True,
                online=True,
            )
        ]
    )

    rec = CameraRecorder(
        recordings_dir=tmp_path / "recordings",
        token="test-token",
        api_base="http://supervisor/core/api",
        store=store,
        ws_bridge=ClientWSManager(),
        enabled=True,
        duration_seconds=25,
        cooldown_seconds=30,
    )

    async def fast_clip(*, camera_id: str, output_path: Path, duration_seconds: int, session: Any = None) -> bool:
        output_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"Y" * 6000)
        return True

    rec._record_webrtc_clip = fast_clip  # type: ignore[method-assign]

    # 1) Empty garage_door clip completes immediately (no motion during clip)
    assert await rec.on_ha_event(
        "state_changed",
        {
            "entity_id": "binary_sensor.garagentor_1_kontakt",
            "old_state": {"state": "off"},
            "new_state": {"state": "on"},
        },
    )
    await asyncio.gather(*list(rec._tasks))

    # 2) Second garage_door within 30s cooldown IS still blocked
    assert not await rec.on_ha_event(
        "state_changed",
        {
            "entity_id": "binary_sensor.garagentor_2_kontakt",
            "old_state": {"state": "off"},
            "new_state": {"state": "on"},
        },
    )

    # 3) BLU Garage within 30s after empty garage_door bypasses cooldown and starts immediately
    assert await rec.on_ha_event(
        "state_changed",
        {
            "entity_id": "binary_sensor.bthome_sensor_2019_bewegung",
            "old_state": {"state": "off"},
            "new_state": {"state": "on"},
        },
    )
    await asyncio.gather(*list(rec._tasks))

    # 4) Second BLU Garage immediately after a blu_motion clip IS blocked by regular cooldown
    assert not await rec.on_ha_event(
        "state_changed",
        {
            "entity_id": "binary_sensor.bthome_sensor_2019_bewegung",
            "old_state": {"state": "off"},
            "new_state": {"state": "on"},
        },
    )


@pytest.mark.asyncio
async def test_recorder_blu_motion_extended_by_garage_door(tmp_path: Path) -> None:
    """v1.33.0: Opening garage door during an active blu_motion clip extends and upgrades to garage_door_motion."""
    from typing import Any

    from app.controllers import ClientWSManager
    from app.recorder import CameraRecorder

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    await store.merge_scan_results(
        [
            Device(
                id="camera.garage_garage_camera",
                ip="127.0.0.1",
                type="ha_camera",
                name="Garage Camera",
                room="Garage",
                ha_entity_id="camera.garage_garage_camera",
                visible=True,
                online=True,
            )
        ]
    )

    rec = CameraRecorder(
        recordings_dir=tmp_path / "recordings",
        token="test-token",
        api_base="http://supervisor/core/api",
        store=store,
        ws_bridge=ClientWSManager(),
        enabled=True,
        duration_seconds=25,
        cooldown_seconds=30,
    )

    started_evt = asyncio.Event()
    release_evt = asyncio.Event()
    sessions: list[Any] = []

    async def fake_clip(*, camera_id: str, output_path: Path, duration_seconds: int, session: Any = None) -> bool:
        sessions.append(session)
        output_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"Z" * 6000)
        started_evt.set()
        await release_evt.wait()
        return True

    rec._record_webrtc_clip = fake_clip  # type: ignore[method-assign]

    assert await rec.on_ha_event(
        "state_changed",
        {
            "entity_id": "binary_sensor.bthome_sensor_2019_bewegung",
            "old_state": {"state": "off"},
            "new_state": {"state": "on"},
        },
    )
    await asyncio.wait_for(started_evt.wait(), timeout=2.0)
    assert sessions[0].trigger == "blu_motion"

    # Garage door opens during active blu_motion clip -> upgrades to garage_door_motion
    assert await rec.on_ha_event(
        "state_changed",
        {
            "entity_id": "binary_sensor.garagentor_1_kontakt",
            "old_state": {"state": "off"},
            "new_state": {"state": "on"},
        },
    )
    assert sessions[0].trigger == "garage_door_motion"

    release_evt.set()
    await asyncio.gather(*list(rec._tasks))
    files = list((tmp_path / "recordings").glob("*.mp4"))
    assert len(files) == 1
    assert files[0].name.endswith("__garage_door_motion.mp4")


@pytest.mark.asyncio
async def test_caretaker_ignores_empty_garage_door_clip_and_aborts_close_on_blu_motion(tmp_path: Path) -> None:
    """v1.33.0: Caretaker ignores empty garage_door clips as motion and aborts auto-close on BLU Garage activity."""
    from datetime import datetime, timezone
    from typing import Any

    from app.caretaker import CaretakerEngine

    store = DeviceStore(tmp_path / "devices.json")
    store.load_sync()
    door_dev = Device(
        id="garage_door_1",
        ip="192.168.178.51",
        type="shelly_gen2",
        name="Garagentor 1",
        room="Garage",
        visible=True,
        online=True,
        extra={"door_sensor_present": True, "door_open": True},
    )
    await store.merge_scan_results([door_dev])

    controlled: list[tuple[str, Any]] = []

    async def fake_control(dev: Device, req: Any) -> Device:
        controlled.append((dev.id, req))
        return dev

    class DummyHAClient:
        enabled = True

        async def _request(self, session: Any, method: str, path: str, timeout: float = 4.0) -> tuple[int, dict[str, Any]]:
            if path.endswith("binary_sensor.bthome_sensor_2019_bewegung"):
                return 200, {
                    "state": "on",
                    "last_changed": "2026-12-15T18:10:05+00:00",
                }
            if path.endswith("event.garage_garage_camera_bewegung"):
                return 200, {"state": "2026-12-15T17:40:00+00:00"}
            return 404, {}

    engine = CaretakerEngine(
        store_path=tmp_path / "caretaker.json",
        device_store=store,
        ha_client=DummyHAClient(),
        control_device_fn=fake_control,
    )

    # 1) _get_last_garage_recording_ts ignores pure garage_door clips, counts blu_motion & garage_door_motion
    class DummyRecorder:
        def list_recordings(self) -> list[dict[str, Any]]:
            return [
                {
                    "camera_id": "camera.garage_garage_camera",
                    "trigger": "garage_door",
                    "created_at": "2026-12-15T18:05:00+00:00",
                },
                {
                    "camera_id": "camera.garage_garage_camera",
                    "trigger": "garage_door_motion",
                    "created_at": "2026-12-15T17:50:00+00:00",
                },
            ]

    engine.recorder = DummyRecorder()
    last_ts = await engine._get_last_garage_recording_ts()
    assert last_ts == datetime(2026, 12, 15, 17, 50, 0, tzinfo=timezone.utc).timestamp()

    # 2) _safe_close_garage_door aborts when BLU Garage switches to "on" during TTS pre-warning
    pushes: list[dict[str, Any]] = []

    async def fake_push(session: Any, **kwargs: Any) -> None:
        pushes.append(kwargs)

    engine.send_push = fake_push  # type: ignore[method-assign]

    ha_states = {
        "event.garage_garage_camera_bewegung": {"state": "2026-12-15T17:40:00+00:00"},
        "binary_sensor.bthome_sensor_2019_bewegung": {
            "state": "off",
            "last_changed": "2026-12-15T17:40:00+00:00",
        },
    }
    await engine._safe_close_garage_door(
        session=None,  # type: ignore[arg-type]
        door_dev=door_dev,
        ha_states=ha_states,
        ga_cfg={
            "tts_enabled": False,
            "motion_entity_id": "binary_sensor.bthome_sensor_2019_bewegung",
        },
    )
    assert controlled == []
    assert any("BLU Garage" in str(p.get("message") or "") for p in pushes)


# ---------------------------------------------------------------------------------------
# v1.34.0 – Wetter- & jahreszeitabhängige Notstrom-Prozedur + Neu-gefunden-Fix
# ---------------------------------------------------------------------------------------


def test_notstrom_state_machine_full_lifecycle() -> None:
    """v1.34.0: NORMAL -> UMSCHALTUNG -> NOTSTROM_AKTIV -> RUECKKEHR_HYSTERESE -> WIEDERHERSTELLUNG -> NORMAL."""
    from datetime import datetime, timedelta, timezone
    from app.notstrom import (
        HA_BYD_SOC_ENTITY,
        HA_GEN24_BACKUP_ENTITY,
        HA_SM_GRID_FREQ_ENTITY,
        HA_SM_GRID_POWER_ENTITY,
        HA_SM_HEAT_POWER_ENTITY,
        HA_VITOCAL_CLIMATE_ENTITY,
        HA_VITOCAL_MODE_ENTITY,
        HA_VITOCAL_OUTDOOR_ENTITY,
        HA_VITOCAL_WW_MODE_ENTITY,
        default_notstrom_config,
        default_notstrom_runtime,
        extract_notstrom_snapshot,
        step_notstrom_state_machine,
    )

    cfg = default_notstrom_config()
    rt = default_notstrom_runtime()
    t0 = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)

    def _step(cur_rt: dict, ha: dict, dt: datetime, energy: dict | None = None) -> dict:
        snap = extract_notstrom_snapshot(state_map=ha, energy=energy, now_local=dt)
        return step_notstrom_state_machine(
            cfg=cfg,
            rt_in=cur_rt,
            snapshot=snap,
            now_ts=dt.timestamp(),
            now_iso=dt.isoformat(timespec="seconds"),
        )

    base_ha: dict[str, dict] = {
        HA_GEN24_BACKUP_ENTITY: {"entity_id": HA_GEN24_BACKUP_ENTITY, "state": "off"},
        HA_SM_GRID_FREQ_ENTITY: {"entity_id": HA_SM_GRID_FREQ_ENTITY, "state": "50.0"},
        HA_SM_GRID_POWER_ENTITY: {"entity_id": HA_SM_GRID_POWER_ENTITY, "state": "450.0"},
        HA_SM_HEAT_POWER_ENTITY: {"entity_id": HA_SM_HEAT_POWER_ENTITY, "state": "-1200.0"},
        HA_BYD_SOC_ENTITY: {"entity_id": HA_BYD_SOC_ENTITY, "state": "45"},
        HA_VITOCAL_OUTDOOR_ENTITY: {"entity_id": HA_VITOCAL_OUTDOOR_ENTITY, "state": "2.0"},
        "sensor.energy_production_today_remaining": {"entity_id": "sensor.energy_production_today_remaining", "state": "1.5"},
        "sensor.energy_production_tomorrow": {"entity_id": "sensor.energy_production_tomorrow", "state": "2.0"},
        HA_VITOCAL_CLIMATE_ENTITY: {"entity_id": HA_VITOCAL_CLIMATE_ENTITY, "state": "auto", "attributes": {"preset_mode": "comfort"}},
        HA_VITOCAL_MODE_ENTITY: {"entity_id": HA_VITOCAL_MODE_ENTITY, "state": "heating"},
        HA_VITOCAL_WW_MODE_ENTITY: {"entity_id": HA_VITOCAL_WW_MODE_ENTITY, "state": "efficient"},
    }

    # 1) Normal grid -> stays NORMAL and normalizes negative Smart Meter Heizung via abs()
    snap0 = extract_notstrom_snapshot(state_map=base_ha, now_local=t0)
    assert snap0["vitocal_live_w"] == 1200.0
    r0 = _step(rt, base_ha, t0)
    assert r0["status"]["state"] == "NORMAL"
    assert r0["commands"] == []

    # 2) Grid drops to 0 Hz for > 30s without BackupMode yet -> UMSCHALTUNG
    ha_drop = dict(base_ha)
    ha_drop[HA_SM_GRID_FREQ_ENTITY] = {"entity_id": HA_SM_GRID_FREQ_ENTITY, "state": "0.0"}
    ha_drop[HA_SM_GRID_POWER_ENTITY] = {"entity_id": HA_SM_GRID_POWER_ENTITY, "state": "0.0"}
    r_drop1 = _step(r0["next_runtime"], ha_drop, t0 + timedelta(seconds=10))
    assert r_drop1["status"]["state"] == "NORMAL"
    r_drop2 = _step(r_drop1["next_runtime"], ha_drop, t0 + timedelta(seconds=50))
    assert r_drop2["status"]["state"] == "UMSCHALTUNG"

    # 3) GEN24 BackupMode ON + grid 0W/0Hz -> debounce 15s -> NOTSTROM_AKTIV (Stage 1)
    ha_bk = dict(ha_drop)
    ha_bk[HA_GEN24_BACKUP_ENTITY] = {"entity_id": HA_GEN24_BACKUP_ENTITY, "state": "on"}
    r_bk1 = _step(r_drop2["next_runtime"], ha_bk, t0 + timedelta(seconds=90))
    r_bk2 = _step(r_bk1["next_runtime"], ha_bk, t0 + timedelta(seconds=110))
    assert r_bk2["status"]["state"] == "NOTSTROM_AKTIV"
    assert r_bk2["status"]["stage"] == 1
    assert r_bk2["next_runtime"]["saved_vitocal"] == {
        "betriebsart": "heating",
        "preset_mode": "comfort",
        "ww_betriebsart": "efficient",
    }
    assert any(c["kind"] == "vitocal_preset" and c["preset_mode"] == "sleep" for c in r_bk2["commands"])
    assert any(c["kind"] == "vitocal_select" and c["entity_id"] == HA_VITOCAL_WW_MODE_ENTITY and c["option"] == "off" for c in r_bk2["commands"])

    # 4) Grid returns -> enters RUECKKEHR_HYSTERESE (waits 5 min = 300s)
    ha_ret = dict(base_ha)
    ha_ret[HA_VITOCAL_CLIMATE_ENTITY] = {"entity_id": HA_VITOCAL_CLIMATE_ENTITY, "state": "auto", "attributes": {"preset_mode": "sleep"}}
    ha_ret[HA_VITOCAL_WW_MODE_ENTITY] = {"entity_id": HA_VITOCAL_WW_MODE_ENTITY, "state": "off"}
    r_ret1 = _step(r_bk2["next_runtime"], ha_ret, t0 + timedelta(minutes=10))
    assert r_ret1["status"]["state"] == "RUECKKEHR_HYSTERESE"
    r_ret2 = _step(r_ret1["next_runtime"], ha_ret, t0 + timedelta(minutes=13))
    assert r_ret2["status"]["state"] == "RUECKKEHR_HYSTERESE"

    # 5) After 5 min stable grid -> WIEDERHERSTELLUNG sends restore commands
    r_rest = _step(r_ret2["next_runtime"], ha_ret, t0 + timedelta(minutes=16))
    assert r_rest["status"]["state"] == "WIEDERHERSTELLUNG"
    assert any(c["kind"] == "vitocal_preset" and c["preset_mode"] == "comfort" for c in r_rest["commands"])
    assert any(c["kind"] == "vitocal_select" and c["entity_id"] == HA_VITOCAL_WW_MODE_ENTITY and c["option"] == "efficient" for c in r_rest["commands"])

    # 6) Once Vitocal confirms original state -> NORMAL
    r_done = _step(r_rest["next_runtime"], base_ha, t0 + timedelta(minutes=16, seconds=30))
    assert r_done["status"]["state"] == "NORMAL"
    assert r_done["commands"] == []


def test_notstrom_weather_and_soc_stages_with_hysteresis() -> None:
    """v1.34.0: Stage 0 Heizstab-Komfort-Lock, Stage 1/2 triggers, and +10% SoC hysteresis."""
    from datetime import datetime, timedelta, timezone
    from app.notstrom import (
        HA_BYD_SOC_ENTITY,
        HA_GEN24_BACKUP_ENTITY,
        HA_SM_GRID_FREQ_ENTITY,
        HA_SM_GRID_POWER_ENTITY,
        HA_SM_HEAT_POWER_ENTITY,
        HA_VITOCAL_CLIMATE_ENTITY,
        HA_VITOCAL_MODE_ENTITY,
        HA_VITOCAL_OUTDOOR_ENTITY,
        HA_VITOCAL_WW_MODE_ENTITY,
        default_notstrom_config,
        default_notstrom_runtime,
        extract_notstrom_snapshot,
        step_notstrom_state_machine,
    )

    cfg = default_notstrom_config()
    rt = default_notstrom_runtime()
    rt["state"] = "NOTSTROM_AKTIV"
    rt["stage"] = 0
    t0 = datetime(2026, 7, 15, 11, 0, 0, tzinfo=timezone.utc)

    def _ha(soc: float, outdoor: float, fc: float, ww_mode: str = "efficient") -> dict[str, dict]:
        return {
            HA_GEN24_BACKUP_ENTITY: {"entity_id": HA_GEN24_BACKUP_ENTITY, "state": "on"},
            HA_SM_GRID_FREQ_ENTITY: {"entity_id": HA_SM_GRID_FREQ_ENTITY, "state": "0.0"},
            HA_SM_GRID_POWER_ENTITY: {"entity_id": HA_SM_GRID_POWER_ENTITY, "state": "0.0"},
            HA_SM_HEAT_POWER_ENTITY: {"entity_id": HA_SM_HEAT_POWER_ENTITY, "state": "-500.0"},
            HA_BYD_SOC_ENTITY: {"entity_id": HA_BYD_SOC_ENTITY, "state": str(soc)},
            HA_VITOCAL_OUTDOOR_ENTITY: {"entity_id": HA_VITOCAL_OUTDOOR_ENTITY, "state": str(outdoor)},
            "sensor.energy_production_today_remaining": {"entity_id": "sensor.energy_production_today_remaining", "state": str(fc)},
            "sensor.energy_production_tomorrow": {"entity_id": "sensor.energy_production_tomorrow", "state": str(fc)},
            HA_VITOCAL_CLIMATE_ENTITY: {"entity_id": HA_VITOCAL_CLIMATE_ENTITY, "state": "auto", "attributes": {"preset_mode": "comfort"}},
            HA_VITOCAL_MODE_ENTITY: {"entity_id": HA_VITOCAL_MODE_ENTITY, "state": "heating"},
            HA_VITOCAL_WW_MODE_ENTITY: {"entity_id": HA_VITOCAL_WW_MODE_ENTITY, "state": ww_mode},
        }

    # 1) Sunny summer (SoC 80%, PV 5000W) -> Stage 0, BUT DHW Komfort is downgraded to efficient (Heizstab lock!)
    snap_sun = extract_notstrom_snapshot(
        state_map=_ha(80, 22, 25, ww_mode="efficient_with_min_comfort"),
        energy={"pv_w": 5000, "battery_soc": 80, "backup_mode": True},
        now_local=t0,
    )
    r_sun = step_notstrom_state_machine(cfg=cfg, rt_in=rt, snapshot=snap_sun, now_ts=t0.timestamp(), now_iso=t0.isoformat())
    assert r_sun["status"]["stage"] == 0
    assert any(
        c["kind"] == "vitocal_select" and c["entity_id"] == HA_VITOCAL_WW_MODE_ENTITY and c["option"] == "efficient"
        for c in r_sun["commands"]
    )

    # 2) Frost night (SoC 45%, -5°C, low forecast 2 kWh) -> escalates immediately to Stage 2
    t1 = t0 + timedelta(minutes=1)
    snap_frost = extract_notstrom_snapshot(
        state_map=_ha(45, -5, 2),
        energy={"pv_w": 0, "battery_soc": 45, "backup_mode": True},
        now_local=t1,
    )
    r_frost = step_notstrom_state_machine(cfg=cfg, rt_in=r_sun["next_runtime"], snapshot=snap_frost, now_ts=t1.timestamp(), now_iso=t1.isoformat())
    assert r_frost["status"]["stage"] == 2
    assert any(c["kind"] == "vitocal_select" and c["entity_id"] == HA_VITOCAL_MODE_ENTITY and c["option"] == "standby" for c in r_frost["commands"])

    # 3) Hysteresis check: SoC rises to 40% (above 35%, below 35+10=45%) with mild temp -> stays Stage 2!
    t2 = t0 + timedelta(minutes=2)
    snap_hold = extract_notstrom_snapshot(
        state_map=_ha(40, 8, 5),
        energy={"pv_w": 200, "battery_soc": 40, "backup_mode": True},
        now_local=t2,
    )
    r_hold = step_notstrom_state_machine(cfg=cfg, rt_in=r_frost["next_runtime"], snapshot=snap_hold, now_ts=t2.timestamp(), now_iso=t2.isoformat())
    assert r_hold["status"]["stage"] == 2

    # 4) Once SoC reaches 46% (>= 35+10) with mild temp -> drops down to Stage 1
    t3 = t0 + timedelta(minutes=3)
    snap_drop = extract_notstrom_snapshot(
        state_map=_ha(46, 8, 5),
        energy={"pv_w": 200, "battery_soc": 46, "backup_mode": True},
        now_local=t3,
    )
    r_drop = step_notstrom_state_machine(cfg=cfg, rt_in=r_hold["next_runtime"], snapshot=snap_drop, now_ts=t3.timestamp(), now_iso=t3.isoformat())
    assert r_drop["status"]["stage"] == 1


def test_notstrom_enforcement_loop_cloud_fallback_and_shelly_evu() -> None:
    """v1.34.0: ViCare unavailable + Smart Meter > 400W triggers cloud-offline push, 4500W high-load alert & optional Shelly EVU."""
    from datetime import datetime, timedelta, timezone
    from app.notstrom import (
        HA_BYD_SOC_ENTITY,
        HA_GEN24_BACKUP_ENTITY,
        HA_SM_GRID_FREQ_ENTITY,
        HA_SM_GRID_POWER_ENTITY,
        HA_SM_HEAT_POWER_ENTITY,
        HA_VITOCAL_CLIMATE_ENTITY,
        HA_VITOCAL_MODE_ENTITY,
        HA_VITOCAL_OUTDOOR_ENTITY,
        HA_VITOCAL_WW_MODE_ENTITY,
        default_notstrom_config,
        default_notstrom_runtime,
        extract_notstrom_snapshot,
        step_notstrom_state_machine,
    )

    cfg = default_notstrom_config()
    cfg["evu_shelly_device_id"] = "shelly-evu-1"
    rt = default_notstrom_runtime()
    t0 = datetime(2026, 12, 16, 20, 0, 0, tzinfo=timezone.utc)
    rt["state"] = "NOTSTROM_AKTIV"
    rt["stage"] = 2
    rt["enforce_unmet_since_ts"] = (t0 - timedelta(seconds=240)).timestamp()

    # ViCare cloud unavailable, local Smart Meter Heizung reports -5200 W (Heizstab / high load!)
    ha_offline = {
        HA_GEN24_BACKUP_ENTITY: {"entity_id": HA_GEN24_BACKUP_ENTITY, "state": "on"},
        HA_SM_GRID_FREQ_ENTITY: {"entity_id": HA_SM_GRID_FREQ_ENTITY, "state": "0.0"},
        HA_SM_GRID_POWER_ENTITY: {"entity_id": HA_SM_GRID_POWER_ENTITY, "state": "0.0"},
        HA_SM_HEAT_POWER_ENTITY: {"entity_id": HA_SM_HEAT_POWER_ENTITY, "state": "-5200.0"},
        HA_BYD_SOC_ENTITY: {"entity_id": HA_BYD_SOC_ENTITY, "state": "30"},
        HA_VITOCAL_OUTDOOR_ENTITY: {"entity_id": HA_VITOCAL_OUTDOOR_ENTITY, "state": "-3.0"},
        HA_VITOCAL_CLIMATE_ENTITY: {"entity_id": HA_VITOCAL_CLIMATE_ENTITY, "state": "unavailable"},
        HA_VITOCAL_MODE_ENTITY: {"entity_id": HA_VITOCAL_MODE_ENTITY, "state": "unavailable"},
        HA_VITOCAL_WW_MODE_ENTITY: {"entity_id": HA_VITOCAL_WW_MODE_ENTITY, "state": "unavailable"},
        "sensor.fronius_wattpilot_ladeleistung": {"entity_id": "sensor.fronius_wattpilot_ladeleistung", "state": "3500"},
    }
    snap = extract_notstrom_snapshot(
        state_map=ha_offline,
        energy={"pv_w": 0, "battery_soc": 30, "backup_mode": True},
        now_local=t0,
    )
    assert snap["vitocal"]["vicare_online"] is False
    assert snap["vitocal_live_w"] == 5200.0
    assert len(snap["wattpilot_active"]) == 1

    res = step_notstrom_state_machine(cfg=cfg, rt_in=rt, snapshot=snap, now_ts=t0.timestamp(), now_iso=t0.isoformat())
    assert res["status"]["cloud_fallback_active"] is True
    assert res["status"]["high_load_active"] is True
    assert any(c["kind"] == "evu_shelly" and c["device_id"] == "shelly-evu-1" and c["lock"] is True for c in res["commands"])
    assert any(p["event_id"] == "notstrom_cloud_fallback" for p in res["push_events"])
    assert any(p["event_id"] == "notstrom_high_load" for p in res["push_events"])
    assert any(p["event_id"] == "notstrom_wattpilot_hint" for p in res["push_events"])


def test_notstrom_priority_over_presence_heating_and_simulation_dry_run() -> None:
    """v1.34.0: Active Notstrom pauses presence_heating; dry-run simulation & voice queries work cleanly."""
    from datetime import datetime, timedelta, timezone
    from app.caretaker import (
        default_caretaker_config,
        default_caretaker_runtime,
        evaluate_caretaker_snapshot,
    )
    from app.notstrom import (
        HA_BYD_SOC_ENTITY,
        HA_GEN24_BACKUP_ENTITY,
        HA_SM_GRID_FREQ_ENTITY,
        HA_SM_GRID_POWER_ENTITY,
        HA_SM_HEAT_POWER_ENTITY,
        HA_VITOCAL_CLIMATE_ENTITY,
        HA_VITOCAL_MODE_ENTITY,
        HA_VITOCAL_OUTDOOR_ENTITY,
        HA_VITOCAL_WW_MODE_ENTITY,
        default_notstrom_config,
        simulate_notstrom_scenario,
    )
    from app.voice import parse_voice_command_offline

    cfg = default_caretaker_config()
    cfg["presence"]["heating_action_mode"] = "push_and_act"
    cfg["presence"]["heating_away_minutes"] = 5
    rt = default_caretaker_runtime()
    t0 = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
    rt["notstrom"]["state"] = "NOTSTROM_AKTIV"
    rt["notstrom"]["stage"] = 2
    rt["condition_since"]["all_away"] = (t0 - timedelta(minutes=60)).isoformat()

    ha_states = {
        "device_tracker.galaxy_z_fold8": {"entity_id": "device_tracker.galaxy_z_fold8", "state": "not_home"},
        "device_tracker.s23_von_ivonne": {"entity_id": "device_tracker.s23_von_ivonne", "state": "not_home"},
        "device_tracker.galaxy_s24": {"entity_id": "device_tracker.galaxy_s24", "state": "not_home"},
        HA_GEN24_BACKUP_ENTITY: {"entity_id": HA_GEN24_BACKUP_ENTITY, "state": "on"},
        HA_SM_GRID_FREQ_ENTITY: {"entity_id": HA_SM_GRID_FREQ_ENTITY, "state": "0.0"},
        HA_SM_GRID_POWER_ENTITY: {"entity_id": HA_SM_GRID_POWER_ENTITY, "state": "0.0"},
        HA_SM_HEAT_POWER_ENTITY: {"entity_id": HA_SM_HEAT_POWER_ENTITY, "state": "-150.0"},
        HA_BYD_SOC_ENTITY: {"entity_id": HA_BYD_SOC_ENTITY, "state": "30"},
        HA_VITOCAL_OUTDOOR_ENTITY: {"entity_id": HA_VITOCAL_OUTDOOR_ENTITY, "state": "-2.0"},
        HA_VITOCAL_CLIMATE_ENTITY: {"entity_id": HA_VITOCAL_CLIMATE_ENTITY, "state": "auto", "attributes": {"preset_mode": "comfort"}},
        HA_VITOCAL_MODE_ENTITY: {"entity_id": HA_VITOCAL_MODE_ENTITY, "state": "heating"},
        HA_VITOCAL_WW_MODE_ENTITY: {"entity_id": HA_VITOCAL_WW_MODE_ENTITY, "state": "efficient"},
    }
    res = evaluate_caretaker_snapshot(
        config=cfg,
        runtime_state=rt,
        devices=[],
        ha_states=ha_states,
        now_utc=t0,
    )
    # presence_heating MUST be paused during Notstrom!
    assert res["pending_actions"]["setback_heating"] is False
    assert res["notstrom"]["state"] == "NOTSTROM_AKTIV"
    assert any(f["id"] == "notstrom_guard" and f["severity"] == "critical" for f in res["findings"])

    # Dry-run simulation tests (default ww_betriebsart is Eco = "efficient")
    sim_default = simulate_notstrom_scenario(cfg=default_notstrom_config())
    assert sim_default["inputs"]["ww_betriebsart"] == "efficient"

    sim_sun = simulate_notstrom_scenario(
        cfg=default_notstrom_config(),
        soc_pct=82,
        outdoor_c=22,
        pv_w=4800,
        forecast_kwh=28,
        vitocal_live_w=1200,
        vicare_online=True,
        ww_betriebsart="efficient_with_min_comfort",
    )
    assert sim_sun["dry_run"] is True
    assert sim_sun["stage"] == 0
    assert any("Heizstab-Schutz" in w for w in sim_sun["warnings"])

    sim_blackout = simulate_notstrom_scenario(
        cfg=default_notstrom_config(),
        soc_pct=28,
        outdoor_c=-4,
        pv_w=0,
        forecast_kwh=2,
        vitocal_live_w=2800,
        vicare_online=False,
    )
    assert sim_blackout["dry_run"] is True
    assert sim_blackout["stage"] == 2
    assert sim_blackout["cloud_fallback_active"] is True

    # Offline voice queries: status + help + 3 control modes
    ct_dev = Device(
        id="ha_caretaker:main",
        ip="127.0.0.1",
        type="ha_caretaker",
        name="Hausmeister",
        room="Haus",
        visible=True,
        online=True,
        extra={
            "enabled": True,
            "overall_severity": "critical",
            "summary": "Notstrom aktiv",
            "notstrom_state": "NOTSTROM_AKTIV",
            "notstrom_stage": 2,
            "notstrom_stage_label": "Stufe 2 · Not-Standby (Kompressor Aus · Frostschutz aktiv)",
        },
    )
    q_status = parse_voice_command_offline("Ist Notstrom aktiv?", [ct_dev], energy={"battery_soc": 30, "backup_mode": True})
    assert q_status.intent == "query"
    assert "Notstrom ist AKTIV" in q_status.reply
    assert "Stufe 2" in q_status.reply

    q_help = parse_voice_command_offline("Wie funktioniert die Notstrom-Prozedur?", [ct_dev])
    assert q_help.intent == "query"
    assert "Notstrom" in q_help.reply or "Heizstab" in q_help.reply

    q_modes = parse_voice_command_offline("Erkläre die Notstrom-Steuermodi Automatik Normal Not-Standby", [ct_dev])
    assert q_modes.intent == "query"
    assert "Automatik" in q_modes.reply or "Not-Standby" in q_modes.reply


@pytest.mark.asyncio
async def test_system_tiles_never_marked_new_and_interaction_clears_is_new(tmp_path: Path) -> None:
    """v1.34.0: Built-in system tiles & shelly_button are never marked is_new; startup cleans stale flags; /seen clears is_new."""
    from app.config import AppSettings
    from app.main import create_app
    from app.storage import DeviceUpdate

    store_file = tmp_path / "devices.json"
    store = DeviceStore(store_file)
    store.load_sync()

    # 1) Auto-seen types merged directly must NOT get is_new=True
    sys_devs = [
        Device(id="ha_caretaker:main", ip="", type="ha_caretaker", name="Hausmeister", room="Haus"),
        Device(id="ha_smoke:all", ip="", type="ha_smoke", name="Rauchmelder", room="Haus"),
        Device(id="ha_system:home_assistant", ip="", type="ha_system", name="Home Assistant", room="Heizungskeller"),
        Device(id="btn-1", ip="192.168.178.77", type="shelly_button", name="Shelly Button Schwarz", room="Garage"),
        Device(id="real-new-1", ip="192.168.178.88", type="shelly_gen2", name="Neue Steckdose", room="Flur"),
    ]
    await store.merge_scan_results(sys_devs)
    for sid in ("ha_caretaker:main", "ha_smoke:all", "ha_system:home_assistant", "btn-1"):
        d = await store.get_device(sid)
        assert d is not None and d.is_new is False
    real_new = await store.get_device("real-new-1")
    assert real_new is not None and real_new.is_new is True

    # 2) shelly_button is NOT downgraded to shelly_gen1 on subsequent LAN scans
    await store.merge_scan_results(
        [Device(id="btn-1", ip="192.168.178.77", type="shelly_gen1", name="Shelly Button1", room="")]
    )
    btn_after = await store.get_device("btn-1")
    assert btn_after is not None and btn_after.type == "shelly_button" and btn_after.is_new is False

    # 3) Editing favorite/category/safety_mode clears is_new automatically
    updated = await store.update_device("real-new-1", DeviceUpdate(favorite=True))
    assert updated is not None and updated.is_new is False

    # 4) Startup cleanup clears persisted stale is_new=True on system tiles
    raw_data = store_file.read_text(encoding="utf-8")
    raw_data = raw_data.replace('"is_new": false', '"is_new": true')
    store_file.write_text(raw_data, encoding="utf-8")
    store2 = DeviceStore(store_file)
    store2.load_sync()
    for sid in ("ha_caretaker:main", "ha_smoke:all", "ha_system:home_assistant", "btn-1"):
        d2 = await store2.get_device(sid)
        assert d2 is not None and d2.is_new is False
    # Real user device keeps is_new=True until seen via API
    d_real2 = await store2.get_device("real-new-1")
    assert d_real2 is not None and d_real2.is_new is True

    # 5) POST /api/devices/{id}/seen marks device seen
    settings = AppSettings(
        data_dir=tmp_path,
        devices_file=store_file,
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        supervisor_token=None,
        supervisor_api_base="http://127.0.0.1:1/api",
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    app.state.runtime.store.load_sync()
    with TestClient(app) as client:
        r_seen = client.post("/api/devices/real-new-1/seen")
        assert r_seen.status_code == 200
        assert r_seen.json()["device"]["is_new"] is False


def test_caretaker_tile_exposes_notstrom_override_mode() -> None:
    from app.caretaker import build_caretaker_device

    dev_auto = build_caretaker_device(
        {"enabled": True, "notstrom": {"enabled": True, "override_mode": "auto"}},
        {"summary": {"overall_severity": "ok", "headline": "Alles OK"}, "notstrom": {}},
        None,
    )
    assert dev_auto.extra["notstrom_enabled"] is True
    assert dev_auto.extra["notstrom_override_mode"] == "auto"
    assert dev_auto.extra["notstrom_override_label"] == "Automatik"

    dev_standby = build_caretaker_device(
        {"enabled": True, "notstrom": {"enabled": True, "override_mode": "force_standby"}},
        {"summary": {"overall_severity": "ok", "headline": "Alles OK"}, "notstrom": {"override_mode": "force_standby"}},
        None,
    )
    assert dev_standby.extra["notstrom_override_mode"] == "force_standby"
    assert "Standby" in dev_standby.extra["notstrom_override_label"]


def test_energy_db_tariffs_and_portal_payloads(tmp_path: Path) -> None:
    from app.energy_db import EnergyHistoryDB, compute_solar_revenue_eur
    from app.energy_portal import EnergyPortalManager

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    tariffs = db.replace_tariffs(
        [
            {"valid_from": "2022-01-01", "import_eur_kwh": 0.30, "export_eur_kwh": 0.10, "label": "Alt"},
            {"valid_from": "2026-01-01", "import_eur_kwh": 0.2551, "export_eur_kwh": 0.1115, "label": "2026"},
        ]
    )
    assert len(tariffs) == 2
    assert compute_solar_revenue_eur(10.0, 20.0, 0.2551, 0.1115) == round(2.551 + 2.23, 2)

    db.upsert_solar_daily(
        [
            {
                "date": "2025-06-01",
                "pv_kwh": 80.0,
                "grid_export_kwh": 50.0,
                "grid_import_kwh": 2.0,
                "source": "solarweb",
            },
            {
                "date": "2026-06-01",
                "pv_kwh": 100.0,
                "grid_export_kwh": 60.0,
                "grid_import_kwh": 5.0,
                "source": "solarweb",
            },
        ]
    )
    tot = db.query_solar_total()
    assert len(tot["years"]) == 2
    assert tot["summary"]["pv_kwh"] == 180.0
    # 2025: 30*0.30 + 50*0.10 = 14.00; 2026: 40*0.2551 + 60*0.1115 = 16.89
    assert abs(tot["years"][0]["revenue_eur"] - 14.0) < 0.05
    assert abs(tot["years"][1]["revenue_eur"] - 16.89) < 0.05

    portal = EnergyPortalManager(data_dir=tmp_path)
    sample_states = {
        "sensor.solarnet_pv_leistung_gesamt_echtzeit": {"state": "6500"},
        "sensor.solarnet_pv_leistung": {"state": "4000"},
        "sensor.solarnet_pv_leistung_2": {"state": "2500"},
        "sensor.byd_battery_box_premium_hv_ladezustand": {"state": "72.0"},
        "sensor.solarnet_ladeleistung": {"state": "2000"},
        "sensor.solarnet_entladeleistung": {"state": "0"},
        "sensor.smart_meter_ts_65a_3_wirkleistung": {"state": "-1500"},
        "sensor.solarnet_leistung_verbrauch": {"state": "3000"},
        "sensor.e3_vitocal_16_vitocal_leistung_positiv": {"state": "1100"},
        "sensor.wattpilot_1_live_leistung": {"state": "0"},
        "sensor.wattpilot_2_live_leistung": {"state": "0"},
        "sensor.e3_vitocal_vorlauftemperatur": {"state": "41.5"},
        "sensor.e3_vitocal_rucklauftemperatur": {"state": "37.0"},
        "sensor.e3_vitocal_16_vitocal_thermische_leistung": {"state": "3850"},
    }
    sp = portal.build_solar_payload(state_map=sample_states, range_kind="day")
    assert sp["live"]["pv"]["total_w"] == 6500
    assert sp["live"]["load"]["rest_house_w"] == 1900

    vp = portal.build_vitocal_payload(state_map=sample_states, range_kind="month")
    assert vp["live"]["spread_k"] == 4.5
    assert vp["live"]["cop_live"] == 3.5
    portal.vitocal_provider.update(mode="open3e_mqtt")
    assert portal.vitocal_provider.mode == "open3e_mqtt"


def test_pyvicare_snapshot_timeseries_and_db_ingest(tmp_path: Path) -> None:
    from app.cloud_migration import ingest_pyvicare_snapshot_into_db
    from app.energy_db import EnergyHistoryDB

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    fake_snap = {
        "devices": [
            {
                "device": {"id": "0", "model": "E3_Vitocal_16"},
                "features": {
                    "data": [
                        {
                            "feature": "heating.power.consumption.heating",
                            "properties": {
                                "day": {"value": [12.5, 14.0], "unit": "kilowattHour"},
                                "dayValueReadAt": {"value": "2026-12-16T12:00:00Z"},
                                "month": {"value": [315.1, 416.6], "unit": "kilowattHour"},
                                "monthValueReadAt": {"value": "2026-12-16T12:00:00Z"},
                                "year": {"value": [3200.0, 3100.0], "unit": "kilowattHour"},
                                "yearValueReadAt": {"value": "2026-12-16T12:00:00Z"},
                            },
                        },
                        {
                            "feature": "heating.heat.production.summary.heating",
                            "properties": {
                                "currentMonth": {"value": 1102.1, "unit": "kilowattHour"},
                                "lastMonth": {"value": 1497.9, "unit": "kilowattHour"},
                                "currentYear": {"value": 11000.0, "unit": "kilowattHour"},
                            },
                        },
                        {
                            "feature": "heating.compressors.0.statistics",
                            "properties": {
                                "hours": {"value": 4002, "unit": "hour"},
                                "starts": {"value": 2062, "unit": ""},
                            },
                        },
                    ]
                },
            }
        ]
    }
    res = ingest_pyvicare_snapshot_into_db(snapshot=fake_snap, vc_dir=tmp_path, db=db)
    assert (tmp_path / "vicare_historie_zeitreihen.csv").is_file()
    assert res["meta"]["total_rows"] >= 9
    stats = db.stats_overview()
    assert stats["vitocal_timeseries"]["count"] >= 9
    assert stats["vitocal_daily"]["count"] >= 2
    assert stats["vitocal_monthly"]["count"] >= 2


def test_vitocal_reference_backfill_and_tsv(tmp_path: Path) -> None:
    from app.cloud_migration import backfill_vitocal_reference_history
    from app.energy_db import EnergyHistoryDB

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    # Seed real Dec 2025 + full 2026 elec + 2026-04..12 heat to mimic live ViCare state
    db.upsert_vitocal_monthly(
        [
            {"ym": "2025-12", "elec_total_kwh": 966.8, "source": "pyvicare"},
            {"ym": "2026-01", "elec_total_kwh": 1240.4, "source": "pyvicare"},
            {"ym": "2026-02", "elec_total_kwh": 767.0, "source": "pyvicare"},
            {"ym": "2026-03", "elec_total_kwh": 549.7, "source": "pyvicare"},
            {"ym": "2026-04", "elec_total_kwh": 268.5, "heat_total_kwh": 523.8, "source": "pyvicare"},
            {"ym": "2026-05", "elec_total_kwh": 116.6, "heat_total_kwh": 363.1, "source": "pyvicare"},
            {"ym": "2026-06", "elec_total_kwh": 36.4, "heat_total_kwh": 144.2, "source": "pyvicare"},
            {"ym": "2026-07", "elec_total_kwh": 22.2, "heat_total_kwh": 97.6, "source": "pyvicare"},
            {"ym": "2026-08", "elec_total_kwh": 41.9, "heat_total_kwh": 199.1, "source": "pyvicare"},
            {"ym": "2026-09", "elec_total_kwh": 42.5, "heat_total_kwh": 145.0, "source": "pyvicare"},
            {"ym": "2026-10", "elec_total_kwh": 205.8, "heat_total_kwh": 592.5, "source": "pyvicare"},
            {"ym": "2026-11", "elec_total_kwh": 583.4, "heat_total_kwh": 2115.5, "source": "pyvicare"},
            {"ym": "2026-12", "elec_total_kwh": 434.0, "heat_total_kwh": 1525.3, "source": "pyvicare"},
        ]
    )

    bf = backfill_vitocal_reference_history(db=db, vc_dir=tmp_path)
    assert len(bf["years"]) == 4
    y23 = db.query_vitocal_year("2023")
    y24 = db.query_vitocal_year("2024")
    y25 = db.query_vitocal_year("2025")
    assert len(y23["months"]) == 4
    assert abs(y23["summary"]["elec_total_kwh"] - 1520.0) < 0.5
    assert abs(y23["summary"]["heat_total_kwh"] - 6090.0) < 0.5
    assert len(y24["months"]) == 12
    assert abs(y24["summary"]["elec_total_kwh"] - 3850.0) < 0.5
    assert abs(y24["summary"]["heat_total_kwh"] - 15900.0) < 0.5
    assert len(y25["months"]) == 12
    assert abs(y25["summary"]["elec_total_kwh"] - 5070.0) < 0.5
    assert abs(y25["summary"]["heat_total_kwh"] - 18300.0) < 0.5
    tot = db.query_vitocal_total()
    assert len(tot["years"]) == 4
    assert (tmp_path / "vicare_monthly.csv").is_file()
    assert (tmp_path / "vicare_yearly.csv").is_file()


def test_byd_perspectives_vitocal_report_and_backup_archive(tmp_path: Path) -> None:
    import tarfile
    from app.energy_db import EnergyHistoryDB
    from app.gdrive_backup import create_energy_backup_archive

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    db.upsert_solar_daily(
        [
            {
                "date": "2026-06-15",
                "pv_kwh": 60.0,
                "load_kwh": 24.0,
                "self_consumption_kwh": 20.0,
                "grid_export_kwh": 40.0,
                "grid_import_kwh": 4.0,
                "batt_charge_kwh": 8.0,
                "batt_discharge_kwh": 7.0,
                "source": "solarweb",
            }
        ]
    )
    yr = db.query_solar_year("2026")
    s = yr["summary"]
    assert abs(s["direct_prod_kwh"] - 12.0) < 0.01  # 60 - 40 - 8
    assert abs(s["direct_cons_kwh"] - 13.0) < 0.01  # 24 - 4 - 7
    assert s["feedin_revenue_eur"] > 0
    assert s["savings_eur"] > 0
    assert s["grid_cost_eur"] > 0

    db.upsert_outdoor_hourly(
        [
            {
                "ts_utc": "2026-01-15T10:00:00Z",
                "date_local": "2026-01-15",
                "hour_local": "2026-01-15 11:00",
                "temp_avg_c": -1.5,
                "temp_min_c": -3.0,
                "temp_max_c": 0.2,
                "source": "ha_recorder",
            }
        ]
    )
    db.upsert_vitocal_daily(
        [
            {
                "date": "2026-01-15",
                "elec_total_kwh": 32.0,
                "heat_total_kwh": 112.0,
                "outdoor_avg_c": -1.8,
                "outdoor_min_c": -5.2,
                "outdoor_max_c": 1.4,
                "source": "pyvicare",
            }
        ]
    )
    db.upsert_vitocal_monthly(
        [
            {
                "ym": "2026-01",
                "elec_total_kwh": 950.0,
                "heat_total_kwh": 3200.0,
                "outdoor_avg_c": -0.9,
                "outdoor_min_c": -9.5,
                "outdoor_max_c": 7.1,
                "source": "pyvicare",
            }
        ]
    )
    rep_m = db.query_vitocal_report(date_from="2026-01-01", date_to="2026-01-31", granularity="month", metric="elec")
    assert len(rep_m["items"]) == 1
    assert rep_m["items"][0]["outdoor_min_c"] == -9.5
    assert rep_m["items"][0]["outdoor_max_c"] == 7.1
    assert rep_m["view_stats"]["outdoor"]["max_c"] == 7.1
    assert rep_m["total_stats"]["energy"]["elec_total_kwh"] == 950.0

    rep_w = db.query_vitocal_report(date_from="2026-01-01", date_to="2026-01-31", granularity="week", metric="heat")
    assert len(rep_w["items"]) == 1
    assert rep_w["items"][0]["heat_total_kwh"] == 112.0

    (tmp_path / "solarweb").mkdir(parents=True, exist_ok=True)
    (tmp_path / "solarweb" / "sample.csv").write_text("date,pv_kwh\n2026-06-15,60\n", encoding="utf-8")
    snap = create_energy_backup_archive(db, tmp_path)
    assert snap["size_bytes"] > 0
    with tarfile.open(snap["archive_path"], "r:gz") as tf:
        names = tf.getnames()
        assert "energy_history.db" in names
        assert "manifest.json" in names
        assert "solarweb/sample.csv" in names


def test_vitocal_schedules_validation_and_cloud_sync_lock() -> None:
    from app.vitocal_provider import (
        DEFAULT_HEATING_SCHEDULE,
        VitocalSyncLock,
        convert_heating_to_dhw_schedule,
        validate_and_normalize_schedule,
    )

    # 1) Schedule validation & overlap / step guards
    norm = validate_and_normalize_schedule(DEFAULT_HEATING_SCHEDULE, kind="heating")
    assert len(norm["mon"]) == 3
    assert norm["mon"][0]["position"] == 0
    assert norm["mon"][2]["mode"] == "comfort"

    with pytest.raises(ValueError):
        validate_and_normalize_schedule(
            {
                "mon": [
                    {"start": "06:00", "end": "10:00", "mode": "normal"},
                    {"start": "09:30", "end": "12:00", "mode": "comfort"},
                ]
            },
            kind="heating",
        )

    with pytest.raises(ValueError):
        validate_and_normalize_schedule(
            {"mon": [{"start": "06:05", "end": "08:00", "mode": "on"}]},
            kind="dhw",
        )

    # 2) Convert heating -> DHW merges adjacent windows
    dhw = convert_heating_to_dhw_schedule(norm)
    assert len(dhw["mon"]) == 2
    assert dhw["mon"][0]["start"] == "04:00"
    assert dhw["mon"][0]["end"] == "07:00"
    assert dhw["mon"][1]["start"] == "15:30"
    assert dhw["mon"][1]["end"] == "22:40"
    assert dhw["sat"] == [{"start": "06:00", "end": "23:00", "mode": "on", "position": 0}]

    # 3) VitocalSyncLock optimistic UI vs confirmation vs open3e bypass
    lock = VitocalSyncLock(ttl_seconds=90.0)
    lock.set_pending("operating_mode", "standby", provider_mode="vicare_cloud", label="Betriebsmodus")
    # Old polled value still returns standby with pending badge
    snap_pending = lock.apply_to_live_snapshot(
        {"operating_mode": "heating", "ww_mode": "efficient"},
        provider_mode="vicare_cloud",
    )
    assert snap_pending["operating_mode"] == "standby"
    assert "operating_mode" in snap_pending["pending_sync"]

    # Once Cloud catches up to standby, lock clears cleanly
    snap_confirmed = lock.apply_to_live_snapshot(
        {"operating_mode": "standby", "ww_mode": "efficient"},
        provider_mode="vicare_cloud",
    )
    assert snap_confirmed["operating_mode"] == "standby"
    assert "operating_mode" not in snap_confirmed["pending_sync"]

    # In open3e_mqtt mode, cloud locks do not hold stale optimistic overrides
    lock.set_pending("operating_mode", "standby", provider_mode="open3e_mqtt")
    snap_local = lock.apply_to_live_snapshot(
        {"operating_mode": "heating"},
        provider_mode="open3e_mqtt",
    )
    assert snap_local["operating_mode"] == "heating"
    assert snap_local["pending_sync"] == {}


def test_ha_full_backup_config_scheduler_and_rotation(tmp_path):
    """Test default HA full-backup config, next-run calculation, schedule matching, and full-only pruning."""
    import asyncio
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.gdrive_backup import (
        GoogleDriveBackupManager,
        HAFullBackupManager,
        compute_next_ha_backup_run,
        sanitize_ha_backup_config,
    )

    tz = ZoneInfo("Europe/Berlin")
    drive_mgr = GoogleDriveBackupManager(
        data_dir=tmp_path,
        supervisor_url="http://supervisor/core/api",
        supervisor_token="test-token",
    )
    mgr = HAFullBackupManager(data_dir=tmp_path, drive_mgr=drive_mgr)

    # 1) Default config active immediately
    cfg = mgr.get_config()
    assert cfg["enabled"] is True
    assert cfg["interval"] == "weekly"
    assert cfg["weekday"] == "monday"
    assert cfg["day_of_month"] == 1
    assert cfg["time"] == "03:00"
    assert cfg["max_local_backups"] == 2
    assert cfg["max_drive_backups"] == 5
    assert cfg["drive_folder_name"] == "Home Assistant"

    # 2) Sanitization & validation
    updated = sanitize_ha_backup_config(
        {
            "enabled": True,
            "interval": "monthly",
            "day_of_month": 15,
            "time": "04:15",
            "max_local_backups": 3,
            "max_drive_backups": 7,
        }
    )
    assert updated["interval"] == "monthly"
    assert updated["day_of_month"] == 15
    assert updated["time"] == "04:15"
    assert updated["max_local_backups"] == 3
    assert updated["max_drive_backups"] == 7

    # 3) Next run calculation (weekly Monday 03:00)
    sunday_night = datetime(2026, 12, 20, 22, 0, tzinfo=tz)
    nxt = compute_next_ha_backup_run(cfg, now_loc=sunday_night)
    assert nxt["next_run_iso"].startswith("2026-12-21T03:00:00")
    assert "Mo" in nxt["next_run_label"]

    # 4) Scheduled trigger matches Monday 03:05, skips Tuesday and duplicate same-day run
    mon_0305 = datetime(2026, 12, 21, 3, 5, tzinfo=tz)
    tue_0305 = datetime(2026, 12, 22, 3, 5, tzinfo=tz)
    assert mgr.should_run_scheduled_now(now_loc=mon_0305) is True
    assert mgr.should_run_scheduled_now(now_loc=tue_0305) is False
    mgr._write_status({"last_scheduled_date": "2026-12-21"})
    assert mgr.should_run_scheduled_now(now_loc=mon_0305) is False

    # 5) Local pruning keeps max_keep full backups and NEVER deletes partial backups
    fake_backups = [
        {"slug": "full_new", "name": "Full New", "date": "2026-12-16T03:00:00+00:00", "type": "full", "size_mb": 1200.0},
        {"slug": "part_1", "name": "Partial 1", "date": "2026-12-15T04:00:00+00:00", "type": "partial", "size_mb": 50.0},
        {"slug": "full_mid", "name": "Full Mid", "date": "2026-12-09T03:00:00+00:00", "type": "full", "size_mb": 1180.0},
        {"slug": "full_old", "name": "Full Old", "date": "2026-12-02T03:00:00+00:00", "type": "full", "size_mb": 1150.0},
        {"slug": "part_0", "name": "Partial Old", "date": "2026-11-30T04:00:00+00:00", "type": "partial", "size_mb": 40.0},
    ]
    deleted_calls: list[tuple[str, str]] = []

    async def fake_list():
        return list(fake_backups)

    async def fake_sup_req(_sess, method, path, **_kwargs):
        deleted_calls.append((method, path))
        return 200, {"result": "ok"}

    mgr._list_supervisor_backups = fake_list  # type: ignore[method-assign]
    drive_mgr._sup_req = fake_sup_req  # type: ignore[method-assign]

    pruned = asyncio.run(mgr.prune_local_full_backups(2))
    assert len(pruned) == 1
    assert deleted_calls == [("DELETE", "/backups/full_old")]

    # 6) Google Drive pruning only deletes excess .tar snapshots and never touches emergency_kit
    async def fake_list_drive(*_args, **_kwargs):
        return [
            {"id": "f3", "name": "ha_full_backup_3.tar", "size_mb": 1200.0},
            {"id": "f2", "name": "ha_full_backup_2.tar", "size_mb": 1190.0},
            {"id": "f1", "name": "ha_full_backup_1.tar", "size_mb": 1180.0},
            {"id": "ek", "name": "home_assistant_backup_emergency_kit_old_3.12.2026_18_52.txt", "size_mb": 0.0},
        ]

    drive_deleted: list[str] = []

    class _FakeResp:
        status = 200
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_a):
            return False

    class _FakeSess:
        def delete(self, url, **_kwargs):
            drive_deleted.append(url.rsplit("/", 1)[-1])
            return _FakeResp()
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_a):
            return False

    async def fake_token(*_a, **_k):
        return "tok"

    drive_mgr._write_auth({"client_id": "cid", "client_secret": "csec", "refresh_token": "rtok"})
    drive_mgr.list_drive_folder_files = fake_list_drive  # type: ignore[method-assign]
    drive_mgr._fetch_access_token = fake_token  # type: ignore[method-assign]
    import aiohttp as _aiohttp
    orig_cs = _aiohttp.ClientSession
    _aiohttp.ClientSession = lambda **_k: _FakeSess()  # type: ignore[assignment]
    try:
        pruned_drv = asyncio.run(drive_mgr.prune_drive_folder("Home Assistant", max_keep=2, name_suffix=".tar"))
    finally:
        _aiohttp.ClientSession = orig_cs  # type: ignore[assignment]
    assert pruned_drv == ["ha_full_backup_1.tar"]
    assert drive_deleted == ["f1"]


def test_ha_backup_api_roundtrip(tmp_path, monkeypatch):
    """Test GET/POST /api/ha/backup/config roundtrip on TestClient."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("HA_TOKEN", raising=False)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)

    from app.main import app, runtime

    client = TestClient(app)
    res_get = client.get("/api/ha/backup/config")
    assert res_get.status_code == 200
    body = res_get.json()
    assert body["config"]["enabled"] is True
    assert body["config"]["interval"] == "weekly"
    assert body["config"]["weekday"] == "monday"
    assert body["config"]["time"] == "03:00"
    assert body["config"]["max_local_backups"] == 2
    assert body["config"]["max_drive_backups"] == 5
    assert body["collision_info"]["parallel_addon_active"] is False
    assert body["collision_info"]["note"] is None

    res_post = client.post(
        "/api/ha/backup/config",
        json={
            "enabled": True,
            "interval": "monthly",
            "weekday": "friday",
            "day_of_month": 10,
            "time": "02:30",
            "max_local_backups": 3,
            "max_drive_backups": 6,
        },
    )
    assert res_post.status_code == 200
    body2 = res_post.json()
    assert body2["config"]["interval"] == "monthly"
    assert body2["config"]["day_of_month"] == 10
    assert body2["config"]["time"] == "02:30"
    assert body2["config"]["max_local_backups"] == 3
    assert body2["config"]["max_drive_backups"] == 6
    assert "next_run_label" in body2["next_run"]
    assert runtime.ha_full_backup.get_config()["max_drive_backups"] == 6


def test_dhw_automation_decisions_and_heizstab_guard(tmp_path):
    """Test Smart DHW automation: PV boost, hysteresis, midday charge, Notstrom pause, and Heizstab guard."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.dhw_automation import (
        DEFAULT_DHW_AUTO_CONFIG,
        DEFAULT_DHW_AUTO_STATE,
        evaluate_dhw_automation,
        sanitize_dhw_auto_config,
    )

    tz = ZoneInfo("Europe/Berlin")
    cfg = sanitize_dhw_auto_config(DEFAULT_DHW_AUTO_CONFIG)
    assert cfg["base_temp_c"] == 49
    assert cfg["pv_boost_temp_c"] == 53

    # Validation checks (limits limescale <= 55 C and keeps soc_off < soc_on)
    fixed = sanitize_dhw_auto_config({"pv_soc_on_pct": 82, "pv_soc_off_pct": 85})
    assert fixed["pv_soc_off_pct"] < fixed["pv_soc_on_pct"]

    base_sensors = {
        "ww_temp_c": 45.0,
        "ww_target_c": 49.0,
        "ww_mode": "efficient",
        "ww_boost_active": False,
        "outdoor_temp_c": 8.0,
        "byd_soc_pct": 90.0,
        "pv_power_w": 2200.0,
        "heizstab_starts": 90,
        "heizstab_hours": 18.0,
    }

    # 1) PV Boost activates at BYD 90% & PV 2200W
    t1 = datetime(2026, 12, 17, 13, 30, tzinfo=tz)
    ev1 = evaluate_dhw_automation(cfg, dict(DEFAULT_DHW_AUTO_STATE), base_sensors, now_loc=t1)
    assert ev1["mode"] == "pv_boost"
    assert ev1["action"] == "set_temp"
    assert ev1["target_value"] == 53

    st1 = {**DEFAULT_DHW_AUTO_STATE, **ev1["state_patch"]}

    # 2) In hysteresis band (BYD 80%, PV 900W) boost holds without flapping
    t2 = datetime(2026, 12, 17, 14, 0, tzinfo=tz)
    ev2 = evaluate_dhw_automation(
        cfg, st1, {**base_sensors, "byd_soc_pct": 80.0, "pv_power_w": 900.0, "ww_target_c": 53.0}, now_loc=t2
    )
    assert ev2["mode"] == "pv_boost"
    assert ev2["action"] is None

    # 3) Below off threshold (BYD 75%) after cooldown -> restores base 49 C
    ev3 = evaluate_dhw_automation(
        cfg, st1, {**base_sensors, "byd_soc_pct": 75.0, "pv_power_w": 900.0, "ww_target_c": 53.0}, now_loc=t2
    )
    assert ev3["mode"] == "base"
    assert ev3["action"] == "set_temp"
    assert ev3["target_value"] == 49

    # 4) Active Heizstab-Waechter stops & locks out if heizstab_starts increments during boost
    ev_hz = evaluate_dhw_automation(
        cfg, st1, {**base_sensors, "heizstab_starts": 91}, now_loc=t2
    )
    assert ev_hz["mode"] == "heizstab_lockout"
    assert ev_hz["action"] == "emergency_stop_boost"
    assert ev_hz["urgent"] is True
    assert ev_hz["state_patch"]["heizstab_lockout"] is True

    # 5) Midday main charge runs once/day in [13:00, 15:30] when WW < 46.5 C and no PV boost
    ev_mid = evaluate_dhw_automation(
        cfg,
        dict(DEFAULT_DHW_AUTO_STATE),
        {**base_sensors, "byd_soc_pct": 40.0, "pv_power_w": 400.0, "ww_temp_c": 44.2},
        now_loc=t1,
    )
    assert ev_mid["mode"] == "midday_charge"
    assert ev_mid["action"] == "ww_boost_start"

    # 6) Notstrom pauses automation immediately
    ev_ns = evaluate_dhw_automation(cfg, dict(DEFAULT_DHW_AUTO_STATE), base_sensors, now_loc=t1, notstrom_active=True)
    assert ev_ns["mode"] == "paused_notstrom"
    assert ev_ns["action"] is None


def test_dhw_auto_api_roundtrip(tmp_path, monkeypatch):
    """Test GET/POST /api/energy/vitocal/dhw-auto and /evaluate."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("HA_TOKEN", raising=False)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)

    from app.main import app

    client = TestClient(app)
    r_get = client.get("/api/energy/vitocal/dhw-auto")
    assert r_get.status_code == 200
    b = r_get.json()
    assert b["config"]["base_temp_c"] == 49
    assert b["config"]["heizstab_guard_enabled"] is True

    r_post = client.post(
        "/api/energy/vitocal/dhw-auto",
        json={"base_temp_c": 48, "pv_boost_temp_c": 52, "midday_trigger_below_c": 46.0},
    )
    assert r_post.status_code == 200
    b2 = r_post.json()
    assert b2["config"]["base_temp_c"] == 48
    assert b2["config"]["pv_boost_temp_c"] == 52

    r_ev = client.post("/api/energy/vitocal/dhw-auto/evaluate", json={"dry_run": True})
    assert r_ev.status_code == 200
    assert r_ev.json()["tick"]["dry_run"] is True


def test_select_vitocal_iot_target_skips_gateway_and_roomcontrol():
    """Ensure Viessmann IoT v2 command targeting chooses heatpump device id='0' over gateway/RoomControl."""
    from app.vitocal_provider import _select_vitocal_iot_target

    payload = {
        "data": [
            {
                "id": "inst1",
                "gateways": [
                    {
                        "serial": "gw1",
                        "devices": [
                            {"id": "gateway", "modelId": "E3_TCU10_x16", "roles": ["type:gateway;TCU300"]},
                            {"id": "RoomControl-1", "modelId": "E3_RoomControl_One_05", "roles": ["type:virtual;smartRoomControl"]},
                            {"id": "0", "modelId": "E3_Vitocal_16", "deviceType": "heating", "roles": ["type:heatpump", "type:dhw;integrated"]},
                        ],
                    }
                ],
            }
        ]
    }
    assert _select_vitocal_iot_target(payload) == ("inst1", "gw1", "0")


def test_energy_portal_fullscreen_zoom_pan_and_help():
    """Verify v1.40.0 chart fullscreen, zoom, pan hooks and help registry entries."""
    from pathlib import Path
    from app.help_registry import MODAL_HELP, build_ai_help_index

    root = Path(__file__).resolve().parents[1]
    js_text = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    css_text = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")

    for marker in (
        "renderFullscreenOverlay",
        "renderFullscreenChartOnly",
        "wireFsStageInteractions",
        "applyZoomAround",
        "panZoomBy",
        "stepFullscreenPeriod",
        "data-ep-fs-open",
        "data-ep-fs-scrollbar",
    ):
        assert marker in js_text, f"Missing JS marker {marker}"

    for css_cls in (".ep-fs-btn", ".ep-fs-overlay", ".ep-fs-pan-pill", ".ep-fs-thumb"):
        assert css_cls in css_text, f"Missing CSS rule {css_cls}"

    kw = MODAL_HELP["energy_portal"]["keywords"]
    for word in ("vollbild", "zoom", "scrollen", "pinch"):
        assert word in kw
    assert "Vollbild" in build_ai_help_index()


def test_v141_compute_proportional_mix() -> None:
    from app.energy_portal import compute_proportional_mix

    flow = {
        "pv": {"total_w": 4000},
        "grid": {"import_w": 1000, "export_w": 1000},
        "battery": {"charge_w": 1000, "discharge_w": 1000},
        "load": {"wattpilot_1_w": 2000, "wattpilot_2_w": 0, "vitocal_w": 1500, "rest_house_w": 500},
    }
    mix = compute_proportional_mix(flow)
    assert mix["sources_w"]["pv_w"] == 2000.0
    assert mix["sources_w"]["byd_w"] == 1000.0
    assert mix["sources_w"]["grid_w"] == 1000.0
    assert abs(mix["shares"]["pv"] - 0.5) < 1e-6
    assert abs(mix["shares"]["byd"] - 0.25) < 1e-6
    assert abs(mix["shares"]["grid"] - 0.25) < 1e-6

    mix_grid = compute_proportional_mix(
        {
            "pv": {"total_w": 0},
            "grid": {"import_w": 2400, "export_w": 0},
            "battery": {"charge_w": 0, "discharge_w": 0},
            "load": {"wattpilot_1_w": 0, "wattpilot_2_w": 0, "vitocal_w": 1800, "rest_house_w": 600},
        }
    )
    assert mix_grid["shares"] == {"pv": 0.0, "byd": 0.0, "grid": 1.0}


def test_v141_consumer_source_db_and_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.energy_db import EnergyHistoryDB
    from app.energy_portal import EnergyPortalManager

    monkeypatch.setenv("CLOUD_BACKUP_DIR", str(tmp_path / "cb"))
    db = EnergyHistoryDB(tmp_path / "cb" / "energy_history.db")
    tariffs = [{"valid_from": "2022-01-01", "import_eur_kwh": 0.30, "export_eur_kwh": 0.10, "label": "Test"}]
    db.replace_tariffs(tariffs)

    n = db.add_consumer_source_deltas(
        "2026-12-17",
        {
            "wattpilot_1": {"pv_kwh": 6.0, "byd_kwh": 2.0, "grid_kwh": 2.0},
            "vitocal": {"pv_kwh": 1.0, "byd_kwh": 1.0, "grid_kwh": 8.0},
        },
    )
    assert n == 2
    db.add_consumer_source_deltas(
        "2026-12-18",
        {
            "vitocal": {"pv_kwh": 0.0, "byd_kwh": 0.0, "grid_kwh": 10.0},
        },
    )

    q_day = db.query_consumer_source("day", "2026-12-17", tariffs=tariffs, today_str="2026-12-18")
    wp1 = q_day["consumers"]["wattpilot_1"]
    assert wp1["total_kwh"] == 10.0
    assert wp1["pv_pct"] == 60.0
    assert wp1["byd_pct"] == 20.0
    assert wp1["grid_pct"] == 20.0
    assert wp1["grid_cost_eur"] == 0.60
    assert wp1["savings_eur"] == 2.40

    q_month = db.query_consumer_source(
        "month",
        "2026-12",
        tariffs=tariffs,
        pending_today={"vitocal": {"pv_kwh": 0.0, "byd_kwh": 0.0, "grid_kwh": 2.0}},
        today_str="2026-12-18",
    )
    assert q_month["consumers"]["vitocal"]["grid_kwh"] == 20.0
    assert q_month["consumers"]["vitocal"]["total_kwh"] == 22.0

    mgr = EnergyPortalManager(data_dir=tmp_path)
    tz = ZoneInfo("Europe/Berlin")
    t0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=tz)
    t1 = datetime(2026, 12, 18, 12, 1, 0, tzinfo=tz)
    t2 = datetime(2026, 12, 18, 12, 1, 30, tzinfo=tz)

    st_charging = {
        "sensor.solarnet_pv_leistung_gesamt_echtzeit": {"state": "3600"},
        "sensor.smart_meter_ts_65a_3_wirkleistung": {"state": "0"},
        "sensor.solarnet_ladeleistung": {"state": "0"},
        "sensor.solarnet_entladeleistung": {"state": "0"},
        "sensor.solarnet_leistung_verbrauch": {"state": "3600"},
        "sensor.wattpilot_1_live_leistung": {"state": "3600"},
        "sensor.wattpilot_33053865_wattpilot_1_carstate": {"state": "Charging"},
        "sensor.e3_vitocal_16_vitocal_leistung_positiv": {"state": "0"},
    }
    assert mgr.integrate_consumer_sources(st_charging, now_ts=100.0, now_local=t0) is False
    assert mgr.integrate_consumer_sources(st_charging, now_ts=160.0, now_local=t1) is True

    st_idle = dict(st_charging)
    st_idle["sensor.wattpilot_1_live_leistung"] = {"state": "0"}
    st_idle["sensor.wattpilot_33053865_wattpilot_1_carstate"] = {"state": "Idle"}
    assert mgr.integrate_consumer_sources(st_idle, now_ts=190.0, now_local=t2) is True

    payload = mgr.build_consumer_mix_payload(ref_date="2026-12-18")
    s1 = payload["wallbox_sessions"]["wattpilot_1"]
    assert s1["active"] is False
    assert abs(s1["pv_kwh"] - 0.06) < 0.002
    assert s1["pv_pct"] == 100.0


def test_v141_ui_and_help_markers() -> None:
    from app.help_registry import DEVICE_HELP, MODAL_HELP, build_ai_help_index

    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    app_js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")

    for marker in (
        "schedOpen: false",
        "toggle-schedules",
        "renderConsumerMixCard",
        "renderVitocalMixCard",
        "ep-mix-bar",
    ):
        assert marker in ep_js, f"Missing energy_portal.js marker: {marker}"

    for marker in ("renderDetailConsumerMixSection", "./api/energy/consumer-mix"):
        assert marker in app_js, f"Missing app.js marker: {marker}"

    for css_cls in (".ep-mix-bar", ".ep-mix-seg.is-pv", ".ep-sched-toggle", ".ep-sched-summary"):
        assert css_cls in css, f"Missing styles.css rule: {css_cls}"

    assert "stromherkunft" in MODAL_HELP["energy_portal"]["keywords"]
    assert "stromherkunft" in DEVICE_HELP["vitocal"]["keywords"]
    assert "stromherkunft" in DEVICE_HELP["wattpilot"]["keywords"]
    assert "Stromherkunft" in build_ai_help_index()


def test_v142_solar_vitocal_join_and_consumer_breakdowns(tmp_path: Path) -> None:
    from app.energy_db import EnergyHistoryDB

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    # Insert solar_5min WITHOUT vitocal_w + vitocal_5min WITH elec_w -> query_solar_day should join it!
    db.upsert_solar_5min(
        [
            {
                "ts_utc": "2026-12-16T10:00:00Z",
                "date_local": "2026-12-16",
                "pv_w": 2000,
                "load_w": 3000,
                "grid_import_w": 1000,
                "grid_export_w": 0,
                "batt_charge_w": 0,
                "batt_discharge_w": 0,
                "batt_soc_pct": 70,
                "ev_w": 0,
            }
        ]
    )
    db.upsert_vitocal_5min(
        [
            {
                "ts_utc": "2026-12-16T10:00:00Z",
                "date_local": "2026-12-16",
                "elec_w": 1850,
            }
        ]
    )
    day_res = db.query_solar_day("2026-12-16")
    assert len(day_res["points"]) == 1
    assert day_res["points"][0]["vitocal_w"] == 1850.0

    # Insert historical solar_daily + vitocal_daily (no consumer_source_daily) -> fallback works!
    db.upsert_solar_daily(
        [
            {
                "date": "2026-12-16",
                "pv_kwh": 10.0,
                "load_kwh": 40.0,
                "self_consumption_kwh": 10.0,
                "grid_export_kwh": 0.0,
                "grid_import_kwh": 30.0,
                "batt_charge_kwh": 2.0,
                "batt_discharge_kwh": 2.0,
                "ev_kwh": 8.0,
            }
        ]
    )
    db.upsert_vitocal_daily([{"date": "2026-12-16", "elec_total_kwh": 20.0}])
    m_res = db.query_solar_month("2026-12")
    d0 = m_res["days"][0]
    assert d0["vitocal_total_kwh"] == 20.0
    assert d0["ev_total_kwh"] == 8.0
    assert d0["rest_total_kwh"] == 12.0
    # direct_prod = 10 - 0 - 2 = 8 kWh; proportional PV share = 8/40 = 20% -> ev_pv=1.6, vit_pv=4.0, rest=2.4
    assert abs(d0["ev_pv_kwh"] - 1.6) < 0.05
    assert abs(d0["vitocal_pv_kwh"] - 4.0) < 0.05
    assert abs(d0["direct_rest_pv_kwh"] - 2.4) < 0.05


def test_v142_original_solarweb_chart_markers() -> None:
    from app.help_registry import MODAL_HELP

    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    for marker in (
        "SOLAR_COLORS",
        "#ecd05b",
        "#9b6bb5",
        "#f97316",
        "#82be66",
        "#949494",
        "#5b9bd5",
        "#5ea844",
        "padMonthDays",
        "ep-hatch-pv",
        '"consumers"',
    ):
        assert marker in ep_js, f"Missing energy_portal.js marker: {marker}"
    for kw in ("verbraucher", "prognose", "flächenkurve"):
        assert kw in MODAL_HELP["energy_portal"]["keywords"]


def test_v143_wattpilot_csv_import_and_history(tmp_path: Path) -> None:
    from app.energy_db import EnergyHistoryDB
    from app.help_registry import MODAL_HELP

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    db.upsert_solar_daily(
        [
            {
                "date": "2026-12-16",
                "pv_kwh": 12.0,
                "load_kwh": 60.0,
                "self_consumption_kwh": 12.0,
                "grid_export_kwh": 0.0,
                "grid_import_kwh": 48.0,
                "batt_charge_kwh": 2.0,
                "batt_discharge_kwh": 2.0,
            }
        ]
    )
    # Add a live measured row for 2026-12-18 (estimated = 0) -> must NOT be overwritten by CSV!
    db.add_consumer_source_deltas(
        "2026-12-18",
        {"wattpilot_1": {"pv_kwh": 5.0, "byd_kwh": 0.0, "grid_kwh": 0.0}},
    )

    sample_csv = (
        '\ufeff"Ladevorgang","ID Chip","ID Chip Name","Eco-Modus [%]","Next-Trip-Modus [%]","Start","Ende","Gesamtzeit","Ladezeit","Energie [kWh]","Netto [EUR]","Steuer [EUR]","Brutto [EUR]","Max. Leistung [kW]","Max. Strom [A]","Zählerstand Anfang [kWh]","Zählerstand Ende [kWh]"\n'
        '"1244","","Ralf","80","0","16/12/2026 07:06:06","16/12/2026 20:44:26","13:38:20","02:32:29","26.561","0.00","0.00","0.00","10.7","16.2","19905.207","19931.768"\n'
        '"1246","","","0","0","18/12/2026 08:00:00","18/12/2026 09:00:00","01:00:00","01:00:00","10.000","0.00","0.00","0.00","10.0","16.0","19958.256","19968.256"\n'
    )
    res = db.import_wattpilot_csv(sample_csv, filename="Wattpilot-33053865-2022-05-09.csv")
    assert res["consumer"] == "wattpilot_1"
    assert res["sessions_imported"] == 2
    assert abs(res["total_kwh"] - 36.56) < 0.02

    # Check live measured 2026-12-18 row was NOT overwritten
    q_live = db.query_consumer_source("day", "2026-12-18", today_str="2026-12-18")
    assert q_live["consumers"]["wattpilot_1"]["pv_kwh"] == 5.0
    assert q_live["has_estimated"] is False

    # Check historical 2026-12-16 row IS estimated & present
    q_hist = db.query_consumer_source("day", "2026-12-16", today_str="2026-12-18")
    assert q_hist["has_estimated"] is True
    assert abs(q_hist["consumers"]["wattpilot_1"]["total_kwh"] - 26.561) < 0.01

    # Check wallbox history query
    hist = db.query_wallbox_history(consumer="wattpilot_1", range_kind="month", ref_date="2026-12")
    assert hist["total_count"] == 2
    assert hist["items"][0]["session_no"] == 1246
    assert hist["items"][1]["chip_name"] == "Ralf"

    # Check UI & help markers
    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    assert "renderWallboxHistoryCard" in ep_js
    assert "data-ep-wb-csv-input" in ep_js
    assert "ladehistorie" in MODAL_HELP["energy_portal"]["keywords"]


def test_v144_solarweb_5min_bulk_import(tmp_path: Path) -> None:
    from app.energy_db import EnergyHistoryDB

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    res = db.upsert_solarweb_5min_bulk(
        solar_5min=[
            ["2025-05-10T10:00:00Z", "2025-05-10", 8400.0, 4200.0, 0.0, 2200.0, 2000.0, 0.0, 72.5, 4200.0, 3000.0, 600.0],
        ],
        solar_daily=[
            {
                "date": "2025-05-10",
                "pv_kwh": 62.5,
                "load_kwh": 28.0,
                "self_consumption_kwh": 24.0,
                "grid_export_kwh": 38.5,
                "grid_import_kwh": 4.0,
                "batt_charge_kwh": 12.0,
                "batt_discharge_kwh": 11.0,
                "ev_kwh": 15.0,
            }
        ],
        consumer_source_daily=[
            ["2025-05-10", "wattpilot_1", 14.5, 0.5, 0.0, 15.0, 0],
            ["2025-05-10", "vitocal", 2.0, 1.0, 0.5, 3.5, 0],
        ],
        label="test_2025",
    )
    assert res == {"solar_5min": 1, "solar_daily": 1, "consumer_source_daily": 2}
    day = db.query_solar_day("2025-05-10")
    assert len(day["points"]) == 1
    assert day["points"][0]["vitocal_w"] == 600.0
    assert day["points"][0]["ev_w"] == 3000.0
    cm = db.query_consumer_source("day", "2025-05-10", today_str="2026-12-18")
    assert cm["has_estimated"] is False
    assert cm["consumers"]["wattpilot_1"]["pv_kwh"] == 14.5
    assert cm["consumers"]["vitocal"]["total_kwh"] == 3.5


def test_v145_solar_thermal_and_vicare_mix_scopes(tmp_path: Path) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.dhw_automation import DEFAULT_DHW_AUTO_CONFIG, DEFAULT_DHW_AUTO_STATE, evaluate_dhw_automation
    from app.energy_portal import EnergyPortalManager
    from app.help_registry import MODAL_HELP
    from app.solar_thermal import SolarThermalTracker, compute_solar_thermal_snapshot

    # 1) Shadow-compensated irradiance via max(MPPT1/6000, MPPT2/3000)
    # MPPT1 (6 kWp garage) shaded -> 600 W (100 W/m²); MPPT2 (3 kWp SE) sunny -> 2100 W (700 W/m²)
    state_sunny = {
        "sensor.heizungskeller_gemeinholzer_mppt_1_dc_leistung": {"state": "600"},
        "sensor.heizungskeller_gemeinholzer_mppt_2_dc_leistung": {"state": "2100"},
        "sensor.e3_vitocal_puffertemperatur": {"state": "44.0"},
        "sensor.e3_vitocal_16_aussentemperatur": {"state": "12.0"},
        "sensor.energy_production_today_4": {"state": "12.0"},
        "sensor.energy_production_today_5": {"state": "20.58"},
        "sensor.energy_production_tomorrow_4": {"state": "15.0"},
        "sensor.energy_production_tomorrow_5": {"state": "25.725"},
    }
    snap = compute_solar_thermal_snapshot(state_sunny)
    assert snap["irradiance_wm2"] == 700.0
    assert snap["active"] is True
    assert snap["thermal_w"] > 1500.0
    assert snap["forecast_today_kwh"] is not None and snap["forecast_today_kwh"] > 0
    assert snap["forecast_tomorrow_kwh"] is not None and snap["forecast_tomorrow_kwh"] > snap["forecast_today_kwh"]

    # 2) Buffer verification & fault hint (UI-only, no push)
    tr = SolarThermalTracker()
    loc = datetime(2026, 6, 15, 11, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    tr.tick(state_sunny, compressor_on=False, now_ts=1000.0, now_local=loc)
    # After 95 min with strong sun and flat buffer -> fault_hint appears
    r_fault = tr.tick(state_sunny, compressor_on=False, now_ts=1000.0 + 5700.0, now_local=loc)
    assert r_fault["snapshot"]["fault_hint"] is not None
    assert r_fault["snapshot"]["buffer_verified"] is False
    # Once buffer rises +2.0 K -> verified and fault_hint cleared
    state_heated = dict(state_sunny)
    state_heated["sensor.e3_vitocal_puffertemperatur"] = {"state": "46.0"}
    r_ok = tr.tick(state_heated, compressor_on=False, now_ts=1000.0 + 5760.0, now_local=loc)
    assert r_ok["snapshot"]["buffer_verified"] is True
    assert r_ok["snapshot"]["fault_hint"] is None

    # 3) Smart DHW Automation defers midday charge when solar thermal >= 800 W & buffer >= 43.5 °C
    cfg = dict(DEFAULT_DHW_AUTO_CONFIG)
    st = dict(DEFAULT_DHW_AUTO_STATE)
    midday_loc = datetime(2026, 6, 15, 13, 15, tzinfo=ZoneInfo("Europe/Berlin"))
    sensors_midday = {
        "ww_temp_c": 45.0,
        "ww_target_c": 49.0,
        "ww_mode": "efficient",
        "ww_boost_active": False,
        "outdoor_temp_c": 16.0,
        "byd_soc_pct": 60.0,
        "pv_power_w": 3000.0,
        "heizstab_starts": 0,
        "solar_thermal_w": 1400.0,
    }
    ev_defer = evaluate_dhw_automation(cfg, st, sensors_midday, now_loc=midday_loc)
    assert ev_defer["action"] is None
    assert "Solarthermie aktiv" in ev_defer["reason"]

    # When buffer drops below 43.5 °C, midday charge still starts despite solar thermal
    sensors_cold = dict(sensors_midday, ww_temp_c=42.8)
    ev_start = evaluate_dhw_automation(cfg, st, sensors_cold, now_loc=midday_loc)
    assert ev_start["action"] == "ww_boost_start"

    # 4) EnergyPortalManager integration + solar_thermal_daily + 4-scope ViCare energy_mix_scopes
    mgr = EnergyPortalManager(data_dir=tmp_path)
    mgr.db.add_solar_thermal_delta("2026-06-15", dkwh=6.4, peak_w=2400.0, dsun_min=180.0, buffer_delta_k=4.2)
    payload = mgr.build_vitocal_payload(state_map=state_sunny, range_kind="month", ref_date="2026-06-15")
    assert set(payload["energy_mix_scopes"].keys()) == {"day", "month", "year", "total"}
    assert payload["solar_thermal"]["yield"]["day"]["heat_kwh"] == 6.4
    assert payload["solar_thermal"]["irradiance_wm2"] == 700.0

    # 5) Frontend & help markers
    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    assert "backupFeedback" in ep_js
    assert "vitocalMixScope" in ep_js
    assert "data-ep-vc-mix-scope" in ep_js
    assert "renderSolarThermalCard" in ep_js
    assert "solarthermie" in MODAL_HELP["energy_portal"]["keywords"]


def test_v1451_tariff_ev_bonus(tmp_path: Path) -> None:
    from app.energy_db import EnergyHistoryDB, compute_solar_revenue_eur

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    saved = db.replace_tariffs(
        [
            {
                "valid_from": "2024-05-15",
                "import_eur_kwh": 0.2551,
                "export_eur_kwh": 0.1122,
                "self_consumption_bonus_eur_kwh": 0.0186,
                "label": "PV #1+#2+#3",
            },
            {
                "valid_from": "2026-12-01",
                "import_eur_kwh": 0.2440,
                "export_eur_kwh": 0.1122,
                "self_consumption_bonus_eur_kwh": 0.0186,
                "label": "VW Naturstrom",
            },
        ]
    )
    assert len(saved) == 2
    assert saved[0]["self_consumption_bonus_eur_kwh"] == 0.0186

    # Verify LEW 2025 numbers: 12440 kWh SC, 5447 kWh export
    rev = compute_solar_revenue_eur(12440.0, 5447.0, 0.2551, 0.1122, 0.0186)
    expected = round(12440.0 * (0.2551 + 0.0186) + 5447.0 * 0.1122, 2)
    assert rev == expected

    # Verify _enrich_solar_revenue includes ev_bonus_eur in feedin_revenue_eur & revenue_eur
    enriched = db._enrich_solar_revenue(
        {"pv_kwh": 100.0, "self_consumption_kwh": 70.0, "grid_export_kwh": 30.0, "load_kwh": 80.0, "grid_import_kwh": 10.0},
        "2025-07-01",
        saved,
    )
    assert enriched["ev_bonus_eur"] == round(70.0 * 0.0186, 2)
    assert enriched["feedin_revenue_eur"] == round(30.0 * 0.1122 + 70.0 * 0.0186, 2)
    assert abs(enriched["revenue_eur"] - (enriched["savings_eur"] + enriched["feedin_revenue_eur"])) <= 0.02


def test_v146_ev_vs_ice_comparison(tmp_path: Path) -> None:
    from app.energy_db import EnergyHistoryDB, compute_ev_vs_ice_comparison
    from app.help_registry import MODAL_HELP

    db = EnergyHistoryDB(tmp_path / "energy_history.db")
    cfg = db.get_ev_comparison_config()
    assert cfg["bev_kwh_per_100km"] == 20.0
    assert cfg["ice_l_per_100km"] == 6.8
    assert cfg["fuel_type"] == "diesel"

    saved = db.save_ev_comparison_config(
        {
            "bev_kwh_per_100km": 20.0,
            "ice_l_per_100km": 6.8,
            "fuel_type": "diesel",
            "fuel_price_eur_l": 1.65,
            "annual_km": 18000,
            "cost_mode": "opportunity",
        }
    )
    assert saved["annual_km"] == 18000.0
    assert db.get_ev_comparison_config()["annual_km"] == 18000.0

    # 2000 kWh total -> 10,000 km; 1600 kWh solar/BYD + 400 kWh grid (100 EUR)
    res = compute_ev_vs_ice_comparison(
        [{"pv_kwh": 1400.0, "byd_kwh": 200.0, "grid_kwh": 400.0, "grid_cost_eur": 100.0}],
        saved,
        export_eur_kwh=0.1122,
        range_kind="year",
    )
    assert res["has_data"] is True
    assert res["charged_km"] == 10000.0
    assert res["ice_liters"] == 680.0
    assert res["ice_eur_per_100km"] == round(6.8 * 1.65, 2)
    assert res["bev_cost_cash_eur"] == 100.0
    assert res["bev_cost_opp_eur"] == round(100.0 + 1600.0 * 0.1122, 2)
    assert res["savings_cash_eur"] > res["savings_opp_eur"] > 800.0
    assert res["co2_saved_kg"] > 1500.0
    assert res["annual"]["home_coverage_pct"] == round((10000.0 / 18000.0) * 100.0, 1)

    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    app_js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "renderEvComparisonCard" in ep_js
    assert "data-ep-ev-mode" in ep_js
    assert "ev_comparison" in app_js
    assert "verbrenner" in MODAL_HELP["energy_portal"]["keywords"]


def test_v147_collapsible_cards_and_period_bars() -> None:
    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    css = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")

    assert "oh_ep_cards_open_v1" in ep_js
    assert "renderCardShell" in ep_js
    assert "renderSolarPeriodBar" in ep_js
    assert "renderTabCollapseBar" in ep_js
    assert "data-ep-card-toggle" in ep_js
    assert "data-ep-cards-all" in ep_js
    for cid in (
        "solar_live",
        "solar_history",
        "solar_mix",
        "solar_ev_cmp",
        "solar_wb_hist",
        "solar_backup",
        "vitocal_live",
        "vitocal_controls",
        "vitocal_dhw_auto",
        "vitocal_schedules",
        "vitocal_history",
        "vitocal_solar_thermal",
        "vitocal_mix",
        "vitocal_backup",
    ):
        assert f'"{cid}"' in ep_js
    assert ".ep-coll-card" in css
    assert ".ep-coll-summary" in css


@pytest.mark.asyncio
async def test_v148_ha_security_and_login_defense(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from app.ha_system import (
        HASystemManager,
        _read_http_ban_config,
        _read_ip_bans,
        _remove_ip_from_bans_file,
        build_ha_system_device,
        classify_http_ban_url,
        extract_ip_from_notification,
        parse_http_ban_entries,
        parse_system_log_entries,
    )
    from app.help_registry import DEVICE_HELP
    from app.voice import parse_voice_command_offline

    # 1. WS system_log/list parsing & http.ban classification
    ws_logs = [
        {
            "name": "homeassistant.components.http.ban",
            "message": [
                "Login attempt or request with invalid authentication from 41.184.206.35.bc.googleusercontent.com (35.206.184.41). Requested URL: '/api/config'. (Mozilla/5.0 (compatible; Scanner/1.0))",
                "Login attempt or request with invalid authentication from 41.184.206.35.bc.googleusercontent.com (35.206.184.41). Requested URL: '/media/test.mp4'. (curl/8.0)",
            ],
            "level": "WARNING",
            "count": 4,
            "timestamp": 1797670000.0,
            "first_occurred": 1797660000.0,
        },
        {
            "name": "homeassistant.components.http.ban",
            "message": [
                "Login attempt or request with invalid authentication from attacker.example.net (203.0.113.55). Requested URL: '/auth/login_flow/abc123'. (Mozilla/5.0)",
            ],
            "level": "WARNING",
            "count": 2,
            "timestamp": 1797671000.0,
            "first_occurred": 1797670500.0,
        },
        {
            "name": "homeassistant.components.recorder",
            "message": ["DB timeout"],
            "level": "ERROR",
            "count": 1,
            "timestamp": 1797671200.0,
        },
    ]

    log_summary = parse_system_log_entries(ws_logs)
    assert log_summary["error_count"] == 1
    assert log_summary["warning_count"] == 6
    assert len(log_summary["entries"]) == 3
    assert log_summary["entries"][0]["source"] == "homeassistant.components.recorder"

    attempts = parse_http_ban_entries(ws_logs)
    assert len(attempts) == 3
    assert classify_http_ban_url("/api/config") == "scanner"
    assert classify_http_ban_url("/media/local/foo.mp4") == "scanner"
    assert classify_http_ban_url("/auth/login_flow/xyz") == "real_login"
    assert classify_http_ban_url("/auth/token") == "real_login"

    by_ip = {}
    for a in attempts:
        by_ip.setdefault(a["ip"], []).append(a)
    assert all(a["classification"] == "scanner" for a in by_ip["35.206.184.41"])
    assert by_ip["35.206.184.41"][0]["hostname"] == "41.184.206.35.bc.googleusercontent.com"
    assert by_ip["203.0.113.55"][0]["classification"] == "real_login"
    assert by_ip["203.0.113.55"][0]["requested_url"] == "/auth/login_flow/abc123"

    assert (
        extract_ip_from_notification(
            "Login attempt or request with invalid authentication from 41.184.206.35.bc.googleusercontent.com (35.206.184.41). See the log for details."
        )
        == "35.206.184.41"
    )

    # 2. .storage/http + configuration.yaml fallback + ip_bans.yaml read/remove
    ha_cfg = tmp_path / "ha_config"
    (ha_cfg / ".storage").mkdir(parents=True)
    (ha_cfg / ".storage" / "http").write_text(
        json.dumps(
            {
                "version": 1,
                "key": "http",
                "data": {"ip_ban_enabled": True, "login_attempts_threshold": -1},
            }
        ),
        encoding="utf-8",
    )
    cfg = _read_http_ban_config(ha_cfg)
    assert cfg["source"] == "storage"
    assert cfg["ip_ban_enabled"] is True
    assert cfg["login_attempts_threshold"] == -1
    assert cfg["ban_inactive_warning"] is True

    # Fallback to configuration.yaml when .storage/http is absent
    ha_cfg_yaml = tmp_path / "ha_config_yaml"
    ha_cfg_yaml.mkdir()
    (ha_cfg_yaml / "configuration.yaml").write_text(
        "http:\n  ip_ban_enabled: true\n  login_attempts_threshold: 5\n",
        encoding="utf-8",
    )
    cfg_yaml = _read_http_ban_config(ha_cfg_yaml)
    assert cfg_yaml["source"] == "yaml"
    assert cfg_yaml["ban_inactive_warning"] is False
    assert cfg_yaml["login_attempts_threshold"] == 5

    bans_file = ha_cfg / "ip_bans.yaml"
    bans_file.write_text(
        "198.51.100.10:\n  banned_at: '2026-12-18T12:00:00+00:00'\n"
        "203.0.113.77:\n  banned_at: '2026-12-19T08:30:00+00:00'\n",
        encoding="utf-8",
    )
    bans = _read_ip_bans(ha_cfg)
    assert {b["ip"] for b in bans} == {"198.51.100.10", "203.0.113.77"}
    assert _remove_ip_from_bans_file(ha_cfg, "198.51.100.10") is True
    assert _remove_ip_from_bans_file(ha_cfg, "198.51.100.10") is False
    assert [b["ip"] for b in _read_ip_bans(ha_cfg)] == ["203.0.113.77"]

    # 3. API routes, PIN protection, and fail-safe auto_dismiss_scanners
    settings = AppSettings(
        data_dir=tmp_path / "data",
        devices_file=tmp_path / "data" / "devices.json",
        subnet="192.168.178.0/24",
        scan_timeout=0.5,
        gen1_poll_interval=60,
        fronius_poll_interval=60,
        admin_pin="0601",
        supervisor_token="test-token",
        supervisor_api_base="http://127.0.0.1:1/api",
        ha_config_dir=ha_cfg,
        arp_table_path=tmp_path / "arp",
    )
    app = create_app(settings)
    rt = app.state.runtime
    rt.store.load_sync()

    dismissed: list[str] = []

    async def _fake_call_service(session, domain: str, service: str, data: dict, *, timeout: float = 5.0) -> bool:
        if domain == "persistent_notification" and service == "dismiss":
            dismissed.append(str(data.get("notification_id") or ""))
            return True
        return True

    # Scenario A: scanner IP -> auto-dismiss triggers when enabled
    scanner_notifs = [
        {
            "notification_id": "http-login",
            "title": "Login attempt failed",
            "message": "Login attempt or request with invalid authentication from 41.184.206.35.bc.googleusercontent.com (35.206.184.41). See the log for details.",
            "created_at": "2026-12-19T06:00:00+00:00",
        }
    ]
    scanner_logs = [ws_logs[0]]

    async def _fake_ws_batch_scanner(commands, *, timeout: float = 8.0):
        return [scanner_logs, scanner_notifs]

    monkeypatch.setattr(rt.ha_client, "call_service", _fake_call_service)
    monkeypatch.setattr(rt.ha_client, "ws_batch", _fake_ws_batch_scanner)

    # Default OFF: must NOT auto-dismiss
    await rt.ha_system.refresh()
    assert dismissed == []
    assert len(rt.ha_system.latest_status["security"]["notifications"]) == 1

    # Enable auto_dismiss_scanners -> MUST auto-dismiss scanner http-login
    await rt.ha_system.set_security_config(auto_dismiss_scanners=True)
    await rt.ha_system.refresh()
    assert dismissed == ["http-login"]
    assert rt.ha_system.latest_status["security"]["notifications"] == []
    assert any(
        ev.get("action") == "auto_dismiss"
        for ev in rt.ha_system.latest_status["security"]["activity_log"]
    )

    # Scenario B: real_login IP -> MUST NEVER auto-dismiss even when enabled!
    dismissed.clear()
    real_login_notifs = [
        {
            "notification_id": "http-login",
            "title": "Login attempt failed",
            "message": "Login attempt or request with invalid authentication from attacker.example.net (203.0.113.55). See the log for details.",
            "created_at": "2026-12-19T07:00:00+00:00",
        }
    ]

    async def _fake_ws_batch_real_login(commands, *, timeout: float = 8.0):
        return [[ws_logs[1]], real_login_notifs]

    monkeypatch.setattr(rt.ha_client, "ws_batch", _fake_ws_batch_real_login)
    await rt.ha_system.refresh()
    assert dismissed == []
    assert len(rt.ha_system.latest_status["security"]["notifications"]) == 1

    # HTTP endpoints + PIN protection
    with TestClient(app) as client:
        # Wrong PIN -> 401
        r_bad = client.post(
            "/api/ha-system/security/unban",
            json={"ip": "203.0.113.77", "pin": "9999"},
        )
        assert r_bad.status_code == 401

        # Correct PIN -> 200 & removed from ip_bans.yaml
        r_ok = client.post(
            "/api/ha-system/security/unban",
            json={"ip": "203.0.113.77", "pin": "0601"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True
        assert _read_ip_bans(ha_cfg) == []

        # Toggle config off
        r_cfg = client.post(
            "/api/ha-system/security/config",
            json={"auto_dismiss_scanners": False},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["auto_dismiss_scanners"] is False

        # Manual dismiss notification
        r_dis = client.post("/api/ha-system/notifications/http-login/dismiss")
        assert r_dis.status_code == 200
        assert "http-login" in dismissed

    # 4. Voice offline parser & help_registry / frontend markers
    ha_dev = build_ha_system_device(rt.ha_system.latest_status)
    res_login = parse_voice_command_offline("Gab es Login-Versuche?", [ha_dev])
    assert "Login" in res_login.reply or "Scanner" in res_login.reply
    res_ban = parse_voice_command_offline("Ist IP-Ban aktiv?", [ha_dev])
    assert "IP-Ban" in res_ban.reply

    assert "login" in DEVICE_HELP["ha_system"]["keywords"]
    assert "ip-ban" in DEVICE_HELP["ha_system"]["keywords"]

    root = Path(__file__).resolve().parents[1]
    app_js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    assert "Sicherheit &amp; Login-Abwehr" in app_js
    assert "dismiss-notif" in app_js
    assert "unban-ip" in app_js
    assert ".ha-sec-badge" in css


def test_v1481_april_2026_missing_heat_repair(tmp_path: Path) -> None:
    from app.energy_db import EnergyHistoryDB

    db_path = tmp_path / "energy_history.db"
    db = EnergyHistoryDB(db_path)
    db.upsert_vitocal_daily(
        [
            {"date": "2026-04-01", "elec_total_kwh": 0.0, "heat_total_kwh": None, "source": "ha_recorder"},
            {"date": "2026-04-02", "elec_total_kwh": 10.0, "heat_total_kwh": None, "source": "ha_recorder"},
            {"date": "2026-04-06", "elec_total_kwh": 10.0, "heat_total_kwh": 25.0, "cop": 2.5, "source": "ha_recorder"},
            {"date": "2026-04-22", "elec_total_kwh": 0.0, "heat_total_kwh": None, "source": "ha_recorder"},
        ]
    )
    db.upsert_vitocal_monthly(
        [{"ym": "2026-04", "elec_total_kwh": 40.0, "heat_total_kwh": 25.0, "cop": 0.63, "source": "pyvicare"}]
    )
    db.upsert_vitocal_yearly(
        [{"year": "2026", "elec_total_kwh": 40.0, "heat_total_kwh": 25.0, "jaz": 0.63, "source": "pyvicare"}]
    )

    # Re-open triggers one-time idempotent repair
    db2 = EnergyHistoryDB(db_path)
    month = db2.query_vitocal_month("2026-04")
    by_date = {d["date"]: d for d in month["days"]}
    assert by_date["2026-04-06"]["heat_total_kwh"] == 25.0
    assert by_date["2026-04-06"]["source"] == "ha_recorder"
    assert by_date["2026-04-02"]["heat_total_kwh"] == 25.0
    assert by_date["2026-04-01"]["elec_total_kwh"] == 10.0
    assert by_date["2026-04-01"]["heat_total_kwh"] == 25.0
    assert by_date["2026-04-22"]["heat_total_kwh"] == 25.0
    assert month["summary"]["heat_total_kwh"] == 100.0
    assert month["summary"]["cop"] == 2.5
    year = db2.query_vitocal_year("2026")
    assert year["summary"]["heat_total_kwh"] == 100.0
    assert year["summary"]["jaz"] == 2.5


def test_v1482_chart_navigation_bounds() -> None:
    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    css = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    assert "function getPeriodBounds(" in ep_js
    assert "function canStepPeriod(" in ep_js
    assert "function clampPeriodDate(" in ep_js
    assert ".ep-date-nav .caretaker-mini-btn:disabled" in css


def test_v1483_fronius_multi_inverter_no_oscillation(tmp_path: Path) -> None:
    from app.controllers import ClientWSManager, DeviceControllerManager
    from app.storage import Device, DeviceStore

    store = DeviceStore(tmp_path / "devices.json")
    mgr = DeviceControllerManager(store=store, ws_bridge=ClientWSManager(), ha_client=None)

    gen24 = Device(id="gen24", ip="192.168.178.10", vendor="Fronius", type="fronius", name="Fronius Gen 24")
    symo_lan = Device(id="symo1", ip="192.168.178.11", vendor="Fronius", type="fronius", name="Fronius Symo 12.5")
    symo_wlan = Device(id="symo2", ip="192.168.178.12", vendor="Fronius", type="fronius", name="Symo WLan Doppelgänger")

    e_gen24 = {"pv_w": 255.0, "grid_w": 22.0, "battery_w": -180.0, "battery_soc": 72.0, "load_w": 97.0}
    e_symo = {"pv_w": 360.0, "grid_w": None, "battery_w": None, "battery_soc": None, "load_w": None}

    r1 = mgr._merge_fronius_site_energy(gen24, e_gen24)
    assert r1["pv_w"] == 255.0
    assert r1["gen24_w"] == 255.0
    assert r1["symo_w"] == 0.0

    r2 = mgr._merge_fronius_site_energy(symo_lan, e_symo)
    assert r2["pv_w"] == 615.0
    assert r2["gen24_w"] == 255.0
    assert r2["symo_w"] == 360.0
    assert r2["load_w"] == 457.0  # 615 + 22 - 180
    assert r2["battery_soc"] == 72.0

    # WLAN duplicate must NOT double-count Symo!
    r3 = mgr._merge_fronius_site_energy(symo_wlan, e_symo)
    assert r3["pv_w"] == 615.0
    assert r3["symo_w"] == 360.0

    # Subsequent GEN24 poll must preserve Symo contribution (no drop back to 221 W!)
    r4 = mgr._merge_fronius_site_energy(gen24, dict(e_gen24, pv_w=221.0))
    assert r4["gen24_w"] == 221.0
    assert r4["symo_w"] == 360.0
    assert r4["pv_w"] == 581.0
    assert r4["load_w"] == 423.0


def test_v1484_live_flow_physical_load_and_no_zero_flicker() -> None:
    from datetime import datetime, timezone
    from app.energy_portal import extract_solar_live_flow

    # Simulates live Symo surplus where HA's sensor.solarnet_leistung_verbrauch erroneously reports 0 W
    state_map = {
        "sensor.solarnet_pv_leistung_gesamt_echtzeit": {"state": "1708"},
        "sensor.solarnet_pv_leistung": {"state": "695"},
        "sensor.solarnet_pv_leistung_2": {"state": "1069"},
        "sensor.smart_meter_ts_65a_3_wirkleistung": {"state": "21"},
        "sensor.solarnet_ladeleistung": {"state": "1279"},
        "sensor.solarnet_entladeleistung": {"state": "0"},
        "sensor.solarnet_leistung_verbrauch": {"state": "0"},
        "sensor.e3_vitocal_16_vitocal_leistung_positiv": {"state": "18"},
    }
    fresh_le = {
        "pv_w": 1764.0,
        "gen24_w": 695.0,
        "symo_w": 1069.0,
        "grid_w": 21.0,
        "battery_w": -1279.0,
        "battery_soc": 73.0,
        "load_w": 506.0,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    flow = extract_solar_live_flow(state_map, latest_energy=fresh_le)
    assert flow["pv"]["total_w"] == 1764.0
    assert flow["grid"]["import_w"] == 21.0
    assert flow["battery"]["charge_w"] == 1279.0
    assert flow["load"]["total_w"] == 506.0
    assert flow["load"]["vitocal_w"] == 18.0
    assert flow["load"]["rest_house_w"] == 488.0


def test_v149_solar_live_kpi_carousel(tmp_path: Path) -> None:
    from app.energy_portal import EnergyPortalManager

    svc = EnergyPortalManager(data_dir=tmp_path)
    db = svc.db
    db.upsert_solar_daily(
        [
            {
                "date": "2026-12-18",
                "pv_kwh": 10.0,
                "load_kwh": 20.0,
                "grid_import_kwh": 12.0,
                "grid_export_kwh": 2.0,
                "batt_charge_kwh": 4.0,
                "batt_discharge_kwh": 4.0,
                "ev_kwh": 5.0,
            }
        ]
    )
    db.upsert_vitocal_monthly(
        [{"ym": "2026-12", "elec_total_kwh": 420.0, "heat_total_kwh": 1500.0, "cop": 3.57}]
    )
    payload = svc.build_solar_payload(state_map={}, range_kind="day")
    lk = payload.get("live_kpis") or {}
    assert set(lk.keys()) == {"day", "month", "year", "total"}
    assert lk["month"]["pv_kwh"] is not None
    assert lk["month"]["vitocal_kwh"] == 420.0
    assert lk["total"]["batt_cycles"] is not None

    root = Path(__file__).resolve().parents[1]
    ep_js = (root / "app" / "static" / "energy_portal.js").read_text(encoding="utf-8")
    css = (root / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    assert "function renderSolarLiveKpis(" in ep_js
    assert "data-ep-kpi-slot" in ep_js
    assert "data-ep-kpi-pause" in ep_js
    assert ".ep-kpi-pager" in css


@pytest.mark.asyncio
async def test_v150_open3e_can_bus_vitocal_provider(tmp_path: Path) -> None:
    from app.vitocal_provider import (
        VitocalProviderConfig,
        execute_vitocal_command,
        extract_vitocal_live_snapshot,
    )

    prov = VitocalProviderConfig(tmp_path / "vitocal_provider.json")
    prov.update(mode="open3e_mqtt")

    state_map = {
        "sensor.vitocal_7471107312373120_connection_status": {"state": "connected", "attributes": {}},
        "sensor.vitocal_7471107312373120_outside_temperature": {"state": "3.5", "attributes": {}},
        "sensor.vitocal_7471107312373120_flow_circuit2_temperature": {"state": "34.5", "attributes": {}},
        "sensor.vitocal_7471107312373120_return_temperature": {"state": "44.9", "attributes": {}},
        "sensor.vitocal_7471107312373120_allengra_flow_rate": {"state": "1230.0", "attributes": {"unit_of_measurement": "L/h"}},
        "binary_sensor.vitocal_7471107312373120_additional_heater_active": {"state": "off", "attributes": {}},
        "binary_sensor.vitocal_7471107312373120_heat_pump_compressor_active": {"state": "on", "attributes": {}},
        "switch.vitocal_7471107312373120_i_want_hot_water": {"state": "on", "attributes": {}},
        "sensor.vitocal_7471107312373120_cop_currently": {"state": "3.3", "attributes": {}},
    }
    snap = extract_vitocal_live_snapshot(state_map, prov)
    assert snap["provider_mode"] == "open3e_mqtt"
    assert snap["open3e_detected"] is True
    assert snap["outdoor_c"] == 3.5
    assert snap["flow_rate_m3h"] == 1.23
    assert snap["rod_active"] is False
    assert snap["compressor_on"] is True
    assert snap["ww_boost_active"] is True
    assert snap["cop_live"] == 3.3

    calls: list[tuple[str, str, dict]] = []

    class _FakeHA:
        enabled = True

        async def call_service(self, session, domain, service, data):
            calls.append((domain, service, data))
            return True

    await execute_vitocal_command(ha_client=_FakeHA(), session=None, provider=prov, action="ww_target_temp", value=50)
    await execute_vitocal_command(ha_client=_FakeHA(), session=None, provider=prov, action="ww_boost_start")
    await execute_vitocal_command(ha_client=_FakeHA(), session=None, provider=prov, action="ww_boost_stop")
    assert calls[0] == ("water_heater", "set_temperature", {"entity_id": "water_heater.vitocal_7471107312373120_water_heater", "temperature": 50.0})
    assert calls[1] == ("switch", "turn_on", {"entity_id": "switch.vitocal_7471107312373120_i_want_hot_water"})
    assert calls[2] == ("switch", "turn_off", {"entity_id": "switch.vitocal_7471107312373120_i_want_hot_water"})
























