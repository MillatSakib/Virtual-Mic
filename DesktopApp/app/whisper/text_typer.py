"""
Cross-platform text injection into the currently focused application.

On Ubuntu GNOME Wayland (where xdotool cannot reach native Wayland windows):
  1. Copies transcribed text into the clipboard using wl-copy (or xclip on X11).
  2. Emits Ctrl+V (or Ctrl+Shift+V for terminals) directly through Linux /dev/uinput
     virtual keyboard (works in Chrome, VS Code, Terminal, Discord, Antigravity — zero sudo).
  3. Optionally restores the user's previous clipboard contents after paste settles.
Falls back to xdotool on X11 if /dev/uinput is unavailable.
"""

from __future__ import annotations

import fcntl
import os
import platform
import shutil
import struct
import subprocess
import threading
import time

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


def _emit(fd: int, ev_type: int, code: int, value: int) -> None:
    os.write(fd, _INPUT_EVENT.pack(0, 0, ev_type, code, value))


def _sync(fd: int) -> None:
    _emit(fd, _EV_SYN, _SYN_REPORT, 0)


def _send_paste_uinput(shift: bool = False) -> bool:
    if not os.path.exists("/dev/uinput"):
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
        return False, "Copied text manually (Windows SendInput paste coming next)"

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
