# Luxsin Amplifier — Home Assistant integration
**Custom Home Assistant integration for the Luxsin X8, X9 and B9 amplifiers, based on the [manufacturer’s API](https://github.com/LuxsinAudio/ControllerAPI).**

X9 and B9 support still needs verification on physical devices.

## What it creates

A single Home Assistant device with several entities, depending on the model and firmware.

**`media_player`**
- **volume_level** — scaled from the device's native 0-200 range
- **source** — input selection
- **sound_mode** — output selection: XLR / RCA / Headphone / XLR + RCA
- **media_title / media_artist**, **play/pause/next/prev** — shown only
  while the active source is Bluetooth (fields `bt_title`/`bt_artist`/
  `bt_status`; actions `bt_play`/`bt_next`)
- **turn_off** — powers the device off. There is no way to power it back on remotely - once off, the device (and its Wi-Fi) is unreachable
- **raw_status** (attribute) — device status, excluded from Recorder history.
  Remove identifiers and track names before sharing it.

**`sensor`**
- **Volume Raw** — native volume level (0–200) for automations and external controls
- **Audio Format** — currently detected signal format (e.g. "PCM 44.1 kHz")

**`light`**
- **LED Light** — on/off + RGB color of the ambient LED (when supported by the device)

**`number`**
- **Balance** — L/R balance, **-15.0..+15.0 dB**
- **Screen Brightness** — LCD brightness levels **0, 1 and 2**.
- **Stereo width**, **Tone** (bass, mid, treble) and **Loudness** (bass, treble, threshold)

**`switch`**
- **DSP Bypass** — ON means DSP processing is skipped
- **PEQ** — master on/off for parametric EQ processing (separate from
  **PEQ Profile**, which picks which saved preset is active)
- **Effects**, **Style**, **Stereo width**, **Crossfeed**, **Tone** and **Loudness**

**`select`**
- **Input** / **Output** — standalone alternatives to media_player's
  source/sound_mode, for dashboards and automations that don't otherwise
  use the media_player domain; both write through the same coordinator
  methods, so state stays in sync with media_player
- **VU Meter Style** — 16 or 17 styles on X8/X9 and up to 18 on B9
- **PEQ Profile** — choose a saved PEQ preset
- **Style value** / **Crossfeed value** — choose a preset, including Custom crossfeed when supported

## Installation

Requires **Home Assistant 2026.6.0 or later**. Use a trusted local network.
The amplifier accepts commands over HTTP without authentication.

### Marketplace (Home Assistant 2026.11 and later)

[![Open Luxsin in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=dotter-ak&repository=luxsin-ha&category=integration)

Use the button above or open **Settings → Marketplace → Add from link**
and enter `https://github.com/dotter-ak/luxsin-ha`. Connect GitHub if prompted.
Install Luxsin and restart Home Assistant.

### Manual

1. Download the [latest release](https://github.com/dotter-ak/luxsin-ha/releases/latest).
2. Copy `custom_components/luxsin` into your Home Assistant `custom_components` directory.
3. **Restart Home Assistant**.

After installation, open **Settings → Devices & services → Add integration → Luxsin**
and enter the amplifier’s IP address or hostname. Use **Reconfigure** if the address changes.

## Changelog
- v 0.4.0
  - Added B9 support. This has not yet been tested on a physical B9.
  - Updated the integration to reflect the revised Luxsin API and newer firmware versions.
  - Added translations for 🇺🇦 Ukrainian, 🇩🇪 German, 🇫🇷 French, 🇳🇱 Dutch, 🇵🇱 Polish, 🇪🇸 Spanish, 🇮🇹 Italian, 🇯🇵 Japanese, 🇩🇰 Danish, 🇳🇴 Norwegian, 🇸🇪 Swedish, 🇫🇮 Finnish, 🇪🇪 Estonian, 🇱🇹 Lithuanian, 🇱🇻 Latvian.
  - Various optimizations and bug fixes.
- v 0.3.1
  - Added diagnostic sensor exposing the native Luxsin
    volume level (`0…200`) for use by ESPHome and other automations.
- v 0.3.0
  - Added safe network-address reconfiguration and MAC-based device identity.
    Existing entity IDs are preserved during migration.
  - Bluetooth transport controls are now exposed only while Bluetooth is the
    active input.
  - Added the X9 Custom crossfeed option.
  - Fixed the manual installation path.
- v 0.2.1
  - Prevented invalid text in PEQ profile metadata from blocking setup.
- v 0.2.0
  - Added Effects controls. Tested on X8; should also work on X9 based on the 
    documented API, but hasn't been verified on real X9 hardware.
  - The integration now forces a full status refresh once a minute, even if
    the device's own change counter (`msgCount`) hasn't moved.
  - Minor fixes
- v 0.1.0
    - Initial Release

## Support

If this integration is useful to you, you're welcome to say thanks with a small donation:

[![Monobank](https://img.shields.io/badge/Donate-Monobank-black?style=flat-square)](https://send.monobank.ua/jar/8ff8Xbyw9p)

## Disclaimer

> This project is not
> affiliated with, endorsed by, or supported by Luxsin Audio, and comes
> with no warranty.
>
> "Luxsin" and the Luxsin logo
> are trademarks of their respective owner, used here only to identify
> the hardware this integration controls.

## License

[MIT](LICENSE).
