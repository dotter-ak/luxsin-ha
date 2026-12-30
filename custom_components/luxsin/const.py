"""Constants for the Luxsin X8/X9/B9 integration.

API reference: https://github.com/LuxsinAudio/ControllerAPI
"""

import re

DOMAIN = "luxsin"

# Observed on X8 hardware. Unknown values must not trigger a toggle.
BT_PAUSED = 1
BT_PLAYING = 2

# Stored config-entry metadata. ``entity_id_prefix`` deliberately remains
# unchanged when the device host changes: existing installations keep the
# host-based entity unique IDs they were created with, while new installations
# use the device MAC as their stable prefix.
CONF_DEVICE_ID = "device_id"
CONF_ENTITY_ID_PREFIX = "entity_id_prefix"


def normalize_device_id(mac: str | None) -> str | None:
    """Normalize a device MAC for config-entry identity comparisons."""
    if not isinstance(mac, str):
        return None
    mac = mac.strip().lower()
    if not re.fullmatch(
        r"(?:[0-9a-f]{12}|(?:[0-9a-f]{2}:){5}[0-9a-f]{2}|(?:[0-9a-f]{2}-){5}[0-9a-f]{2}|(?:[0-9a-f]{4}\.){2}[0-9a-f]{4})",
        mac,
    ):
        return None
    return re.sub(r"[:.-]", "", mac)


# Fixed start-to-start interval for normal polling and recovery.
DEFAULT_SCAN_INTERVAL = 3
DEFAULT_TIMEOUT = 3.0

# --------------------------------------------------------------------------
# Input names depend on the device model. Outputs are shared.
# Optional entities are created only for fields reported by the device.
DEFAULT_MODEL_KEY = "x8"  # fallback if the model can't be recognized

INPUT_NAMES_BY_MODEL: dict[str, list[str]] = {
    "x8": ["USB", "USB-C", "Coaxial", "Optical", "Bluetooth", "IIS"],
    "b9": [
        "USB-B",
        "USB-C",
        "Coaxial",
        "Optical",
        "Bluetooth",
        "IIS",
        "Audio-in",
        "Local",
    ],
    "x9": [
        "USB-B",
        "USB-C",
        "Coaxial",
        "Optical",
        "Bluetooth",
        "HDMI-EARC",
        "Audio-in",
        "Local",
    ],
}
OUTPUT_NAMES = ["XLR", "RCA", "Headphone", "XLR + RCA"]


def detect_model(device: object) -> str | None:
    if not isinstance(device, str):
        return None
    key = re.sub(r"^luxsin[-_ ]?", "", device.strip().lower())
    return key if key in INPUT_NAMES_BY_MODEL else None


def normalize_model_key(device_field: str | None) -> str:
    return detect_model(device_field) or DEFAULT_MODEL_KEY


def input_names_for(model_key: str) -> list[str]:
    return INPUT_NAMES_BY_MODEL.get(model_key, INPUT_NAMES_BY_MODEL[DEFAULT_MODEL_KEY])


# Native volume range for both models: 0..200.
MAX_VOLUME = 200

# --------------------------------------------------------------------------
# Balance: confirmed identical for both models (-150..150 raw, displayed as
# -15.0..+15.0 dB) by the X8 and X9 API guides. The number
# entity works directly in dB and converts to/from the raw integer when
# talking to the device.
# --------------------------------------------------------------------------
BALANCE_MIN_DB = -15.0
BALANCE_MAX_DB = 15.0
BALANCE_STEP_DB = 0.1
BALANCE_SCALE = 10  # raw = round(dB * BALANCE_SCALE)

# Legacy screenLight range used by the integration. The current API
# describes a wider range, pending verification on hardware.
SCREEN_BRIGHTNESS_MIN = 0
SCREEN_BRIGHTNESS_MAX = 2

# --------------------------------------------------------------------------
# Effects share the same ranges except for the loudness threshold.

# Style (effect_value, 0..15). Neither document names the 16 presets
# individually; these are the standard EQ preset names used by the
# product UI.
EFFECT_STYLE_NAMES = [
    "Classical",
    "Dance",
    "Popular",
    "Reggae",
    "Live",
    "Rock",
    "Soft",
    "Electronic",
    "Club",
    "Full bass",
    "Full treble",
    "Headphone",
    "Hall",
    "Party",
    "Ska",
    "Slow rock",
]

# Older X8 firmware supports only the three built-in presets.
CROSSFEED_NAMES = [
    "BS2B default (700 Hz, 4.5 dB)",
    "BS2B popular (700 Hz, 6 dB)",
    "BS2B relax (650 Hz, 9.5 dB)",
]


def crossfeed_names_for(
    model_key: str, raw: dict | None = None, *, custom: bool = False
) -> list[str]:
    """Return the model-specific crossfeed presets.

    Keep the legacy X8 options until firmware capabilities are known.
    """
    raw = raw or {}
    if (
        custom
        or model_key in ("x9", "b9")
        or raw.get("crossfeed_value") == 3
        or {"crossfeed_custom_fc", "crossfeed_custom_gain"} <= raw.keys()
    ):
        return [*CROSSFEED_NAMES, "Custom"]
    return CROSSFEED_NAMES


# Stereo width (width_value): raw 0..100, plain integer - the firmware
# maps it internally as 0.02 * value for the DSP, but that scaling isn't
# user-facing.
WIDTH_MIN = 0
WIDTH_MAX = 100

# Tone/color gain (color_bass_gain/color_mid_gain/color_treble_gain): raw
# -100..100, integer tenths of dB, displayed -10.0..+10.0 dB.
COLOR_GAIN_MIN_DB = -10.0
COLOR_GAIN_MAX_DB = 10.0
COLOR_GAIN_STEP_DB = 0.1
COLOR_GAIN_SCALE = 10  # raw = round(dB * COLOR_GAIN_SCALE)

# Loudness bass/treble gain (loudness_bass_gain/loudness_treble_gain): raw
# 0..100, integer tenths of dB, displayed 0.0..10.0 dB.
LOUDNESS_GAIN_MIN_DB = 0.0
LOUDNESS_GAIN_MAX_DB = 10.0
LOUDNESS_GAIN_STEP_DB = 0.1
LOUDNESS_GAIN_SCALE = 10  # raw = round(dB * LOUDNESS_GAIN_SCALE)

# Loudness threshold (loudness_threshold_gain): raw value IS the dB value
# directly (not scaled). Range differs by model:
# X8: -40..0. X9: -30..0.
LOUDNESS_THRESHOLD_MAX_DB = 0
LOUDNESS_THRESHOLD_MIN_DB_BY_MODEL: dict[str, int] = {"x8": -40, "x9": -30, "b9": -40}


def loudness_threshold_min_for(model_key: str) -> int:
    return LOUDNESS_THRESHOLD_MIN_DB_BY_MODEL.get(
        model_key, LOUDNESS_THRESHOLD_MIN_DB_BY_MODEL[DEFAULT_MODEL_KEY]
    )


def vu_count(model: str, raw: dict) -> int:
    maximum = 18 if model == "b9" else 17
    count = raw.get("vu_count")
    if type(count) is int and 1 <= count <= maximum:
        return count
    return 18 if model == "b9" else 16


FLAGS = frozenset(
    {
        "dsp_enable",
        "audio_enable",
        "effect_enable",
        "width_enable",
        "led_enable",
        "crossfeed_enable",
        "color_enable",
        "loudness_enable",
        "peqEnable",
    }
)
RANGES = {
    "volume": (0, MAX_VOLUME),
    "balance": (-150, 150),
    "width_value": (0, 100),
    "output": (0, 3),
    "input": (0, 7),
    "vu": (0, 17),
    "effect_value": (0, 15),
    "screenLight": (SCREEN_BRIGHTNESS_MIN, SCREEN_BRIGHTNESS_MAX),
    "crossfeed_value": (0, 3),
    "crossfeed_custom_fc": (500, 1000),
    "crossfeed_custom_gain": (10, 150),
    "loudness_threshold_gain": (-40, 0),
    "peqSelect": (0, 65535),
    "vu_count": (1, 18),
    **{field: (0, 1) for field in FLAGS},
    **{f"led_{channel}": (0, 255) for channel in ("red", "green", "blue")},
    **{f"color_{band}_gain": (-100, 100) for band in ("bass", "mid", "treble")},
    **{f"loudness_{band}_gain": (0, 100) for band in ("bass", "treble")},
}
COMMANDS = {"power": (1, 1), "bt_next": (0, 1), "bt_play": (1, 1)}
