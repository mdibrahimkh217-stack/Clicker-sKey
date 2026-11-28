[Uploading README.md…]()
# ClickersKey

A mouse-driven globe for your most-used keys, for Windows.

Hold the right mouse button, flick toward a slot, release to fire it.

## Features

- One gesture: hold the right button, flick toward a slot, release to fire it, or release in the middle to cancel.
- Keys, shortcuts, custom commands and recorded clicks.
- Clipboard history in slots.
- Stairs for more pages, and the wheel to rotate actions.
- Globe size follows mouse or touchpad.
- Colours, transparency, textures and themes.
- Turn on/off by key, the middle button, or Left+Right.

## Install

Download `ClickersKey-Setup.exe` from the Releases page and run it.

## Run from source

```bat
pip install -r requirements.txt
python clickerskey.py
```

## Build

```bat
build.bat
```

This creates `dist\ClickersKey\ClickersKey.exe`, and `Output\ClickersKey-Setup.exe` if [Inno Setup](https://jrsoftware.org/isinfo.php) is installed.

## Notes

- Settings are saved in `%APPDATA%\ClickersKey\config.json`.
- Settings can be moved to another PC with Export settings / Import settings in the app.

## Author

Ibrahim
