"""Low-level client for the Luxsin X8/X9/B9 HTTP API.

All models share endpoints and a custom Base64 alphabet. See const.py
for model-specific input names.

    GET /dev/info.cgi?action=sync
        -> response body: gzip(custom_base64(JSON)). The decoded JSON
           includes the common status fields plus a "peq" array of saved
           PEQ presets. ("syncData" returns the same status fields without
           "peq" and provides a fallback for incomplete sync responses.)

    GET /dev/info.cgi?action=setting&<param>=<value>
        -> writes one or more parameters (multiple can be combined in one
           request). A successful response is the plain text
           "Settings updated".

    GET /msgCount
        -> plain integer change counter. Poll this cheaply and only fetch
           a full /dev/info.cgi?action=sync when the value changes.

The custom Base64 alphabet is just a permutation of the standard alphabet:
translate character-by-character, then decode as normal Base64.

API reference: https://github.com/LuxsinAudio/ControllerAPI
"""
from __future__ import annotations

import base64
import binascii
import gzip
import io
import ipaddress
import json
import logging
import math
import re
import zlib
from dataclasses import dataclass
from time import monotonic
from typing import Any

import aiohttp
from homeassistant.exceptions import HomeAssistantError
from yarl import URL

from .const import (
    COMMANDS,
    FLAGS,
    RANGES,
    detect_model,
    input_names_for,
    loudness_threshold_min_for,
    normalize_device_id,
)

_LOGGER = logging.getLogger(__name__)
MAX_BODY = 4 * 1024 * 1024

# Device-specific alphabet -> standard Base64 alphabet, position-for-position.
_CUSTOM_ALPHABET = "KLMPQRSTUVWXYZABCGHdefIJjkNOlmnopqrstuvwxyzabcghiDEF34501289+67/"
_STANDARD_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_REMAP_TABLE = str.maketrans(_CUSTOM_ALPHABET, _STANDARD_ALPHABET)


class LuxsinError(HomeAssistantError):
    """Base error for the Luxsin client."""


class LuxsinConnectionError(LuxsinError):
    """The device could not be reached (network, timeout, HTTP error)."""


class LuxsinHTTPError(LuxsinConnectionError):
    """The amplifier replied with an unsuccessful HTTP status."""


class LuxsinTimeoutError(LuxsinConnectionError):
    """The endpoint did not respond within the request budget."""


async def _single_attempt(
    request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
) -> aiohttp.ClientResponse:
    """A setting GET can already have taken effect when the connection drops."""
    try:
        return await handler(request)
    except (aiohttp.ClientOSError, aiohttp.ServerDisconnectedError) as err:
        # aiohttp retries these exceptions for GET, even for a side effect.
        raise LuxsinConnectionError("setting: response lost") from err


class LuxsinProtocolError(LuxsinError):
    """A response was received but could not be decompressed/decoded/parsed."""


@dataclass
class LuxsinStatus:
    """Parsed device status."""

    volume: int | None = None
    input: int | None = None
    output: int | None = None
    # Full decoded JSON, kept around for fields not mapped to a typed
    # attribute or a dedicated entity yet.
    raw: dict[str, Any] | None = None
    # Saved PEQ presets, from the same "sync" response as `raw`.
    peq_profiles: list[dict[str, Any] | None] | None = None


def _finite_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def _decode_payload(raw_body: bytes) -> dict[str, Any]:
    """gzip(custom-base64(JSON)) -> dict."""
    if raw_body[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw_body)) as stream:
                payload = stream.read(MAX_BODY + 1)
        except (OSError, EOFError, zlib.error) as err:
            raise LuxsinProtocolError(f"gzip decompress failed: {err}") from err
    else:
        # In case something in front of the device (proxy, aiohttp itself)
        # already transparently decompressed a gzip Content-Encoding.
        payload = raw_body

    try:
        if len(payload) > MAX_BODY:
            raise LuxsinProtocolError("Oversized status")
        remapped_text = payload.decode("ascii").strip()
    except UnicodeDecodeError as err:
        raise LuxsinProtocolError(f"unexpected payload encoding: {err}") from err

    b64_text = "".join(remapped_text.split()).translate(_REMAP_TABLE)
    b64_text += "=" * (-len(b64_text) % 4)  # restore Base64 padding if missing

    try:
        json_bytes = base64.b64decode(b64_text, validate=True)
    except (ValueError, binascii.Error) as err:
        raise LuxsinProtocolError(f"base64 decode failed: {err}") from err

    # Some X9 firmware versions return invalid UTF-8 in optional PEQ profile
    # metadata (for example, a malformed ``brand`` value). Preserve the valid
    # status data and replace only those undecodable characters instead of
    # preventing the whole integration from starting.
    try:
        data = json.loads(
            json_bytes.decode("utf-8", errors="replace"),
            parse_float=_finite_number,
            parse_constant=_finite_number,
        )
    except (ValueError, RecursionError) as err:
        raise LuxsinProtocolError("invalid JSON status") from err

    if not isinstance(data, dict):
        raise LuxsinProtocolError(f"expected JSON object, got {type(data)}")
    return data


def normalize_host(host: str) -> str:
    host = host.strip()
    if host.startswith("[") and host.endswith("]") and ":" in host:
        host = host[1:-1]
    if "%" not in host:
        try:
            return str(ipaddress.ip_address(host))
        except ValueError:
            pass
    host = host.removesuffix(".").lower()
    if (
        len(host) > 253
        or re.fullmatch(r"[0-9.]+", host)
        or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
            for part in host.split(".")
        )
    ):
        raise LuxsinProtocolError("Invalid host")
    return host


def parse_status(data: dict[str, Any]) -> LuxsinStatus:
    """Keep optional fields isolated while preserving original PEQ slot numbers."""
    raw = dict(data)
    model = detect_model(raw.get("device"))
    if not model:
        raise LuxsinProtocolError("Missing or unsupported device model")
    for key, (low, high) in RANGES.items():
        if key not in raw:
            continue
        value = raw[key]
        if key in FLAGS and isinstance(value, bool):
            raw[key] = int(value)
            continue
        if key == "input":
            high = len(input_names_for(model)) - 1
        if key == "loudness_threshold_gain":
            low = loudness_threshold_min_for(model)
        if type(value) is not int or not low <= value <= high:
            del raw[key]
    if not any(k in raw for k in ("volume", "input", "output")):
        raise LuxsinProtocolError("Incomplete status")
    for key in ("bt_artist", "bt_title", "bt_srcname", "audioFormat", "alias"):
        if not isinstance(raw.get(key), str):
            raw.pop(key, None)
    for key in ("bt_status", "msgCount"):
        if type(raw.get(key)) is not int or raw[key] < 0:
            raw.pop(key, None)
    if raw.get("mac") is None:
        raw.pop("mac", None)
    elif not normalize_device_id(raw["mac"]):
        raise LuxsinProtocolError("Invalid device MAC")
    if type(raw.get("version")) not in (str, int, float):
        raw.pop("version", None)
    profiles = raw.get("peq")
    slots = None
    if isinstance(profiles, list):
        slots = [p if isinstance(p, dict) else None for p in profiles]
        raw["peq"] = slots
    else:
        raw.pop("peq", None)
    return LuxsinStatus(
        raw.get("volume"), raw.get("input"), raw.get("output"), raw, slots
    )


def validate_setting(key: str, value: int) -> None:
    limits = RANGES.get(key) or COMMANDS.get(key)
    if (
        not limits
        or key in {"vu_count", "crossfeed_custom_fc", "crossfeed_custom_gain"}
        or type(value) is not int
        or not limits[0] <= value <= limits[1]
    ):
        raise LuxsinProtocolError(f"Invalid setting: {key}")


class LuxsinClient:
    """HTTP transport for one local amplifier."""

    def __init__(
        self,
        host: str,
        session: aiohttp.ClientSession,
        timeout: float = 3.0,
    ) -> None:
        self._host = normalize_host(host)
        self._base = URL.build(scheme="http", host=self._host)
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    @property
    def host(self) -> str:
        return self._host

    async def _get(self, action: str, **values: int) -> bytes:
        started = monotonic()
        result = "cancelled"
        try:
            body = await self._request(action, **values)
            result = "ok"
            return body
        except LuxsinError as err:
            result = type(err).__name__
            raise
        finally:
            _LOGGER.debug("GET %s: %s in %.3fs", action, result, monotonic() - started)

    async def _request(self, action: str, **values: int) -> bytes:
        url = (
            self._base / "msgCount"
            if action == "msgCount"
            else (self._base / "dev/info.cgi").with_query(action=action, **values)
        )
        limit = MAX_BODY if action.startswith("sync") else 8192
        try:
            async with self._session.get(
                url,
                timeout=self._timeout,
                allow_redirects=False,
                auto_decompress=False,
                middlewares=(_single_attempt,) if action == "setting" else None,
            ) as resp:
                if resp.status != 200:
                    raise LuxsinHTTPError(f"{action}: HTTP {resp.status}")
                body = bytearray()
                async for chunk in resp.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > limit:
                        raise LuxsinProtocolError(f"{action}: oversized response")
                if not action.startswith("sync") and body[:2] == b"\x1f\x8b":
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
                        body = bytearray(stream.read(limit + 1))
                    if len(body) > limit:
                        raise LuxsinProtocolError(f"{action}: oversized response")
                return bytes(body)
        except TimeoutError as err:
            raise LuxsinTimeoutError(f"{action}: timeout") from err
        except aiohttp.ClientError as err:
            raise LuxsinConnectionError(f"{action}: {type(err).__name__}") from err
        except (OSError, EOFError, zlib.error) as err:
            raise LuxsinProtocolError(f"{action}: invalid gzip") from err

    async def async_get_msg_count(self) -> int:
        body = (await self._get("msgCount")).strip()
        if not body.isdigit() or len(body) > 20:
            raise LuxsinProtocolError("Invalid msgCount")
        return int(body)

    async def async_get_device_id(self) -> str:
        try:
            data = json.loads(await self._get("getId"))
        except (ValueError, RecursionError) as err:
            raise LuxsinProtocolError("Invalid getId JSON") from err
        mac = normalize_device_id(data.get("mac")) if isinstance(data, dict) else None
        if not mac:
            raise LuxsinProtocolError("Invalid getId MAC")
        return mac

    async def async_get_full_status(self) -> LuxsinStatus:
        return parse_status(_decode_payload(await self._get("sync")))

    async def async_get_common_status(self) -> LuxsinStatus:
        return parse_status(_decode_payload(await self._get("syncData")))

    async def async_set_params(self, values: dict[str, int]) -> None:
        if not values or (
            len(values) > 1 and not all(k.startswith("led_") for k in values)
        ):
            raise LuxsinProtocolError("Invalid batch")
        for key, value in values.items():
            validate_setting(key, value)
        body = await self._get("setting", **values)
        if not re.fullmatch(
            rb"\s*(?:Settings updated|<html>\s*<body>\s*Settings updated\s*</body>\s*</html>)\s*",
            body,
            re.IGNORECASE,
        ):
            raise LuxsinProtocolError("Unconfirmed setting response")

    async def async_set_param(self, param: str, value: int) -> None:
        await self.async_set_params({param: value})
