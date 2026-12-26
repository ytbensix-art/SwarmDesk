"""Send only to a private invisible edit control. Never use OS-wide keyboard injection."""
import ctypes
import io
import json
from pathlib import Path
import runpy
import sys

import win32api
import win32con
import win32gui
from pywinauto import keyboard, win32functions, win32structures


def verify(text):
    hwnd = win32gui.CreateWindowEx(0, "EDIT", "", win32con.WS_POPUP | win32con.ES_MULTILINE,
                                   0, 0, 400, 100, 0, 0, 0, None)
    assert not win32gui.IsWindowVisible(hwnd)

    def record(count, ptr, size):
        assert size == ctypes.sizeof(win32structures.INPUT)
        events = ctypes.cast(ptr, ctypes.POINTER(win32structures.INPUT))
        for index in range(count):
            item = events[index].ki
            if item.dwFlags & keyboard.KEYEVENTF_KEYUP:
                continue
            assert item.dwFlags & keyboard.KEYEVENTF_UNICODE
            win32gui.SendMessage(hwnd, win32con.WM_CHAR, item.wScan, 1)
        return count

    def reject(*args, **kwargs):
        raise AssertionError("Unexpected virtual key action")

    # Exercise the application's escaping and pywinauto's parser and key packing.
    # Intercept global output and deliver its Unicode events only to this HWND.
    win32functions.SendInput = record
    win32api.keybd_event = reject
    try:
        sys.stdin = io.StringIO(json.dumps(["type", {"text": text}, ""]))
        runpy.run_path(str(Path(__file__).resolve().parents[1] / "swarm/desktop.py"))
        actual = win32gui.GetWindowText(hwnd)
        assert actual == text, (text, actual)
        print("verified", ascii(text))
    finally:
        win32gui.DestroyWindow(hwnd)


if __name__ == "__main__":
    verify("{}[foo] ^%+~() {ENTER} Привет")
