"""Exercise the real entry lifecycle with a simulated local amplifier."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.luxsin.api import (
    LuxsinClient,
    LuxsinConnectionError,
    LuxsinError,
    LuxsinProtocolError,
    parse_status,
)
from custom_components.luxsin.const import DOMAIN
from custom_components.luxsin.coordinator import LuxsinCoordinator
from custom_components.luxsin.identity import conflict

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")
MAC = "020000000001"
OTHER = "020000000002"


def status(**fields):
    raw = {
        "device": "Luxsin-X8",
        "mac": MAC,
        "volume": 80,
        "input": 1,
        "output": 0,
        "msgCount": 1,
        "peq": [],
    }
    return parse_status({**raw, **fields})


def add(hass, uid=MAC, **data):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, unique_id=uid, data={"host": "amp.local", **data}
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize("failures", [1, 8, 201])
async def test_no_setup_retry_for_mixed_failures(hass, failures):
    entry = add(hass)
    errors = [
        LuxsinConnectionError("HTTP 503"),
        LuxsinProtocolError("gzip"),
        LuxsinProtocolError("invalid JSON"),
        LuxsinConnectionError("timeout"),
    ]
    with (
        patch.object(
            LuxsinClient,
            "async_get_common_status",
            side_effect=[errors[n % 4] for n in range(failures)] + [status()],
        ) as read,
        patch.object(
            LuxsinClient,
            "async_get_full_status",
            side_effect=LuxsinProtocolError("incomplete"),
        ),
        patch.object(LuxsinClient, "async_get_msg_count", return_value=0) as count,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coord = hass.data[DOMAIN][entry.entry_id]
        for i in range(failures):
            assert entry.state is ConfigEntryState.LOADED
            assert not coord.last_update_success
            assert read.await_count == i + 1
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3.1))
            await hass.async_block_till_done()
        assert coord.last_update_success and coord.data.volume == 80
        assert read.await_count == failures + 1
        count.assert_not_called()
        assert await hass.config_entries.async_unload(entry.entry_id)
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(days=1))
        await hass.async_block_till_done()
        count.assert_not_called()


async def test_fixed_cadence_for_day_and_slow_requests(hass):
    c = LuxsinCoordinator(hass, AsyncMock())
    delays = []

    def schedule(hass, delay, fn):
        delays.append(delay)
        return lambda: None

    with (
        patch("custom_components.luxsin.coordinator.async_call_later", schedule),
        patch("custom_components.luxsin.coordinator.monotonic") as clock,
    ):
        for i in range(28800):
            c._attempt = i * 3
            elapsed = (0, 1, 3)[i % 3]
            clock.return_value = c._attempt + elapsed
            c.start()
            assert delays[-1] + elapsed == 3
            c._cancel = None
    c.stop()


async def test_reconnect_same_count_and_late_fields(hass):
    entry = add(hass)
    with (
        patch.object(
            LuxsinClient,
            "async_get_common_status",
            side_effect=[status(), status(volume=33, screenLight=1)],
        ) as read,
        patch.object(
            LuxsinClient,
            "async_get_full_status",
            side_effect=[
                status(msgCount=2),
                status(msgCount=3, screenLight=2),
            ],
        ),
        patch.object(
            LuxsinClient,
            "async_get_msg_count",
            side_effect=[LuxsinConnectionError(), 2, 3],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coord = hass.data[DOMAIN][entry.entry_id]
        await coord.async_refresh()
        assert not coord.last_update_success
        with pytest.raises(LuxsinError):
            await coord.async_apply_volume(100)
        await coord.async_refresh()
        await hass.async_block_till_done()
        assert coord.data.volume == 33 and read.await_count == 2
        key = er.async_get(hass).async_get_entity_id(
            "number", DOMAIN, "luxsin_amp.local_screenLight"
        )
        assert key and hass.states.get(key).state == "1"
        await coord.async_refresh()
        assert hass.states.get(key).state == "unavailable"
        await coord.async_refresh()
        assert hass.states.get(key).state == "0"
        assert len(hass.states.async_all("number")) == 1
        await hass.config_entries.async_unload(entry.entry_id)


async def test_wrong_device_cannot_publish_or_write(hass):
    entry = add(hass)
    with (
        patch.object(
            LuxsinClient,
            "async_get_common_status",
            side_effect=[status(mac=OTHER), status()],
        ),
        patch.object(
            LuxsinClient,
            "async_get_full_status",
            return_value=status(mac=OTHER),
        ),
        patch.object(LuxsinClient, "async_get_msg_count", return_value=2),
        patch.object(LuxsinClient, "async_set_param") as write,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        c = hass.data[DOMAIN][entry.entry_id]
        assert not c.last_update_success and c.data is None
        assert entry.unique_id == MAC and "device_id" not in entry.data
        await c.async_refresh()
        await hass.async_block_till_done()
        assert c.last_update_success
        await c.async_refresh()
        assert not c.last_update_success
        assert entry.data["device_id"] == entry.unique_id == MAC
        with pytest.raises(LuxsinError):
            await c.async_apply_volume(105)
        write.assert_not_called()
        await hass.config_entries.async_unload(entry.entry_id)


def test_identity_checks_both_fields_and_conflicts(hass):
    legacy = add(hass, "legacy", device_id="02:00:00:00:00:01")
    assert conflict(hass, MAC) == "already_configured"
    assert conflict(hass, OTHER, legacy) == "wrong_device"
    current = add(hass, OTHER)
    assert conflict(hass, MAC, current) == "wrong_device"
    assert conflict(hass, OTHER) == "already_configured"


async def test_only_latest_volume_is_sent(hass):
    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    c.data = status()
    started = asyncio.Event()
    release = asyncio.Event()

    async def write(key, value):
        started.set()
        await release.wait()

    client.async_set_param.side_effect = write
    first = asyncio.create_task(c.async_apply_volume(55))
    await started.wait()
    tasks = [asyncio.create_task(c.async_apply_volume(n)) for n in (60, 65, 70, 53)]
    await asyncio.sleep(0)
    assert c.data.volume == 53
    release.set()
    await asyncio.gather(first, *tasks)
    assert [a.args[1] for a in client.async_set_param.await_args_list] == [55, 53]


@pytest.mark.parametrize(
    "method,args",
    [
        ("async_apply_input", (2,)),
        ("async_apply_output", (1,)),
        ("async_apply_param", ("balance", 0)),
        ("async_apply_led", (1, (3, 4, 5))),
    ],
)
async def test_write_error_bypasses_counter(hass, method, args):
    client = AsyncMock()
    client.async_get_common_status.return_value = status(
        balance=1, led_enable=0, led_red=1, led_green=2, led_blue=3
    )
    client.async_set_param.side_effect = LuxsinConnectionError()
    client.async_set_params.side_effect = LuxsinConnectionError()
    c = LuxsinCoordinator(hass, client)
    await c.async_refresh()
    with pytest.raises(LuxsinError):
        await getattr(c, method)(*args)
    if method == "async_apply_led":
        client.async_set_params.assert_awaited_once_with(
            {"led_enable": 1, "led_red": 3, "led_green": 4, "led_blue": 5}
        )
    assert client.async_get_common_status.await_count == 2
    client.async_get_msg_count.assert_not_called()


async def test_stale_peq_selection_and_pending_volume_after_output_change(hass):
    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    c.data = status(peq=[{"name": "first"}], peqSelect=0)
    client.async_get_full_status.return_value = status(
        peq=[{"name": "replacement"}], peqSelect=0
    )
    client.async_get_common_status.return_value = status(output=1)
    async with c._lock:
        pending = asyncio.create_task(c.async_apply_peq_select(0))
        await asyncio.sleep(0)
        c.data = status(peq=[{"name": "replacement"}], peqSelect=0)
    with pytest.raises(LuxsinError, match="profiles changed"):
        await pending
    client.async_set_param.assert_not_called()
    async with c._lock:
        route = asyncio.create_task(c.async_apply_output(1))
        volume = asyncio.create_task(c.async_apply_volume(155))
        await asyncio.sleep(0)
    await route
    with pytest.raises(LuxsinError, match="state changed"):
        await volume
    client.async_set_param.assert_awaited_once_with("output", 1)


async def test_recovery_during_sync_and_shutdown(hass):
    entry = add(hass)
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    with (
        patch.object(LuxsinClient, "async_get_common_status", return_value=status()),
        patch.object(LuxsinClient, "async_get_msg_count", side_effect=slow),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
        await started.wait()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await cancelled.wait()
        assert entry.entry_id not in hass.data[DOMAIN]


async def test_counter_protocol_error_and_partial_sync_recover(hass):
    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    client.async_get_full_status.side_effect = [
        LuxsinProtocolError("gzip"),
        status(volume=42),
    ]
    client.async_get_msg_count.side_effect = LuxsinProtocolError("msgCount")
    client.async_get_common_status.return_value = status(peq=None, volume=41)
    await c.async_refresh()
    await c.async_refresh()
    assert c.data.volume == 41 and c.data.peq_profiles is None
    await c.async_refresh()
    assert c.last_update_success and c.data.volume == 41
    client.async_get_full_status.assert_awaited_once()
    c._full_retry = 0
    await c.async_refresh()
    assert c.data.volume == 42 and c.data.peq_profiles == []
    client.async_get_msg_count.assert_awaited_once()


async def test_x9_ignores_out_of_range_brightness_across_reload(hass):
    entry = add(hass)
    with patch.object(
        LuxsinClient,
        "async_get_common_status",
        side_effect=[
            status(device="Luxsin-X9", screenLight=55),
            status(device="Luxsin-X9", screenLight=1),
        ],
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator.last_update_success
        assert "screenLight" not in coordinator.data.raw
        assert "x9_percent_brightness" not in entry.data
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        key = er.async_get(hass).async_get_entity_id(
            "number", DOMAIN, "luxsin_amp.local_screenLight"
        )
        assert key and hass.states.get(key).attributes["max"] == 2
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_b9_full_capabilities_and_private_diagnostics(hass):
    from custom_components.luxsin.const import FLAGS
    from custom_components.luxsin.diagnostics import async_get_config_entry_diagnostics

    entry = add(hass)
    fields = {name: 1 for name in FLAGS}
    device = status(
        device="Luxsin-B9",
        input=4,
        bt_status=2,
        bt_title="private",
        alias="private",
        audioFormat="PCM",
        peq=[{"name": "private"}],
        peqSelect=0,
        effect_value=0,
        crossfeed_value=3,
        width_value=25,
        screenLight=2,
        vu_count=18,
        vu=17,
        led_red=10,
        led_green=20,
        led_blue=30,
        balance=20,
        color_bass_gain=2,
        color_mid_gain=3,
        color_treble_gain=4,
        loudness_threshold_gain=-40,
        loudness_bass_gain=6,
        loudness_treble_gain=7,
        **fields,
    )
    with (
        patch.object(LuxsinClient, "async_get_common_status", return_value=device),
        patch.object(LuxsinClient, "async_set_param") as write,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for domain, count in {
            "light": 1,
            "media_player": 1,
            "switch": 8,
            "sensor": 2,
            "number": 9,
            "select": 6,
        }.items():
            states = hass.states.async_all(domain)
            assert len(states) == count
            assert all(s.state not in {"unknown", "unavailable"} for s in states)
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert diag["model"] == "b9" and diag["peq_slots"] == 1
        for value in ("private", MAC, "amp.local"):
            assert value not in str(diag)
        c = hass.data[DOMAIN][entry.entry_id]
        await c.async_apply_param("audio_enable", 0)
        write.assert_awaited_once_with("audio_enable", 0)
        assert any(s.state == "unavailable" for s in hass.states.async_all("number"))
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_disabled_polling_and_same_counter_cache(hass):
    entry = add(hass)
    hass.config_entries.async_update_entry(entry, pref_disable_polling=True)
    with (
        patch.object(
            LuxsinClient, "async_get_common_status", return_value=status()
        ) as read,
        patch.object(
            LuxsinClient, "async_get_full_status", return_value=status()
        ) as full,
        patch.object(LuxsinClient, "async_get_msg_count", return_value=1) as count,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        c = hass.data[DOMAIN][entry.entry_id]
        assert c._cancel is None
        await c.async_refresh()
        read.assert_awaited_once()
        count.assert_awaited_once()
        c._last_sync -= 61
        await c.async_refresh()
        full.assert_awaited_once()
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_route_change_rejects_queued_volume_and_rebases_ha_steps(hass):
    entry = add(hass)
    device = status(volume=40)

    async def read():
        return device

    async def send(key, value):
        nonlocal device
        if key == "output":
            device = status(volume=40, output=value)

    with (
        patch.object(LuxsinClient, "async_get_common_status", side_effect=read),
        patch.object(LuxsinClient, "async_get_full_status", side_effect=read),
        patch.object(LuxsinClient, "async_set_param", side_effect=send) as write,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        try:
            c = hass.data[DOMAIN][entry.entry_id]
            mp = hass.states.async_entity_ids("media_player")[0]

            async def call(name, **kwargs):
                await hass.services.async_call(
                    "media_player", name, {"entity_id": mp, **kwargs}, blocking=True
                )

            for index, mode in [(2, "Headphone"), (0, "XLR")]:
                async with c._lock:
                    route = asyncio.create_task(
                        call("select_sound_mode", sound_mode=mode)
                    )
                    for _ in range(5):
                        await asyncio.sleep(0)
                    volume = asyncio.create_task(call("volume_set", volume_level=0.9))
                    for _ in range(5):
                        await asyncio.sleep(0)
                results = await asyncio.gather(route, volume, return_exceptions=True)
                assert results[0] is None and isinstance(results[1], LuxsinError)
                assert (
                    c.data.output == index
                    and c.data.volume == c.data.raw["volume"] == 40
                )
                assert hass.states.get(mp).attributes["volume_level"] == 0.2
                await call("volume_down")
                assert [x.args for x in write.await_args_list] == [
                    ("output", index),
                    ("volume", 39),
                ]
                write.reset_mock()
        finally:
            await hass.config_entries.async_unload(entry.entry_id)


async def test_slow_basic_status_gets_whole_timeout(hass):
    client = AsyncMock()

    async def full():
        await asyncio.sleep(2.2)
        return status()

    async def common():
        await asyncio.sleep(1.3)
        return status(peq=None)

    client.async_get_common_status.side_effect = common
    client.async_get_full_status.side_effect = full
    c = LuxsinCoordinator(hass, client)
    await c.async_refresh()
    assert c.last_update_success and c.data.volume == 80
    client.async_get_full_status.assert_not_awaited()
    await c.async_refresh()
    assert c.data.peq_profiles == []


async def test_bluetooth_serialized_intents(hass):
    from custom_components.luxsin.media_player import LuxsinMediaPlayer

    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    device = status(input=4, bt_status=1)
    c.data = device
    player = LuxsinMediaPlayer(c, add(hass))

    async def read():
        return device

    async def toggle(key, value):
        nonlocal device
        assert (key, value) == ("bt_play", 1)
        device = status(input=4, bt_status=3 - device.raw["bt_status"])

    client.async_get_common_status.side_effect = read
    client.async_get_full_status.side_effect = read
    client.async_set_param.side_effect = toggle
    await asyncio.gather(player.async_media_play(), player.async_media_play())
    assert client.async_set_param.await_count == 1
    await player.async_media_pause()
    assert device.raw["bt_status"] == 1 and client.async_set_param.await_count == 2
    device = status(input=4, bt_status=0)
    await player.async_media_play()
    assert client.async_set_param.await_count == 2


async def test_dropped_ack_does_not_replay_command(hass, socket_enabled):
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    from yarl import URL

    requests = []

    async def accept(reader, writer):
        try:
            requests.append((await reader.readuntil(b"\r\n\r\n")).splitlines()[0])
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(accept, "127.0.0.1", 0) as server:
        client = LuxsinClient("127.0.0.1", async_get_clientsession(hass))
        client._base = URL.build(
            scheme="http", host="127.0.0.1", port=server.sockets[0].getsockname()[1]
        )
        with pytest.raises(LuxsinConnectionError):
            await client.async_set_param("bt_next", 1)
    assert len(requests) == 1 and b"bt_next=1" in requests[0]


async def test_single_request_per_offline_cycle(hass):
    client = AsyncMock()
    client.async_get_common_status.side_effect = LuxsinConnectionError("refused")
    c = LuxsinCoordinator(hass, client)
    for _ in range(10):
        await c.async_refresh()
    assert not c.last_update_success and c.failed_reads == 10
    assert client.async_get_common_status.await_count == 10
    client.async_get_full_status.assert_not_called()
    client.async_get_common_status.side_effect = None
    client.async_get_common_status.return_value = status(peq=None)
    await c.async_refresh()
    assert c.last_update_success and c.failed_reads == 0 and c.data.volume == 80


async def test_missing_counter_and_unchanged_data(hass):
    from homeassistant.core import callback

    from custom_components.luxsin.api import LuxsinHTTPError

    client = AsyncMock()
    client.async_get_msg_count.side_effect = LuxsinHTTPError("msgCount: HTTP 404")
    client.async_get_common_status.side_effect = [
        status(),
        status(peq=None),
        status(peq=None, volume=50),
    ]
    c = LuxsinCoordinator(hass, client)
    await c.async_refresh()
    seen = []

    @callback
    def changed():
        seen.append(c.data.volume)

    unsub = c.async_add_listener(changed)
    await c.async_refresh()
    assert c.last_update_success and not seen
    await c.async_refresh()
    assert seen == [50] and c.data.peq_profiles == []
    client.async_get_msg_count.assert_awaited_once()
    client.async_get_full_status.assert_not_awaited()
    unsub()


async def test_full_only_model_and_unknown_mac(hass):
    client = AsyncMock()
    client.async_get_common_status.side_effect = LuxsinProtocolError("unsupported")
    client.async_get_full_status.return_value = status(mac=None)
    client.async_get_device_id.return_value = MAC
    client.async_get_msg_count.return_value = 1
    c = LuxsinCoordinator(hass, client, add(hass))
    await c.async_refresh()
    assert c.last_update_success and c.data.raw["mac"] == MAC
    await c.async_refresh()
    client.async_get_msg_count.assert_awaited_once()
    client.async_get_full_status.assert_awaited_once()
    await c.async_apply_volume(33)
    await c.async_refresh()
    assert client.async_get_full_status.await_count == 2
    client.async_get_common_status.assert_awaited_once()


async def test_power_readback_with_polling_disabled(hass):
    entry = add(hass)
    hass.config_entries.async_update_entry(entry, pref_disable_polling=True)
    client = AsyncMock()
    c = LuxsinCoordinator(hass, client, entry)
    c.data = status()
    client.async_set_param.side_effect = LuxsinConnectionError("lost power ack")
    client.async_get_common_status.side_effect = [
        status(),
        LuxsinConnectionError("off"),
        status(),
    ]
    with pytest.raises(LuxsinError):
        await c.async_send_command("power", 1)
    assert c.last_update_success and not c._blocked
    client.async_set_param.side_effect = None
    await c.async_send_command("power", 1)
    assert not c.last_update_success
    with pytest.raises(LuxsinError):
        await c.async_apply_volume(55)
    await c.async_refresh()
    await c.async_apply_volume(55)
    assert c.data.volume == 55 and c._cancel is None


async def test_firmware_custom_crossfeed_and_missing_volume(hass):
    from custom_components.luxsin.sensor import LuxsinVolumeRawSensor

    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    client.async_get_common_status.side_effect = [
        status(crossfeed_value=3, volume=None),
        status(crossfeed_value=0),
        status(crossfeed_value=0, version="changed"),
    ]
    sensor = LuxsinVolumeRawSensor(c, add(hass))
    await c.async_refresh()
    assert not sensor.available and "Custom" in c.crossfeed_options
    await c.async_apply_param("crossfeed_value", 0)
    await c.async_refresh()
    assert sensor.available and "Custom" in c.crossfeed_options
    await c.async_apply_param("crossfeed_value", 3)
    await c.async_refresh()
    assert "Custom" not in c.crossfeed_options


async def test_volume_readback_failure_requires_recovery(hass):
    from custom_components.luxsin.media_player import LuxsinMediaPlayer

    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    c.data = status(volume=40)
    player = LuxsinMediaPlayer(c, add(hass))
    client.async_set_param.side_effect = [LuxsinConnectionError("no ack"), None]
    client.async_get_common_status.side_effect = [
        LuxsinConnectionError("offline"),
        status(volume=32),
    ]
    with pytest.raises(LuxsinError):
        await c.async_apply_volume(180)
    assert (
        c.data.volume is None
        and "volume" not in c.data.raw
        and not c.last_update_success
    )
    with pytest.raises(LuxsinError):
        await c.async_apply_volume(179)
    await c.async_refresh()
    await player.async_volume_down()
    assert [call.args for call in client.async_set_param.await_args_list] == [
        ("volume", 180),
        ("volume", 31),
    ]


async def test_basic_readback_keeps_slots_but_checks_before_selection(hass):
    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    client.async_get_common_status.side_effect = [
        status(peq=[{"name": "P"}], peqSelect=0),
        status(peq=None, peqSelect=0),
    ]
    client.async_get_full_status.return_value = status(peq=[{"name": "Q"}], peqSelect=0)
    await c.async_refresh()
    await c.async_apply_volume(75)
    await c.async_refresh()
    assert c.data.peq_profiles == [{"name": "P"}]
    client.async_get_full_status.assert_not_awaited()
    with pytest.raises(LuxsinError, match="profiles changed"):
        await c.async_apply_peq_select(0)
    client.async_set_param.assert_awaited_once_with("volume", 75)


async def test_delayed_bluetooth_toggle_does_not_stall_on_cached_counter(hass):
    client = AsyncMock()
    c = LuxsinCoordinator(hass, client)
    c.data = status(input=4, bt_status=1)
    client.async_get_common_status.side_effect = [
        status(input=4, bt_status=1),
        status(input=4, bt_status=1),
        status(input=4, bt_status=2),
    ]
    client.async_get_msg_count.return_value = 1
    await c.async_set_playback(True)
    await c.async_set_playback(True)
    client.async_set_param.assert_awaited_once_with("bt_play", 1)
    await c.async_refresh()
    assert c.data.raw["bt_status"] == 2
    client.async_get_msg_count.assert_not_awaited()
