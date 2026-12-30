"""Shared base entity for all Luxsin platforms.

Centralizes DeviceInfo construction so media_player, sensor, etc. are all
grouped under one HA device with a consistent model/MAC.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, format_mac
from homeassistant.helpers.entity import DeviceInfo, Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_ENTITY_ID_PREFIX, DOMAIN
from .coordinator import LuxsinCoordinator


def luxsin_device_info(
    coordinator: LuxsinCoordinator, entry: ConfigEntry
) -> DeviceInfo:
    """Describe the device using its stable identifier and any known status."""
    host = entry.data[CONF_HOST]
    identity = entry.data.get(CONF_ENTITY_ID_PREFIX, host)
    info = DeviceInfo(
        identifiers={(DOMAIN, identity)},
        name=f"Luxsin ({host})",
        manufacturer="Luxsin",
    )
    raw = coordinator.data.raw if coordinator.data else None
    if raw is not None:
        mac = raw.get("mac")
        if isinstance(mac, str) and mac:
            info["connections"] = {(CONNECTION_NETWORK_MAC, format_mac(mac))}
        info["model"] = raw.get("device") or "Luxsin"
        if raw.get("version") is not None:
            info["sw_version"] = str(raw["version"])
    return info


class LuxsinEntity(CoordinatorEntity[LuxsinCoordinator]):
    """Base class providing a shared DeviceInfo built from the latest raw status.

    Also supports a simple parent/child availability chain: subclasses can
    set `_parent_params` to a tuple of raw-status boolean field names (e.g.
    ("audio_enable", "effect_enable")) that must ALL be truthy for this
    entity to be considered available. Used by the Effects group (Style,
    Stereo width, Crossfeed, Tone, Loudness and their children) so turning
    off a parent switch visibly deactivates its descendants instead of
    leaving them interactable but meaningless.
    """

    _attr_has_entity_name = True
    _parent_params: tuple[str, ...] = ()

    def __init__(self, coordinator: LuxsinCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_device_info = luxsin_device_info(coordinator, entry)

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        raw = self.coordinator.data.raw if self.coordinator.data else None
        if raw is None:
            return False
        param = getattr(self, "_param", None)
        if param and param not in raw:
            return False
        if not all(k in raw for k in getattr(self, "_required_fields", ())):
            return False
        return all(bool(raw.get(param)) for param in self._parent_params)


def entity_unique_id(entry: ConfigEntry, suffix: str) -> str:
    """Build a stable entity unique ID while preserving legacy IDs.

    Entries created before config-flow version 2 use their original host as
    the stored prefix. Reconfiguring such an entry to a new address therefore
    does not create replacement entities or break existing automations.
    """
    prefix = entry.data.get(CONF_ENTITY_ID_PREFIX, entry.data[CONF_HOST])
    return f"{DOMAIN}_{prefix}_{suffix}"


def has_fields(raw: dict | None, *fields: str) -> bool:
    """Whether ALL of the given fields are present in the last observed
    device status.

    Used by platforms (light/number/switch/select) so an entity is only
    created for capabilities the connected device's firmware actually
    reports, instead of hardcoding assumptions about which build has what.
    """
    if raw is None:
        return False
    return all(field in raw for field in fields)


def watch_entities(
    coordinator: LuxsinCoordinator,
    entry: ConfigEntry,
    add_entities: AddEntitiesCallback,
    discover: Callable[[LuxsinCoordinator, ConfigEntry, AddEntitiesCallback], None],
) -> None:
    """Discover new capabilities on schema changes without removing existing IDs."""
    added: set[str | None] = set()
    previous: frozenset[str] | None = None

    def add_new(
        new_entities: Iterable[Entity], update_before_add: bool = False
    ) -> None:
        fresh = [entity for entity in new_entities if entity.unique_id not in added]
        if fresh:
            add_entities(fresh, update_before_add)
            added.update(entity.unique_id for entity in fresh)
            logging.getLogger(__name__).debug(
                "Discovered %d entities for %s", len(added), discover.__module__
            )

    def update() -> None:
        nonlocal previous
        if not coordinator.last_update_success or coordinator.data is None:
            return
        fields = frozenset(coordinator.data.raw or {})
        if fields != previous:
            discover(coordinator, entry, add_new)
            previous = fields

    entry.async_on_unload(coordinator.async_add_listener(update))
    update()
