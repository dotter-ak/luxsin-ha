"""End-to-end config-entry setup and unload tests."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, CONF_HOST, STATE_UNAVAILABLE
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.luxsin.api import LuxsinConnectionError, LuxsinStatus
from custom_components.luxsin.const import CONF_ENTITY_ID_PREFIX, DOMAIN

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.mark.parametrize("reconnect", [True, False])
async def test_setup_while_offline(hass, reconnect) -> None:
    status = LuxsinStatus(
        volume=100,
        input=0,
        output=0,
        raw={
            "device": "Luxsin-X8",
            "mac": "AA:BB:CC:DD:EE:FF",
            "version": "1.0",
            "volume": 100,
            "input": 0,
            "output": 0,
            "audioFormat": "PCM 44.1 kHz",
            "screenLight": 1,
            "dsp_enable": 1,
            "led_enable": 1,
            "led_red": 255,
            "led_green": 0,
            "led_blue": 0,
        },
        peq_profiles=[],
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id="legacy-host",
        data={CONF_HOST: "legacy-host"},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    existing_input = registry.async_get_or_create(
        "select", DOMAIN, "luxsin_legacy-host_input_select", config_entry=entry
    )

    with (
        patch(
            "custom_components.luxsin.api.LuxsinClient.async_get_common_status",
            side_effect=[LuxsinConnectionError("offline"), status],
        ) as get_status,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert entry.unique_id == "legacy-host"
        media_player_id = registry.async_get_entity_id(
            "media_player", DOMAIN, "luxsin_legacy-host_media_player"
        )
        assert media_player_id is not None
        assert hass.states.get(media_player_id).state == STATE_UNAVAILABLE

        if not reconnect:
            assert await hass.config_entries.async_unload(entry.entry_id)

        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
        await hass.async_block_till_done()

        if not reconnect:
            assert get_status.await_count == 1
            return

        assert get_status.await_count == 2
        assert entry.state is ConfigEntryState.LOADED
        assert entry.unique_id == "aabbccddeeff"
        assert hass.states.get(media_player_id).state != STATE_UNAVAILABLE
        assert hass.states.get(existing_input.entity_id).state != STATE_UNAVAILABLE
        for platform, suffix in (
            ("sensor", "audio_format"),
            ("number", "screenLight"),
            ("switch", "dsp_enable"),
            ("light", "led"),
        ):
            entity_id = registry.async_get_entity_id(
                platform, DOMAIN, f"luxsin_legacy-host_{suffix}"
            )
            assert entity_id is not None
            assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
        device_id = registry.async_get(media_player_id).device_id
        assert device_id is not None
        assert registry.async_get(existing_input.entity_id).device_id == device_id
        device = dr.async_get(hass).async_get(device_id)
        assert device is not None
        assert device.model == "Luxsin-X8"
        assert device.sw_version == "1.0"
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_setup_and_unload_keep_legacy_entity_unique_id(hass) -> None:
    status = LuxsinStatus(
        volume=100,
        input=0,
        output=0,
        raw={
            "device": "Luxsin-X8",
            "mac": "AA:BB:CC:DD:EE:FF",
            "version": "1.0",
            "volume": 100,
            "input": 0,
            "output": 0,
            "audioFormat": "PCM 44.1 kHz",
        },
        peq_profiles=[],
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id="old-host",
        data={
            CONF_HOST: "new-host",
            CONF_ENTITY_ID_PREFIX: "old-host",
        },
    )
    entry.add_to_hass(hass)

    registry = er.async_get(hass)
    existing = registry.async_get_or_create(
        "media_player",
        DOMAIN,
        "luxsin_old-host_media_player",
        suggested_object_id="existing_luxsin",
        config_entry=entry,
    )

    with (
        patch(
            "custom_components.luxsin.api.LuxsinClient.async_get_msg_count",
            return_value=1,
        ),
        patch(
            "custom_components.luxsin.api.LuxsinClient.async_get_common_status",
            return_value=status,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    entity_id = registry.async_get_entity_id(
        "media_player", DOMAIN, "luxsin_old-host_media_player"
    )
    assert entity_id == existing.entity_id
    assert entry.unique_id == "aabbccddeeff"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    # Home Assistant keeps the registry-backed entity as a restored,
    # unavailable state after unload; it must not be replaced or removed.
    unloaded_state = hass.states.get(entity_id)
    assert unloaded_state is not None
    assert unloaded_state.state == STATE_UNAVAILABLE


async def test_volume_service_updates_state_before_device_response(hass) -> None:
    status = LuxsinStatus(
        volume=100,
        input=0,
        output=0,
        raw={
            "device": "Luxsin-X8",
            "mac": "AA:BB:CC:DD:EE:FF",
            "volume": 100,
            "input": 0,
            "output": 0,
        },
        peq_profiles=[],
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_HOST: "luxsin.local", CONF_ENTITY_ID_PREFIX: "luxsin.local"},
    )
    entry.add_to_hass(hass)
    write_started = asyncio.Event()
    release_write = asyncio.Event()

    async def delayed_write(param: str, value: int) -> None:
        write_started.set()
        await release_write.wait()

    with (
        patch(
            "custom_components.luxsin.api.LuxsinClient.async_get_msg_count",
            return_value=1,
        ),
        patch(
            "custom_components.luxsin.api.LuxsinClient.async_get_common_status",
            return_value=status,
        ),
        patch(
            "custom_components.luxsin.api.LuxsinClient.async_set_param",
            side_effect=delayed_write,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        media_player_id = registry.async_get_entity_id(
            "media_player", DOMAIN, "luxsin_luxsin.local_media_player"
        )
        sensor_id = registry.async_get_entity_id(
            "sensor", DOMAIN, "luxsin_luxsin.local_volume_raw"
        )
        assert media_player_id is not None
        assert sensor_id is not None

        service_call = asyncio.create_task(
            hass.services.async_call(
                "media_player",
                "volume_set",
                {ATTR_ENTITY_ID: media_player_id, "volume_level": 0.75},
                blocking=True,
            )
        )
        await write_started.wait()
        await asyncio.sleep(0)

        assert not service_call.done()
        assert hass.states.get(media_player_id).attributes["volume_level"] == 0.75
        assert hass.states.get(sensor_id).state == "150"

        release_write.set()
        await service_call
