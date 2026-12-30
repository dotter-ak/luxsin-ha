"""Poll Luxsin devices and serialize writes with authoritative reads.

API reference: https://github.com/LuxsinAudio/ControllerAPI
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    LuxsinClient,
    LuxsinError,
    LuxsinHTTPError,
    LuxsinProtocolError,
    LuxsinStatus,
    LuxsinTimeoutError,
    validate_setting,
)
from .const import (
    BT_PAUSED,
    BT_PLAYING,
    COMMANDS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TIMEOUT,
    DOMAIN,
    crossfeed_names_for,
    detect_model,
    input_names_for,
    loudness_threshold_min_for,
    normalize_device_id,
    normalize_model_key,
    vu_count,
)
from .identity import LuxsinIdentityError, bind_identity

_LOGGER = logging.getLogger(__name__)
FULL_SYNC_SECONDS = 60


class LuxsinCoordinator(DataUpdateCoordinator[LuxsinStatus]):
    """Keep a single start-to-start timer independent of optimistic state updates."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: LuxsinClient,
        entry: ConfigEntry | None = None,
    ) -> None:
        super().__init__(
            hass, _LOGGER, name=DOMAIN, config_entry=entry, always_update=False
        )
        self.client = client
        self._lock = asyncio.Lock()
        self._last_count: int | None = None
        self._last_sync = 0.0
        self._full_retry = 0.0
        self._count_retry = 0.0
        self._prefer_full = False
        self._need_catalog = True
        self._bt_pending: int | None = None
        self._custom_crossfeed = False
        self._firmware: tuple | None = None
        self.last_method: str | None = None
        self.error_category: str | None = None
        self.failed_reads = 0
        self.queue_ms = 0
        self.read_ms = 0
        self._attempt = 0.0
        self._offline_since: float | None = None
        self._force_sync = True
        self._stopped = False
        self._poll_task: asyncio.Task | None = None
        self._cancel: Callable[[], None] | None = None
        self._volume_revision = 0
        self._epoch = 0
        self._confirmed_volume: int | None = None
        self._pending_volume: int | None = None
        self._route_pending = False
        self._blocked = False

    @property
    def volume_confirmed(self) -> bool:
        return bool(
            self.last_update_success
            and self.data
            and self._confirmed_volume is not None
            and self._pending_volume is None
            and self.data.volume == self._confirmed_volume
        )

    @property
    def model_key(self) -> str:
        return normalize_model_key(
            (self.data.raw or {}).get("device") if self.data else None
        )

    @callback
    def start(self) -> None:
        if (
            self._stopped
            or self.hass.is_stopping
            or self._cancel
            or (self.config_entry and self.config_entry.pref_disable_polling)
        ):
            return
        delay = max(0, self._attempt + DEFAULT_SCAN_INTERVAL - monotonic())
        _LOGGER.debug("Next Luxsin check in %.3fs", delay)
        self._cancel = async_call_later(self.hass, delay, self._poll)

    async def _poll(self, now) -> None:
        self._cancel = None
        if self._stopped or self.hass.is_stopping:
            return
        self._poll_task = asyncio.current_task()
        try:
            await self.async_refresh()
        finally:
            self._poll_task = None
            self.start()

    @callback
    def stop(self) -> None:
        self._stopped = True
        if self._poll_task and self._poll_task is not asyncio.current_task():
            self._poll_task.cancel()
        self._invalidate()
        if self._cancel:
            self._cancel()
            self._cancel = None

    @callback
    def async_on_first_status(
        self, entry: ConfigEntry, handle_status: Callable[[], None]
    ) -> None:
        """Retry metadata registration until it succeeds."""
        done = False

        @callback
        def update() -> None:
            nonlocal done
            if not done and self.last_update_success and self.data is not None:
                # Retry even if the next poll has the same counter.
                self.always_update = True
                handle_status()
                done = True
                self.always_update = False

        entry.async_on_unload(self.async_add_listener(update))
        update()

    def _invalidate(self) -> None:
        self._epoch += 1
        self._volume_revision += 1
        self._pending_volume = None
        self._force_sync = True

    async def _fetch_status(self, full: bool) -> LuxsinStatus:
        """Only try a second endpoint when the first actually answered."""
        try:
            if full:
                # A timeout should not force another expensive read after recovery.
                self._full_retry = monotonic() + FULL_SYNC_SECONDS
                status = await self.client.async_get_full_status()
            else:
                status = await self.client.async_get_common_status()
        except (LuxsinProtocolError, LuxsinHTTPError):
            if full:
                self._full_retry = monotonic() + FULL_SYNC_SECONDS
                self._prefer_full = False
                status = await self.client.async_get_common_status()
            else:
                status = await self.client.async_get_full_status()
                self._prefer_full = True
            full = not full
        self.last_method = "sync" if full else "syncData"
        if full or status.peq_profiles is not None:
            self._last_sync = monotonic()
            self._need_catalog = status.peq_profiles is None
            self._full_retry = (
                self._last_sync + FULL_SYNC_SECONDS if self._need_catalog else 0
            )
        return status

    async def _read(
        self, *, basic: bool = False, catalog: bool = False
    ) -> LuxsinStatus:
        now = monotonic()
        count = None
        reconnect = self.data is None or not self.last_update_success
        full = self._prefer_full or catalog
        if not (reconnect or basic or self._force_sync or catalog):
            if now >= self._full_retry and (
                self._need_catalog or now - self._last_sync >= FULL_SYNC_SECONDS
            ):
                full = True
            elif now >= self._count_retry:
                try:
                    count = await self.client.async_get_msg_count()
                except (LuxsinProtocolError, LuxsinHTTPError):
                    # An unsupported counter must not take a working device offline.
                    self._count_retry = now + FULL_SYNC_SECONDS
                else:
                    if count == self._last_count:
                        return self.data
                    full = self._prefer_full or now >= self._full_retry
        try:
            status = await self._fetch_status(full)
        except LuxsinTimeoutError:
            # Give the other endpoint a fresh budget on the next tick.
            self._prefer_full = not full
            raise
        raw = status.raw or {}
        if self.config_entry:
            if not detect_model(raw.get("device")) or not any(
                k in raw for k in ("volume", "input", "output")
            ):
                raise LuxsinProtocolError("Incomplete Luxsin status")
            mac = normalize_device_id(raw.get("mac"))
            if "mac" in raw and not mac:
                raise LuxsinProtocolError("Malformed MAC")
            if not mac:
                mac = await self.client.async_get_device_id()
                raw["mac"] = mac
            if self._stopped:
                raise LuxsinError("Unloaded")
            bind_identity(self.hass, self.config_entry, mac)
        model = normalize_model_key(raw.get("device"))
        firmware = (model, raw.get("version"))
        if self._firmware != firmware:
            self._firmware = firmware
            self._custom_crossfeed = False
        if model == "x8" and len(crossfeed_names_for(model, raw)) == 4:
            self._custom_crossfeed = True
        if status.peq_profiles is None:
            if (
                not reconnect
                and self.data
                and not self._need_catalog
                and not self._full_retry
                and self.data.peq_profiles is not None
            ):
                # syncData omits the catalog. A failed full read invalidates it.
                status = replace(
                    status,
                    peq_profiles=self.data.peq_profiles,
                    raw={**raw, "peq": self.data.peq_profiles},
                )
            else:
                self._need_catalog = True
        if self.data and (
            self.data.output != status.output
            or status.volume is None
            and self._pending_volume is not None
        ):
            self._invalidate()
        self._last_count = raw.get("msgCount", count)
        if not basic or status.input != 4 or raw.get("bt_status") == self._bt_pending:
            self._bt_pending = None
        # Recheck a delayed toggle even when the device counter has not changed.
        self._force_sync = self._bt_pending is not None
        self._blocked = False
        self._confirmed_volume = status.volume
        if self._pending_volume is not None:
            status = replace(
                status,
                volume=self._pending_volume,
                raw={**(status.raw or {}), "volume": self._pending_volume},
            )
        return status

    async def _async_update_data(self) -> LuxsinStatus:
        queued = monotonic()
        async with self._lock:
            self._attempt = monotonic()
            self.queue_ms = round((self._attempt - queued) * 1000)
            if self._stopped:
                raise UpdateFailed("Unloaded")
            try:
                async with asyncio.timeout(DEFAULT_TIMEOUT):
                    status = await self._read()
            except (LuxsinError, TimeoutError) as err:
                self._invalidate()
                self.failed_reads += 1
                self.error_category = (
                    err.reason
                    if isinstance(err, LuxsinIdentityError)
                    else type(err).__name__
                )
                if isinstance(err, TimeoutError):
                    self._prefer_full = (
                        not self._prefer_full and self._full_retry <= monotonic()
                    )
                if self._offline_since is None:
                    self._offline_since = self._attempt
                raise UpdateFailed(str(err) or "Luxsin refresh timed out") from err
            finally:
                self.read_ms = round((monotonic() - self._attempt) * 1000)
                _LOGGER.debug(
                    "Status attempt %d ms after %d ms in queue",
                    self.read_ms,
                    self.queue_ms,
                )
            self.failed_reads = 0
            self.error_category = None
            if self._offline_since is not None:
                _LOGGER.info(
                    "Luxsin available after %.1fs", monotonic() - self._offline_since
                )
                self._offline_since = None
            return status

    @property
    def crossfeed_options(self) -> list[str]:
        return crossfeed_names_for(
            self.model_key,
            self.data.raw if self.data else None,
            custom=self._custom_crossfeed,
        )

    def _check(self, values: dict[str, int]) -> None:
        if (
            self._stopped
            or self._blocked
            or not self.last_update_success
            or self.data is None
        ):
            raise LuxsinError("Device unavailable")
        raw = self.data.raw or {}
        model = self.model_key
        limits = {
            "input": len(input_names_for(model)) - 1,
            "crossfeed_value": len(self.crossfeed_options) - 1,
            "vu": vu_count(model, raw) - 1,
        }
        for key, value in values.items():
            validate_setting(key, value)
            if key not in COMMANDS and key not in raw:
                raise LuxsinError(f"Unavailable setting: {key}")
            if key in limits and value > limits[key]:
                raise LuxsinError("Unsupported setting value")
            if key == "loudness_threshold_gain" and value < loudness_threshold_min_for(
                model
            ):
                raise LuxsinError("Threshold outside device range")
            if key.startswith("bt_") and (
                self.data.input != 4 or "bt_status" not in raw
            ):
                raise LuxsinError("Bluetooth is unavailable")

    def _publish(self, values: dict[str, int]) -> None:
        assert self.data
        self.async_set_updated_data(
            replace(
                self.data,
                raw={**(self.data.raw or {}), **values},
                volume=values.get("volume", self.data.volume),
                input=values.get("input", self.data.input),
                output=values.get("output", self.data.output),
            )
        )

    def _require_readback(self) -> None:
        """Do not use an uncertain volume as the basis for another step."""
        self._invalidate()
        self._blocked = True
        self._confirmed_volume = None
        if self.data and self.last_update_success and not self._stopped:
            raw = dict(self.data.raw or {})
            raw.pop("volume", None)
            self.async_set_updated_data(replace(self.data, raw=raw, volume=None))

    async def _write(
        self,
        values: dict[str, int],
        revision: int | None = None,
        *,
        playback: int | None = None,
    ) -> None:
        self._check(values)
        epoch = self._epoch
        profiles = self.data.peq_profiles if "peqSelect" in values else None
        readback = False
        try:
            async with self._lock:
                if epoch != self._epoch:
                    raise LuxsinError("Device state changed")
                if revision is not None and revision != self._volume_revision:
                    return
                self._check(values)
                if playback is not None or profiles is not None:
                    # Decide against fresh state under the same lock as the write.
                    try:
                        async with asyncio.timeout(DEFAULT_TIMEOUT):
                            current = await self._read(
                                basic=playback is not None, catalog=profiles is not None
                            )
                    except (LuxsinError, TimeoutError) as err:
                        self._invalidate()
                        self.async_set_update_error(
                            UpdateFailed("Command preflight failed")
                        )
                        raise LuxsinError("Unable to verify current status") from err
                    if self._stopped:
                        raise LuxsinError("Unloaded")
                    self.async_set_updated_data(current)
                    if profiles is not None and profiles != current.peq_profiles:
                        raise LuxsinError("PEQ profiles changed during selection")
                    self._check(values)
                    if playback is not None:
                        actual = (current.raw or {}).get("bt_status")
                        if (
                            actual not in (BT_PAUSED, BT_PLAYING)
                            or actual == playback
                            or self._bt_pending is not None
                        ):
                            return
                        self._bt_pending = playback
                self._force_sync = True
                readback = "output" in values or "power" in values
                if readback:
                    self._require_readback()
                try:
                    if len(values) == 1:
                        key, value = next(iter(values.items()))
                        await self.client.async_set_param(key, value)
                    else:
                        await self.client.async_set_params(values)
                except (LuxsinError, TimeoutError, asyncio.CancelledError):
                    if not readback:
                        self._require_readback()
                        readback = True
                    raise
                if (
                    not self._stopped
                    and not readback
                    and revision is None
                    and not COMMANDS.keys() & values.keys()
                ):
                    self._publish(values)
        finally:
            # Release the command lock before entering the coordinator again.
            if readback and not self._stopped:
                await self.async_refresh()

    async def async_set_playback(self, playing: bool) -> None:
        await self._write({"bt_play": 1}, playback=BT_PLAYING if playing else BT_PAUSED)

    async def async_apply_volume(self, volume: int) -> None:
        if self._route_pending:
            raise LuxsinError("Device state changed")
        values = {"volume": volume}
        self._check(values)
        self._volume_revision += 1
        revision = self._volume_revision
        self._pending_volume = volume
        self._publish(values)
        try:
            await self._write(values, revision)
        except asyncio.CancelledError:
            # Cancellation before acquiring the lock never reached the device.
            if revision == self._volume_revision and not self._stopped:
                self._require_readback()
                await self.async_refresh()
            raise
        finally:
            if revision == self._volume_revision:
                self._pending_volume = None
                self._force_sync = True

    async def async_apply_input(self, index: int) -> None:
        await self._write({"input": index})

    async def async_apply_output(self, index: int) -> None:
        if self._route_pending:
            raise LuxsinError("Output change in progress")
        self._route_pending = True
        try:
            await self._write({"output": index})
        finally:
            self._route_pending = False

    async def async_apply_param(self, param: str, value: int) -> None:
        if param == "output":
            await self.async_apply_output(value)
            return
        if param in COMMANDS or param in ("volume", "peqSelect"):
            raise LuxsinError("Use the dedicated command")
        await self._write({param: value})

    async def async_apply_peq_select(self, index: int) -> None:
        profiles = self.data.peq_profiles if self.data else None
        if not profiles or not 0 <= index < len(profiles) or profiles[index] is None:
            raise LuxsinError("Invalid PEQ slot")
        await self._write({"peqSelect": index})

    async def async_apply_led(
        self, enable: int | None = None, rgb: tuple[int, int, int] | None = None
    ) -> None:
        values = {} if enable is None else {"led_enable": enable}
        if rgb is not None:
            values.update(zip(("led_red", "led_green", "led_blue"), rgb, strict=True))
        if values:
            await self._write(values)

    async def async_send_command(self, param: str, value: int) -> None:
        if param not in COMMANDS or param == "bt_play":
            raise LuxsinError("Unknown command")
        await self._write({param: value})
