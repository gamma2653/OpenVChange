"""One copy of the app at a time: the lock file, locks left behind, and what a second copy says."""

import logging
import os
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QMessageBox

from openvchange import __main__ as app_main
from openvchange import instance, logs
from openvchange.__main__ import take_instance_lock


@pytest.fixture
def lock_path(tmp_path):
    return tmp_path / "OpenVChange" / instance.FILE_NAME


@pytest.fixture
def held():
    """Locks made by a test, released after it."""
    locks = []
    yield locks
    for lock in locks:
        lock.release()


def take(path, held):
    lock = instance.InstanceLock(path)
    held.append(lock)
    lock.acquire()
    return lock


def test_the_lock_is_kept_beside_the_settings(settings_path):
    assert instance.InstanceLock().path == settings_path.parent / "openvchange.lock"


def test_the_first_copy_takes_the_lock(lock_path, held):
    lock = take(lock_path, held)

    assert lock.held
    assert lock_path.exists()  # its folder is made for it
    assert instance.holder(lock_path) == os.getpid()


def test_a_second_copy_is_refused_and_told_which_process_runs(lock_path, held):
    take(lock_path, held)

    with pytest.raises(instance.AlreadyRunning) as refused:
        take(lock_path, held)

    assert refused.value.pid == os.getpid()
    assert "already running" in str(refused.value)
    assert f"process {os.getpid()}" in str(refused.value)
    assert lock_path.exists()


@pytest.mark.parametrize(
    ("platform", "where"), [("win32", "on the taskbar"), ("darwin", "in the Dock"), ("linux", "on the taskbar")]
)
def test_a_second_copy_is_told_where_to_look_on_its_system(monkeypatch, platform, where):
    monkeypatch.setattr(instance, "sys", SimpleNamespace(platform=platform))

    assert f"look for it {where}. " in str(instance.AlreadyRunning(1234))


def test_releasing_lets_the_next_copy_start(lock_path, held):
    first = take(lock_path, held)

    first.release()

    assert not first.held
    assert not lock_path.exists()
    assert take(lock_path, held).held


def test_taking_and_releasing_twice_is_harmless(lock_path, held):
    lock = take(lock_path, held)
    lock.acquire()
    assert lock.held

    lock.release()
    lock.release()
    assert not lock.held


@pytest.mark.parametrize("content", [b"", b"not a lock file\n", b"0\n"], ids=["empty", "garbage", "no pid"])
def test_a_lock_file_that_names_no_process_is_taken_over(lock_path, held, content):
    # As a power cut can leave it: there, but naming nobody.
    lock_path.parent.mkdir(parents=True)
    lock_path.write_bytes(content)

    take(lock_path, held)

    assert instance.holder(lock_path) == os.getpid()


def test_a_lock_file_naming_a_running_process_that_no_copy_holds_is_taken_over(lock_path, tmp_path, held):
    # After a restart on Windows, the number a crashed copy wrote may belong to a running
    # process of the same program again, and Qt cannot tell. Here that process is this one:
    # Qt writes a real lock file for it, and the copy at lock_path is held by nobody.
    model_path = tmp_path / "model.lock"
    model = QLockFile(str(model_path))
    assert model.tryLock(0)
    content = model_path.read_bytes()
    model.unlock()
    lock_path.parent.mkdir(parents=True)
    lock_path.write_bytes(content)
    assert instance.holder(lock_path) == os.getpid()

    lock = take(lock_path, held)

    assert lock.held
    assert instance.holder(lock_path) == os.getpid()


# --- another process --------------------------------------------------------------

# Holds the lock as a running copy of the app does, until a line arrives on stdin. Then it
# ends as a crash would, without giving the lock back: the file stays behind.
HOLDER = textwrap.dedent(
    """
    import os
    import sys
    from PySide6.QtCore import QLockFile
    lock = QLockFile(sys.argv[1])
    lock.setStaleLockTime(0)
    print("locked" if lock.tryLock(0) else "refused", flush=True)
    sys.stdin.readline()
    os._exit(0)
    """
)


@pytest.fixture
def other_copy(lock_path):
    """Another process that holds the lock."""
    lock_path.parent.mkdir(parents=True)
    process = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(lock_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout.readline().strip() == "locked"
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=30)
        process.stdin.close()
        process.stdout.close()


def test_a_copy_running_in_another_process_keeps_this_one_out(lock_path, held, other_copy):
    with pytest.raises(instance.AlreadyRunning) as refused:
        take(lock_path, held)

    assert refused.value.pid is not None
    assert refused.value.pid != os.getpid()
    assert lock_path.exists()  # left to the copy that holds it


def test_a_lock_left_by_a_copy_that_crashed_is_taken_over(lock_path, held, other_copy):
    other_copy.stdin.write("\n")
    other_copy.stdin.flush()
    other_copy.wait(timeout=30)
    assert lock_path.exists()  # nothing gave it back

    take(lock_path, held)

    assert instance.holder(lock_path) == os.getpid()


# --- what main() does with it ----------------------------------------------------------


def test_a_second_copy_says_so_and_does_not_start(lock_path, held, caplog):
    take(lock_path, held)
    second = instance.InstanceLock(lock_path)
    held.append(second)
    told = []

    with caplog.at_level(logging.WARNING):
        assert take_instance_lock(second, told.append) is False

    assert len(told) == 1
    assert "already running" in told[0]
    assert "Not starting" in caplog.text
    assert not second.held


def test_the_first_copy_starts_without_a_word(lock_path, held):
    guard = instance.InstanceLock(lock_path)
    held.append(guard)
    told = []

    assert take_instance_lock(guard, told.append) is True

    assert told == []
    assert guard.held


def test_a_lock_that_cannot_be_made_does_not_stop_the_app(tmp_path, caplog):
    blocker = tmp_path / "a file"
    blocker.write_text("")
    guard = instance.InstanceLock(blocker / "OpenVChange" / instance.FILE_NAME)
    told = []

    with caplog.at_level(logging.WARNING):
        assert take_instance_lock(guard, told.append) is True

    assert told == []
    assert not guard.held
    assert "without the guard" in caplog.text


# --- main() itself -----------------------------------------------------------------------


class NoHooks:
    """Stands in for logs.UnhandledErrors: main() must not replace the excepthooks of the tests."""

    report = None

    def install(self):
        pass


class QuickApp:
    """Stands in for the QApplication: the session ends as soon as it starts."""

    def __init__(self):
        self.held_while_running = None

    def exec(self):
        self.held_while_running = instance.holder(instance.default_path())
        return 0


class Window:
    """Stands in for MainWindow, and counts how often it is built."""

    built = 0

    def __init__(self, **kwargs):
        Window.built += 1

    def report_unhandled(self, error):
        pass

    def show(self):
        pass


@pytest.fixture
def started(monkeypatch, qapp):
    """main() without a log file, without the excepthooks, and with stand-ins for the app and window."""
    app = QuickApp()

    def no_log(path=None):
        raise logs.LogError("no log in tests")

    monkeypatch.setattr(logs, "start", no_log)
    monkeypatch.setattr(logs, "UnhandledErrors", NoHooks)
    monkeypatch.setattr(app_main, "make_application", lambda qt_args: app)
    monkeypatch.setattr(app_main, "MainWindow", Window)
    monkeypatch.setattr(Window, "built", 0)
    return app


def run_main():
    with pytest.raises(SystemExit) as ended:
        app_main.main(["openvchange"])
    return ended.value.code


def test_main_holds_the_lock_while_the_app_runs_and_gives_it_back(started):
    assert run_main() == 0

    assert Window.built == 1
    assert started.held_while_running == os.getpid()
    assert not instance.default_path().exists()


def broken_window(**kwargs):
    raise RuntimeError("no window")


def test_main_gives_the_lock_back_when_the_window_cannot_be_built(started, monkeypatch, held, capsys):
    monkeypatch.setattr(app_main, "MainWindow", broken_window)

    assert run_main() == 1

    assert "OpenVChange could not start: RuntimeError: no window." in capsys.readouterr().err
    assert not instance.default_path().exists()
    assert take(instance.default_path(), held).held


def test_a_window_that_cannot_be_built_shows_no_box_without_a_screen(started, monkeypatch):
    boxes = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: boxes.append(args))
    monkeypatch.setattr(app_main, "MainWindow", broken_window)

    assert run_main() == 1

    assert boxes == []  # on the offscreen platform it would wait for a click nobody can make


def test_a_window_that_cannot_be_built_is_logged_and_shown_with_where_the_log_is(
    started, monkeypatch, tmp_path, caplog
):
    log_path = tmp_path / "openvchange.log"
    monkeypatch.setattr(logs, "start", lambda path=None: log_path)
    boxes = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: boxes.append(args))
    monkeypatch.setattr(app_main, "HEADLESS_PLATFORMS", ())
    monkeypatch.setattr(app_main, "MainWindow", broken_window)

    with caplog.at_level(logging.INFO):
        assert run_main() == 1

    assert len(boxes) == 1
    assert boxes[0][2] == f"OpenVChange could not start: RuntimeError: no window. Details are in the log: {log_path}"
    failures = [record for record in caplog.records if record.getMessage() == "The window could not be built"]
    assert len(failures) == 1
    assert failures[0].exc_info is not None  # with its traceback


def test_a_second_copy_prints_why_and_shows_no_box_without_a_screen(started, held, monkeypatch, capsys):
    take(instance.default_path(), held)
    boxes = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: boxes.append(args))

    assert run_main() == 1

    assert "already running" in capsys.readouterr().err
    assert boxes == []  # on the offscreen platform it would wait for a click nobody can make
    assert Window.built == 0
    assert instance.holder(instance.default_path()) == os.getpid()  # the first copy keeps its lock


def test_a_second_copy_shows_the_message_where_there_is_a_screen(started, held, monkeypatch):
    take(instance.default_path(), held)
    boxes = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: boxes.append(args))
    monkeypatch.setattr(app_main, "HEADLESS_PLATFORMS", ())

    assert run_main() == 1

    assert len(boxes) == 1
    assert "already running" in boxes[0][2]
    assert Window.built == 0
