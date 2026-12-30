"""select entities for the Luxsin X8/X9/B9 amplifier: input, output, VU meter
style, and PEQ preset.

Input/output are already selectable through the media_player entity
(source/sound_mode), but a standalone select entity is often more
convenient for dashboards and automations that don't otherwise deal with
the media_player domain. Both write through the same coordinator methods
media_player uses, so state stays consistent between the two. Input
options depend on the model (see const.py: INPUT_NAMES_BY_MODEL); output
options are identical for both models.

The integration exposes the 16 styles seen in the legacy X8 capture.
The PEQ selector reads the preset list from sync and writes the selected
index through peqSelect.

API reference: https://github.com/LuxsinAudio/ControllerAPI
"""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    DOMAIN,
    EFFECT_STYLE_NAMES,
    OUTPUT_NAMES,
    input_names_for,
    vu_count,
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

    entities: list[SelectEntity] = []

    if has_fields(raw, "input"):
        entities.append(LuxsinInputSelect(coordinator, entry))
    else:
        _LOGGER.debug("input field missing on this device - select entity not created")

    if has_fields(raw, "output"):
        entities.append(LuxsinOutputSelect(coordinator, entry))
    else:
        _LOGGER.debug("output field missing on this device - select entity not created")

    if has_fields(raw, "vu"):
        entities.append(LuxsinVuStyleSelect(coordinator, entry))
    else:
        _LOGGER.debug("vu field missing on this device - select entity not created")

    entities.append(LuxsinPeqSelect(coordinator, entry))

    if has_fields(raw, "effect_value"):
        entities.append(LuxsinEffectStyleSelect(coordinator, entry))
    else:
        _LOGGER.debug("effect_value field missing on this device - select entity not created")

    if has_fields(raw, "crossfeed_value"):
        entities.append(LuxsinCrossfeedSelect(coordinator, entry))
    else:
        _LOGGER.debug("crossfeed_value field missing on this device - select entity not created")

    if entities:
        async_add_entities(entities)


class LuxsinInputSelect(LuxsinEntity, SelectEntity):
    """Choose the active input. Mirrors media_player's source, as a
    standalone entity."""

    _param = "input"
    _attr_translation_key = "input"
    _attr_icon = "mdi:import"

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, "input_select")

    @property
    def options(self) -> list[str]:
        return input_names_for(self.coordinator.model_key)

    @property
    def current_option(self) -> str | None:
        if self.coordinator.data is None or self.coordinator.data.input is None:
            return None
        idx = self.coordinator.data.input
        names = self.options
        if 0 <= idx < len(names):
            return names[idx]
        return None

    async def async_select_option(self, option: str) -> None:
        names = self.options
        if option not in names:
            _LOGGER.warning("Unknown Luxsin input: %s", option)
            return
        await self.coordinator.async_apply_input(names.index(option))


class LuxsinOutputSelect(LuxsinEntity, SelectEntity):
    """Choose the active output. Mirrors media_player's sound_mode, as a
    standalone entity."""

    _param = "output"
    _attr_translation_key = "output"
    _attr_icon = "mdi:export"
    _attr_options = OUTPUT_NAMES

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, "output_select")

    @property
    def current_option(self) -> str | None:
        if self.coordinator.data is None or self.coordinator.data.output is None:
            return None
        idx = self.coordinator.data.output
        if 0 <= idx < len(OUTPUT_NAMES):
            return OUTPUT_NAMES[idx]
        return None

    async def async_select_option(self, option: str) -> None:
        if option not in OUTPUT_NAMES:
            _LOGGER.warning("Unknown Luxsin output: %s", option)
            return
        await self.coordinator.async_apply_output(OUTPUT_NAMES.index(option))


class LuxsinVuStyleSelect(LuxsinEntity, SelectEntity):
    """Choose the VU meter display style.

    Generic labels follow the numeric style indices.
    """

    _param = "vu"
    _attr_translation_key = "vu_meter_style"
    _attr_icon = "mdi:gauge"

    @property
    def options(self) -> list[str]:
        count = vu_count(self.coordinator.model_key, self.coordinator.data.raw or {})
        return [f"Style {i}" for i in range(count)]

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, "vu_select")

    @property
    def current_option(self) -> str | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get("vu") is None:
            return None
        idx = raw["vu"]
        if 0 <= idx < len(self.options):
            return self.options[idx]
        return None

    async def async_select_option(self, option: str) -> None:
        if option not in self.options:
            _LOGGER.warning("Unknown VU style option: %s", option)
            return
        await self.coordinator.async_apply_param("vu", self.options.index(option))


class LuxsinPeqSelect(LuxsinEntity, SelectEntity):
    """Choose a PEQ preset saved on the device.

    Always created, even if the device currently has zero saved presets -
    `options` is then simply an empty list and `current_option` is None,
    rather than the entity not existing at all. This avoids depending on
    whatever the device's preset list happens to look like at the moment
    Home Assistant starts up: presets added later (directly on the
    device) show up here automatically on the next full sync, without
    needing to reload the integration.

    Child of the PEQ switch (peqEnable, switch.py) - unavailable while
    PEQ processing is turned off.
    """

    _attr_translation_key = "peq_profile"
    _attr_icon = "mdi:equalizer"
    _parent_params = ("peqEnable",)

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, "peq_select")

    @property
    def _slots(self) -> dict[str, int]:
        names: dict[str, int] = {}
        profiles = self.coordinator.data.peq_profiles if self.coordinator.data else None
        for i, profile in enumerate(profiles or []):
            if not isinstance(profile, dict):
                continue
            value = profile.get("name")
            label = value.strip() if isinstance(value, str) else ""
            label = label or f"Slot {i}"
            while label in names:
                label += f" [{i}]"
            names[label] = i
        return names

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.peq_profiles is not None

    @property
    def options(self) -> list[str]:
        return list(self._slots)

    @property
    def current_option(self) -> str | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        idx = raw.get("peqSelect") if raw else None
        if type(idx) is not int:
            return None
        return next((name for name, slot in self._slots.items() if slot == idx), None)

    async def async_select_option(self, option: str) -> None:
        if (slot := self._slots.get(option)) is not None:
            await self.coordinator.async_apply_peq_select(slot)


class LuxsinEffectStyleSelect(LuxsinEntity, SelectEntity):
    """Choose the effect_value EQ preset (0..15).

    Child of Style (effect_enable), which is itself a child of Effects
    (audio_enable) - unavailable unless both are on.
    """

    _param = "effect_value"
    _attr_translation_key = "style_value"
    _attr_icon = "mdi:music-note-eighth"
    _attr_options = EFFECT_STYLE_NAMES
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable", "effect_enable")

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, "effect_value_select")

    @property
    def current_option(self) -> str | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get("effect_value") is None:
            return None
        idx = raw["effect_value"]
        if 0 <= idx < len(EFFECT_STYLE_NAMES):
            return EFFECT_STYLE_NAMES[idx]
        return None

    async def async_select_option(self, option: str) -> None:
        if option not in EFFECT_STYLE_NAMES:
            _LOGGER.warning("Unknown Luxsin effect style: %s", option)
            return
        await self.coordinator.async_apply_param("effect_value", EFFECT_STYLE_NAMES.index(option))


class LuxsinCrossfeedSelect(LuxsinEntity, SelectEntity):
    """Choose a crossfeed preset (Custom requires firmware support).

    Child of Crossfeed (crossfeed_enable), which is itself a child of
    Effects (audio_enable) - unavailable unless both are on.
    """

    _param = "crossfeed_value"
    _attr_translation_key = "crossfeed_value"
    _attr_icon = "mdi:swap-horizontal"
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable", "crossfeed_enable")

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, "crossfeed_value_select")

    @property
    def options(self) -> list[str]:
        return self.coordinator.crossfeed_options

    @property
    def current_option(self) -> str | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or raw.get("crossfeed_value") is None:
            return None
        idx = raw["crossfeed_value"]
        names = self.options
        if 0 <= idx < len(names):
            return names[idx]
        return None

    async def async_select_option(self, option: str) -> None:
        names = self.options
        if option not in names:
            _LOGGER.warning("Unknown Luxsin crossfeed preset: %s", option)
            return
        await self.coordinator.async_apply_param("crossfeed_value", names.index(option))
