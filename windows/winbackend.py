"""
Windows backend for ClickersKey.  Pure ctypes (plus the optional `uiautomation`
package for recognising controls).  Replaces everything that used Xlib / AT-SPI:

  * MouseHub      one global low-level mouse hook that can swallow events, plus
                  Raw Input to tell a mouse from a touchpad
  * send_keys     key presses through SendInput
  * mouse clicks  through SendInput
  * window helpers (top-level windows, process name, title, rectangle, activate)
  * uia_*         "which control is under this point" / "find it again" (UI Automation)
  * EventLoop     small helper: wait for mouse events and hot-keys (used by the
                  on/off watcher and the recorders)

X button numbers are kept everywhere so saved settings stay compatible:
1 = left, 2 = middle, 3 = right, 8 = side button 1 (back), 9 = side button 2 (forward).
"""
import ctypes
import os
import queue
import threading
import time
from ctypes import wintypes as wt

LRESULT = ctypes.c_ssize_t

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:
    dwmapi = None

HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


# ------------------------------------------------------------------ structures
class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HANDLE),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HANDLE),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT),
                ("dwFlags", wt.DWORD), ("hwndTarget", wt.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wt.DWORD), ("dwSize", wt.DWORD),
                ("hDevice", wt.HANDLE), ("wParam", wt.WPARAM)]


class RAWMOUSE(ctypes.Structure):
    _fields_ = [("usFlags", wt.USHORT), ("_pad", wt.USHORT),
                ("usButtonFlags", wt.USHORT), ("usButtonData", wt.USHORT),
                ("ulRawButtons", wt.ULONG), ("lLastX", wt.LONG), ("lLastY", wt.LONG),
                ("ulExtraInformation", wt.ULONG)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("mouse", RAWMOUSE)]


# ------------------------------------------------------------------ prototypes
def _proto(fn, restype, *argtypes):
    fn.restype = restype
    fn.argtypes = list(argtypes)


_proto(user32.SetWindowsHookExW, wt.HHOOK, ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD)
_proto(user32.CallNextHookEx, LRESULT, wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM)
_proto(user32.UnhookWindowsHookEx, wt.BOOL, wt.HHOOK)
_proto(user32.GetMessageW, ctypes.c_int, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
_proto(user32.PeekMessageW, wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
_proto(user32.TranslateMessage, wt.BOOL, ctypes.POINTER(wt.MSG))
_proto(user32.DispatchMessageW, LRESULT, ctypes.POINTER(wt.MSG))
_proto(user32.PostThreadMessageW, wt.BOOL, wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)
_proto(user32.RegisterHotKey, wt.BOOL, wt.HWND, ctypes.c_int, wt.UINT, wt.UINT)
_proto(user32.UnregisterHotKey, wt.BOOL, wt.HWND, ctypes.c_int)
_proto(user32.SendInput, wt.UINT, wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
_proto(user32.SetCursorPos, wt.BOOL, ctypes.c_int, ctypes.c_int)
_proto(user32.GetCursorPos, wt.BOOL, ctypes.POINTER(wt.POINT))
_proto(user32.MapVirtualKeyW, wt.UINT, wt.UINT, wt.UINT)
_proto(user32.VkKeyScanW, ctypes.c_short, wt.WCHAR)
_proto(user32.EnumWindows, wt.BOOL, WNDENUMPROC, wt.LPARAM)
_proto(user32.IsWindowVisible, wt.BOOL, wt.HWND)
_proto(user32.IsIconic, wt.BOOL, wt.HWND)
_proto(user32.GetWindow, wt.HWND, wt.HWND, wt.UINT)
_proto(user32.GetWindowLongW, wt.LONG, wt.HWND, ctypes.c_int)
_proto(user32.GetWindowTextLengthW, ctypes.c_int, wt.HWND)
_proto(user32.GetWindowTextW, ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
_proto(user32.GetClassNameW, ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
_proto(user32.GetWindowThreadProcessId, wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
_proto(user32.GetWindowRect, wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
_proto(user32.GetForegroundWindow, wt.HWND)
_proto(user32.SetForegroundWindow, wt.BOOL, wt.HWND)
_proto(user32.ShowWindow, wt.BOOL, wt.HWND, ctypes.c_int)
_proto(user32.RegisterClassW, wt.ATOM, ctypes.POINTER(WNDCLASSW))
_proto(user32.CreateWindowExW, wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
       wt.HINSTANCE, wt.LPVOID)
_proto(user32.DefWindowProcW, LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_proto(user32.DestroyWindow, wt.BOOL, wt.HWND)
_proto(user32.RegisterRawInputDevices, wt.BOOL, ctypes.POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT)
_proto(user32.GetRawInputData, wt.UINT, wt.HANDLE, wt.UINT, wt.LPVOID, ctypes.POINTER(wt.UINT), wt.UINT)
_proto(user32.GetRawInputDeviceInfoW, wt.UINT, wt.HANDLE, wt.UINT, wt.LPVOID, ctypes.POINTER(wt.UINT))
_proto(kernel32.GetModuleHandleW, wt.HMODULE, wt.LPCWSTR)
_proto(kernel32.GetCurrentThreadId, wt.DWORD)
_proto(kernel32.OpenProcess, wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
_proto(kernel32.CloseHandle, wt.BOOL, wt.HANDLE)
_proto(kernel32.QueryFullProcessImageNameW, wt.BOOL, wt.HANDLE, wt.DWORD, wt.LPWSTR,
       ctypes.POINTER(wt.DWORD))
if dwmapi is not None:
    _proto(dwmapi.DwmGetWindowAttribute, ctypes.c_long, wt.HWND, wt.DWORD, wt.LPVOID, wt.DWORD)

WH_MOUSE_LL = 14
WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
WM_INPUT = 0x00FF
PM_REMOVE = 1
LLMHF_INJECTED = 0x01
LLMHF_LOWER_IL_INJECTED = 0x02
RID_INPUT = 0x10000003
RIDI_DEVICENAME = 0x20000007
RIDEV_INPUTSINK = 0x00000100
RIM_TYPEMOUSE = 0
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 1, 2, 4, 8, 0x4000


def cursor_pos():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


# =========================================================== mouse device kind
_TOUCH_WORDS = ("touchpad", "trackpad", "synaptics", "syna", "elan", "alps", "cirque",
                "glidepoint", "sentelic", "i2c", "acpi")


def classify_device_name(name):
    """'touchpad' for laptop touchpads (best effort, from the device path), else 'mouse'."""
    n = (name or "").lower()
    return "touchpad" if any(w in n for w in _TOUCH_WORDS) else "mouse"


# ================================================================== mouse hub
class MouseHub:
    """One global low-level mouse hook for the whole program.

    A handler is called as fn(ev) with ev = (kind, button, x, y, delta):
      kind 'down' / 'up' (button 1, 2, 3, 8, 9), or 'wheel' (delta > 0 = wheel up).
    It returns True to swallow the event. Events that the program injected itself
    (or any other program injected) are never shown to handlers."""

    def __init__(self):
        self.handlers = []
        self.dev_listeners = []          # fn(button, kind)
        self.lock = threading.Lock()
        self.thread = None
        self.tid = 0
        self.ready = threading.Event()
        self.hook = None
        self.error = ""
        self._dev_cache = {}

    # ---- public
    def add(self, fn):
        self._ensure()
        with self.lock:
            if fn not in self.handlers:
                self.handlers.append(fn)

    def remove(self, fn):
        with self.lock:
            if fn in self.handlers:
                self.handlers.remove(fn)

    def add_device_listener(self, fn):
        self._ensure()
        with self.lock:
            if fn not in self.dev_listeners:
                self.dev_listeners.append(fn)

    def remove_device_listener(self, fn):
        with self.lock:
            if fn in self.dev_listeners:
                self.dev_listeners.remove(fn)

    def stop(self):
        if self.thread is not None and self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
            self.thread.join(1.5)
            self.thread = None

    # ---- internals
    def _ensure(self):
        if self.thread is None:
            self.ready.clear()
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
            self.ready.wait(3.0)

    def _run(self):
        self.tid = kernel32.GetCurrentThreadId()
        hinst = kernel32.GetModuleHandleW(None)
        self._proc = HOOKPROC(self._hook)               # keep a reference
        self.hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, hinst, 0)
        if not self.hook:
            self.error = "Windows refused the mouse hook (error %d)." % ctypes.get_last_error()
        hwnd = self._make_raw_window(hinst)
        self.ready.set()
        msg = wt.MSG()
        while True:
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r in (0, -1):
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
        if hwnd:
            user32.DestroyWindow(hwnd)

    _BTN = {0x201: ("down", 1), 0x202: ("up", 1), 0x204: ("down", 3), 0x205: ("up", 3),
            0x207: ("down", 2), 0x208: ("up", 2)}

    def _decode(self, wparam, info):
        b = self._BTN.get(wparam)
        if b:
            return (b[0], b[1], info.pt.x, info.pt.y, 0)
        if wparam in (0x20B, 0x20C):                      # side buttons
            which = (info.mouseData >> 16) & 0xFFFF
            btn = 8 if which == 1 else 9 if which == 2 else None
            if btn is None:
                return None
            return ("down" if wparam == 0x20B else "up", btn, info.pt.x, info.pt.y, 0)
        if wparam == 0x20A:                               # wheel
            delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
            return ("wheel", 0, info.pt.x, info.pt.y, delta)
        return None

    def _hook(self, ncode, wparam, lparam):
        try:
            if ncode == 0 and wparam != 0x200 and self.handlers:      # 0x200 = mouse move
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (info.flags & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED)):
                    ev = self._decode(wparam, info)
                    if ev is not None:
                        swallow = False
                        for h in list(self.handlers):
                            try:
                                if h(ev):
                                    swallow = True
                            except Exception:
                                pass
                        if swallow:
                            return 1
        except Exception:
            pass
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    # ---- Raw Input: which device pressed the button
    def _make_raw_window(self, hinst):
        try:
            self._wndproc = WNDPROC(self._wnd)
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = hinst
            wc.lpszClassName = "ClickersKeyRawInput"
            user32.RegisterClassW(ctypes.byref(wc))
            hwnd = user32.CreateWindowExW(0, "ClickersKeyRawInput", "ClickersKeyRawInput", 0,
                                          0, 0, 0, 0, ctypes.c_void_p(-3).value,   # HWND_MESSAGE
                                          None, hinst, None)
            if not hwnd:
                return None
            rid = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK, hwnd)
            if not user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(rid)):
                return hwnd
            return hwnd
        except Exception:
            return None

    def _wnd(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                self._raw(lparam)
            except Exception:
                pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    _RAW_DOWN = ((0x0004, 3), (0x0040, 8), (0x0100, 9), (0x0001, 1), (0x0010, 2))

    def _raw(self, hraw):
        if not self.dev_listeners:
            return
        size = wt.UINT(0)
        hdr = ctypes.sizeof(RAWINPUTHEADER)
        user32.GetRawInputData(hraw, RID_INPUT, None, ctypes.byref(size), hdr)
        if size.value == 0:
            return
        buf = ctypes.create_string_buffer(max(size.value, ctypes.sizeof(RAWINPUT)))
        if user32.GetRawInputData(hraw, RID_INPUT, buf, ctypes.byref(size), hdr) != size.value:
            return
        ri = RAWINPUT.from_buffer_copy(buf)
        if ri.header.dwType != RIM_TYPEMOUSE:
            return
        flags = ri.mouse.usButtonFlags
        dev = ri.header.hDevice
        for bit, btn in self._RAW_DOWN:
            if flags & bit:
                kind = self._kind_of(dev)
                if kind:
                    for fn in list(self.dev_listeners):
                        try:
                            fn(btn, kind)
                        except Exception:
                            pass

    def _kind_of(self, hdev):
        if not hdev:
            return None
        if hdev in self._dev_cache:
            return self._dev_cache[hdev]
        kind = "mouse"
        try:
            n = wt.UINT(0)
            user32.GetRawInputDeviceInfoW(hdev, RIDI_DEVICENAME, None, ctypes.byref(n))
            if n.value:
                buf = ctypes.create_unicode_buffer(n.value + 1)
                user32.GetRawInputDeviceInfoW(hdev, RIDI_DEVICENAME, buf, ctypes.byref(n))
                kind = classify_device_name(buf.value)
        except Exception:
            pass
        self._dev_cache[hdev] = kind
        return kind


_HUB = None


def hub():
    global _HUB
    if _HUB is None:
        _HUB = MouseHub()
    return _HUB


# ========================================================== hot-keys + events
class EventLoop:
    """Collects mouse events (from the hub, never swallowing) and hot-key presses on
    one worker thread.  Use as a context manager inside that thread:

        with EventLoop(hotkeys=[(0, VK_ESCAPE)], stop=event) as ev:
            r = ev.poll(1.0)     # ('down', btn, x, y, 0) | ('hotkey', index) | ('stop',) | None
    """

    def __init__(self, hotkeys=(), stop=None, mouse=True):
        self.hotkeys = list(hotkeys)
        self.stop = stop or threading.Event()
        self.use_mouse = mouse
        self.q = queue.Queue()
        self.failed = []                 # indexes of hot-keys Windows would not register
        self._ids = {}

    def _handler(self, ev):
        self.q.put(ev)
        return False

    def __enter__(self):
        if self.use_mouse:
            hub().add(self._handler)
        for i, (mods, vk) in enumerate(self.hotkeys):
            hid = 0x100 + i
            if user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
                self._ids[i] = hid
            else:
                self.failed.append(i)
        return self

    def __exit__(self, *a):
        if self.use_mouse:
            hub().remove(self._handler)
        for hid in self._ids.values():
            user32.UnregisterHotKey(None, hid)
        self._ids = {}

    def poll(self, timeout):
        end = time.monotonic() + max(0.0, timeout)
        msg = wt.MSG()
        while True:
            if self.stop.is_set():
                return ("stop",)
            while user32.PeekMessageW(ctypes.byref(msg), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE):
                for i, hid in self._ids.items():
                    if msg.wParam == hid:
                        return ("hotkey", i)
            try:
                return self.q.get(timeout=min(0.02, max(0.0, end - time.monotonic())))
            except queue.Empty:
                pass
            if time.monotonic() >= end:
                return None


# ============================================================ SendInput helpers
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2
_MOUSE_FLAGS = {1: (0x0002, 0x0004, 0), 3: (0x0008, 0x0010, 0), 2: (0x0020, 0x0040, 0),
                8: (0x0080, 0x0100, 1), 9: (0x0080, 0x0100, 2)}


def _send(inputs):
    n = len(inputs)
    arr = (INPUT * n)(*inputs)
    user32.SendInput(n, arr, ctypes.sizeof(INPUT))


def _mouse_input(flags, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(0, 0, data, flags, 0, 0)
    return i


def mouse_click(btn, count=1):
    """Presses and releases a button where the pointer is now (count 2 = double click)."""
    down, up, data = _MOUSE_FLAGS.get(btn, _MOUSE_FLAGS[1])
    for k in range(count):
        _send([_mouse_input(down, data), _mouse_input(up, data)])
        if k + 1 < count:
            time.sleep(0.05)


def mouse_click_later(btn):
    """A normal click handed back to the system, sent from a helper thread
    (never from inside the hook)."""
    threading.Thread(target=mouse_click, args=(btn, 1), daemon=True).start()


def click_at(x, y, btn, double=False):
    old = cursor_pos()
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)
    mouse_click(btn, 2 if double else 1)
    time.sleep(0.05)
    user32.SetCursorPos(old[0], old[1])


# ---- keys: X keysym names -> Windows virtual-key codes
_VK = {
    "control_l": 0xA2, "control_r": 0xA3, "alt_l": 0xA4, "alt_r": 0xA5,
    "shift_l": 0xA0, "shift_r": 0xA1, "super_l": 0x5B, "super_r": 0x5C, "meta_l": 0xA4,
    "return": 0x0D, "kp_enter": 0x0D, "escape": 0x1B, "tab": 0x09, "iso_left_tab": 0x09,
    "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "prior": 0x21, "next": 0x22, "page_up": 0x21, "page_down": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "space": 0x20,
    "print": 0x2C, "pause": 0x13, "caps_lock": 0x14, "num_lock": 0x90, "scroll_lock": 0x91,
    "menu": 0x5D,
    "minus": 0xBD, "equal": 0xBB, "bracketleft": 0xDB, "bracketright": 0xDD,
    "semicolon": 0xBA, "apostrophe": 0xDE, "comma": 0xBC, "period": 0xBE,
    "slash": 0xBF, "backslash": 0xDC, "grave": 0xC0,
    "kp_multiply": 0x6A, "kp_add": 0x6B, "kp_subtract": 0x6D, "kp_decimal": 0x6E,
    "kp_divide": 0x6F,
    "xf86audiomute": 0xAD, "xf86audiolowervolume": 0xAE, "xf86audioraisevolume": 0xAF,
    "xf86audionext": 0xB0, "xf86audioprev": 0xB1, "xf86audiostop": 0xB2,
    "xf86audioplay": 0xB3, "xf86homepage": 0xAC, "xf86mail": 0xB4,
}
for _n in range(1, 25):
    _VK["f%d" % _n] = 0x6F + _n
for _n in range(10):
    _VK["kp_%d" % _n] = 0x60 + _n
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0xA3, 0xA5,
             0x90, 0x6F, 0x5B, 0x5C, 0x5D}


def vk_for(name):
    """Virtual-key code for an X keysym name such as 'Control_L', 'F4', 'a', 'Return'; None if unknown."""
    if not name:
        return None
    low = name.lower()
    if low in _VK:
        return _VK[low]
    if len(name) == 1:
        if name.isalpha() and name.isascii():
            return ord(name.upper())
        if name.isdigit():
            return ord(name)
        try:
            r = user32.VkKeyScanW(name)
            return (r & 0xFF) if (r & 0xFF) != 0xFF else None
        except Exception:
            return None
    return None


def _key_input(vk, up):
    flags = KEYEVENTF_KEYUP if up else 0
    if vk in _EXTENDED:
        flags |= KEYEVENTF_EXTENDEDKEY
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0) & 0xFF, flags, 0, 0)
    return i


KEY_HOLD_SECONDS = 0.09          # how long a fired key combination stays pressed


def send_keys(names):
    """Presses the keys in order, releases them in reverse order (a shortcut)."""
    vks = [v for v in (vk_for(n) for n in names) if v]
    if not vks:
        return
    for v in vks:
        _send([_key_input(v, False)])
        time.sleep(0.006)
    # Hold the combination for a moment, like a finger would: apps that follow modifiers on
    # their own thread otherwise see them as already released.
    time.sleep(KEY_HOLD_SECONDS)
    for v in reversed(vks):
        _send([_key_input(v, True)])
        time.sleep(0.006)


# ================================================================ window helpers
def _text(fn, hwnd, n=512):
    buf = ctypes.create_unicode_buffer(n)
    fn(hwnd, buf, n)
    return buf.value


def win_title(hwnd):
    return _text(user32.GetWindowTextW, hwnd)


def win_class(hwnd):
    return _text(user32.GetClassNameW, hwnd, 256)


def win_pid(hwnd):
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def pid_exe_path(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)         # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
    finally:
        kernel32.CloseHandle(h)
    return ""


def win_exe(hwnd):
    """Program name of a window, e.g. 'chrome.exe' (lower case)."""
    return os.path.basename(pid_exe_path(win_pid(hwnd))).lower()


def win_hidden(hwnd):
    return bool(user32.IsIconic(hwnd))


def _cloaked(hwnd):
    if dwmapi is None:
        return False
    v = ctypes.c_int(0)
    try:
        if dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), 4) == 0:
            return v.value != 0
    except Exception:
        pass
    return False


_SKIP_CLASSES = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"}


def win_clients():
    """Normal application windows, top-most first."""
    out = []

    def cb(hwnd, _lp):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):   # owned popups
                return True
            ex = user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF
            if (ex & 0x80) and not (ex & 0x40000):                              # tool window
                return True
            if _cloaked(hwnd) or user32.GetWindowTextLengthW(hwnd) == 0:
                return True
            if win_class(hwnd).lower() in _SKIP_CLASSES:
                return True
            out.append(int(hwnd))
        except Exception:
            pass
        return True

    proc = WNDENUMPROC(cb)
    user32.EnumWindows(proc, 0)
    return out


def win_rect(hwnd):
    """(x, y, w, h) of the visible window frame in screen coordinates, or None."""
    r = wt.RECT()
    if dwmapi is not None:
        try:
            if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) == 0 \
                    and r.right > r.left:
                return (r.left, r.top, r.right - r.left, r.bottom - r.top)
        except Exception:
            pass
    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    return None


def win_window_at(x, y):
    for w in win_clients():
        if win_hidden(w):
            continue
        r = win_rect(w)
        if r and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]:
            return w
    return None


def win_active():
    return int(user32.GetForegroundWindow() or 0)


def win_activate(hwnd):
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)                   # SW_RESTORE
        # a harmless key tap (F24) lets this program take the foreground
        _send([_key_input(0x87, False), _key_input(0x87, True)])
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


# ============================================== UI Automation (control recording)
_UIA = None
_UIA_LOCK = threading.Lock()
_ACTION_ORDER = ("InvokePattern", "TogglePattern", "SelectionItemPattern", "ExpandCollapsePattern")


def uia():
    """The `uiautomation` module, or None when it is not installed / cannot start."""
    global _UIA
    with _UIA_LOCK:
        if _UIA is None:
            try:
                import uiautomation as auto
                _UIA = auto
            except Exception:
                _UIA = False
    return _UIA or None


class uia_thread:
    """`with uia_thread():` around UI Automation work done on a worker thread."""
    def __enter__(self):
        self.ctx = None
        a = uia()
        if a is not None:
            try:
                self.ctx = a.UIAutomationInitializerInThread()
            except Exception:
                self.ctx = None
        return self

    def __exit__(self, *e):
        if self.ctx is not None:
            try:
                self.ctx.Uninitialize()
            except Exception:
                pass


def _u_name(c):
    try:
        return c.Name or ""
    except Exception:
        return ""


def _u_role(c):
    try:
        return c.ControlTypeName or ""
    except Exception:
        return ""


def _u_rid(c):
    try:
        return tuple(c.GetRuntimeId())
    except Exception:
        return None


def _u_action(c):
    """(kind, pattern) of a click-like action this control offers, or None."""
    a = uia()
    for pname in _ACTION_ORDER:
        try:
            p = c.GetPattern(getattr(a.PatternId, pname))
        except Exception:
            p = None
        if p:
            return pname, p
    return None


def _u_children(c):
    try:
        kids = c.GetChildren()
    except Exception:
        return
    for i, k in enumerate(kids[:400]):
        yield i, k


def _u_showing(c):
    try:
        return not c.IsOffscreen
    except Exception:
        return True


def uia_rect(node):
    try:
        r = node.BoundingRectangle
        return (r.left, r.top, r.width(), r.height())
    except Exception:
        return None


def uia_do(node):
    """Runs the control's own action (press / toggle / select / expand). True if done."""
    act = _u_action(node)
    if not act:
        return False
    name, p = act
    try:
        if name == "InvokePattern":
            return bool(p.Invoke(0.0) is not False)
        if name == "TogglePattern":
            return bool(p.Toggle(0.0) is not False)
        if name == "SelectionItemPattern":
            return bool(p.Select(0.0) is not False)
        if name == "ExpandCollapsePattern":
            return bool(p.Expand(0.0) is not False)
    except Exception:
        return False
    return False


def uia_at(x, y, win_title_hint=""):
    """The control under screen point (x, y) as a spec dict, or None when the
    program does not expose it."""
    a = uia()
    if a is None:
        return None
    try:
        node = a.ControlFromPoint(int(x), int(y))
        if node is None:
            return None
        top = node.GetTopLevelControl()
        top_id = _u_rid(top) if top is not None else None
        # a label inside a button is not the thing to press: climb to the clickable one
        target, probe = node, node
        for _ in range(8):
            if probe is None or _u_rid(probe) == top_id:
                break
            if _u_action(probe):
                target = probe
                break
            probe = probe.GetParentControl()
        if top is None or _u_rid(target) == top_id:
            return None
        chain, path = [], []
        cur = target
        for _ in range(40):
            par = cur.GetParentControl()
            if par is None:
                break
            idx, cid = -1, _u_rid(cur)
            try:
                for i, k in enumerate(par.GetChildren()):
                    if _u_rid(k) == cid:
                        idx = i
                        break
            except Exception:
                pass
            path.insert(0, idx)
            if _u_rid(par) == top_id:
                break
            chain.insert(0, [_u_role(par), _u_name(par)])
            cur = par
        exe = os.path.basename(pid_exe_path(top.ProcessId)).lower()
        return {"app": exe, "win": _u_name(top), "role": _u_role(target),
                "name": _u_name(target), "chain": chain[-8:], "path": path}
    except Exception:
        return None


def uia_find(ctl, budget=1.5):
    """Finds a recorded control again. Returns (node, status): status 'ok', 'noapp'
    (the program is not open, or UI Automation cannot see it) or 'nocontrol'."""
    a = uia()
    if a is None:
        return None, "noapp"
    try:
        wins = []
        for h in win_clients():
            if win_exe(h) == (ctl.get("app") or "").lower() and not win_hidden(h):
                c = a.ControlFromHandle(h)
                if c is not None:
                    wins.append(c)
        if not wins:
            return None, "noapp"
        wins.sort(key=lambda w: 0 if _u_name(w) == ctl.get("win") else 1)
        want_chain = [tuple(c) for c in ctl.get("chain", [])]
        want_path = list(ctl.get("path", []))
        t_end = time.monotonic() + budget
        best, best_score, seen = None, -1, 0
        for win in wins[:6]:
            stack = [(win, [], [])]
            while stack and seen < 6000 and time.monotonic() < t_end:
                node, chain, path = stack.pop()
                seen += 1
                if node is not win:
                    if _u_role(node) == ctl.get("role") and _u_name(node) == ctl.get("name") \
                            and (ctl.get("name") or path == want_path) and _u_showing(node):
                        sc = 0
                        for x, y in zip(reversed(chain), reversed(want_chain)):
                            if tuple(x) == y:
                                sc += 1
                            else:
                                break
                        if path == want_path:
                            sc += 100
                        if sc > best_score:
                            best, best_score = node, sc
                for i, c in _u_children(node):
                    if _u_showing(c):
                        stack.append((c, chain + [(_u_role(node), _u_name(node))], path + [i]))
            if best is not None and _u_name(win) == ctl.get("win"):
                break
        return (best, "ok") if best is not None else (None, "nocontrol")
    except Exception:
        return None, "noapp"
