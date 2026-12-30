"""Allowlisted diagnostics without addresses, aliases or media metadata."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import LuxsinCoordinator


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    coordinator: LuxsinCoordinator = hass.data[DOMAIN][entry.entry_id]
    data = coordinator.data
    raw = (data.raw or {}) if data else {}
    return {
        "online": coordinator.last_update_success,
        "last_status_method": coordinator.last_method,
        "volume_confirmed": coordinator.volume_confirmed,
        "failure_category": coordinator.error_category,
        "consecutive_failures": coordinator.failed_reads,
        "queue_ms": coordinator.queue_ms,
        "read_ms": coordinator.read_ms,
        "model": coordinator.model_key if data else None,
        "polling_enabled": not entry.pref_disable_polling,
        "vu_count": raw.get("vu_count"),
        "peq_slots": len(data.peq_profiles)
        if data and data.peq_profiles is not None
        else None,
        "last_error_type": type(coordinator.last_exception).__name__
        if not coordinator.last_update_success and coordinator.last_exception
        else None,
    }
