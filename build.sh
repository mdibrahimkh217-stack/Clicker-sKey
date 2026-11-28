#!/bin/bash
# Builds clickerskey_<version>_all.deb from clickerskey.py
set -e
cd "$(dirname "$0")"

NAME=clickerskey
VER=0.38.5
PKG=${NAME}_${VER}_all
rm -rf "$PKG" "$PKG.deb"

mkdir -p "$PKG/DEBIAN" \
         "$PKG/usr/bin" \
         "$PKG/usr/share/$NAME" \
         "$PKG/usr/share/applications" \
         "$PKG/usr/share/icons/hicolor" \
         "$PKG/etc/xdg/autostart"

install -m 755 clickerskey.py "$PKG/usr/share/$NAME/clickerskey.py"

# app icon = the same globe that is drawn for the tray
QT_QPA_PLATFORM=offscreen python3 clickerskey.py --make-icons "$PKG/usr/share/icons/hicolor"

cat > "$PKG/usr/bin/$NAME" << 'LAUNCH'
#!/bin/sh
export QT_QPA_PLATFORM=xcb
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
Depends: python3, python3-pyqt5, python3-xlib, python3-gi, gir1.2-atspi-2.0, at-spi2-core
Maintainer: Ibrahim
Description: ClickersKey - globe-style mouse key launcher
 Hold the right mouse button, flick toward a key on a small globe,
 release to fire it. Settings window and tray icon. X11 only.
CTRL

dpkg-deb --build --root-owner-group "$PKG"
echo
echo "Done: $PKG.deb"
echo "Install with: sudo apt install ./$PKG.deb"
