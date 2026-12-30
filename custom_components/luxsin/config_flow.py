"""Config flow for the Luxsin X8/X9/B9 integration."""

from __future__ import annotations

import logging
from typing import Any

try:
    import probatio as vol  # type: ignore[import-not-found]
except ImportError:  # Core versions before the schema library transition
    import voluptuous as vol  # type: ignore[no-redef]

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_HOST
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import LuxsinClient, LuxsinError, normalize_host
from .const import (
    CONF_DEVICE_ID,
    CONF_ENTITY_ID_PREFIX,
    DOMAIN,
    normalize_device_id,
)
from .identity import conflict

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema({vol.Required(CONF_HOST): str})


class LuxsinConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for Luxsin X8/X9/B9."""

    VERSION = 2

    async def _async_device_id_for_host(self, host: str) -> str:
        client = LuxsinClient(host, async_get_clientsession(self.hass))
        try:
            device_id = await client.async_get_device_id()
        except LuxsinError:
            device_id = None
        try:
            status = await client.async_get_common_status()
        except LuxsinError:
            status = await client.async_get_full_status()
        reported = normalize_device_id((status.raw or {}).get("mac"))
        if device_id and reported and device_id != reported:
            raise LuxsinError("Conflicting device identity")
        if not (result := reported or device_id):
            raise LuxsinError("Missing device identity")
        return result

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST]
            try:
                host = normalize_host(host)
                device_id = await self._async_device_id_for_host(host)
            except LuxsinError:
                _LOGGER.debug("Luxsin discovery failed")
                errors["base"] = "cannot_connect"
            else:
                if conflict(self.hass, device_id):
                    return self.async_abort(reason="already_configured")
                await self.async_set_unique_id(device_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Luxsin ({host})",
                    data={
                        CONF_HOST: host,
                        CONF_DEVICE_ID: device_id,
                        CONF_ENTITY_ID_PREFIX: device_id,
                    },
                )

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update the network address without replacing existing entities."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST]
            try:
                host = normalize_host(host)
                device_id = await self._async_device_id_for_host(host)
            except LuxsinError:
                _LOGGER.debug("Luxsin discovery failed")
                errors["base"] = "cannot_connect"
            else:
                if reason := conflict(self.hass, device_id, entry):
                    errors["base"] = reason
                else:
                    # Preserve the original host-derived prefix for legacy
                    # entries. Only the connection address and config-entry
                    # identity change; entity unique IDs remain untouched.
                    entity_id_prefix = entry.data.get(
                        CONF_ENTITY_ID_PREFIX, entry.data[CONF_HOST]
                    )
                    return self.async_update_reload_and_abort(
                        entry,
                        unique_id=device_id,
                        title=f"Luxsin ({host})",
                        data_updates={
                            CONF_HOST: host,
                            CONF_DEVICE_ID: device_id,
                            CONF_ENTITY_ID_PREFIX: entity_id_prefix,
                        },
                    )

        schema = vol.Schema(
            {vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str}
        )
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )
