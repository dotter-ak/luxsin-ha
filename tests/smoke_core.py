"""Exercise setup on newer Core releases without pytest plugin version pins.

Run from the repository root with python -m tests.smoke_core.
"""

import asyncio
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er


async def check(directory: str) -> None:
    Path(directory, "custom_components").symlink_to(Path("custom_components").resolve())
    hass = core.HomeAssistant(directory)
    loader.async_setup(hass)
    hass.config.skip_pip = True
    try:
        assert await bootstrap.async_from_config_dict(
            {
                "homeassistant": {
                    "time_zone": "UTC",
                    "country": "UA",
                    "language": "en",
                    "unit_system": "metric",
                    "latitude": 50,
                    "longitude": 30,
                    "elevation": 120,
                }
            },
            hass,
        )
        from custom_components.luxsin.api import (
            LuxsinClient,
            LuxsinProtocolError,
            parse_status,
        )
        from custom_components.luxsin.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        status = parse_status(
            {
                "device": "Luxsin-B9",
                "mac": "02:00:00:00:00:01",
                "volume": 40,
                "input": 5,
                "output": 0,
                "screenLight": 0,
                "vu_count": 18,
                "vu": 17,
                "peq": [],
            }
        )
        with (
            patch.object(
                LuxsinClient, "async_get_device_id", return_value="020000000001"
            ),
            patch.object(LuxsinClient, "async_get_common_status", return_value=status),
            patch.object(LuxsinClient, "async_get_full_status", return_value=status),
        ):
            result = await hass.config_entries.flow.async_init(
                "luxsin",
                context={"source": config_entries.SOURCE_USER},
                data={"host": "example.invalid"},
            )
            await hass.async_block_till_done()
            entry = result["result"]
            assert entry.state is config_entries.ConfigEntryState.LOADED
            registry = er.async_get(hass)
            for domain, suffix, expected in [
                ("number", "screenLight", "2"),
                ("select", "vu_select", "Style 17"),
                ("select", "input_select", "IIS"),
            ]:
                key = registry.async_get_entity_id(
                    domain, "luxsin", f"luxsin_020000000001_{suffix}"
                )
                assert key and hass.states.get(key).state == expected, (
                    key,
                    hass.states.async_all(domain),
                )
            assert await hass.config_entries.async_unload(entry.entry_id)

            # A warranty replacement can leave two MACs on the same HA device.
            devices = dr.async_get(hass)
            (device,) = dr.async_entries_for_config_entry(devices, entry.entry_id)
            original = set(device.connections)
            stale = (dr.CONNECTION_NETWORK_MAC, "02:00:00:00:00:02")
            devices.async_update_device(device.id, new_connections=original | {stale})
            assert await hass.config_entries.async_setup(entry.entry_id)
            diag = await async_get_config_entry_diagnostics(hass, entry)
            assert not diag["online"] and diag["failure_category"] == "wrong_device"
            assert stale[1] not in str(diag)
            devices.async_update_device(device.id, new_connections=original)
            with patch(
                "custom_components.luxsin.identity.conflict",
                return_value="already_configured",
            ):
                await hass.data["luxsin"][entry.entry_id].async_refresh()
            diag = await async_get_config_entry_diagnostics(hass, entry)
            assert diag["failure_category"] == "already_configured"
            await hass.data["luxsin"][entry.entry_id].async_refresh()
            diag = await async_get_config_entry_diagnostics(hass, entry)
            assert diag["online"] and diag["failure_category"] is None
            assert await hass.config_entries.async_unload(entry.entry_id)

            with (
                patch.object(
                    LuxsinClient,
                    "async_get_full_status",
                    side_effect=[LuxsinProtocolError("gzip"), status],
                ),
                patch.object(
                    LuxsinClient,
                    "async_get_common_status",
                    side_effect=LuxsinProtocolError("booting"),
                ),
            ):
                assert await hass.config_entries.async_setup(entry.entry_id)
                assert entry.state is config_entries.ConfigEntryState.LOADED
                coordinator = hass.data["luxsin"][entry.entry_id]
                assert not coordinator.last_update_success
                diag = await async_get_config_entry_diagnostics(hass, entry)
                assert diag["failure_category"] == "LuxsinProtocolError"
                async with asyncio.timeout(6):
                    while not coordinator.last_update_success:
                        await asyncio.sleep(0.1)
                await hass.async_block_till_done()
                diag = await async_get_config_entry_diagnostics(hass, entry)
                assert diag["online"] and diag["failure_category"] is None
                assert hass.states.get(key).state == "IIS"
                assert await hass.config_entries.async_unload(entry.entry_id)
            print(
                "Home Assistant",
                version("homeassistant"),
                "B9 setup, identity diagnostics, recovery and unload passed",
            )
    finally:
        await hass.async_stop(force=True)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(check(directory))
