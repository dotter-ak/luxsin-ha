"""Check device identity before publishing state or changing configuration."""

from typing import Literal

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .api import LuxsinProtocolError
from .const import CONF_DEVICE_ID, DOMAIN, normalize_device_id

IdentityConflict = Literal["wrong_device", "already_configured"]


class LuxsinIdentityError(LuxsinProtocolError):
    """A saved device identity conflicts with the reported MAC."""

    def __init__(self, reason: IdentityConflict) -> None:
        super().__init__(f"Device identity conflict: {reason}")
        self.reason = reason


def known_ids(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    values = [entry.unique_id, entry.data.get(CONF_DEVICE_ID)]
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        values.extend(
            value
            for kind, value in device.connections
            if kind == dr.CONNECTION_NETWORK_MAC
        )
    return {mac for value in values if (mac := normalize_device_id(value))}


def conflict(
    hass: HomeAssistant, device_id: str, entry: ConfigEntry | None = None
) -> IdentityConflict | None:
    if entry and (
        known_ids(hass, entry) - {device_id}
        or (
            entry.data.get(CONF_DEVICE_ID) is not None
            and not normalize_device_id(entry.data[CONF_DEVICE_ID])
        )
    ):
        return "wrong_device"
    if any(
        device_id in known_ids(hass, other)
        for other in hass.config_entries.async_entries(DOMAIN)
        if entry is None or other.entry_id != entry.entry_id
    ):
        return "already_configured"
    return None


def bind_identity(hass: HomeAssistant, entry: ConfigEntry, mac: str) -> None:
    """Compare and persist without yielding between the two operations."""
    reason = conflict(hass, mac, entry)
    if reason:
        raise LuxsinIdentityError(reason)
    if entry.unique_id != mac or entry.data.get(CONF_DEVICE_ID) != mac:
        hass.config_entries.async_update_entry(
            entry, unique_id=mac, data={**entry.data, CONF_DEVICE_ID: mac}
        )
