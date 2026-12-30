"""switch entities for the Luxsin X8/X9/B9 amplifier.

Each switch maps one boolean (0/1) JSON field to a plain on/off toggle,
written through the same /dev/info.cgi?action=setting&<param>=<value>
mechanism as volume/input/output.

DSP Bypass treats dsp_enable=0 as bypassed. The API does not explicitly
specify the polarity. PEQ uses peqEnable=1 for enabled.

API reference: https://github.com/LuxsinAudio/ControllerAPI
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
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

    candidates: list[
        tuple[str, Callable[[LuxsinCoordinator, ConfigEntry], SwitchEntity]]
    ] = [
        ("dsp_enable", LuxsinDspSwitch),
        ("peqEnable", LuxsinPeqEnableSwitch),
        ("audio_enable", LuxsinEffectsSwitch),
        ("effect_enable", LuxsinStyleEnableSwitch),
        ("width_enable", LuxsinStereoWidthEnableSwitch),
        ("crossfeed_enable", LuxsinCrossfeedEnableSwitch),
        ("color_enable", LuxsinToneEnableSwitch),
        ("loudness_enable", LuxsinLoudnessEnableSwitch),
    ]
    entities = []
    for field, cls in candidates:
        if has_fields(raw, field):
            entities.append(cls(coordinator, entry))
        else:
            _LOGGER.debug("%s field missing on this device - switch not created", field)

    if entities:
        async_add_entities(entities)


class _LuxsinParamSwitch(LuxsinEntity, SwitchEntity):
    """Shared base: one boolean (0/1) JSON field <-> one switch."""

    _param: str = ""

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = entity_unique_id(entry, self._param)

    @property
    def is_on(self) -> bool | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or self._param not in raw:
            return None
        return bool(raw[self._param])

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_apply_param(self._param, 1)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_apply_param(self._param, 0)


class LuxsinDspSwitch(_LuxsinParamSwitch):
    """DSP Bypass: ON means the DSP processing chain is bypassed.

    Interpret dsp_enable=1 as active processing and 0 as bypass.
    """

    _param = "dsp_enable"
    _attr_translation_key = "dsp_bypass"
    _attr_icon = "mdi:debug-step-over"
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None or self._param not in raw:
            return None
        return not bool(raw[self._param])

    async def async_turn_on(self, **kwargs) -> None:
        # "Bypass ON" means DSP processing OFF -> dsp_enable=0
        await self.coordinator.async_apply_param(self._param, 0)

    async def async_turn_off(self, **kwargs) -> None:
        # "Bypass OFF" means DSP processing ON -> dsp_enable=1
        await self.coordinator.async_apply_param(self._param, 1)


class LuxsinPeqEnableSwitch(_LuxsinParamSwitch):
    """Master on/off for parametric EQ processing.

    Separate from the "PEQ Profile" select entity (select.py), which
    picks *which* saved preset is active - this just turns PEQ
    processing on/off entirely, regardless of which preset is selected.

    Exposed as a regular Controls entity (no entity_category) rather than
    Configuration, since it's a day-to-day on/off toggle rather than a
    setup/config-time setting.
    """

    _param = "peqEnable"
    _attr_translation_key = "peq"
    _attr_icon = "mdi:equalizer"


class LuxsinEffectsSwitch(_LuxsinParamSwitch):
    """Effects: master on/off for the whole DSP audio-processing chain
    (Style, Stereo width, Crossfeed, Tone, Loudness).

    Turning this off makes every entity in that group unavailable, since
    all of them declare "audio_enable" as a parent in `_parent_params`
    (see entity.py).
    """

    _param = "audio_enable"
    _attr_translation_key = "effects"
    _attr_icon = "mdi:tune-variant"
    _attr_entity_category = EntityCategory.CONFIG


class LuxsinStyleEnableSwitch(_LuxsinParamSwitch):
    """Style: enable/disable the effect_value EQ preset.

    Child of Effects (audio_enable); its own child is the Style value
    select entity (effect_value, see select.py).
    """

    _param = "effect_enable"
    _attr_translation_key = "style"
    _attr_icon = "mdi:tune"
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable",)


class LuxsinStereoWidthEnableSwitch(_LuxsinParamSwitch):
    """Stereo width: enable/disable the width_value soundstage effect.

    Child of Effects (audio_enable); its own child is the Stereo width
    value number entity (width_value, see number.py).
    """

    _param = "width_enable"
    _attr_translation_key = "stereo_width"
    _attr_icon = "mdi:arrow-expand-horizontal"
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable",)


class LuxsinCrossfeedEnableSwitch(_LuxsinParamSwitch):
    """Crossfeed: enable/disable the crossfeed_value BS2B preset.

    Child of Effects (audio_enable); its own child is the Crossfeed value
    select entity (crossfeed_value, see select.py).
    """

    _param = "crossfeed_enable"
    _attr_translation_key = "crossfeed"
    _attr_icon = "mdi:swap-horizontal"
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable",)


class LuxsinToneEnableSwitch(_LuxsinParamSwitch):
    """Tone: enable/disable the bass/mid/treble color EQ.

    Child of Effects (audio_enable); its children are the Bass/Mid/Treble
    number entities (color_bass_gain/color_mid_gain/color_treble_gain, see
    number.py).
    """

    _param = "color_enable"
    _attr_translation_key = "tone"
    _attr_icon = "mdi:equalizer-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable",)


class LuxsinLoudnessEnableSwitch(_LuxsinParamSwitch):
    """Loudness: enable/disable the loudness compensation curve.

    Child of Effects (audio_enable); its children are the Threshold/Bass/
    Treble number entities (loudness_threshold_gain/loudness_bass_gain/
    loudness_treble_gain, see number.py).
    """

    _param = "loudness_enable"
    _attr_translation_key = "loudness"
    _attr_icon = "mdi:volume-vibrate"
    _attr_entity_category = EntityCategory.CONFIG
    _parent_params = ("audio_enable",)
