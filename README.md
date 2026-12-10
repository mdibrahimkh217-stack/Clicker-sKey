# Clicker's Key

**Hold right-click, flick, release.** Your few most-used keys, one flick away from the mouse.

Clicker's Key is a small mouse-driven key launcher. Hold the right mouse button and a globe
appears under the cursor. Flick toward a slot and release to fire it. Release in the middle
to cancel. It is not a keyboard replacement: it keeps the handful of keys you reach for all
day (F11, Esc, Enter, Alt+Tab...) under your hand, and leaves the rest to the real keyboard.

## Features

- **One gesture:** hold, flick, release. The directions never move, so your hand learns them.
- **Keys, shortcuts and commands:** record a key stroke, run your own command, or use a recorded click.
- **Clipboard history:** slots can paste your last copied items.
- **More than six actions?** Hit the stairs slot for the next page, or turn the mouse wheel to rotate the actions.
- **Mouse or touchpad:** the globe size follows the device you are using.
- **Your look:** colours, transparency, textures and ready-made themes; import and export your settings.
- **Always at hand:** turn it on or off with a key (default F9), the middle button, or Left+Right together.
- **Stays on screen:** keep the globe on your screen without its spheres; hover it and they appear, drag it anywhere.
- **Sphere texture, Spotlight and solid spheres:** put your own picture on the label spheres, or switch the soft glow off.
- **Globe size from 30 %:** tiny globe, spheres stay readable.
- Lives in the system tray; starts quietly at login without opening any window.

## Platforms

- **Linux** (X11, e.g. Linux Mint Cinnamon): `.deb` package.
- **Windows:** source is in `windows/`; the current releases are Linux only.

## Install

**Linux:** double-click the `.deb` file, or run `sudo apt install ./clickerskey_<version>_all.deb`.
Then start "Clicker's Key" from your menu.

**Windows:** not part of the current releases.

## Build from source (Linux)

```
cd linux && ./build.sh
```

This produces `clickerskey_<version>_all.deb` from `clickerskey.py`.
Requires: `python3`, `python3-pyqt5`, `python3-xlib`, `python3-gi`, `gir1.2-atspi-2.0`, `at-spi2-core`.

## License

Clicker's Key is free software, released under the **GNU General Public License v3.0**.
You may use, study, share and modify it under the terms of that license; the full text is in
the [LICENSE](LICENSE) file.

    Copyright (C) 2026 Ibrahim

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program. If not, see <https://www.gnu.org/licenses/>.

Buying a build from the itch.io page pays for the convenience (ready-made packages, updates,
support). The source code is always free to get from the repository below.

## Source code

The complete source for every released version is available at:
**https://github.com/mdibrahimkh217-stack/Clicker-sKey**

## Third-party components

Clicker's Key is built on free software: Python, Qt through PyQt5 (GPL v3), python-xlib (LGPL)
and PyGObject (LGPL) on Linux. Their sources and licenses are available from their own projects.
The Windows build bundles Python and PyQt5; their license texts and sources are available from
the projects' websites.

## Support

Questions or bugs: **https://github.com/mdibrahimkh217-stack/Clicker-sKey/issues**

## Screenshots

<p align="center">
  <img width="560" alt="Screenshot from 2026-11-29 12-42-16" src="https://github.com/user-attachments/assets/022e31ac-dd41-453e-b7ff-59a5749fabeb" />
</p>

<p align="center">
  <img width="560" alt="Screenshot from 2026-11-29 12-42-28" src="https://github.com/user-attachments/assets/bcf9e6a5-a744-44e0-92c5-50ca313b993e" />
</p>

<p align="center">
  <img width="680" alt="Clicker globe images" src="https://github.com/user-attachments/assets/5b746768-bd5d-4a3e-ae14-981a31c89961" />
</p>
