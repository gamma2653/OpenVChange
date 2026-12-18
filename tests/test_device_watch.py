"""Hearing from Windows that devices were plugged in or removed."""

import ctypes
import sys
import time
from types import SimpleNamespace

import pytest

from openvchange import devicewatch
from openvchange.devicewatch import DBT_DEVNODES_CHANGED, WM_DEVICECHANGE, DeviceWatcher

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


@pytest.fixture
def watcher(qapp):
    w = DeviceWatcher()
    w.settle.setInterval(1)
    heard = []
    w.changed.connect(lambda: heard.append(True))
    yield w, heard
    w.close()


def wait(qapp, seconds: float = 0.2) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)


def post_thread_message(message: int, wparam: int) -> None:
    """Put a message into the queue of this thread, as the shortcut tests do."""
    kernel32 = ctypes.WinDLL("kernel32")
    user32 = ctypes.WinDLL("user32")
    assert user32.PostThreadMessageW(kernel32.GetCurrentThreadId(), message, wparam, 0)


def test_a_burst_of_changes_is_reported_once(qapp, watcher):
    w, heard = watcher
    for _ in range(3):
        w.notice()

    wait(qapp)

    assert heard == [True]


def test_each_quiet_spell_ends_a_change(qapp, watcher):
    w, heard = watcher
    w.notice()
    wait(qapp)
    w.notice()
    wait(qapp)

    assert heard == [True, True]


def test_nothing_is_reported_after_close(qapp, watcher):
    w, heard = watcher
    w.notice()
    w.close()

    wait(qapp)

    assert heard == []


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_elsewhere_nothing_listens_but_a_change_noticed_is_reported(qapp, monkeypatch, platform):
    monkeypatch.setattr(devicewatch, "sys", SimpleNamespace(platform=platform))
    w = DeviceWatcher()
    w.settle.setInterval(1)
    heard = []
    w.changed.connect(lambda: heard.append(True))
    try:
        assert w._listener is None
        w.notice()
        wait(qapp)
        assert heard == [True]
    finally:
        w.close()


@windows_only
def test_a_device_change_from_windows_is_heard(qapp, watcher):
    _, heard = watcher

    post_thread_message(WM_DEVICECHANGE, DBT_DEVNODES_CHANGED)
    wait(qapp)

    assert heard == [True]


@windows_only
def test_other_messages_are_not_taken_for_a_device_change(qapp, watcher):
    _, heard = watcher

    post_thread_message(WM_DEVICECHANGE, 0x0017)  # DBT_QUERYCHANGECONFIG
    post_thread_message(WM_DEVICECHANGE + 1, DBT_DEVNODES_CHANGED)
    wait(qapp)

    assert heard == []
