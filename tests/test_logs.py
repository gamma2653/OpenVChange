"""The log file, the hooks for unhandled exceptions, and how the window leads to the log."""

import logging
import sys
import threading
from pathlib import Path

import pytest
from PySide6.QtGui import QDesktopServices

from openvchange import logs
from openvchange.__main__ import RECONNECT_ATTEMPTS, MainWindow


@pytest.fixture(autouse=True)
def no_log_left_open():
    """Whatever a test starts, the next one starts without a log file."""
    yield
    logs.stop()


def file_handlers():
    return [h for h in logging.getLogger().handlers if isinstance(h, logs.LogFile)]


# --- the file --------------------------------------------------------------------


def test_the_log_is_kept_beside_the_settings(settings_path):
    path = logs.start()

    assert path == settings_path.parent / "openvchange.log"
    logging.getLogger("openvchange.audio").info("Audio started")
    text = path.read_text(encoding="utf-8")
    assert "INFO openvchange.audio" in text
    assert "Audio started" in text


def test_messages_of_the_entry_script_reach_the_file(tmp_path):
    # In the executable, and with python -m, __main__.py runs as __main__.
    path = logs.start(tmp_path / "openvchange.log")

    logging.getLogger("__main__").warning("Could not save settings")

    assert "WARNING __main__" in path.read_text(encoding="utf-8")


def test_detail_below_info_is_left_out(tmp_path):
    path = logs.start(tmp_path / "openvchange.log")

    logging.getLogger("openvchange.test").debug("every buffer")

    assert "every buffer" not in path.read_text(encoding="utf-8")


def test_device_names_in_any_language_are_kept_as_written(tmp_path):
    path = logs.start(tmp_path / "openvchange.log")

    logging.getLogger("openvchange.test").info("Mikrofon (Ünïcödé) und Lautsprecher")

    assert "Mikrofon (Ünïcödé)" in path.read_text(encoding="utf-8")


def test_a_name_utf8_cannot_write_is_escaped_not_lost(tmp_path):
    # How Python reads a byte of a Linux file name that is not text.
    path = logs.start(tmp_path / "openvchange.log")

    logging.getLogger("openvchange.test").info("Scene loaded: Show%s", chr(0xDCFF))

    assert r"Scene loaded: Show\udcff" in path.read_text(encoding="utf-8")


def test_starting_again_writes_one_file(tmp_path):
    logs.start(tmp_path / "first.log")
    path = logs.start(tmp_path / "second.log")

    (handler,) = file_handlers()
    assert Path(handler.baseFilename) == path
    assert handler.maxBytes == logs.MAX_BYTES
    assert handler.backupCount == logs.BACKUPS


def test_stop_closes_the_file_and_puts_the_level_back(tmp_path):
    root = logging.getLogger()
    before = root.level
    logs.start(tmp_path / "openvchange.log")
    assert root.level <= logging.INFO

    logs.stop()

    assert file_handlers() == []
    assert root.level == before
    logs.stop()  # nothing to stop: nothing happens


@pytest.mark.parametrize("blocked", ["parent is a file", "file is a folder"])
def test_a_folder_that_cannot_be_written_gives_no_log(tmp_path, blocked):
    if blocked == "parent is a file":
        (tmp_path / "OpenVChange").write_text("", encoding="utf-8")
        path = tmp_path / "OpenVChange" / "openvchange.log"
    else:
        path = tmp_path / "openvchange.log"
        path.mkdir()

    with pytest.raises(logs.LogError, match="could not be written"):
        logs.start(path)

    assert file_handlers() == []


@pytest.fixture
def small_log(tmp_path):
    """A logger writing to a LogFile capped at 200 bytes, three lines of 50."""
    path = tmp_path / "openvchange.log"
    handler = logs.LogFile(path, max_bytes=200, backups=2)
    log = logging.getLogger("openvchange.test.rotation")
    log.setLevel(logging.INFO)
    log.propagate = False
    log.addHandler(handler)
    yield path, handler, log
    log.removeHandler(handler)
    handler.close()


def line(number):
    return f"{'x' * 45}{number:04}"  # 50 bytes with its newline


def test_the_log_is_capped_in_size(small_log):
    path, _, log = small_log

    for number in range(40):
        log.info(line(number))

    assert path.exists()
    assert (path.parent / "openvchange.log.1").exists()
    assert (path.parent / "openvchange.log.2").exists()
    assert not (path.parent / "openvchange.log.3").exists()
    for name in ("openvchange.log", "openvchange.log.1", "openvchange.log.2"):
        assert (path.parent / name).stat().st_size <= 200
    # The newest is in the current file.
    assert line(39) in path.read_text(encoding="utf-8")


def test_a_log_that_cannot_be_renamed_keeps_being_written(small_log):
    path, handler, log = small_log

    def held_open(source, dest):
        raise PermissionError(13, "The process cannot access the file")

    handler.rotator = held_open
    for number in range(10):
        log.info(line(number))

    text = path.read_text(encoding="utf-8")
    assert all(line(number) in text for number in range(10))
    assert not (path.parent / "openvchange.log.1").exists()

    handler.rotator = None  # the other program let go of it
    for number in range(10, 12):
        log.info(line(number))

    assert (path.parent / "openvchange.log.1").exists()
    assert line(11) in path.read_text(encoding="utf-8")


def test_the_first_line_says_what_runs():
    described = logs.describe_system()

    assert described.startswith("Python 3.")
    assert described.endswith("from source")


# --- unhandled exceptions --------------------------------------------------------


@pytest.fixture
def errors():
    """UnhandledErrors installed over two recorders, all put back afterwards by hand.

    Not with monkeypatch: pytest sets a thread hook of its own around each test, and
    would then be left with a stale one.
    """
    saved = sys.excepthook, threading.excepthook
    printed = []
    sys.excepthook = lambda kind, error, trace: printed.append(error)
    threading.excepthook = lambda args: printed.append(args.exc_value)
    hooks = logs.UnhandledErrors()
    hooks.install()
    hooks.printed = printed
    try:
        yield hooks
    finally:
        hooks.uninstall()
        sys.excepthook, threading.excepthook = saved


def raise_unhandled(error):
    """Hand an exception to sys.excepthook, as Python and Qt do with one nothing caught."""
    try:
        raise error
    except type(error):
        sys.excepthook(*sys.exc_info())


def test_an_unhandled_exception_is_logged_and_reported(tmp_path, errors):
    path = logs.start(tmp_path / "openvchange.log")
    reported = []
    errors.report = reported.append

    raise_unhandled(ValueError("the knob fell off"))

    text = path.read_text(encoding="utf-8")
    assert "CRITICAL openvchange.logs" in text
    assert "Unhandled exception" in text
    assert "Traceback" in text
    assert "ValueError: the knob fell off" in text
    assert [str(error) for error in reported] == ["the knob fell off"]
    # Where there is a console, it is still printed there.
    assert [str(error) for error in errors.printed] == ["the knob fell off"]


def test_an_interrupt_is_not_an_error(tmp_path, errors):
    path = logs.start(tmp_path / "openvchange.log")
    reported = []
    errors.report = reported.append

    raise_unhandled(KeyboardInterrupt())

    assert "Unhandled" not in path.read_text(encoding="utf-8")
    assert reported == []
    assert len(errors.printed) == 1


def test_a_report_that_fails_is_logged_too(tmp_path, errors):
    path = logs.start(tmp_path / "openvchange.log")

    def broken(error):
        raise RuntimeError("the window is gone")

    errors.report = broken

    raise_unhandled(ValueError("first"))

    text = path.read_text(encoding="utf-8")
    assert "ValueError: first" in text
    assert "Could not report an unhandled exception" in text
    assert "RuntimeError: the window is gone" in text


def test_an_unhandled_exception_in_another_thread_is_logged(tmp_path, errors):
    path = logs.start(tmp_path / "openvchange.log")
    reported = []
    errors.report = reported.append

    def boom():
        raise RuntimeError("from a thread")

    thread = threading.Thread(target=boom, name="device-test")
    thread.start()
    thread.join()

    text = path.read_text(encoding="utf-8")
    assert "Unhandled exception in thread device-test" in text
    assert "RuntimeError: from a thread" in text
    assert reported == []  # only the main thread's reach the window
    assert [str(error) for error in errors.printed] == ["from a thread"]


def test_an_exception_handed_over_in_another_thread_is_logged_not_reported(tmp_path, errors):
    # An audio callback's error reaches sys.excepthook in PortAudio's thread, where the
    # window must not be touched.
    path = logs.start(tmp_path / "openvchange.log")
    reported = []
    errors.report = reported.append

    thread = threading.Thread(target=raise_unhandled, args=(ValueError("from the audio thread"),))
    thread.start()
    thread.join()

    text = path.read_text(encoding="utf-8")
    assert "Unhandled exception" in text
    assert "ValueError: from the audio thread" in text
    assert reported == []
    assert [str(error) for error in errors.printed] == ["from the audio thread"]


def test_installing_again_keeps_the_hooks_that_were_there_before(errors):
    errors.install()

    raise_unhandled(ValueError("once"))

    assert [str(error) for error in errors.printed] == ["once"]
    errors.uninstall()
    assert sys.excepthook != errors.on_exception
    assert threading.excepthook != errors.on_thread_exception


def test_uninstall_puts_the_previous_hooks_back(errors):
    errors.uninstall()

    assert sys.excepthook != errors.on_exception
    assert threading.excepthook != errors.on_thread_exception


# --- the window ------------------------------------------------------------------


@pytest.fixture
def log_path(tmp_path):
    return tmp_path / "OpenVChange" / "openvchange.log"


def test_open_log_folder_opens_the_folder_and_names_the_file(qapp, log_path, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    window = MainWindow(log_path=log_path)

    assert window.route.open_log_button.isEnabled()
    assert str(log_path) in window.route.open_log_button.toolTip()
    window.route.open_log_button.click()

    assert [Path(folder) for folder in opened] == [log_path.parent]
    assert window.status_label.text() == f"Status: The log is {log_path}"
    window.close()


def test_every_route_can_open_the_log_folder(qapp, log_path, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    window = MainWindow(log_path=log_path)
    window.add_route()

    window.routes[1].open_log_button.click()

    assert [Path(folder) for folder in opened] == [log_path.parent]
    window.close()


def test_a_log_folder_that_cannot_be_opened_still_names_the_file(qapp, log_path, monkeypatch):
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: False)
    window = MainWindow(log_path=log_path)

    window.on_open_log_folder()

    assert window.status_label.text() == f"Status: Could not open the log folder. The log is {log_path}"
    window.close()


def test_without_a_log_the_button_says_why(qapp):
    problem = r"C:\Users\a\AppData\Roaming\OpenVChange\openvchange.log could not be written (access is denied)"
    window = MainWindow(log_problem=problem)

    assert not window.route.open_log_button.isEnabled()
    assert window.route.open_log_button.toolTip() == f"No log is being written: {problem}"
    window.close()


def test_an_unhandled_error_is_shown_with_where_to_read_more(qapp, log_path):
    window = MainWindow(log_path=log_path)

    window.report_unhandled(KeyError("gain"))

    assert window.status_label.text() == f"Status: Something went wrong: KeyError: gain. Details are in the log: {log_path}"
    window.close()
    window.report_unhandled(KeyError("gain"))  # a closed window says nothing, and does not fail


def messages(caplog):
    return [record.getMessage() for record in caplog.records]


def test_status_messages_are_logged_once_each(qapp, caplog):
    caplog.set_level(logging.INFO)
    window = MainWindow()

    window.status_label.setText("Status: Waiting for the cable")
    window.status_label.setText("Status: Waiting for the cable")

    assert messages(caplog).count("Status: Waiting for the cable") == 1
    window.close()


def test_the_devices_found_are_logged(qapp, caplog):
    caplog.set_level(logging.INFO)
    window = MainWindow()

    found = [message for message in messages(caplog) if message.startswith("Devices found: ")]
    assert found
    # Every device, whatever the filter shows.
    assert "Microphone (MME)" in found[0]
    assert "Microphone (USB Audio)" in found[0]
    window.close()


def test_starting_losing_a_device_and_reconnecting_are_logged(qapp, caplog):
    window = MainWindow()
    caplog.set_level(logging.INFO)

    window.on_start()
    window.audio_processor.streams[0].started = False  # as PortAudio leaves an unplugged device
    window.watch_streams()
    window.try_reconnect()

    lost = "Microphone (USB Audio) and Speakers (Realtek)"
    said = messages(caplog)
    starts = [index for index, message in enumerate(said) if message.startswith("Audio started at ")]
    started = [said[index] for index in starts]
    assert len(started) == 2
    assert all(message.endswith(f"Hz on {lost}") for message in started)
    assert "Status: Running" in said
    assert f"The audio stream of {lost} stopped by itself" in said
    assert f"Status: {lost} stopped responding. Trying to reconnect; press Stop to give up" in said
    assert f"Looking for the devices again (attempt 1 of {RECONNECT_ATTEMPTS})" in said
    assert f"Status: Running again after {lost} stopped responding" in said
    # Both start messages read the same, so compare positions rather than looking them up by text.
    assert starts[0] < said.index(f"The audio stream of {lost} stopped by itself") < starts[1]
    window.close()


def test_a_device_change_is_logged(qapp, caplog):
    window = MainWindow()
    caplog.set_level(logging.INFO)

    window.on_devices_changed()

    assert "Windows reports that devices were plugged in or removed" in messages(caplog)
    window.close()
