#!/bin/bash
# Builds clickerskey_<version>_all.deb from clickerskey.py
set -e
cd "$(dirname "$0")"

NAME=clickerskey
VER=0.50.7
PKG=${NAME}_${VER}_all
rm -rf "$PKG" "$PKG.deb"

mkdir -p "$PKG/DEBIAN" \
         "$PKG/usr/bin" \
         "$PKG/usr/share/$NAME" \
         "$PKG/usr/share/applications" \
         "$PKG/usr/share/doc/$NAME" \
         "$PKG/usr/share/icons/hicolor" \
         "$PKG/etc/xdg/autostart"

install -m 755 clickerskey.py "$PKG/usr/share/$NAME/clickerskey.py"

cat > "$PKG/usr/share/doc/$NAME/copyright" << 'COPY'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: ClickersKey
Upstream-Contact: Ibrahim

Files: *
Copyright: 2026 Ibrahim
License: GPL-3+

License: GPL-3+
 This program is free software: you can redistribute it and/or modify
 it under the terms of the GNU General Public License as published by
 the Free Software Foundation, either version 3 of the License, or
 (at your option) any later version.
 .
 This program is distributed in the hope that it will be useful,
 but WITHOUT ANY WARRANTY; without even the implied warranty of
 MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 GNU General Public License for more details.
 .
 On Debian systems, the complete text of the GNU General Public
 License version 3 can be found in /usr/share/common-licenses/GPL-3.
COPY

# app icon = the same globe that is drawn for the tray
QT_QPA_PLATFORM=offscreen python3 clickerskey.py --make-icons "$PKG/usr/share/icons/hicolor"

cat > "$PKG/usr/bin/$NAME" << 'LAUNCH'
#!/bin/sh
export QT_QPA_PLATFORM=xcb
# GTK colours, unless the user uses Kvantum or has chosen another Qt platform theme
if [ ! -f "${XDG_CONFIG_HOME:-$HOME/.config}/Kvantum/kvantum.kvconfig" ]; then
    export QT_QPA_PLATFORMTHEME="${QT_QPA_PLATFORMTHEME:-gtk3}"
fi
exec python3 /usr/share/clickerskey/clickerskey.py "$@"
LAUNCH
chmod 755 "$PKG/usr/bin/$NAME"

cat > "$PKG/usr/share/applications/$NAME.desktop" << 'DESK'
[Desktop Entry]
Type=Application
Name=ClickersKey
Comment=Hold right-click, flick, release: your few most-used keys, one flick away
Exec=clickerskey
Icon=clickerskey
Terminal=false
Categories=Utility;
DESK

cat > "$PKG/etc/xdg/autostart/$NAME.desktop" << 'AUTO'
[Desktop Entry]
Type=Application
Name=ClickersKey
Exec=clickerskey --hidden
Icon=clickerskey
Terminal=false
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=3
AUTO

cat > "$PKG/DEBIAN/control" << CTRL
Package: $NAME
Version: $VER
Section: utils
Priority: optional
Architecture: all
Depends: python3, python3-pyqt6 | python3-pyqt5, qt6-gtk-platformtheme | qt5-gtk-platformtheme, libxcb-cursor0, python3-xlib, python3-gi, gir1.2-atspi-2.0, at-spi2-core, qt6-image-formats-plugins | qt5-image-formats-plugins
Recommends: qt6-style-kvantum | qt5-style-kvantum
Maintainer: Ibrahim
Description: ClickersKey - globe-style mouse key launcher
 Hold the right mouse button, flick toward a key on a small globe,
 release to fire it. Settings window and tray icon. X11 only.
CTRL

dpkg-deb --build --root-owner-group "$PKG"
echo
echo "Done: $PKG.deb"
echo "Install with: sudo apt install ./$PKG.deb"
