## Clicker's Key 0.40.7 (Linux and Windows)

**Hold right-click, flick, release.** Your few most-used keys, one flick away from the mouse.
Download the `.deb` for **Linux (X11, e.g. Linux Mint Cinnamon)** or `ClickersKey-Setup.exe` for **Windows**.
On Linux, double-click the `.deb` or run `sudo apt install ./clickerskey_0.40.7_all.deb`.

### What's new

- **Shortcuts now reach other apps reliably (e.g. AutoKey hotkeys):** a fired shortcut used to be
  pressed and released in the same instant. Apps that follow Ctrl/Alt/Shift on their own thread
  saw the modifiers as already released and ignored the shortcut, although the same shortcut
  worked from the real keyboard. The combination is now held for about 90 ms, like a finger
  would, on Linux and on Windows.
- **Linux: shortcuts with Shift + a symbol key work:** a combination such as Alt+Shift+= was
  recorded under a name the system does not know, so the symbol key was never sent. All
  shifted symbols (`+ ! @ # $ % ^ & * ( ) _ { } : " < > ? ~ |`) are now recorded and sent
  correctly, and old saved shortcuts of this kind work again without re-recording.
- **No more flash with "Stays on screen" (0.40.5):** the globe's window now stays fully painted
  and only the area that reacts to the mouse changes, so the occasional 1 ms ghost shape is gone.

### Highlights of Clicker's Key

- **One gesture:** hold, flick, release. The directions never move, so your hand learns them.
- **Keys, shortcuts and commands:** record a key stroke, run your own command, or use a recorded click.
- **Clipboard history:** slots can paste your last copied items.
- **More than six actions?** Use the stairs slot for the next page, or turn the wheel to rotate the actions.
- **Mouse or touchpad:** the globe size follows the device you are using.
- **Your look:** colours, transparency, textures and ready-made themes; import and export your settings.
- **Always at hand:** switch it on or off with a key (default F9), the middle button, or Left+Right together.
- Lives in the system tray and starts quietly at login.

Free software under the GNU GPL v3 or later.
