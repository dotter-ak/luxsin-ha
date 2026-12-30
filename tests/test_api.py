"""Unit tests for the Luxsin X8 wire protocol codec (custom_components/luxsin/api.py).

Covers:
  - Synthetic round-trip: encode a payload the way the device does
    (JSON -> base64 -> custom alphabet -> gzip), decode it with our
    client, and check we get the original JSON back - including the
    "zero value" edge case that historically breaks naive JSON-presence
    checks (e.g. ArduinoJson's `if (root["field"])` truthiness bug this
    project's ESPHome predecessor hit).
  - Sanitized X8 sync and syncPeq captures. The browser already removed
    gzip, so these exercise the custom Base64 decoder directly.

API reference: https://github.com/LuxsinAudio/ControllerAPI
"""
from __future__ import annotations

import base64
import gzip
import json
import random

import pytest

from custom_components.luxsin import api as _api

LuxsinProtocolError = _api.LuxsinProtocolError
_CUSTOM_ALPHABET = _api._CUSTOM_ALPHABET
_STANDARD_ALPHABET = _api._STANDARD_ALPHABET
_decode_payload = _api._decode_payload

_ENCODE_TABLE = str.maketrans(_STANDARD_ALPHABET, _CUSTOM_ALPHABET)


def _encode_like_device(payload: dict) -> bytes:
    """Reverse of _decode_payload: JSON -> base64 -> custom alphabet -> gzip."""
    json_bytes = json.dumps(payload).encode()
    std_b64 = base64.b64encode(json_bytes).decode()
    custom_b64 = std_b64.translate(_ENCODE_TABLE)
    return gzip.compress(custom_b64.encode())


@pytest.mark.parametrize("trial", range(50))
def test_round_trip_random_payloads(trial: int) -> None:
    """Random payloads survive encode -> decode unchanged."""
    rng = random.Random(trial)
    payload = {
        "volume": rng.randint(0, 200),
        "input": rng.randint(0, 7),
        "output": rng.randint(0, 3),
        "extra_field": rng.choice([0, 1, "", "text", None, True, False]),
    }
    wire = _encode_like_device(payload)
    assert _decode_payload(wire) == payload


def test_round_trip_zero_values() -> None:
    """Zero is a valid, meaningful value for volume/input/output - this is
    exactly the case ArduinoJson's truthiness check got wrong upstream in
    the ESPHome version of this project (`if (root["field"])` is False
    when the field is 0). The Python client uses `.get()` so this isn't a
    risk here, but it's worth pinning as a regression test."""
    payload = {"volume": 0, "input": 0, "output": 0}
    wire = _encode_like_device(payload)
    decoded = _decode_payload(wire)
    assert decoded == payload
    assert decoded["volume"] == 0
    assert decoded["input"] == 0
    assert decoded["output"] == 0


def test_decode_rejects_non_json_object() -> None:
    """A validly-encoded JSON array (not object) should raise, not silently
    return something callers would misuse as a dict."""
    json_bytes = json.dumps([1, 2, 3]).encode()
    std_b64 = base64.b64encode(json_bytes).decode()
    custom_b64 = std_b64.translate(_ENCODE_TABLE)
    wire = gzip.compress(custom_b64.encode())
    with pytest.raises(LuxsinProtocolError):
        _decode_payload(wire)


def test_decode_rejects_garbage() -> None:
    with pytest.raises(LuxsinProtocolError):
        _decode_payload(b"not a valid payload at all")


def test_decode_handles_missing_base64_padding() -> None:
    """Real device responses have been observed without full Base64
    padding; _decode_payload should restore it rather than fail."""
    payload = {"volume": 42}
    json_bytes = json.dumps(payload).encode()
    std_b64 = base64.b64encode(json_bytes).decode().rstrip("=")  # strip padding
    custom_b64 = std_b64.translate(_ENCODE_TABLE)
    wire = gzip.compress(custom_b64.encode())
    assert _decode_payload(wire) == payload


def test_decode_replaces_invalid_utf8_in_peq_metadata() -> None:
    """Malformed optional PEQ text must not prevent device setup.

    Captured from a Luxsin X9: the ``brand`` value of one saved PEQ profile
    contained byte 0xb8, which is not valid UTF-8.
    """
    json_bytes = b'{"volume":42,"peq":[{"name":"Profile","brand":"\xb8"}]}'
    std_b64 = base64.b64encode(json_bytes).decode()
    custom_b64 = std_b64.translate(_ENCODE_TABLE)
    wire = gzip.compress(custom_b64.encode())

    data = _decode_payload(wire)
    assert data["volume"] == 42
    assert data["peq"][0]["brand"] == "\ufffd"


# ---------------------------------------------------------------------------
# X8 captures with a locally administered test MAC and synthetic PEQ labels.
# Sanitize decoded fields before encoding any replacement capture.
# ---------------------------------------------------------------------------

_REAL_SYNC_DATA = (
    "nEVbjI2wmIRwkHU8YMirmv6bmI4uUsxDZstbUvuglTf3UsxiXMVhmJGimJCrAsQbUwkulwZyO51r"
    "AsU1XMVFj0VukI2YNImxmMU8YrirmwerAsYbUwk4J5ZhmI23UsxDZrirl5DukJKrAsYbUwZslvfu"
    "Ot6vkrU8YMirjwf3mS6gdSuwNTCrAsYbUvV4mTGhOuZxO0V3UsxDXMVtkJkyj5erArVYmJqFNI1c"
    "IPprXMVqmIGyO3khlv4qmMU8UuLPdHKpUPC3XsQpN3q8UrirjJf3O3qhOIerAsYbUvcgO5VojwVu"
    "jJGxOSuwNTCrAsQbUwk4e5fgl56EUsxDYMirNSGcNI44mSfiO5DqlrU8YMirNSGcNfG2lSerAsKb"
    "UwLsOHU8YEirkTVudI6tkHU8YMirkSRsG5RyOrU8YHirkSRsCJVsUsxiXMVrjIDqOvZuUsxiXMV1"
    "OTUrAsKbUwZhmI2te0GulMU8YHirjv6hmRZhmI2tUsxiXMVtl0LokI2qjvDuUsxDXMVikJRdkIDu"
    "j0CrAsKbUwLulefgjIVbkHU8YMirkIkvkIZ3J5fgjIVbkHU8YMirkIkvkIZ3J0kqOTfuUsxiXMV0"
    "NIG3NR6uOvRrOSerAsKbUwmykTGxJ0kqOTfuUsxEZHirl5ZuOvfokI2qjvDuUsxiXMVFj5fgkf65"
    "jID4kHU8YMirj0Vhl0ZvkIftJ5fgjIVbkHU8YMirj0Vhl0ZvkIftJ0kqOTfuUsxiXMVFmIV0O56v"
    "kJVokI2qjvDuUsxiXMVFmIV0O56vkJVomvRbmIerAsliXMVFmIV0O56vkJVolvR3kHU8YHirl0fr"
    "m56hkvfEJ54ynR63nJLuUsxiXMVFmIV0O56vkJVok5RyOrU8YMirjJftNI6okI2qjvDuUsxiXMVq"
    "OvRbO5mTjIugUsxiXMVFmIV0O56vkJVokSfbjJuoOIRyOrU8YMirl0frm56hkvfEJ5GuOSR2Usxi"
    "XMVsO5Dhlu6uOvRrOSerAsKbUvZhOS6EJ5Vql0Zok5RyOrU8YMirj56bO0VoOIutJ5mqNI1rAsKb"
    "UvZhOS6EJ0GEkIVbkf6wjIugUsxiXMVtjIZIO5D4OIfQNJVuj0CrAsKbUvGqj3uclSftjI2skHU8"
    "YHirOS64kS2ul0ZojvRFl46wjIugUsx0YMirOS64kS2ul0ZomTVujvDuJ5mqNI1rAsliXMVbO0ft"
    "OvfFl463NTVul5qhOSGok5RyOrU8XdQ4XMVbO0ftOvfFl46uOvRrOSerAsKbUvDukR6uOvRrOSer"
    "AsKbUvDukR6EkICrAsU4ZHirOSftJ5mEkIfgUsx3AHirOSftJ5VbmIerAsKbUvV3J0Z3jJG4lEU8"
    "YMirOIRsUsxrYPU8YPK8YPK8YPK8YPK8YPQrXMVcl5mPO0fgmMU8Y03="
)


def test_decode_real_sync_data_capture() -> None:
    """Regression test against an actual /dev/info.cgi?action=sync capture
    from a live X8 (input=USB, output=RCA, DSP off, no active PEQ/loudness)."""
    data = _decode_payload(_REAL_SYNC_DATA.encode("ascii"))

    assert data["device"] == "Luxsin-X8"
    assert data["mac"] == "02:00:00:00:00:01"
    assert data["volume"] == 169
    assert data["input"] == 0
    assert data["output"] == 1
    assert data["balance"] == 0
    assert data["dsp_enable"] == 1
    assert data["peqEnable"] == 0
    assert data["loudness_enable"] == 0
    assert data["screenLight"] == 2
    assert data["vu"] == 3
    assert data["vu_count"] == 16
    assert data["bt_status"] == 0
    # These fields are present in the captured X8 response.
    assert data["subwoofer_enable"] == 0
    assert data["subwoofer_value"] == 70


def test_decode_real_sync_peq_capture() -> None:
    """Regression test against an actual ?action=syncPeq capture: a "peq"
    array of saved presets, each with a "name" field used by select.py."""
    real_sync_peq = (
        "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"
        "mMU8Y03="
    )

    data = _decode_payload(real_sync_peq.encode("ascii"))

    assert data["peqSelect"] == 0
    assert data["peqEnable"] == 0
    peq = data["peq"]
    assert isinstance(peq, list)
    assert len(peq) == 2
    for i, profile in enumerate(peq, 1):
        assert profile["name"] == f"Example profile {i}"
        assert profile["brand"] == "Example"
        assert profile["model"] == "Test 01"
        assert profile["target"] == f"Test target {i}"
        assert "filters" in profile


@pytest.mark.parametrize(
    "body",
    [gzip.compress(b"abc")[:-3], gzip.compress(b"abc")[:10] + b"\x07" + b"\0" * 10],
)
def test_gzip_errors_wrapped(body):
    with pytest.raises(LuxsinProtocolError, match="gzip"):
        _decode_payload(body)


@pytest.mark.parametrize(
    "host",
    ["", "http://amp", "amp/path", "user@amp", "amp?test", "::bad::", "192.168.999.1"],
)
def test_bad_host(host):
    with pytest.raises(LuxsinProtocolError):
        _api.normalize_host(host)


def test_partial_validation():
    raw = {
        "device": "Luxsin-B9",
        "volume": 999,
        "output": 1,
        "input": True,
        "screenLight": 3,
        "dsp_enable": "0",
        "led_red": -1,
        "led_green": True,
        "led_blue": 255,
        "bt_status": [],
        "audioFormat": None,
        "peq": [None, {"name": "A"}],
    }
    status = _api.parse_status(raw)
    assert status.raw == {
        "device": "Luxsin-B9",
        "output": 1,
        "led_blue": 255,
        "peq": raw["peq"],
    }
    assert status.volume is status.input is None
    for value in [
        {},
        {"device": 3, "volume": 25},
        {"device": "X8", "volume": "20"},
        {"device": "X9", "mac": 23, "volume": 15},
    ]:
        with pytest.raises(LuxsinProtocolError):
            _api.parse_status(value)


async def test_http_transport():
    from unittest.mock import MagicMock

    session = MagicMock()
    payload = _encode_like_device({"device": "Luxsin-B9", "volume": 12, "peq": []})
    client = _api.LuxsinClient(" [2001:db8::1] ", session)
    response = session.get.return_value.__aenter__.return_value
    response.status = 200

    def reply(data):
        async def chunks(size):
            yield data[:2]
            yield data[2:]

        response.content.iter_chunked = chunks

    for body in [payload, gzip.decompress(payload)]:
        reply(body)
        assert (await client.async_get_full_status()).volume == 12
        assert (
            str(session.get.call_args.args[0])
            == "http://[2001:db8::1]/dev/info.cgi?action=sync"
        )
        assert not session.get.call_args.kwargs["allow_redirects"]
    reply(b'{"mac":"AB:CD:EF:12:34:56"}')
    assert await client.async_get_device_id() == "abcdef123456"
    reply(b"bad")
    with pytest.raises(LuxsinProtocolError):
        await client.async_get_msg_count()
    with pytest.raises(LuxsinProtocolError):
        await client.async_set_param("volume", 33)
    for ack in [b"Settings updated", b"<html><body>Settings updated</body></html>"]:
        reply(ack)
        await client.async_set_params({"led_enable": 1, "led_red": 8})
        assert str(session.get.call_args.args[0]).endswith(
            "action=setting&led_enable=1&led_red=8"
        )
    for key, value in [
        ("power", 0),
        ("volume", -1),
        ("volume", 201),
        ("volume", True),
        ("unknown", 1),
    ]:
        with pytest.raises(LuxsinProtocolError):
            await client.async_set_param(key, value)
    response.status = 302
    with pytest.raises(_api.LuxsinConnectionError):
        await client.async_get_full_status()


def test_input_range_depends_on_model():
    with pytest.raises(LuxsinProtocolError):
        _api.parse_status({"device": "X8", "input": 7})
    assert _api.parse_status({"device": "X8", "input": 7, "volume": 10}).input is None
    assert _api.parse_status({"device": "B9", "input": 7}).input == 7
