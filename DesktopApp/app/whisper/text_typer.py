"""
Cross-platform text injection into the currently focused application.

- Ubuntu GNOME Wayland / X11:
  1. Copies transcribed UTF-8 text to clipboard via wl-copy (or xclip on X11).
  2. Emits Ctrl+V (or Ctrl+Shift+V for terminals) via /dev/uinput (zero sudo),
     falling back to xdotool on X11.
  3. Optionally restores previous clipboard contents after paste settles.
- Windows 10/11:
  1. Uses Win32 CF_UNICODETEXT clipboard via ctypes (supports Bengali/Unicode natively,
     thread-safe from worker threads).
  2. Emits Ctrl+V (or Ctrl+Shift+V) via Win32 user32.SendInput with exact 64-bit
     INPUT struct alignment.
  3. Optionally restores previous clipboard contents after paste settles.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import struct
import subprocess
import threading
import time

try:
    import fcntl
except ImportError:
    fcntl = None  # Windows does not ship fcntl

# Linux input/uinput constants (x86_64)
_UI_SET_EVBIT = 0x40045564
_UI_SET_KEYBIT = 0x40045565
_UI_DEV_SETUP = 0x405C5503
_UI_DEV_CREATE = 0x5501
_UI_DEV_DESTROY = 0x5502

_EV_SYN = 0x00
_EV_KEY = 0x01
_SYN_REPORT = 0x00
_BUS_USB = 0x03

_KEY_LEFTCTRL = 29
_KEY_LEFTSHIFT = 42
_KEY_V = 47

_INPUT_EVENT = struct.Struct("llHHi")
_UINPUT_SETUP = struct.Struct("HHHH80sI")

# Win32 constants
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_SHIFT = 0x10
_VK_V = 0x56


def _emit(fd: int, ev_type: int, code: int, value: int) -> None:
    os.write(fd, _INPUT_EVENT.pack(0, 0, ev_type, code, value))


def _sync(fd: int) -> None:
    _emit(fd, _EV_SYN, _SYN_REPORT, 0)


def _send_paste_uinput(shift: bool = False) -> bool:
    if fcntl is None or not os.path.exists("/dev/uinput"):
        return False
    fd = -1
    try:
        fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(fd, _UI_SET_EVBIT, _EV_KEY)
        fcntl.ioctl(fd, _UI_SET_KEYBIT, _KEY_LEFTCTRL)
        fcntl.ioctl(fd, _UI_SET_KEYBIT, _KEY_LEFTSHIFT)
        fcntl.ioctl(fd, _UI_SET_KEYBIT, _KEY_V)

        setup = _UINPUT_SETUP.pack(_BUS_USB, 0x1234, 0x5678, 1, b"virtualmic-typer", 0)
        fcntl.ioctl(fd, _UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, _UI_DEV_CREATE)
        # Brief settle so Mutter/libinput attaches the virtual keyboard device
        time.sleep(0.18)

        _emit(fd, _EV_KEY, _KEY_LEFTCTRL, 1)
        _sync(fd)
        if shift:
            time.sleep(0.015)
            _emit(fd, _EV_KEY, _KEY_LEFTSHIFT, 1)
            _sync(fd)
        time.sleep(0.02)
        _emit(fd, _EV_KEY, _KEY_V, 1)
        _sync(fd)
        time.sleep(0.03)
        _emit(fd, _EV_KEY, _KEY_V, 0)
        _sync(fd)
        if shift:
            time.sleep(0.015)
            _emit(fd, _EV_KEY, _KEY_LEFTSHIFT, 0)
            _sync(fd)
        time.sleep(0.015)
        _emit(fd, _EV_KEY, _KEY_LEFTCTRL, 0)
        _sync(fd)
        time.sleep(0.08)
        return True
    except OSError:
        return False
    finally:
        if fd >= 0:
            try:
                fcntl.ioctl(fd, _UI_DEV_DESTROY)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def _send_paste_xdotool(shift: bool = False) -> bool:
    if shutil.which("xdotool") is None:
        return False
    combo = "ctrl+shift+v" if shift else "ctrl+v"
    try:
        res = subprocess.run(
            ["xdotool", "key", "--clearmodifiers", combo],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _win32_clipboard_get() -> str | None:
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.restype = ctypes.c_int
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int

        for _ in range(5):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.02)
        else:
            return None
        try:
            handle = user32.GetClipboardData(_CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:
        return None


def _win32_clipboard_set(text: str) -> bool:
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.EmptyClipboard.restype = ctypes.c_int
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.restype = ctypes.c_int
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p

        raw = text.encode("utf-16-le") + b"\x00\x00"
        for _ in range(5):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.02)
        else:
            return False
        try:
            if not user32.EmptyClipboard():
                return False
            handle = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
            if not handle:
                return False
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                kernel32.GlobalFree(handle)
                return False
            ctypes.memmove(ptr, raw, len(raw))
            kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(_CF_UNICODETEXT, handle):
                kernel32.GlobalFree(handle)
                return False
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def _send_paste_win32(shift: bool = False) -> bool:
    try:
        ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

        class _MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class _KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class _INPUT_UNION(ctypes.Union):
            _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

        class _INPUT(ctypes.Structure):
            _fields_ = [("type", ctypes.c_ulong), ("u", _INPUT_UNION)]

        def _key_ev(vk: int, keyup: bool = False) -> _INPUT:
            ev = _INPUT()
            ev.type = _INPUT_KEYBOARD
            ev.u.ki.wVk = vk
            ev.u.ki.wScan = 0
            ev.u.ki.dwFlags = _KEYEVENTF_KEYUP if keyup else 0
            ev.u.ki.time = 0
            ev.u.ki.dwExtraInfo = 0
            return ev

        seq = [_key_ev(_VK_CONTROL, False)]
        if shift:
            seq.append(_key_ev(_VK_SHIFT, False))
        seq.append(_key_ev(_VK_V, False))
        seq.append(_key_ev(_VK_V, True))
        if shift:
            seq.append(_key_ev(_VK_SHIFT, True))
        seq.append(_key_ev(_VK_CONTROL, True))

        arr = (_INPUT * len(seq))(*seq)
        user32 = ctypes.windll.user32
        user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
        user32.SendInput.restype = ctypes.c_uint
        sent = user32.SendInput(len(seq), arr, ctypes.sizeof(_INPUT))
        return sent == len(seq)
    except Exception:
        return False


def _clipboard_get() -> bytes | None:
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        try:
            res = subprocess.run(
                ["wl-paste", "--no-newline"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                check=False,
            )
            if res.returncode == 0:
                return res.stdout
        except Exception:
            pass
    if shutil.which("xclip"):
        try:
            res = subprocess.run(
                ["xclip", "-selection", "clipboard", "-o"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                check=False,
            )
            if res.returncode == 0:
                return res.stdout
        except Exception:
            pass
    return None


def _clipboard_set(data: bytes) -> bool:
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        try:
            proc = subprocess.Popen(
                ["wl-copy"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            proc.communicate(input=data, timeout=1.5)
            if proc.returncode == 0:
                return True
        except Exception:
            pass
    if shutil.which("xclip"):
        try:
            proc = subprocess.Popen(
                ["xclip", "-selection", "clipboard"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            proc.communicate(input=data, timeout=1.5)
            if proc.returncode == 0:
                return True
        except Exception:
            pass
    return False


def type_text_at_cursor(
    text: str,
    auto_paste: bool = True,
    shift_paste: bool = False,
    restore_clipboard: bool = True,
) -> tuple[bool, str]:
    """
    Copies text to clipboard and optionally pastes into the active window.
    Returns (pasted_ok, status_detail).
    """
    if not text:
        return False, "Empty text"

    if platform.system().lower() == "windows":
        previous = _win32_clipboard_get() if (auto_paste and restore_clipboard) else None
        if not _win32_clipboard_set(text):
            return False, "Windows clipboard unavailable"
        if not auto_paste:
            return True, "Copied to clipboard"
        time.sleep(0.14)
        pasted = _send_paste_win32(shift=shift_paste)
        if pasted and previous is not None:
            def _restore_win():
                time.sleep(0.45)
                _win32_clipboard_set(previous)
            threading.Thread(target=_restore_win, daemon=True).start()
        if pasted:
            return True, "Typed via SendInput"
        return False, "Copied to clipboard (SendInput blocked by elevated window)"

    previous = _clipboard_get() if (auto_paste and restore_clipboard) else None
    copied = _clipboard_set(text.encode("utf-8"))
    if not copied:
        return False, "Clipboard tool (wl-copy / xclip) not available"

    if not auto_paste:
        return True, "Copied to clipboard"

    # Brief settle so user fingers release hotkey modifiers (e.g. Ctrl+Alt+Space)
    # and Wayland clipboard advertises the selection before Ctrl+V
    time.sleep(0.14)
    pasted = _send_paste_uinput(shift=shift_paste)
    method = "uinput"
    if not pasted:
        pasted = _send_paste_xdotool(shift=shift_paste)
        method = "xdotool"

    if pasted and previous is not None:
        def _restore():
            time.sleep(0.45)
            _clipboard_set(previous)
        threading.Thread(target=_restore, daemon=True).start()

    if pasted:
        return True, f"Typed via {method}"
    return False, "Copied to clipboard (install ydotool or enable /dev/uinput for auto-paste)"
