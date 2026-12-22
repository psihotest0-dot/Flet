"""The blinking button on the taskbar (``views.attention``), without a real window."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from views import attention
from views.attention import FLASH_TIMES, FLASHW_TRAY, FLUTTER_WINDOW_CLASS

TITLE = "AI Agent Client"


@pytest.fixture
def user32(monkeypatch):
    """The windows of a computer where ours (77) is not the one in front (5)."""
    library = MagicMock()
    library.FindWindowW.return_value = 77
    library.GetForegroundWindow.return_value = 5
    library.flashed = []
    library.FlashWindowEx.side_effect = lambda info: library.flashed.append(info._obj)
    monkeypatch.setattr(attention.sys, "platform", "win32")
    monkeypatch.setattr(attention, "_user32", lambda: library)
    return library


def test_the_button_of_a_window_behind_another_one_blinks(user32):
    assert attention.flash_taskbar(TITLE) is True

    user32.FindWindowW.assert_called_once_with(FLUTTER_WINDOW_CLASS, TITLE)
    (info,) = user32.flashed
    assert (info.hwnd, info.dwFlags, info.uCount) == (77, FLASHW_TRAY, FLASH_TIMES)
    assert info.cbSize == attention.ctypes.sizeof(info)


@pytest.mark.parametrize(
    ("found", "in_front"), [(77, 77), (None, 5)], ids=["in-front", "not-found"]
)
def test_nothing_blinks_when_there_is_no_need_or_no_window(user32, found, in_front):
    user32.FindWindowW.return_value = found
    user32.GetForegroundWindow.return_value = in_front

    assert attention.flash_taskbar(TITLE) is False
    assert user32.flashed == []


def test_elsewhere_windows_is_not_asked(user32, monkeypatch):
    monkeypatch.setattr(attention.sys, "platform", "linux")

    assert attention.flash_taskbar(TITLE) is False
    user32.FindWindowW.assert_not_called()


def test_a_windows_that_refuses_is_a_line_in_the_log(user32, caplog):
    user32.FlashWindowEx.side_effect = OSError("no")

    assert attention.flash_taskbar(TITLE) is False
    assert "taskbar" in caplog.text


@pytest.mark.skipif(attention.sys.platform != "win32", reason="Windows only")
def test_the_real_library_takes_the_calls():
    """The names and the types are right; there is no window with this title."""
    assert attention.flash_taskbar("no such window 7e570000") is False
