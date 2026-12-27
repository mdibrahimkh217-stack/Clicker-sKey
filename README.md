<h1 align="center">🖱️ Clicker's Key</h1>

<p align="center"><b>A tiny mouse-driven key launcher: hold the middle button, flick, release, and your<br>most-used keys fire without your hand leaving the mouse.</b></p>

<p align="center">
  <a href="https://github.com/mdibrahimkh217-stack/Clicker-sKey/releases/latest"><img alt="version" src="https://img.shields.io/github/v/release/mdibrahimkh217-stack/Clicker-sKey?label=version"></a>
  <img alt="platform" src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-lightgrey">
  <img alt="display server" src="https://img.shields.io/badge/Linux-X11-brightgreen">
  <img alt="GUI" src="https://img.shields.io/badge/GUI-PyQt6%20%2F%20PyQt5-blue">
  <img alt="license" src="https://img.shields.io/badge/license-GPL--3.0--or--later-orange">
</p>

---

## 📸 Screenshots

<table>
  <tr>
    <td align="center" width="33%"><img src="docs/screenshots/globe.png" alt="The globe with its label spheres"><br><b>The globe</b> · flick and release</td>
    <td align="center" width="33%"><img src="docs/screenshots/slots.png" alt="Slots tab"><br><b>Slots</b> · keys, commands and profiles</td>
    <td align="center" width="33%"><img src="docs/screenshots/customization.png" alt="Customization tab"><br><b>Customization</b> · themes, size and activation</td>
  </tr>
</table>

---

Clicker's Key is a small mouse-driven key launcher. Hold the middle mouse button (default) and a globe
appears under the cursor. Flick toward a slot and release to fire it. Release in the middle
to cancel. It is not a keyboard replacement: it keeps the handful of keys you reach for all
day (F11, Esc, Enter, Alt+Tab...) under your hand, and leaves the rest to the real keyboard.

## ✨ Features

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
- **Profiles from the tray:** switch every slot at once from the Profile menu.
- Lives in the system tray; starts quietly at login without opening any window.

## 🎞️ Globe pictures, clocks and animations

1. **Customization → Globe texture → Load texture**, then select one picture or many.
2. Pictures are cropped from the centre automatically. To change one, type its number in **SL No**, move or resize the circle, then press **OK**.
3. Every picture gets 24 h ÷ the number of pictures. The first **Set time** you give picture 1 moves the whole theme; later, a time set on a picture adds it there while the others keep their times. **Reset to auto** clears your times and renumbers.
4. **Save theme** writes `.json` for one picture and `.cktheme` for several. Only the cropped pictures go into the theme; originals stay on your computer.
5. **Load theme** opens a theme; then press **Save & apply**.

**Ready-made clocks:** [12-hour](Theme/digital-clock-ampm.cktheme) · [24-hour](Theme/digital-clock-24h.cktheme)

**Make your own with any AI:** give it [Animation-handover.md](Theme/Animation-handover.md). It asks what you want (30 ideas) and makes numbered pictures that fit the globe.

See the [changelog](CHANGELOG.md).

## 💻 Platforms

- **Linux** (X11, e.g. Xubuntu or Linux Mint Cinnamon): `.deb` package.
- **Windows:** `Setup.exe` installer.

## 📦 Install

Download from the [latest release](https://github.com/mdibrahimkh217-stack/Clicker-sKey/releases/latest): it has both the Linux and the Windows files.

**Linux:** double-click the `.deb` file, or run `sudo apt install ./clickerskey_<version>_all.deb`.
Then start "Clicker's Key" from your menu.

**Windows:** run `ClickersKey-Setup.exe`.

## 🔧 Build from source

**Linux**

```
cd linux && ./build.sh
```

This produces `clickerskey_<version>_all.deb` from `clickerskey.py`.
Requires: `python3`, `python3-pyqt6` (or `python3-pyqt5`), `python3-xlib`, `python3-gi`, `gir1.2-atspi-2.0`, `at-spi2-core`.

**Windows** (needs Python): run `build.bat` inside `windows/`.

## 📄 License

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

Clicker's Key is built on free software: Python, Qt through PyQt6 or PyQt5 (GPL v3), python-xlib (LGPL)
and PyGObject (LGPL) on Linux. Their sources and licenses are available from their own projects.
The Windows build bundles Python and PyQt5; their license texts and sources are available from
the projects' websites.

## Support

Questions or bugs: **https://github.com/mdibrahimkh217-stack/Clicker-sKey/issues**

## 🖼️ More screenshots

<p align="center">
  <img width="560" alt="Screenshot from 2026-11-29 12-42-16" src="https://github.com/user-attachments/assets/022e31ac-dd41-453e-b7ff-59a5749fabeb" />
</p>

<p align="center">
  <img width="560" alt="Screenshot from 2026-11-29 12-42-28" src="https://github.com/user-attachments/assets/bcf9e6a5-a744-44e0-92c5-50ca313b993e" />
</p>

<p align="center">
  <img width="680" alt="Clicker globe images" src="https://github.com/user-attachments/assets/5b746768-bd5d-4a3e-ae14-981a31c89961" />
</p>
