"""number entities for the Luxsin X8/X9/B9 amplifier.

Balance is stored in tenths of a dB (-150..150). The brightness slider
uses the inverted 0..2 scale. Subwoofer fields remain available
through the media player raw_status attribute.

API reference: https://github.com/LuxsinAudio/ControllerAPI
"""

from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    BALANCE_MAX_DB,
    BALANCE_MIN_DB,
    BALANCE_SCALE,
    BALANCE_STEP_DB,
    COLOR_GAIN_MAX_DB,
    COLOR_GAIN_MIN_DB,
    COLOR_GAIN_SCALE,
    COLOR_GAIN_STEP_DB,
    DOMAIN,
    LOUDNESS_GAIN_MAX_DB,
    LOUDNESS_GAIN_MIN_DB,
    LOUDNESS_GAIN_SCALE,
    LOUDNESS_GAIN_STEP_DB,
    LOUDNESS_THRESHOLD_MAX_DB,
    SCREEN_BRIGHTNESS_MAX,
    SCREEN_BRIGHTNESS_MIN,
    WIDTH_MAX,
    WIDTH_MIN,
    loudness_threshold_min_for,
)
from .coordinator import LuxsinCoordinator
from .entity import LuxsinEntity, entity_unique_id, has_fields, watch_entities

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: LuxsinCoordinator = hass.data[DOMAIN][entry.entry_id]
    watch_entities(coordinator, entry, async_add_entities, _async_add_entities)


def _async_add_entities(
    coordinator: LuxsinCoordinator,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    raw = coordinator.data.raw if coordinator.data else None

    entities: list[NumberEntity] = []
    if has_fields(raw, "balance"):
        entities.append(LuxsinBalanceNumber(coordinator, entry))
    else:
        _LOGGER.debug("balance field missing on this device - number entity not created")

    if has_fields(raw, "screenLight"):
        entities.append(LuxsinScreenBrightnessNumber(coordinator, entry))
    else:
        _LOGGER.debug("screenLight field missing on this device - number entity not created")

    if has_fields(raw, "width_value"):
        entities.append(LuxsinStereoWidthNumber(coordinator, entry))
    else:
        _LOGGER.debug("width_value field missing on this device - number entity not created")

    if has_fields(raw, "color_bass_gain"):
        entities.append(LuxsinColorGainNumber(coordinator, entry, "color_bass_gain"))
    else:
        _LOGGER.debug("color_bass_gain field missing on this device - number entity not created")

    if has_fields(raw, "color_mid_gain"):
        entities.append(LuxsinColorGainNumber(coordinator, entry, "color_mid_gain"))
    else:
        _LOGGER.debug("color_mid_gain field missing on this device - number entity not created")

    if has_fields(raw, "color_treble_gain"):
        entities.append(LuxsinColorGainNumber(coordinator, entry, "color_treble_gain"))
    else:
        _LOGGER.debug("color_treble_gain field missing on this device - number entity not created")

    if has_fields(raw, "loudness_threshold_gain"):
        entities.append(LuxsinLoudnessThresholdNumber(coordinator, entry))
    else:
        _LOGGER.debug(
            "loudness_threshold_gain field missing on this device - number entity not created"
        )

    if has_fields(raw, "loudness_bass_gain"):
        entities.append(
            LuxsinLoudnessGainNumber(coordinator, entry, "loudness_bass_gain")
        )
    else:
        _LOGGER.debug("loudness_bass_gain field missing on this device - number entity not created")

    if has_fields(raw, "loudness_treble_gain"):
        entities.append(
            LuxsinLoudnessGainNumber(coordinator, entry, "loudness_treble_gain")
        )
    else:
        _LOGGER.debug(
            "loudness_treble_gain field missing on this device - number entity not created"
        )

    if entities:
        async_add_entities(entities)


class LuxsinBalanceNumber(LuxsinEntity, NumberEntity):
    """L/R balance, in dB (raw device field is tenths of a dB, -150..150)."""

    _param = "balance"
    _attr_translation_key = "balance"
    _attr_icon = "mdi:equalizer"
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = "dB"
    _attr_native_min_value = BALANCE_MIN_DB
    _attr_native_max_value = BALANCE_MAX_DB
    _attr_native_step = BALANCE_STEP_DB

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, self._param)

    @property
    def native_value(self) -> float | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get(self._param) is None:
            return None
        return raw[self._param] / BALANCE_SCALE

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_apply_param(self._param, round(value * BALANCE_SCALE))


class LuxsinScreenBrightnessNumber(LuxsinEntity, NumberEntity):
    """Invert the three LCD levels so that 2 is brightest in Home Assistant."""

    _param = "screenLight"
    _attr_translation_key = "screen_brightness"
    _attr_icon = "mdi:brightness-6"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = SCREEN_BRIGHTNESS_MIN
    _attr_native_max_value = SCREEN_BRIGHTNESS_MAX
    _attr_native_step = 1

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, self._param)

    @property
    def native_value(self) -> float | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get(self._param) is None:
            return None
        return SCREEN_BRIGHTNESS_MAX - raw[self._param]

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_apply_param(
            self._param, int(SCREEN_BRIGHTNESS_MAX - value)
        )


class LuxsinStereoWidthNumber(LuxsinEntity, NumberEntity):
    """Stereo width (width_value), raw 0..100, no unit conversion.

    Child of Stereo width (width_enable), which is itself a child of
    Effects (audio_enable) - unavailable unless both are on.
    """

    _param = "width_value"
    _attr_translation_key = "stereo_width_value"
    _attr_icon = "mdi:arrow-expand-horizontal"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = WIDTH_MIN
    _attr_native_max_value = WIDTH_MAX
    _attr_native_step = 1
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable", "width_enable")

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, self._param)

    @property
    def native_value(self) -> float | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get(self._param) is None:
            return None
        return raw[self._param]

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_apply_param(self._param, round(value))


class LuxsinColorGainNumber(LuxsinEntity, NumberEntity):
    """One tone/color band (color_bass_gain / color_mid_gain /
    color_treble_gain), in dB (raw field is integer tenths of a dB,
    -100..100).

    Child of Tone (color_enable), which is itself a child of Effects
    (audio_enable) - unavailable unless both are on.
    """

    _attr_icon = "mdi:equalizer-outline"
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = "dB"
    _attr_native_min_value = COLOR_GAIN_MIN_DB
    _attr_native_max_value = COLOR_GAIN_MAX_DB
    _attr_native_step = COLOR_GAIN_STEP_DB
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable", "color_enable")

    def __init__(
        self, coordinator: LuxsinCoordinator, entry: ConfigEntry, param: str
    ) -> None:
        self._param = param
        self._attr_translation_key = param
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, self._param)

    @property
    def native_value(self) -> float | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get(self._param) is None:
            return None
        return raw[self._param] / COLOR_GAIN_SCALE

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_apply_param(self._param, round(value * COLOR_GAIN_SCALE))


class LuxsinLoudnessGainNumber(LuxsinEntity, NumberEntity):
    """One loudness band (loudness_bass_gain / loudness_treble_gain), in dB
    (raw field is integer tenths of a dB, 0..100).

    Child of Loudness (loudness_enable), which is itself a child of
    Effects (audio_enable) - unavailable unless both are on.
    """

    _attr_icon = "mdi:volume-vibrate"
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = "dB"
    _attr_native_min_value = LOUDNESS_GAIN_MIN_DB
    _attr_native_max_value = LOUDNESS_GAIN_MAX_DB
    _attr_native_step = LOUDNESS_GAIN_STEP_DB
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable", "loudness_enable")

    def __init__(
        self, coordinator: LuxsinCoordinator, entry: ConfigEntry, param: str
    ) -> None:
        self._param = param
        self._attr_translation_key = param
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, self._param)

    @property
    def native_value(self) -> float | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get(self._param) is None:
            return None
        return raw[self._param] / LOUDNESS_GAIN_SCALE

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_apply_param(self._param, round(value * LOUDNESS_GAIN_SCALE))


class LuxsinLoudnessThresholdNumber(LuxsinEntity, NumberEntity):
    """Loudness threshold (loudness_threshold_gain), in dB - the raw value
    IS the dB value directly (not scaled).

    Range differs by model: the X8 API guide documents -40..0,
    the X9 API guide documents -30..0.

    Child of Loudness (loudness_enable), which is itself a child of
    Effects (audio_enable) - unavailable unless both are on.
    """

    _param = "loudness_threshold_gain"
    _attr_translation_key = "loudness_threshold"
    _attr_icon = "mdi:volume-vibrate"
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = "dB"
    _attr_native_max_value = LOUDNESS_THRESHOLD_MAX_DB
    _attr_native_step = 1
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable", "loudness_enable")

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, self._param)

    @property
    def native_min_value(self) -> float:
        return loudness_threshold_min_for(self.coordinator.model_key)

    @property
    def native_value(self) -> float | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get(self._param) is None:
            return None
        return raw[self._param]

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_apply_param(self._param, round(value))
