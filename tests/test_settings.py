"""Settings remembered between launches."""

import json
import os
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import SIGNAL
from PySide6.QtGui import QKeySequence

from openvchange import settings
from openvchange.__main__ import MainWindow
from openvchange.hotkey import MOD_ALT, MOD_CONTROL
from openvchange.settings import DamagedSettings, SettingsError
from tests.fakes import DEFAULT_DEVICES, MME, WASAPI, FakePyAudio, device

# --- the file ------------------------------------------------------------------


def test_missing_file_means_no_settings(tmp_path):
    assert settings.load(tmp_path / "nothing.json") == {}


def test_save_creates_the_folder_and_round_trips(tmp_path):
    path = tmp_path / "a" / "b" / "settings.json"
    settings.save(path, {"version": 1, "preset": {"gain": 3}})
    assert settings.load(path) == {"version": 1, "preset": {"gain": 3}}
    assert [p.name for p in path.parent.iterdir()] == ["settings.json"]


@pytest.mark.parametrize("content", ["", "{ broken", "[1, 2]", '"text"', "null"])
def test_damaged_file_is_reported(tmp_path, content):
    path = tmp_path / "settings.json"
    path.write_text(content)
    with pytest.raises(DamagedSettings, match="damaged"):
        settings.load(path)


def test_lists_nested_too_deep_for_python_are_a_damaged_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"preset": ' + "[" * 20000 + "]" * 20000 + "}")
    with pytest.raises(DamagedSettings, match="damaged"):
        settings.load(path)


@pytest.mark.skipif(not hasattr(sys, "get_int_max_str_digits"), reason="this Python reads numbers of any length")
def test_a_number_too_long_for_python_is_a_damaged_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"preset": {"gain": ' + "9" * 5000 + "}}")
    with pytest.raises(DamagedSettings, match="damaged"):
        settings.load(path)


def test_a_file_that_is_not_text_is_damaged(tmp_path):
    path = tmp_path / "settings.json"
    path.write_bytes(b'{"preset": \x80\x81}')
    with pytest.raises(DamagedSettings, match="not a text file"):
        settings.load(path)


def test_a_file_that_cannot_be_read_says_why_and_is_not_called_damaged(tmp_path):
    path = tmp_path / "settings.json"
    path.mkdir()
    with pytest.raises(SettingsError, match=r"^the file could not be read \(.+\)$") as refused:
        settings.load(path)
    assert not isinstance(refused.value, DamagedSettings)


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
def test_a_utf16_file_with_a_byte_order_mark_loads(tmp_path, encoding):
    path = tmp_path / "settings.json"
    path.write_bytes("﻿".encode(encoding) + '{"preset": {"gain": 2}}'.encode(encoding))
    assert settings.load(path) == {"preset": {"gain": 2}}


def test_file_with_a_byte_order_mark_loads(tmp_path):
    path = tmp_path / "settings.json"
    path.write_bytes(b"\xef\xbb\xbf" + b'{"preset": {"gain": 2}}')
    assert settings.load(path) == {"preset": {"gain": 2}}


def test_a_file_too_large_to_be_settings_is_damaged(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    content = json.dumps({"preset": {"gain": 2}})
    path.write_text(content)
    monkeypatch.setattr(settings, "LARGEST_FILE", len(content))
    assert settings.load(path) == {"preset": {"gain": 2}}

    monkeypatch.setattr(settings, "LARGEST_FILE", len(content) - 1)
    with pytest.raises(DamagedSettings, match="^the file is too large to be a settings file$"):
        settings.load(path)


def test_failed_save_keeps_the_previous_settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    settings.save(path, {"preset": {"gain": 1}})

    def refuse(src, dst):
        raise PermissionError("locked")

    monkeypatch.setattr(settings.os, "replace", refuse)
    with pytest.raises(SettingsError, match=r"could not be written \(.+\)"):
        settings.save(path, {"preset": {"gain": 2}})

    monkeypatch.undo()
    assert settings.load(path) == {"preset": {"gain": 1}}
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]  # no settings.json.part left


def test_the_settings_are_on_the_disk_before_they_replace_the_file(tmp_path, monkeypatch):
    # Otherwise a power cut could leave the move done and the file empty.
    path = tmp_path / "settings.json"
    settings.save(path, {"preset": {"gain": 1}})
    events = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        events.append("fsync")
        real_fsync(fd)

    def replace(source, target):
        events.append("replace")
        real_replace(source, target)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    settings.save(path, {"preset": {"gain": 2}})
    monkeypatch.undo()

    assert events == ["fsync", "replace"]
    assert settings.load(path) == {"preset": {"gain": 2}}
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]


def test_default_path_is_per_user_and_named_after_the_app(monkeypatch, tmp_path):
    monkeypatch.undo()  # look at the real function, not the one the fixture installed
    path = settings.default_path()
    assert path.name == "settings.json"
    assert path.parent.name == "OpenVChange"
    assert path.is_absolute()


def on(monkeypatch, platform):
    """Make settings.py see another system. Only its own `sys` is replaced, not the one of the tests."""
    monkeypatch.setattr(settings, "sys", SimpleNamespace(platform=platform))


def home_is(monkeypatch, folder):
    monkeypatch.setattr(settings.Path, "home", classmethod(lambda cls: folder))


def test_default_path_on_windows_is_under_appdata(monkeypatch, tmp_path):
    monkeypatch.undo()
    on(monkeypatch, "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert settings.default_path() == tmp_path / "OpenVChange" / "settings.json"


def test_default_path_on_macos_is_under_application_support(monkeypatch, tmp_path):
    monkeypatch.undo()
    on(monkeypatch, "darwin")
    home_is(monkeypatch, tmp_path)
    assert settings.default_path() == tmp_path / "Library" / "Application Support" / "OpenVChange" / "settings.json"


def test_default_path_on_linux_ignores_a_relative_xdg_folder(monkeypatch, tmp_path):
    # It would put the settings under whatever folder the app was started from.
    monkeypatch.undo()
    on(monkeypatch, "linux")
    home_is(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", "config")
    assert settings.default_path() == tmp_path / ".config" / "OpenVChange" / "settings.json"


def test_default_path_on_linux_follows_xdg(monkeypatch, tmp_path):
    monkeypatch.undo()
    on(monkeypatch, "linux")
    home_is(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert settings.default_path() == tmp_path / "config" / "OpenVChange" / "settings.json"

    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert settings.default_path() == tmp_path / ".config" / "OpenVChange" / "settings.json"


# --- the window ----------------------------------------------------------------


def reopen(window) -> MainWindow:
    window.close()
    return MainWindow()


def test_first_launch_starts_with_defaults_and_writes_nothing(qapp, settings_path):
    w = MainWindow()
    assert w.route.gain_slider.value() == 0
    assert w.status_label.text() == "Status: Stopped"
    assert not settings_path.exists()
    w.close()


def test_settings_survive_a_restart(qapp, settings_path):
    w = MainWindow()
    w.route.gain_slider.setValue(7)
    w.route.pitch_slider.setValue(-25)
    w.route.compressor_checkbox.setChecked(True)
    w.route.compressor_ratio_slider.setValue(80)
    w.route.effects_checkbox.setChecked(False)
    w.route.buffer_size_combo.setCurrentIndex(1)
    w.route.pitch_voices_spin.setValue(6)
    before = w.route.get_preset()

    w = reopen(w)

    assert w.route.get_preset() == before
    assert w.route.effects.pitch_semitones == pytest.approx(-2.5)
    assert w.route.effects.compressor_enabled
    assert not w.audio_processor.routes[0].effects_enabled
    assert w.audio_processor.routes[0].chunk_size == 256
    assert w.route.effects.pitch_num_voices == 6
    assert w.route.compressor_ratio_slider.isEnabled()
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_devices_survive_a_restart(qapp):
    w = MainWindow()
    w.route.output.device.setCurrentIndex(1)

    w = reopen(w)

    assert w.route.input.device.currentText() == "Microphone (USB Audio)"
    assert w.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    w.close()


def test_devices_are_found_again_after_their_indexes_moved(qapp):
    w = MainWindow()
    w.route.output.device.setCurrentIndex(1)
    w.close()
    FakePyAudio.devices = [device("New Webcam Mic", WASAPI, inputs=1, outputs=0), *FakePyAudio.devices]

    w = MainWindow()

    assert w.route.input.device.currentText() == "Microphone (USB Audio)"
    assert w.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    assert w.route.output.device.currentData() == 5
    w.close()


def test_show_all_devices_and_a_device_of_another_host_api_survive_a_restart(qapp):
    w = MainWindow()
    w.route.show_all_devices_checkbox.setChecked(True)
    w.route.input.device.setCurrentIndex(0)
    assert w.route.input.device.currentText() == "Microphone (MME) [MME]"

    w = reopen(w)

    assert w.route.show_all_devices_checkbox.isChecked()
    assert w.route.input.device.currentText() == "Microphone (MME) [MME]"
    w.close()


def test_a_device_that_is_gone_is_mentioned_and_the_rest_is_restored(qapp):
    w = MainWindow()
    w.route.output.device.setCurrentIndex(1)
    w.route.gain_slider.setValue(5)
    w.close()
    FakePyAudio.devices = [d for d in FakePyAudio.devices if "CABLE" not in d["name"]]

    w = MainWindow()

    assert w.route.output.device.currentText() == "Speakers (Realtek)"
    assert w.route.input.device.currentText() == "Microphone (USB Audio)"
    assert w.route.gain_slider.value() == 5
    assert w.status_label.text() == "Status: Stopped (the output device used last time was not found)"
    w.close()


CABLE = "CABLE Input (VB-Audio Virtual Cable)"
CABLE_IDENTITY = f"Windows WASAPI: {CABLE}"


def launch_without_the_cable(w: MainWindow) -> MainWindow:
    """Close with the cable as the output of the route, unplug it, and open the app again."""
    assert w.route.output.select(CABLE_IDENTITY)
    w.close()
    FakePyAudio.devices = [d for d in DEFAULT_DEVICES if d["name"] != CABLE]
    return MainWindow()


def test_a_device_missing_at_launch_is_remembered_at_close(qapp, settings_path):
    w = launch_without_the_cable(MainWindow())
    assert w.route.output.device.currentText() == "Speakers (Realtek)"

    w.close()

    # Not the speakers shown in its place: the next launch with the cable plugged in uses it.
    assert json.loads(settings_path.read_text(encoding="utf-8"))["routes"][0]["output_device"] == CABLE_IDENTITY


def test_a_device_missing_at_launch_is_selected_once_it_is_plugged_in(qapp):
    w = launch_without_the_cable(MainWindow())

    FakePyAudio.devices = list(DEFAULT_DEVICES)
    w.on_devices_changed()

    assert w.route.output.identity() == CABLE_IDENTITY
    assert w.status_label.text() == (
        f'Status: Devices changed (plugged in: "{CABLE}"; the output device, "{CABLE}", is back and selected again)'
    )
    w.close()


def test_a_device_missing_at_launch_is_named_as_its_list_would_show_it(qapp):
    w = MainWindow()
    w.set_show_all_devices(True)
    w = launch_without_the_cable(w)
    assert w.route.output.device.currentText() == "Speakers (Realtek) [Windows WASAPI]"

    w.route.refresh_devices_button.click()  # still not there: it stays the choice
    FakePyAudio.devices = list(DEFAULT_DEVICES)
    w.route.refresh_devices_button.click()

    assert w.route.output.identity() == CABLE_IDENTITY
    assert w.status_label.text() == (
        "Status: Found 2 input and 3 output devices "
        f'(the output device, "{CABLE} [Windows WASAPI]", is back and selected again)'
    )
    w.close()


def test_a_device_missing_at_launch_keeps_its_channel(qapp, settings_path):
    w = MainWindow()
    assert w.route.output.restore(CABLE_IDENTITY, 1)
    w = launch_without_the_cable(w)

    w.close()

    saved = json.loads(settings_path.read_text(encoding="utf-8"))["routes"][0]
    assert (saved["output_device"], saved["output_channel"]) == (CABLE_IDENTITY, 1)
    FakePyAudio.devices = list(DEFAULT_DEVICES)
    w = MainWindow()
    assert w.route.output.identity() == CABLE_IDENTITY
    assert w.route.output.channel.currentText() == "Ch 2"
    w.close()


def test_a_device_picked_in_place_of_one_missing_at_launch_is_the_choice(qapp, settings_path):
    w = MainWindow()
    w.set_show_all_devices(True)
    w = launch_without_the_cable(w)
    assert w.route.output.select("MME: Speakers (MME)")

    FakePyAudio.devices = list(DEFAULT_DEVICES)
    w.route.refresh_devices_button.click()

    assert w.route.output.identity() == "MME: Speakers (MME)"
    w.close()
    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["routes"][0]["output_device"] == "MME: Speakers (MME)"


def test_a_saved_device_that_is_not_text_is_not_kept(qapp, settings_path):
    MainWindow().close()
    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    saved["routes"][0]["output_device"] = 5
    settings_path.write_text(json.dumps(saved))

    w = MainWindow()

    assert w.status_label.text() == "Status: Stopped (the output device used last time was not found)"
    w.close()
    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["routes"][0]["output_device"] == "Windows WASAPI: Speakers (Realtek)"


def test_starting_on_the_device_shown_in_place_of_a_missing_one_makes_it_the_choice(qapp, settings_path):
    w = launch_without_the_cable(MainWindow())

    w.on_start()
    w.on_stop()
    w.close()

    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["routes"][0]["output_device"] == "Windows WASAPI: Speakers (Realtek)"


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{ broken", "the file is damaged"),
        ('{"show_all_devices": "yes"}', 'the file is damaged: "show_all_devices" is not true or false'),
        ('{"effects_shortcut": 5, "preset": {"gain": 5}}', 'the file is damaged: "effects_shortcut" is not text'),
        ('{"preset": {"gain": "loud"}}', "'gain' must be a whole number, not the text \"loud\""),
        ('{"preset": [1, 2]}', 'the file is damaged: "preset" is not a JSON object'),
        ('{"preset": null}', 'the file is damaged: "preset" is not a JSON object'),
    ],
)
def test_unusable_settings_are_reported_and_defaults_are_used(qapp, settings_path, content, reason):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(content)

    w = MainWindow()

    assert w.status_label.text() == (
        f"Status: Your saved settings could not be restored: {reason}. It was kept as settings.json.bad"
    )
    assert w.route.gain_slider.value() == 0
    assert not w.route.show_all_devices_checkbox.isChecked()
    w.close()

    # Closing saved the defaults, and did not write over the file that could not be used.
    assert (settings_path.parent / "settings.json.bad").read_text() == content
    assert json.loads(settings_path.read_text())["preset"]["gain"] == 0


def test_a_settings_file_that_is_too_large_is_set_aside(qapp, settings_path, monkeypatch):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"preset": {"gain": 5}, "padding": "x" * 200}))
    monkeypatch.setattr(settings, "LARGEST_FILE", 100)

    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Your saved settings could not be restored: the file is too large to be a settings file. "
        "It was kept as settings.json.bad"
    )
    assert w.route.gain_slider.value() == 0
    w.close()


def test_a_settings_file_that_cannot_be_read_is_left_where_it_is(qapp, settings_path):
    settings_path.mkdir(parents=True)  # a folder where the file should be

    w = MainWindow()

    assert w.status_label.text().startswith(
        "Status: Your saved settings could not be restored: the file could not be read ("
    )
    assert "kept as" not in w.status_label.text()
    assert w.status_label.text().endswith(". Nothing will be saved over it when the window closes")
    assert settings_path.is_dir()
    assert not (settings_path.parent / "settings.json.bad").exists()
    assert w.close()


def test_a_settings_file_that_could_not_be_read_is_not_written_over_at_close(qapp, settings_path, monkeypatch):
    content = json.dumps({"preset": {"gain": 5}})
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(content)

    def locked(path):
        raise SettingsError("the file could not be read (permission denied)")

    # Held by another program while the window opens, and let go before it closes.
    readable = settings.load
    monkeypatch.setattr(settings, "load", locked)
    w = MainWindow()
    monkeypatch.setattr(settings, "load", readable)

    assert w.status_label.text() == (
        "Status: Your saved settings could not be restored: the file could not be read (permission denied). "
        "Nothing will be saved over it when the window closes"
    )
    w.route.gain_slider.setValue(3)
    w.close()

    assert settings_path.read_text() == content


def test_a_damaged_file_that_cannot_be_set_aside_is_not_written_over_at_close(qapp, settings_path, monkeypatch):
    content = '{"preset": {"gain": "loud"}}'
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(content)

    def refuse(path):
        raise SettingsError("the file could not be renamed (access is denied)")

    monkeypatch.setattr(settings, "set_aside", refuse)
    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Your saved settings could not be restored: 'gain' must be a whole number, not the text \"loud\". "
        "Nothing will be saved over it when the window closes"
    )
    w.close()

    assert settings_path.read_text() == content
    assert not (settings_path.parent / "settings.json.bad").exists()


def test_a_damaged_file_replaces_one_kept_before(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    kept = settings_path.parent / "settings.json.bad"
    kept.write_text("kept last time")
    settings_path.write_text("{ broken")

    w = MainWindow()

    assert w.status_label.text().endswith(". It was kept as settings.json.bad")
    w.close()

    assert kept.read_text() == "{ broken"


def test_settings_from_a_newer_version_still_load(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"version": 9, "theme": "dark", "preset": {"gain": 4, "reverb": 3}}))

    w = MainWindow()

    assert w.route.gain_slider.value() == 4
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_closing_works_even_if_settings_cannot_be_saved(qapp, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    w = MainWindow(settings_path=blocker / "settings.json")

    assert w.close()

    assert w.audio_processor.pa is None


def test_closing_saves_and_lets_portaudio_go_even_if_it_cannot_be_shut_down(qapp, settings_path, monkeypatch):
    w = MainWindow()
    w.route.gain_slider.setValue(3)

    def refuse():
        raise OSError("Internal PortAudio error", -9986)

    monkeypatch.setattr(w.audio_processor.pa, "terminate", refuse)

    assert w.close()

    assert w.audio_processor.pa is None
    assert json.loads(settings_path.read_text())["preset"]["gain"] == 3


def test_closing_twice_saves_once(qapp, settings_path):
    w = MainWindow()
    w.route.gain_slider.setValue(3)
    w.close()
    saved = settings_path.read_text()

    w.route.gain_slider.setValue(9)
    w.close()

    assert settings_path.read_text() == saved


def test_settings_are_saved_when_windows_ends_the_session(qapp, settings_path):
    w = MainWindow()
    w.show()
    w.route.gain_slider.setValue(6)

    w.on_session_ending(None)

    assert json.loads(settings_path.read_text())["preset"]["gain"] == 6
    assert w.isVisible()  # the window stays open: the user may still cancel
    assert not w.closed
    w.close()


def test_the_end_of_the_session_does_not_save_over_a_file_that_could_not_be_read(qapp, settings_path, monkeypatch):
    content = json.dumps({"preset": {"gain": 5}})
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(content)

    def locked(path):
        raise SettingsError("the file could not be read (permission denied)")

    readable = settings.load
    monkeypatch.setattr(settings, "load", locked)
    w = MainWindow()
    monkeypatch.setattr(settings, "load", readable)
    w.route.gain_slider.setValue(3)

    w.on_session_ending(None)

    assert settings_path.read_text() == content
    w.close()


def test_the_window_listens_for_the_end_of_the_session_until_it_closes(qapp):
    signal = SIGNAL("commitDataRequest(QSessionManager&)")
    before = qapp.receivers(signal)

    w = MainWindow()
    assert qapp.receivers(signal) == before + 1

    w.close()
    assert qapp.receivers(signal) == before


def test_an_explicit_settings_path_is_used(qapp, tmp_path, settings_path):
    path = tmp_path / "elsewhere.json"
    w = MainWindow(settings_path=path)
    w.route.gain_slider.setValue(2)
    w.close()

    assert json.loads(path.read_text())["preset"]["gain"] == 2
    assert not settings_path.exists()


# --- routes --------------------------------------------------------------------


def keys(text: str) -> QKeySequence:
    return QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)


def two_routes(w: MainWindow) -> None:
    """The USB microphone to the speakers, and channel 2 of the MME microphone to channel 2 of the cable."""
    w.set_show_all_devices(True)
    w.add_route()
    w.route.input.restore("MME: Microphone (MME)", 1)
    w.route.output.restore("Windows WASAPI: CABLE Input (VB-Audio Virtual Cable)", 1)


def test_routes_survive_a_restart(qapp):
    w = MainWindow()
    two_routes(w)

    w = reopen(w)

    assert [w.tabs.tabText(i) for i in range(w.tabs.count())] == ["Route 1", "Route 2"]
    assert w.tabs.currentIndex() == 1
    first, second = w.routes
    assert first.input.device.currentText() == "Microphone (USB Audio) [Windows WASAPI]"
    assert first.output.device.currentText() == "Speakers (Realtek) [Windows WASAPI]"
    assert second.input.device.currentText() == "Microphone (MME) [MME]"
    assert second.input.channel.currentText() == "Ch 2"
    assert second.output.channel.currentText() == "Ch 2"
    assert len(w.audio_processor.routes) == 2
    w.close()


def test_the_settings_of_every_route_survive_a_restart(qapp):
    w = MainWindow()
    w.route.gain_slider.setValue(4)
    w.route.buffer_size_combo.setCurrentIndex(1)
    w.add_route()
    w.route.pitch_slider.setValue(-50)
    w.route.effects_checkbox.setChecked(False)
    w.route.pitch_voices_spin.setValue(6)
    w.route.set_shortcut(keys("Ctrl+Alt+2"))
    w.add_route()
    w.route.effects_checkbox.setChecked(True)
    w.route.delay_slider.setValue(250)
    w.route.buffer_size_combo.setCurrentIndex(5)
    w.tabs.setCurrentIndex(1)

    w = reopen(w)

    assert w.tabs.currentIndex() == 1
    first, second, third = w.routes
    assert first.gain_slider.value() == 4 and first.buffer_size_combo.currentData() == 256
    assert second.pitch_slider.value() == -50 and not second.effects_checkbox.isChecked()
    assert second.hotkey.sequence == keys("Ctrl+Alt+2")
    assert second.hotkey_edit.keySequence() == keys("Ctrl+Alt+2")
    assert third.delay_slider.value() == 250 and third.effects_checkbox.isChecked()
    engine = w.audio_processor
    assert engine.routes[0].effects.gain_target == pytest.approx(10 ** (4 / 20))
    assert [r.chunk_size for r in engine.routes] == [256, 256, 4096]
    assert [r.effects.pitch_num_voices for r in engine.routes] == [4, 6, 6]
    assert engine.routes[1].effects.pitch_semitones == -5.0 and not engine.routes[1].effects_enabled
    assert engine.routes[2].effects.delay_ms == 250 and engine.routes[2].effects_enabled
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_settings_from_before_there_were_routes_give_one_route(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "version": 1,
                "input_device": "Windows WASAPI: Microphone (USB Audio)",
                "output_device": "Windows WASAPI: CABLE Input (VB-Audio Virtual Cable)",
                "show_all_devices": False,
                "effects_shortcut": "Ctrl+Alt+F9",
                "preset": {"gain": 7, "pitch": -25, "effects_enabled": False, "buffer_size": 256},
            }
        )
    )

    w = MainWindow()

    assert len(w.routes) == 1
    assert w.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    assert w.route.gain_slider.value() == 7
    assert w.route.effects.pitch_semitones == -2.5
    assert not w.audio_processor.routes[0].effects_enabled
    assert w.audio_processor.routes[0].chunk_size == 256
    assert w.route.hotkey.sequence == keys("Ctrl+Alt+F9")
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_the_file_still_says_what_earlier_versions_look_for(qapp, settings_path):
    w = MainWindow()
    w.route.gain_slider.setValue(3)
    w.route.set_shortcut(keys("Ctrl+Alt+1"))
    w.add_route()
    w.route.gain_slider.setValue(-9)
    w.close()

    saved = json.loads(settings_path.read_text())

    assert saved["version"] == 2
    assert saved["input_device"] == "Windows WASAPI: Microphone (USB Audio)"
    assert saved["output_device"] == "Windows WASAPI: Speakers (Realtek)"
    assert saved["effects_shortcut"] == "Ctrl+Alt+1"
    assert saved["preset"]["gain"] == 3
    assert saved["preset"]["buffer_size"] == 1024
    assert [route["preset"]["gain"] for route in saved["routes"]] == [3, -9]
    assert [route["shortcut"] for route in saved["routes"]] == ["Ctrl+Alt+1", ""]
    assert saved["selected_route"] == 1


def test_a_device_or_channel_that_is_gone_is_named_by_its_route(qapp):
    w = MainWindow()
    two_routes(w)
    w.close()
    FakePyAudio.devices = [
        device("Microphone (MME)", MME, inputs=1, outputs=0),
        *(d for d in FakePyAudio.devices[1:] if "CABLE" not in d["name"]),
    ]

    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Stopped (the input device of route 2 and the output device of route 2 used last time was not found)"
    )
    assert len(w.routes) == 2
    assert w.routes[1].input.channel.currentText() == "All"
    w.close()


@pytest.mark.parametrize("channel", [2, 2**31, 2**63, 10**30])
def test_a_saved_channel_too_large_for_any_device_counts_as_gone(qapp, settings_path, channel):
    w = MainWindow()
    two_routes(w)
    w.close()
    saved = json.loads(settings_path.read_text())
    saved["routes"][1]["input_channel"] = channel
    settings_path.write_text(json.dumps(saved))

    w = MainWindow()

    assert w.status_label.text() == "Status: Stopped (the input device of route 2 used last time was not found)"
    assert w.routes[1].input.device.currentText() == "Microphone (MME) [MME]"
    assert w.routes[1].input.channel.currentText() == "All"
    assert w.routes[1].output.channel.currentText() == "Ch 2"
    w.close()

    # The device is listed, so it is not kept as missing: the channel is not saved again.
    assert json.loads(settings_path.read_text())["routes"][1]["input_channel"] is None


def test_a_remembered_shortcut_that_is_now_taken_names_its_route(qapp, settings_path, fake_hotkeys):
    w = MainWindow()
    w.add_route()
    w.route.set_shortcut(keys("Ctrl+Alt+2"))
    w.close()
    fake_hotkeys.taken = {(MOD_CONTROL | MOD_ALT, ord("2"))}

    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Stopped (the shortcut Ctrl+Alt+2 of route 2 is kept for the next start, "
        "but cannot be used now: another application already uses it)"
    )
    assert w.routes[1].hotkey.sequence.isEmpty()
    w.close()

    # Kept, so it is used again once the other application lets it go.
    assert json.loads(settings_path.read_text())["routes"][1]["shortcut"] == "Ctrl+Alt+2"
    fake_hotkeys.taken = set()

    w = MainWindow()

    assert w.routes[1].hotkey.sequence == keys("Ctrl+Alt+2")
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def taken_at_launch(settings_path, fake_hotkeys) -> MainWindow:
    """A window whose saved shortcut, Ctrl+Alt+2, another application holds when it opens."""
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"shortcut": "Ctrl+Alt+2"}]}))
    fake_hotkeys.taken = {(MOD_CONTROL | MOD_ALT, ord("2"))}
    return MainWindow()


def test_remove_forgets_a_shortcut_kept_from_the_settings(qapp, settings_path, fake_hotkeys):
    w = taken_at_launch(settings_path, fake_hotkeys)
    assert w.route.remove_shortcut_button.isEnabled()
    assert "Ctrl+Alt+2" in w.route.hotkey_edit.toolTip()

    w.route.remove_shortcut_button.click()

    assert w.status_label.text() == "Status: Shortcut removed"
    assert not w.route.remove_shortcut_button.isEnabled()
    assert w.route.hotkey_edit.toolTip() == ""
    w.close()

    assert json.loads(settings_path.read_text())["routes"][0]["shortcut"] == ""


def test_a_shortcut_set_in_place_of_one_kept_from_the_settings_is_saved(qapp, settings_path, fake_hotkeys):
    w = taken_at_launch(settings_path, fake_hotkeys)

    w.route.set_shortcut(keys("Ctrl+Alt+3"))

    assert w.route.kept_shortcut == ""
    w.close()
    assert json.loads(settings_path.read_text())["routes"][0]["shortcut"] == "Ctrl+Alt+3"


def test_a_saved_shortcut_that_another_route_has_is_not_kept(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"shortcut": "Ctrl+Alt+1"}, {"shortcut": "Ctrl+Alt+1"}]}))

    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Stopped (the shortcut Ctrl+Alt+1 of route 2 cannot be used: route 1 already uses it)"
    )
    assert not w.routes[1].remove_shortcut_button.isEnabled()
    w.close()

    assert [route["shortcut"] for route in json.loads(settings_path.read_text())["routes"]] == ["Ctrl+Alt+1", ""]


def test_a_saved_shortcut_that_another_route_keeps_is_not_kept_twice(qapp, settings_path, fake_hotkeys):
    # Kept for both, it would clash at every start, and both would keep it again.
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"shortcut": "Ctrl+Alt+2"}, {"shortcut": "Ctrl+Alt+2"}]}))
    fake_hotkeys.taken = {(MOD_CONTROL | MOD_ALT, ord("2"))}

    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Stopped (the shortcut Ctrl+Alt+2 of route 1 is kept for the next start, "
        "but cannot be used now: another application already uses it; "
        "the shortcut Ctrl+Alt+2 of route 2 cannot be used: route 1 already keeps it)"
    )
    assert w.routes[0].kept_shortcut == "Ctrl+Alt+2"
    assert w.routes[1].kept_shortcut == ""
    assert not w.routes[1].remove_shortcut_button.isEnabled()
    w.close()

    assert [route["shortcut"] for route in json.loads(settings_path.read_text())["routes"]] == ["Ctrl+Alt+2", ""]


def test_a_kept_shortcut_that_another_route_takes_is_not_saved_again(qapp, settings_path, fake_hotkeys):
    w = taken_at_launch(settings_path, fake_hotkeys)
    w.add_route()
    fake_hotkeys.taken = set()  # the other application let it go

    w.routes[1].set_shortcut(keys("Ctrl+Alt+2"))
    w.close()

    # Saved for both, route 1 would take it back at the next start.
    assert [route["shortcut"] for route in json.loads(settings_path.read_text())["routes"]] == ["", "Ctrl+Alt+2"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"routes": []}, '"routes" is empty'),
        ({"routes": "all"}, '"routes" is not a list'),
        ({"routes": [5]}, "route 1 is not a JSON object"),
        ({"routes": None}, '"routes" is not a list'),
        ({"routes": [{"input_channel": "left"}]}, 'the "input_channel" of route 1 is not a channel number'),
        ({"routes": [{"output_channel": -1}]}, 'the "output_channel" of route 1 is not a channel number'),
        ({"routes": [{"output_channel": True}]}, 'the "output_channel" of route 1 is not a channel number'),
        ({"routes": [{"shortcut": 5}]}, 'the "shortcut" of route 1 is not text'),
        ({"routes": [{}, {"shortcut": ["Ctrl", "E"]}]}, 'the "shortcut" of route 2 is not text'),
        ({"routes": [{}, {}, {"shortcut": False}]}, 'the "shortcut" of route 3 is not text'),
        ({"routes": [{"preset": None}]}, 'the "preset" of route 1 is not a JSON object'),
        ({"routes": [{}] * 65}, '"routes" holds 65 routes, more than the 64 this version opens'),
    ],
)
def test_routes_that_make_no_sense_are_reported_and_nothing_is_applied(qapp, settings_path, change, reason):
    saved = {"show_all_devices": True, "preset": {"gain": 5}, "routes": [{"preset": {"gain": 5}}], **change}
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps(saved))

    w = MainWindow()

    assert w.status_label.text() == (
        f"Status: Your saved settings could not be restored: the file is damaged: {reason}. "
        "It was kept as settings.json.bad"
    )
    assert w.route.hotkey.backend.registered == {}
    assert w.route.gain_slider.value() == 0
    assert not w.show_all_devices
    assert len(w.routes) == 1
    w.close()


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"routes": [{"shortcut": 5}]}, 'the "shortcut" of route 1 is not text'),
        ({"routes": [{}, {"shortcut": {"key": "E"}}]}, 'the "shortcut" of route 2 is not text'),
        ({"effects_shortcut": True}, '"effects_shortcut" is not text'),
        ({"preset": "gain"}, '"preset" is not a JSON object'),
        ({"routes": [{"name": 5}]}, 'the "name" of route 1 is not text'),
        ({"routes": [{}, {"preset": [1, 2]}]}, 'the "preset" of route 2 is not a JSON object'),
        ({"routes": [{}] * 65}, '"routes" holds 65 routes, more than the 64 this version opens'),
    ],
)
def test_settings_routes_names_what_is_wrong_and_where(data, reason):
    with pytest.raises(DamagedSettings) as refused:
        settings.routes(data)
    assert str(refused.value) == f"the file is damaged: {reason}"


def test_as_many_routes_as_add_route_allows_are_read():
    assert len(settings.routes({"routes": [{}] * settings.MOST_ROUTES})) == settings.MOST_ROUTES


def test_a_shortcut_may_be_left_out_or_null():
    found = settings.routes({"routes": [{}, {"shortcut": None}, {"shortcut": "Ctrl+Alt+1"}]})
    assert [route["shortcut"] for route in found] == [None, None, "Ctrl+Alt+1"]
    assert settings.routes({"effects_shortcut": None})[0]["shortcut"] is None


def test_a_null_shortcut_restores_the_route_without_one(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"shortcut": None, "preset": {"gain": 5}}]}))

    w = MainWindow()

    assert w.status_label.text() == "Status: Stopped"
    assert w.route.gain_slider.value() == 5
    assert w.route.hotkey.sequence.isEmpty()
    w.close()


def test_a_saved_shortcut_this_version_cannot_read_is_mentioned(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"shortcut": "Ctrl+Nonsense", "preset": {"gain": 5}}]}))

    w = MainWindow()

    assert w.status_label.text().startswith(
        "Status: Stopped (the shortcut Ctrl+Nonsense is kept for the next start, but cannot be used now: "
    )
    assert w.route.gain_slider.value() == 5
    assert w.route.hotkey.sequence.isEmpty()
    w.close()

    # A newer version may know it: it is saved as it was written.
    assert json.loads(settings_path.read_text())["routes"][0]["shortcut"] == "Ctrl+Nonsense"


def test_a_wrong_value_on_any_route_refuses_the_whole_file(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"preset": {"gain": 5}}, {"preset": {"gain": "loud"}}]}))

    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Your saved settings could not be restored: "
        "route 2: 'gain' must be a whole number, not the text \"loud\". "
        "It was kept as settings.json.bad"
    )
    assert len(w.routes) == 1
    assert w.route.gain_slider.value() == 0
    w.close()

    kept = json.loads((settings_path.parent / "settings.json.bad").read_text())
    assert [route["preset"]["gain"] for route in kept["routes"]] == [5, "loud"]


def test_a_value_out_of_range_is_fitted_and_its_route_is_named(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{}, {"preset": {"gain": 500}}], "selected_route": 7}))

    w = MainWindow()

    assert w.status_label.text() == "Status: Stopped (route 2: 'gain' was changed from 500 to 100 to fit its range)"
    assert w.tabs.currentIndex() == 0
    assert w.audio_processor.routes[1].effects.gain_target == pytest.approx(10 ** (100 / 20))
    w.close()
