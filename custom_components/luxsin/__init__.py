"""The Luxsin X8/X9/B9 amplifier integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_loaded_integration

from .api import LuxsinClient, LuxsinProtocolError
from .const import (
    CONF_ENTITY_ID_PREFIX,
    DEFAULT_TIMEOUT,
    DOMAIN,
)
from .coordinator import LuxsinCoordinator
from .entity import luxsin_device_info

PLATFORMS: list[Platform] = [
    Platform.MEDIA_PLAYER,
    Platform.SENSOR,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.SELECT,
]


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate legacy entries without changing their entity unique IDs."""
    if entry.version > 1:
        return True

    data = dict(entry.data)
    data.setdefault(CONF_ENTITY_ID_PREFIX, data[CONF_HOST])
    hass.config_entries.async_update_entry(entry, data=data, version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Load saved devices even when their API is still starting up."""
    if CONF_ENTITY_ID_PREFIX not in entry.data:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ENTITY_ID_PREFIX: entry.data[CONF_HOST]}
        )
    try:
        client = LuxsinClient(
            entry.data[CONF_HOST],
            async_get_clientsession(hass),
            timeout=DEFAULT_TIMEOUT,
        )
    except LuxsinProtocolError as err:
        raise ConfigEntryError(
            "Invalid Luxsin address. Reconfigure the device."
        ) from err
    logging.getLogger(__name__).debug(
        "Starting Luxsin integration %s",
        async_get_loaded_integration(hass, DOMAIN).version,
    )
    coordinator = LuxsinCoordinator(hass, client, entry)
    entry.async_on_unload(coordinator.stop)
    await coordinator.async_refresh()

    @callback
    def restore_device_metadata() -> None:
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, **luxsin_device_info(coordinator, entry)
        )

    if not coordinator.last_update_success:
        coordinator.async_on_first_status(entry, restore_device_metadata)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        coordinator.stop()
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise
    coordinator.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Luxsin config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id).stop()
    return unload_ok
