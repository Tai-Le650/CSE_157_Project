"""Keyboard input on Windows through SendInput, shaped like a real keyboard.

PyAutoGUI presses keys with keybd_event, scan code 0 and no extended-key flag, and sends every key of a
shortcut within microseconds. Programs that read scan codes or check which physical key was used can
ignore such input. Here every key carries its scan code, the arrow/navigation/media keys carry the
extended-key flag (so an arrow is not mistaken for a numeric-keypad key), and each key is held briefly so
modifiers are seen as held down. Modifiers are always released, even if sending fails part-way.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import Callable, Sequence

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
MAPVK_VK_TO_VSC = 0
HOLD_S = 0.015

VK_CODES = {
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "nexttrack": 0xB0, "prevtrack": 0xB1, "playpause": 0xB3,
    "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
}
EXTENDED_KEYS = frozenset({"left", "up", "right", "down", "pageup", "pagedown", "end", "home", "volumemute", "volumedown", "volumeup", "nexttrack", "prevtrack", "playpause"})


def key_downs(modifiers: Sequence[str], key: str, scan_code: Callable[[int], int]) -> list[tuple[int, int, int]]:
    """(virtual key, scan code, flags) for pressing each modifier and then the key; release in reverse order."""
    events = []
    for name in (*modifiers, key):
        vk = VK_CODES[name]
        events.append((vk, scan_code(vk), KEYEVENTF_EXTENDEDKEY if name in EXTENDED_KEYS else 0))
    return events


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _InputUnion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _InputUnion)]


_user32 = None


def _dll():
    global _user32
    if _user32 is None:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
    return _user32


def _send(user32, vk: int, scan: int, flags: int) -> None:
    event = INPUT(type=INPUT_KEYBOARD, union=_InputUnion(ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)))
    if user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
        raise OSError(ctypes.get_last_error(), "SendInput did not accept the key event")


def press(key: str, modifiers: Sequence[str] = ()) -> None:
    user32 = _dll()
    downs = key_downs(modifiers, key, lambda vk: user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC))
    held: list[tuple[int, int, int]] = []
    try:
        for vk, scan, flags in downs:
            _send(user32, vk, scan, flags)
            held.append((vk, scan, flags))
            time.sleep(HOLD_S)
    finally:
        release_error: OSError | None = None
        for vk, scan, flags in reversed(held):
            try:
                _send(user32, vk, scan, flags | KEYEVENTF_KEYUP)
            except OSError as exc:
                release_error = release_error or exc
            time.sleep(HOLD_S)
        if release_error is not None:
            raise release_error
