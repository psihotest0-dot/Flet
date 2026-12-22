"""Windows: the button of the app on the taskbar asks for attention.

Flet has no way to say "something came" when the window is minimised or behind another
one. Windows does: the button on the taskbar blinks a few times and stays coloured until
the window is opened. It says nothing of what came, and takes nothing from the user's
hands (the window does not jump in front).

Elsewhere, and when the window is not found, nothing happens.
"""

from __future__ import annotations

import ctypes
import logging
import sys

logger = logging.getLogger(__name__)

# The class every Flutter window has on Windows; the title tells ours from the others.
FLUTTER_WINDOW_CLASS = "FLUTTER_RUNNER_WIN32_WINDOW"
FLASHW_TRAY = 0x2  # the button on the taskbar, not the frame of the window
FLASH_TIMES = 4


class _FlashInfo(ctypes.Structure):
    """``FLASHWINFO`` of Windows."""

    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("hwnd", ctypes.c_void_p),
        ("dwFlags", ctypes.c_uint32),
        ("uCount", ctypes.c_uint32),
        ("dwTimeout", ctypes.c_uint32),
    ]


def _user32():
    """The library of the windows, with the types the calls below need."""
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.FlashWindowEx.argtypes = [ctypes.POINTER(_FlashInfo)]
    return user32


def flash_taskbar(title: str) -> bool:
    """Blink the button of the window called ``title``; ``True`` if it was asked to.

    Not when that window is the one the user works in: what came is before their eyes.
    """
    if sys.platform != "win32":
        return False
    try:
        user32 = _user32()
        window = user32.FindWindowW(FLUTTER_WINDOW_CLASS, title)
        if not window or window == user32.GetForegroundWindow():
            return False
        info = _FlashInfo(
            ctypes.sizeof(_FlashInfo), window, FLASHW_TRAY, FLASH_TIMES, 0
        )
        user32.FlashWindowEx(ctypes.byref(info))
    except (OSError, AttributeError) as ex:
        logger.warning("The taskbar button was not blinked: %s", ex)
        return False
    return True
