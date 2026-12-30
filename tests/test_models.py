"""Check model-dependent reads and writes without sending commands to hardware."""

from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.luxsin.api import LuxsinError, parse_status
from custom_components.luxsin.const import DOMAIN
from custom_components.luxsin.coordinator import LuxsinCoordinator
from custom_components.luxsin.media_player import LuxsinMediaPlayer
from custom_components.luxsin.number import (
    LuxsinLoudnessThresholdNumber,
    LuxsinScreenBrightnessNumber,
)
from custom_components.luxsin.select import (
    LuxsinCrossfeedSelect,
    LuxsinEffectStyleSelect,
    LuxsinInputSelect,
    LuxsinOutputSelect,
    LuxsinPeqSelect,
    LuxsinVuStyleSelect,
)


@pytest.fixture
def entry():
    return MockConfigEntry(domain=DOMAIN, data={"host": "amp"})


async def configured(hass, model, **params):
    client = AsyncMock()
    raw = {
        "device": "Luxsin-" + model,
        "volume": 30,
        "input": 0,
        "output": 0,
        "peq": [],
        "screenLight": 1,
        "vu": 0,
        "crossfeed_value": 0,
        "loudness_threshold_gain": -25,
    }
    device = {**raw, **params}
    client.async_get_common_status.side_effect = lambda: parse_status(device)
    client.async_get_full_status.side_effect = lambda: parse_status(device)
    client.async_set_param.side_effect = lambda key, value: device.update({key: value})
    c = LuxsinCoordinator(hass, client)
    await c.async_refresh()
    return c


@pytest.mark.parametrize(
    ("model", "vu", "custom", "threshold"),
    [
        ("X8", 16, False, -40),
        ("X8", 17, True, -40),
        ("X9", 17, True, -30),
        ("B9", 18, True, -40),
    ],
)
async def test_capabilities(hass, entry, model, vu, custom, threshold):
    raw = (
        {"crossfeed_custom_fc": 700, "crossfeed_custom_gain": 60}
        if custom and model == "X8"
        else {}
    )
    c = await configured(
        hass,
        model,
        vu_count=vu,
        vu=vu - 1,
        **raw,
    )
    assert c.model_key == model.lower()
    styles = LuxsinVuStyleSelect(c, entry)
    assert len(styles.options) == vu
    assert styles.state == f"Style {vu - 1}"
    await styles.async_select_option(styles.options[-1])
    c.client.async_set_param.assert_awaited_with("vu", vu - 1)
    with pytest.raises(LuxsinError):
        await c.async_apply_param("vu", vu)
    assert ("Custom" in LuxsinCrossfeedSelect(c, entry).options) == custom
    assert LuxsinLoudnessThresholdNumber(c, entry).native_min_value == threshold


@pytest.mark.parametrize("model", ["X8", "X9", "B9"])
async def test_screen_brightness_levels(hass, entry, model):
    c = await configured(hass, model, screenLight=2)
    screen = LuxsinScreenBrightnessNumber(c, entry)
    assert screen.native_min_value == 0
    assert screen.native_max_value == 2
    assert screen.native_step == 1
    assert screen.native_value == 0
    for level, raw in ((1, 1), (2, 0), (0, 2)):
        await screen.async_set_native_value(level)
        c.client.async_set_param.assert_awaited_with("screenLight", raw)
        assert screen.native_value == level
    with pytest.raises(LuxsinError):
        await c.async_apply_param("screenLight", 3)
    assert c.client.async_set_param.await_count == 3


async def test_b9_sources(hass, entry):
    c = await configured(hass, "B9")
    player = LuxsinMediaPlayer(c, entry)
    selector = LuxsinInputSelect(c, entry)
    assert (
        player.source_list
        == selector.options
        == [
            "USB-B",
            "USB-C",
            "Coaxial",
            "Optical",
            "Bluetooth",
            "IIS",
            "Audio-in",
            "Local",
        ]
    )
    for i, source in enumerate(player.source_list):
        await selector.async_select_option(source)
        c.client.async_set_param.assert_awaited_with("input", i)
        assert player.source == selector.state == source
    for i, output in enumerate(player.sound_mode_list):
        await player.async_select_sound_mode(output)
        c.client.async_set_param.assert_awaited_with("output", i)
        assert LuxsinOutputSelect(c, entry).state == output


async def test_peq_slots(hass, entry):
    c = await configured(
        hass,
        "B9",
        peq=[{"name": "A"}, None, {"name": "A"}, {"name": 77}, {"name": "Slot 3"}],
        peqSelect=2,
        peqEnable=1,
    )
    select = LuxsinPeqSelect(c, entry)
    assert select.options == ["A", "A [2]", "Slot 3", "Slot 3 [4]"]
    assert select.state == "A [2]"
    await select.async_select_option("A [2]")
    c.client.async_set_param.assert_awaited_once_with("peqSelect", 2)
    with pytest.raises(LuxsinError):
        await c.async_apply_peq_select(1)


async def test_unknown_enum_not_selectable(hass, entry):
    c = await configured(hass, "X8")
    c.data.input = c.data.output = 99
    c.data.raw.update(vu=99, effect_value=99, crossfeed_value=99)
    for cls in (
        LuxsinInputSelect,
        LuxsinOutputSelect,
        LuxsinVuStyleSelect,
        LuxsinEffectStyleSelect,
        LuxsinCrossfeedSelect,
    ):
        entity = cls(c, entry)
        assert entity.current_option is entity.state is None
