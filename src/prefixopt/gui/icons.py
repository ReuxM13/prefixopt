"""Application identity and embedded, multi-resolution desktop icons.

Qt owns the native HICON handles; do not replace them with unmanaged Win32
handles or override Qt 6's DPI-awareness at runtime.
"""

import ctypes
import logging
import sys

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon

from . import resources_rc  # noqa: F401  Registers :/prefixopt resources.

logger = logging.getLogger("prefixopt.gui.icons")
WINDOWS_APP_ID = "prefixopt.gui"  # Keep the existing taskbar grouping identity.
DESKTOP_FILE_NAME = "prefixopt"


def set_windows_app_id() -> bool:
    """Call BEFORE creating QApplication/windows; type the UTF-16 Win32 API."""
    if sys.platform != "win32":
        return False
    try:
        function = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        function.argtypes = [ctypes.c_wchar_p]
        function.restype = ctypes.c_long
        result = function(WINDOWS_APP_ID)
        if result != 0:
            logger.error("SetCurrentProcessExplicitAppUserModelID failed: 0x%08X", result & 0xFFFFFFFF)
            return False
        return True
    except (AttributeError, OSError):
        logger.exception("Failed to set Windows AppUserModelID")
        return False


def load_app_icon() -> QIcon:
    """Works from checkout, wheel and frozen app without external asset paths."""
    icon = QIcon()
    icon.addFile(":/prefixopt/icon.ico")
    # PNG support is built into Qt. Keep a fallback for platforms/distributions
    # where the ICO reader plugin is unavailable; also covers high-DPI sizes.
    icon.addFile(":/prefixopt/icon.png", QSize(512, 512))
    if icon.isNull():
        logger.error("Embedded application icon could not be loaded")
    return icon


def configure_app_icon(app) -> QIcon:
    """Set the process-wide icon before any top-level windows are created."""
    app.setDesktopFileName(DESKTOP_FILE_NAME)
    icon = load_app_icon()
    app.setWindowIcon(icon)
    return icon
