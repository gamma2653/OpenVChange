"""One copy of the app at a time: the lock file, locks left behind, and what a second copy says."""

import logging
import os
import subprocess
import sys
import textwrap

import pytest

from openvchange import instance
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
