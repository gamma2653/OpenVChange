"""Hearing from Windows that devices were plugged in or removed.

Windows only. Elsewhere nothing is installed and `changed` is only emitted after a call
to `notice()`.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, QTimer, Signal

if sys.platform == "win32":
    from ctypes import wintypes

WM_DEVICECHANGE = 0x0219
DBT_DEVNODES_CHANGED = 0x0007
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004

# The kinds of WM_DEVICECHANGE that mean a device came or went.
DEVICE_EVENTS = frozenset({DBT_DEVNODES_CHANGED, DBT_DEVICEARRIVAL, DBT_DEVICEREMOVECOMPLETE})

# Windows sends several messages for one device, and sets up its audio endpoints a little
# after the first. `changed` waits until it has been quiet this long, in milliseconds.
SETTLE_MS = 1500


class _Listener(QAbstractNativeEventFilter):
    """Watches the messages of the GUI thread for a device change."""

    def __init__(self, on_change) -> None:
        super().__init__()
        self.on_change = on_change

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_DEVICECHANGE and msg.wParam in DEVICE_EVENTS:
                self.on_change()
        return False, 0


class DeviceWatcher(QObject):
    """Emits `changed` once devices have been plugged in or removed and Windows is quiet again."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.settle = QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.setInterval(SETTLE_MS)
        self.settle.timeout.connect(self.changed.emit)
        self._listener = None
        if sys.platform == "win32":
            self._listener = _Listener(self.notice)
            QCoreApplication.instance().installNativeEventFilter(self._listener)

    def notice(self) -> None:
        """A device change was heard. `changed` follows once none has been heard for a while."""
        self.settle.start()

    def close(self) -> None:
        """Stop listening. Safe to call more than once."""
        self.settle.stop()
        if self._listener is not None:
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._listener)
            self._listener = None
