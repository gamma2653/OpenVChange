"""The log file: what happened while the app ran, for when something goes wrong.

The packaged app has no console, so without a file every warning and every unhandled
exception would reach nobody. The log is kept beside settings.json and capped in size: the
current file and BACKUPS older ones of about MAX_BYTES each. The app never needs it to run:
a folder that cannot be written means no log, not a failed start. Nothing here depends on Qt.
"""

from __future__ import annotations

import logging
import logging.handlers
import platform
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from openvchange import settings
from openvchange.presets import reason

FILE_NAME = "openvchange.log"
# Once the file reaches this size it becomes openvchange.log.1, and an earlier .1 becomes
# .2. Older files than that are deleted.
MAX_BYTES = 1_000_000
BACKUPS = 2
FORMAT = "%(asctime)s %(levelname)s %(name)s [%(threadName)s] %(message)s"

logger = logging.getLogger(__name__)

_handler: LogFile | None = None
_previous_level = logging.WARNING


class LogError(Exception):
    """The log file could not be opened. The message is meant for the user."""


def default_path() -> Path:
    """Where the log lives for the current user: beside the settings."""
    return settings.default_path().parent / FILE_NAME


class LogFile(logging.handlers.RotatingFileHandler):
    """A log file capped in size, which keeps being written when it cannot be renamed.

    On Windows a file cannot be renamed while another program has it open, such as a
    second copy of the app or an editor. The standard handler then drops the message that
    was to start the new file, and tries again with every message after it. This one keeps
    writing to the current file, and tries again once it has grown by a tenth of the cap.
    """

    def __init__(self, path: str | Path, max_bytes: int = MAX_BYTES, backups: int = BACKUPS) -> None:
        # A file name on Linux can hold bytes that are not text, which UTF-8 cannot write.
        # They are escaped, or the message that names the file would be lost.
        super().__init__(
            path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8", errors="backslashreplace"
        )
        # After a rename failed: the size of the file at which to try again.
        self.retry_at = 0

    def shouldRollover(self, record: logging.LogRecord) -> bool:
        if self.retry_at and self.stream is not None:
            self.stream.seek(0, 2)
            if self.stream.tell() < self.retry_at:
                return False
        return super().shouldRollover(record)

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except OSError:
            # The old file is still where it was. Go on writing to it.
            if self.stream is None:
                self.stream = self._open()
            self.stream.seek(0, 2)
            self.retry_at = self.stream.tell() + max(self.maxBytes // 10, 1)
        else:
            self.retry_at = 0


def start(path: str | Path | None = None) -> Path:
    """Write what the app logs, at INFO and above, to the log file from now on.

    The handler is put on the root logger: in the executable the entry script runs as
    __main__, so the window's logger is not under the package. Starting again replaces the
    file that was being written. Returns the path of the file.

    Raises LogError if the file cannot be opened; the app then runs without a log.
    """
    global _handler, _previous_level
    path = Path(path) if path is not None else default_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = LogFile(path)
    except OSError as e:
        raise LogError(f"{path} could not be written ({reason(e)})") from e
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter(FORMAT))

    stop()
    root = logging.getLogger()
    _previous_level = root.level
    root.setLevel(min(root.level, logging.INFO))
    root.addHandler(handler)
    _handler = handler
    return path


def stop() -> None:
    """Stop writing the log file and close it. Does nothing if none is being written."""
    global _handler
    if _handler is None:
        return
    root = logging.getLogger()
    root.removeHandler(_handler)
    _handler.close()
    root.setLevel(_previous_level)
    _handler = None


def describe_system() -> str:
    """The Python, the system, and how the app was started, for the first line of a session."""
    how = "packaged" if getattr(sys, "frozen", False) else "from source"
    return f"Python {platform.python_version()} on {platform.platform()}, {how}"


class UnhandledErrors:
    """Logs every exception that nothing caught, in the main thread and in any other.

    Qt hands an exception raised in a slot to sys.excepthook and carries on, so without
    this the packaged app would lose it without a trace. `report`, if set, is then called
    with each exception of the main thread, so that the window can say something went
    wrong. sys.excepthook also runs in other threads (an error passed on in an audio
    callback reaches it in PortAudio's thread), and widgets may only be touched from the
    main thread, so those are logged and not reported. The hooks that were in place
    before are still called while there is a console to print to.
    """

    def __init__(self) -> None:
        self.report: Callable[[BaseException], None] | None = None
        self._previous: Callable[..., object] | None = None
        self._previous_thread: Callable[..., object] | None = None

    def install(self) -> None:
        """Put these hooks in place. Installing again keeps the hooks that were there before."""
        # A hook of this instance kept as the previous one would call itself without end.
        if sys.excepthook != self.on_exception:
            self._previous = sys.excepthook
            sys.excepthook = self.on_exception
        if threading.excepthook != self.on_thread_exception:
            self._previous_thread = threading.excepthook
            threading.excepthook = self.on_thread_exception

    def uninstall(self) -> None:
        """Put back the hooks that were there before, if nothing replaced these since."""
        if self._previous is not None and sys.excepthook == self.on_exception:
            sys.excepthook = self._previous
        if self._previous_thread is not None and threading.excepthook == self.on_thread_exception:
            threading.excepthook = self._previous_thread

    def on_exception(self, kind, error, trace) -> None:
        if not issubclass(kind, KeyboardInterrupt):
            logger.critical("Unhandled exception", exc_info=(kind, error, trace))
            on_main_thread = threading.current_thread() is threading.main_thread()
            if self.report is not None and error is not None and on_main_thread:
                try:
                    self.report(error)
                except Exception:
                    logger.exception("Could not report an unhandled exception")
        previous = self._previous or sys.__excepthook__
        if sys.stderr is not None:
            previous(kind, error, trace)

    def on_thread_exception(self, args) -> None:
        if not issubclass(args.exc_type, SystemExit):
            name = args.thread.name if args.thread is not None else "unknown"
            logger.critical(
                "Unhandled exception in thread %s", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback)
            )
        previous = self._previous_thread or threading.__excepthook__
        if sys.stderr is not None:
            previous(args)
