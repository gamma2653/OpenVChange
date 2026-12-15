"""One copy of the app at a time.

Two copies would get in each other's way: each saves settings.json when its window closes,
so the one closed last undoes what was changed in the other; both write the same log; a
keyboard shortcut can be registered by only one of them; and both may hold the same
devices. The first copy holds a lock file beside settings.json for as long as it runs. A
second copy that finds it held says so and quits.

A copy that crashed, or a PC that lost power, leaves the file behind. It is not in the
way. QLockFile writes the process and the program into it, and takes over a file whose
process is gone or is another program. It never takes over a file that names no process
(left empty by a power cut). And on Windows, where it cannot tell that the PC restarted,
it never takes over a file whose process number was given to another process of the same
program after the restart (python.exe, run from source). So whenever Qt refuses, the file
is removed here. That fails while a running copy holds the file open, so only one left
behind goes.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import QLockFile

from openvchange import settings
from openvchange.presets import reason

FILE_NAME = "openvchange.lock"

logger = logging.getLogger(__name__)


class LockError(Exception):
    """The lock file could not be made. The app then runs without the guard, as it runs without a log."""


def where_windows_wait() -> str:
    """Where a window that is minimised or behind others can be found on this system."""
    return "in the Dock" if sys.platform == "darwin" else "on the taskbar"


class AlreadyRunning(Exception):
    """Another copy of the app holds the lock. The message is meant for the user."""

    def __init__(self, pid: int | None = None) -> None:
        self.pid = pid
        which = f" (process {pid})" if pid is not None else ""
        super().__init__(
            f"OpenVChange is already running{which}. Its window may be minimised or behind another "
            f"window: look for it {where_windows_wait()}. This copy closes without changing anything, since "
            "two copies would each save their settings over those of the other."
        )


def default_path() -> Path:
    """Where the lock lives for the current user: beside the settings."""
    return settings.default_path().parent / FILE_NAME


def holder(path: str | Path) -> int | None:
    """The process named in a lock file, or None if it names none or cannot be read."""
    try:
        with open(path, "rb") as f:
            first = f.readline(32)
    except OSError:
        return None
    try:
        pid = int(first.strip())
    except ValueError:
        return None
    return pid if pid > 0 else None


class InstanceLock:
    """The lock one running copy of the app holds, until release() or the end of the process."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_path()
        self._lock: QLockFile | None = None

    @property
    def held(self) -> bool:
        return self._lock is not None

    def acquire(self) -> None:
        """Take the lock. Does nothing if this object holds it already.

        Raises AlreadyRunning if another copy holds it, and LockError if the file cannot be
        made.
        """
        if self._lock is not None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise LockError(f"{self.path.parent} could not be created ({reason(e)})") from e
        lock = QLockFile(str(self.path))
        # Held for the whole session, so the age of the file says nothing: only a holder
        # that is gone makes it stale.
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            if lock.error() != QLockFile.LockError.LockFailedError:
                raise LockError(f"{self.path} could not be written")
            pid = holder(self.path)
            # Qt may refuse a file that no copy holds: one that names no process, or, on
            # Windows, one whose process number was reused after a restart. Removing it
            # fails while a running copy holds it open (its share mode on Windows, its flock
            # elsewhere), so only a leftover one goes.
            if not lock.removeStaleLockFile() or not lock.tryLock(0):
                raise AlreadyRunning(pid)
            named = f"process {pid}" if pid is not None else "no process"
            logger.info("Removed a lock file that no running copy held (it named %s): %s", named, self.path)
        self._lock = lock

    def release(self) -> None:
        """Give the lock back and remove its file. Does nothing if it is not held."""
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None
