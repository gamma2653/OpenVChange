"""The system-wide shortcut."""

import ctypes
import json
import os
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QApplication

from openvchange import hotkey
from openvchange.__main__ import MainWindow
from openvchange.hotkey import (
    HOTKEY_ID,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    WM_HOTKEY,
    GlobalHotkey,
    HotkeyError,
    shifted_digit,
    to_windows,
)
from openvchange.widgets import ShortcutEdit
from tests.fakes import FakeHotkeyBackend

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")

# Read before conftest.py puts the fake in its place for each test.
REAL_DEFAULT_BACKEND = hotkey.default_backend


def keys(text: str) -> QKeySequence:
    return QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)


def as_shown(text: str) -> str:
    """A shortcut as messages write it: Qt's native text. On Windows and Linux that is `text`; macOS writes symbols."""
    return keys(text).toString(QKeySequence.SequenceFormat.NativeText)


# --- translating a shortcut ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "modifiers", "code"),
    [
        ("Ctrl+E", MOD_CONTROL, 0x45),
        ("Ctrl+Alt+E", MOD_CONTROL | MOD_ALT, 0x45),
        ("Ctrl+Shift+F9", MOD_CONTROL | MOD_SHIFT, 0x78),
        ("Alt+7", MOD_ALT, 0x37),
        ("Ctrl+Shift+1", MOD_CONTROL | MOD_SHIFT, 0x31),
        ("F13", 0, 0x7C),
        ("Shift+F1", MOD_SHIFT, 0x70),
        ("F24", 0, 0x87),
        ("Ctrl+Space", MOD_CONTROL, 0x20),
        ("Ctrl+Alt+PgDown", MOD_CONTROL | MOD_ALT, 0x22),
        ("Alt+Ins", MOD_ALT, 0x2D),
    ],
)
def test_shortcuts_translate_to_windows_codes(qapp, text, modifiers, code):
    assert to_windows(keys(text)) == (modifiers, code)


@pytest.mark.parametrize("text", ["E", "Shift+E", "7", "Space", "Shift+Home"])
def test_keys_used_for_typing_need_a_real_modifier(qapp, text):
    with pytest.raises(HotkeyError, match="would get in the way of typing"):
        to_windows(keys(text))


@pytest.mark.parametrize("text", ["Ctrl+,", "Ctrl+Alt+-", "Ctrl+Tab", "Ctrl+Return", "Ctrl+Esc"])
def test_other_keys_are_refused(qapp, text):
    with pytest.raises(HotkeyError, match="not supported"):
        to_windows(keys(text))


@pytest.mark.parametrize("text", ["", "Ctrl+K, Ctrl+E"])
def test_only_a_single_combination_is_accepted(qapp, text):
    with pytest.raises(HotkeyError, match="single key combination"):
        to_windows(keys(text))


# --- Shift with a digit ----------------------------------------------------------

CTRL = Qt.KeyboardModifier.ControlModifier
ALT = Qt.KeyboardModifier.AltModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.mark.parametrize(
    ("modifiers", "native_key", "expected"),
    [
        (CTRL | SHIFT, 0x31, "Ctrl+Shift+1"),
        (ALT | SHIFT, 0x30, "Alt+Shift+0"),
        (CTRL | ALT | SHIFT, 0x39, "Ctrl+Alt+Shift+9"),
        (SHIFT, 0x35, "Shift+5"),
    ],
)
def test_shift_and_a_digit_key_give_that_digit(qapp, modifiers, native_key, expected):
    assert QKeySequence(shifted_digit(modifiers, native_key)) == keys(expected)


@pytest.mark.parametrize(
    ("modifiers", "native_key"),
    [
        (CTRL, 0x31),  # no Shift: Qt records the digit itself
        (CTRL | SHIFT, 0x45),  # a letter
        (CTRL | SHIFT, 0x61),  # 1 on the number pad
        (CTRL | SHIFT, 0x78),  # F9
        (CTRL | SHIFT, 0),  # no Windows code at all
    ],
)
def test_other_presses_are_left_to_qt(modifiers, native_key):
    assert shifted_digit(modifiers, native_key) is None


# --- registering -----------------------------------------------------------------


@pytest.fixture
def shortcut(qapp):
    h = GlobalHotkey()
    yield h
    h.close()


def test_setting_a_shortcut_registers_it(shortcut):
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))

    assert shortcut.backend.registered == {HOTKEY_ID: (MOD_CONTROL | MOD_SHIFT, 0x78)}
    assert shortcut.sequence == keys("Ctrl+Shift+F9")


def test_changing_the_shortcut_gives_the_old_one_back_first(shortcut):
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))
    shortcut.set_sequence(keys("Alt+F3"))

    assert shortcut.backend.calls == [
        ("register", MOD_CONTROL | MOD_SHIFT, 0x78),
        ("unregister",),
        ("register", MOD_ALT, 0x72),
    ]
    assert shortcut.backend.registered == {HOTKEY_ID: (MOD_ALT, 0x72)}


def test_an_empty_shortcut_turns_it_off(shortcut):
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))
    shortcut.set_sequence(QKeySequence())

    assert shortcut.backend.registered == {}
    assert shortcut.sequence.isEmpty()


def test_a_shortcut_in_use_elsewhere_is_refused_and_the_old_one_stays(shortcut):
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))
    FakeHotkeyBackend.taken = {(MOD_ALT, 0x72)}

    with pytest.raises(HotkeyError, match="another application already uses it"):
        shortcut.set_sequence(keys("Alt+F3"))

    assert shortcut.sequence == keys("Ctrl+Shift+F9")
    assert shortcut.backend.registered == {HOTKEY_ID: (MOD_CONTROL | MOD_SHIFT, 0x78)}


def test_when_the_old_shortcut_cannot_be_taken_back_the_error_says_none_is_in_use(shortcut):
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))
    # Another application holds the new one, and takes the old one the moment it is let go.
    FakeHotkeyBackend.taken = {(MOD_ALT, 0x72), (MOD_CONTROL | MOD_SHIFT, 0x78)}

    with pytest.raises(HotkeyError) as refused:
        shortcut.set_sequence(keys("Alt+F3"))

    assert str(refused.value) == (
        f"another application already uses it, and {as_shown('Ctrl+Shift+F9')}, which it was to replace, "
        "could not be registered again (another application already uses it), so no shortcut is in use now"
    )
    assert shortcut.sequence.isEmpty()
    assert shortcut.backend.registered == {}


def test_an_unusable_shortcut_is_refused_before_the_old_one_is_touched(shortcut):
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))

    with pytest.raises(HotkeyError):
        shortcut.set_sequence(keys("Shift+E"))

    assert shortcut.backend.calls == [("register", MOD_CONTROL | MOD_SHIFT, 0x78)]
    assert shortcut.sequence == keys("Ctrl+Shift+F9")


def test_close_gives_the_shortcut_back_and_may_be_repeated(shortcut):
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))
    shortcut.close()
    shortcut.close()
    assert shortcut.backend.registered == {}


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_only_windows_has_a_backend_for_shortcuts(monkeypatch, platform):
    monkeypatch.setattr(hotkey, "sys", SimpleNamespace(platform=platform))
    assert REAL_DEFAULT_BACKEND() is None


@windows_only
def test_windows_has_its_own_backend():
    assert isinstance(REAL_DEFAULT_BACKEND(), hotkey.WindowsBackend)


def test_where_shortcuts_are_not_supported_setting_one_says_so(qapp, monkeypatch):
    monkeypatch.setattr(hotkey, "default_backend", lambda: None)
    h = GlobalHotkey()

    assert not h.supported
    with pytest.raises(HotkeyError, match="need Windows"):
        h.set_sequence(keys("Ctrl+Shift+F9"))
    h.set_sequence(QKeySequence())
    h.close()


# --- hearing about a press -------------------------------------------------------


def post_hotkey_message(message: int, identifier: int) -> None:
    """Put a message into the queue of this thread, as Windows does on a key press."""
    kernel32 = ctypes.WinDLL("kernel32")
    user32 = ctypes.WinDLL("user32")
    assert user32.PostThreadMessageW(kernel32.GetCurrentThreadId(), message, identifier, 0)


@windows_only
def test_a_press_is_heard(qapp, shortcut):
    heard = []
    shortcut.pressed.connect(lambda: heard.append(True))
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))

    post_hotkey_message(WM_HOTKEY, HOTKEY_ID)
    qapp.processEvents()

    assert heard == [True]


@windows_only
def test_other_messages_and_other_shortcuts_are_ignored(qapp, shortcut):
    heard = []
    shortcut.pressed.connect(lambda: heard.append(True))
    shortcut.set_sequence(keys("Ctrl+Shift+F9"))

    post_hotkey_message(WM_HOTKEY, HOTKEY_ID + 1)
    post_hotkey_message(WM_HOTKEY + 1, HOTKEY_ID)
    qapp.processEvents()

    assert heard == []


@windows_only
def test_nothing_is_heard_after_close(qapp):
    h = GlobalHotkey()
    heard = []
    h.pressed.connect(lambda: heard.append(True))
    h.set_sequence(keys("Ctrl+Shift+F9"))
    h.close()

    post_hotkey_message(WM_HOTKEY, HOTKEY_ID)
    qapp.processEvents()

    assert heard == []


@windows_only
@pytest.mark.skipif(bool(os.environ.get("CI")), reason="build machines may have no desktop to register with")
def test_windows_accepts_and_releases_a_real_shortcut(qapp):
    backend = hotkey.WindowsBackend()
    combination = (MOD_CONTROL | MOD_ALT | MOD_SHIFT, 0x87)  # Ctrl+Alt+Shift+F24

    backend.register(HOTKEY_ID, *combination)
    try:
        with pytest.raises(HotkeyError, match="another application already uses it"):
            backend.register(HOTKEY_ID + 1, *combination)
    finally:
        backend.unregister(HOTKEY_ID)

    backend.register(HOTKEY_ID, *combination)
    backend.unregister(HOTKEY_ID)


def test_holding_the_keys_counts_once():
    assert MOD_NOREPEAT == 0x4000


# --- in the window ---------------------------------------------------------------


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.close()


def enter(window, text: str) -> None:
    """Type a shortcut into the field and leave it."""
    window.route.hotkey_edit.setKeySequence(keys(text))
    window.route.hotkey_edit.editingFinished.emit()


def press(widget, key, modifiers, native_key, text):
    """Deliver a key press to a widget, as Qt does for one made while it has the focus.

    The event goes to the widget alone: nothing reaches the system or another application.
    """
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key.value, modifiers, 0, native_key, 0, text))


@pytest.fixture
def windows_keys(monkeypatch):
    """Read the native key codes of the presses as Windows' codes, as on Windows."""
    monkeypatch.setattr(ShortcutEdit, "windows_keys", True)


def test_the_field_records_one_combination(window):
    assert isinstance(window.route.hotkey_edit, ShortcutEdit)
    assert window.route.hotkey_edit.maximumSequenceLength() == 1


def test_ctrl_shift_and_a_digit_are_recorded_as_that_digit(window, windows_keys):
    # On a US keyboard, Shift+1 types "!", which Qt would record.
    press(window.route.hotkey_edit, Qt.Key.Key_Exclam, CTRL | SHIFT, 0x31, "!")

    assert window.route.hotkey_edit.keySequence() == keys("Ctrl+Shift+1")
    assert window.route.hotkey.sequence == keys("Ctrl+Shift+1")
    assert window.route.hotkey.backend.registered == {HOTKEY_ID: (MOD_CONTROL | MOD_SHIFT, 0x31)}
    assert window.status_label.text() == f"Status: {as_shown('Ctrl+Shift+1')} now switches the effects"


def test_shift_and_a_digit_alone_are_refused_by_the_digit_they_are(window, windows_keys):
    press(window.route.hotkey_edit, Qt.Key.Key_Exclam, SHIFT, 0x31, "!")

    assert window.status_label.text() == (
        f"Status: {as_shown('Shift+1')} cannot be used: it needs Ctrl, Alt, or the Windows key, "
        "or it would get in the way of typing"
    )
    assert window.route.hotkey.sequence.isEmpty()
    assert window.route.hotkey_edit.keySequence().isEmpty()


def test_other_presses_in_the_field_are_recorded_by_qt(window, windows_keys):
    press(window.route.hotkey_edit, Qt.Key.Key_E, CTRL | ALT, 0x45, "")

    assert window.route.hotkey_edit.keySequence() == keys("Ctrl+Alt+E")


def test_without_windows_key_codes_shift_and_a_digit_are_left_to_qt(window, monkeypatch):
    monkeypatch.setattr(ShortcutEdit, "windows_keys", False)

    press(window.route.hotkey_edit, Qt.Key.Key_Exclam, CTRL | SHIFT, 0x31, "!")

    assert window.route.hotkey_edit.keySequence() != keys("Ctrl+Shift+1")
    assert window.route.hotkey.backend.registered == {}


def test_a_shortcut_with_shift_and_a_digit_survives_a_restart(qapp, settings_path, windows_keys):
    w = MainWindow()
    press(w.route.hotkey_edit, Qt.Key.Key_At, ALT | SHIFT, 0x32, "@")
    w.close()
    assert json.loads(settings_path.read_text())["routes"][0]["shortcut"] == "Alt+Shift+2"

    w = MainWindow()

    assert w.route.hotkey.sequence == keys("Alt+Shift+2")
    assert w.route.hotkey.backend.registered == {HOTKEY_ID: (MOD_ALT | MOD_SHIFT, 0x32)}
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_no_shortcut_is_set_by_default(window):
    assert window.route.hotkey.sequence.isEmpty()
    assert window.route.hotkey_edit.keySequence().isEmpty()
    assert window.route.hotkey.backend.registered == {}


def test_entering_a_shortcut_registers_it(window):
    enter(window, "Ctrl+Shift+F9")

    assert window.route.hotkey.sequence == keys("Ctrl+Shift+F9")
    assert window.status_label.text() == f"Status: {as_shown('Ctrl+Shift+F9')} now switches the effects"


def test_pressing_the_shortcut_switches_the_effects(window):
    enter(window, "Ctrl+Shift+F9")
    assert window.audio_processor.routes[0].effects_enabled

    window.route.hotkey.pressed.emit()
    assert not window.audio_processor.routes[0].effects_enabled
    assert not window.route.effects_checkbox.isChecked()

    window.route.hotkey.pressed.emit()
    assert window.audio_processor.routes[0].effects_enabled


@windows_only
def test_a_press_reaches_the_window_through_the_message_queue(qapp, window):
    enter(window, "Ctrl+Shift+F9")

    post_hotkey_message(WM_HOTKEY, HOTKEY_ID)
    qapp.processEvents()

    assert not window.route.effects_checkbox.isChecked()


def test_a_shortcut_that_cannot_be_used_is_explained_and_the_field_goes_back(window):
    enter(window, "Ctrl+Shift+F9")

    enter(window, "Shift+E")

    assert window.status_label.text() == (
        f"Status: {as_shown('Shift+E')} cannot be used: it needs Ctrl, Alt, or the Windows key, "
        "or it would get in the way of typing"
    )
    assert window.route.hotkey_edit.keySequence() == keys("Ctrl+Shift+F9")
    assert window.route.hotkey.sequence == keys("Ctrl+Shift+F9")


def test_a_shortcut_in_use_elsewhere_is_explained(window):
    FakeHotkeyBackend.taken = {(MOD_CONTROL | MOD_ALT, 0x45)}
    enter(window, "Ctrl+Alt+E")
    assert window.status_label.text() == (
        f"Status: {as_shown('Ctrl+Alt+E')} cannot be used: another application already uses it"
    )
    assert window.route.hotkey_edit.keySequence().isEmpty()


def test_a_shortcut_lost_while_changing_it_is_shown_as_gone(window):
    enter(window, "Ctrl+Shift+F9")
    FakeHotkeyBackend.taken = {(MOD_CONTROL | MOD_ALT, 0x45), (MOD_CONTROL | MOD_SHIFT, 0x78)}

    enter(window, "Ctrl+Alt+E")

    assert window.status_label.text() == (
        f"Status: {as_shown('Ctrl+Alt+E')} cannot be used: another application already uses it, "
        f"and {as_shown('Ctrl+Shift+F9')}, "
        "which it was to replace, could not be registered again (another application already uses it), "
        "so no shortcut is in use now"
    )
    assert window.route.hotkey.sequence.isEmpty()
    assert window.route.hotkey_edit.keySequence().isEmpty()
    assert not window.route.remove_shortcut_button.isEnabled()


def test_clearing_the_field_removes_the_shortcut(window):
    enter(window, "Ctrl+Shift+F9")
    enter(window, "")

    assert window.route.hotkey.backend.registered == {}
    assert window.status_label.text() == "Status: Shortcut removed"


def test_remove_takes_the_shortcut_away(window):
    assert not window.route.remove_shortcut_button.isEnabled()
    enter(window, "Ctrl+Shift+F9")
    assert window.route.remove_shortcut_button.isEnabled()

    window.route.remove_shortcut_button.click()

    assert window.route.hotkey.backend.registered == {}
    assert window.route.hotkey.sequence.isEmpty()
    assert window.route.hotkey_edit.keySequence().isEmpty()
    assert window.status_label.text() == "Status: Shortcut removed"
    assert not window.route.remove_shortcut_button.isEnabled()


def test_a_removed_shortcut_is_not_remembered(qapp, settings_path):
    w = MainWindow()
    enter(w, "Ctrl+Shift+F9")
    w.route.remove_shortcut_button.click()
    w.close()

    assert json.loads(settings_path.read_text())["effects_shortcut"] == ""


def test_the_field_has_no_clear_button_of_its_own(window):
    # Qt's clear button empties the field without emitting editingFinished, so the
    # shortcut stayed registered, and came back at the next launch. Remove replaces it.
    assert not window.route.hotkey_edit.isClearButtonEnabled()


def test_leaving_the_field_unchanged_does_nothing(window):
    enter(window, "Ctrl+Shift+F9")
    window.status_label.setText("Status: Running")

    window.route.hotkey_edit.editingFinished.emit()

    assert window.status_label.text() == "Status: Running"
    assert len(window.route.hotkey.backend.calls) == 1


def test_the_shortcut_survives_a_restart(qapp, settings_path):
    w = MainWindow()
    enter(w, "Ctrl+Shift+F9")
    w.close()
    assert w.route.hotkey.backend.registered == {}
    assert json.loads(settings_path.read_text())["effects_shortcut"] == "Ctrl+Shift+F9"

    w = MainWindow()

    assert w.route.hotkey.sequence == keys("Ctrl+Shift+F9")
    assert w.route.hotkey_edit.keySequence() == keys("Ctrl+Shift+F9")
    assert w.route.hotkey.backend.registered == {HOTKEY_ID: (MOD_CONTROL | MOD_SHIFT, 0x78)}
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_a_remembered_shortcut_that_is_now_taken_is_mentioned(qapp, settings_path):
    w = MainWindow()
    enter(w, "Ctrl+Shift+F9")
    w.route.gain_slider.setValue(4)
    w.close()
    FakeHotkeyBackend.taken = {(MOD_CONTROL | MOD_SHIFT, 0x78)}

    w = MainWindow()

    assert w.route.hotkey.sequence.isEmpty()
    assert w.route.gain_slider.value() == 4
    assert w.status_label.text() == (
        "Status: Stopped (the shortcut Ctrl+Shift+F9 is kept for the next start, "
        "but cannot be used now: another application already uses it)"
    )
    w.close()

    # Not lost by the save at close: it is tried again at the next start.
    assert json.loads(settings_path.read_text())["effects_shortcut"] == "Ctrl+Shift+F9"


def test_the_field_is_disabled_where_shortcuts_are_not_supported(qapp, monkeypatch):
    monkeypatch.setattr(hotkey, "default_backend", lambda: None)
    w = MainWindow()
    assert not w.route.hotkey_edit.isEnabled()
    assert not w.route.remove_shortcut_button.isEnabled()
    w.close()


def test_closing_the_window_gives_the_shortcut_back(window):
    enter(window, "Ctrl+Shift+F9")
    backend = window.route.hotkey.backend

    window.close()

    assert backend.registered == {}


def test_each_shortcut_has_an_id_of_its_own(qapp):
    first, second = GlobalHotkey(), GlobalHotkey()
    try:
        assert first.hotkey_id == HOTKEY_ID
        assert second.hotkey_id == HOTKEY_ID + 1
        first.set_sequence(keys("Ctrl+Alt+1"))
        second.set_sequence(keys("Ctrl+Alt+2"))
        assert set(first.backend.registered) == {HOTKEY_ID}
        assert set(second.backend.registered) == {HOTKEY_ID + 1}
    finally:
        first.close()
        second.close()

    assert GlobalHotkey().hotkey_id == HOTKEY_ID  # ids are given back


@windows_only
def test_a_press_reaches_the_shortcut_it_is_for(qapp):
    first, second = GlobalHotkey(), GlobalHotkey()
    heard = []
    first.pressed.connect(lambda: heard.append(1))
    second.pressed.connect(lambda: heard.append(2))
    first.set_sequence(keys("Ctrl+Alt+1"))
    second.set_sequence(keys("Ctrl+Alt+2"))

    post_hotkey_message(WM_HOTKEY, second.hotkey_id)
    qapp.processEvents()

    assert heard == [2]
    first.close()
    second.close()
