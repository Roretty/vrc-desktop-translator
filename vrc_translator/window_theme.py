"""Windows 11 caption colors, keeping the native frame, snap and resize behavior.

Attributes: https://learn.microsoft.com/windows/win32/api/dwmapi/ne-dwmapi-dwmwindowattribute
"""
import ctypes
import sys
from PySide6.QtCore import QObject, QEvent, Qt
from PySide6.QtWidgets import QApplication, QWidget

CAPTION_COLORS = {34: 0x008BBAC8, 35: 0x00CCF2FF, 36: 0x001F2325}


def apply_caption_colors(widget):
    if sys.platform != 'win32' or sys.getwindowsversion().build < 22000:
        return False
    if QApplication.platformName() != 'windows':
        return False
    if not widget.isWindow() or not widget.windowFlags() & Qt.WindowTitleHint:
        return False
    if widget.windowFlags() & Qt.FramelessWindowHint:
        return False
    try:
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        set_attribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        set_attribute.restype = ctypes.c_long
        handle = int(widget.winId())
        success = True
        for attribute, value in CAPTION_COLORS.items():
            color = ctypes.c_uint32(value)
            success = (set_attribute(handle, attribute, ctypes.byref(color), ctypes.sizeof(color)) == 0) and success
        return success
    except (OSError, AttributeError, RuntimeError):
        # Unsupported desktops still get their normal, usable system title bar.
        return False


class NativeTitleTheme(QObject):
    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Show, QEvent.WindowActivate) and isinstance(watched, QWidget):
            apply_caption_colors(watched)
        return False


def install_title_theme(app):
    app.native_title_theme = NativeTitleTheme(app)
    app.installEventFilter(app.native_title_theme)
