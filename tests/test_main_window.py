"""The main window: device lists, controls, presets, and start/stop."""

import gc
import json
import time
import weakref

import pyaudio
import pytest
from PySide6.QtWidgets import QFileDialog, QTabBar

from openvchange import presets
from openvchange.__main__ import RECONNECT_ATTEMPTS, RECONNECT_MS, MainWindow
from openvchange.audio import Levels
from tests.fakes import DEFAULT_DEVICES, MME, WASAPI, FakePyAudio, device
from tests.helpers import sine, to_pcm


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.close()


def combo_items(combo) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count())]


# A preset saved by an earlier version: no "effects_enabled" key, values in slider units.
LEGACY_PRESET = {
    "gain": 5,
    "bass": 0,
    "treble": 0,
    "pitch": -23,
    "delay": 586,
    "high_pass_enabled": False,
    "high_pass_freq": 80,
    "low_pass_enabled": False,
    "low_pass_freq": 16000,
    "expander_enabled": False,
    "expander_threshold": 1,
    "expander_ratio": 20,
    "expander_attack": 5,
    "expander_release": 100,
    "compressor_enabled": True,
    "compressor_threshold": -10,
    "compressor_ratio": 114,
    "compressor_attack": 27,
    "compressor_release": 229,
    "compressor_makeup": 1,
    "deesser_enabled": True,
    "deesser_threshold": -2,
    "deesser_reduction": 12,
    "buffer_size": 4096,
    "pitch_voices": 6,
}


# --- devices -------------------------------------------------------------------


def test_device_lists_show_only_wasapi_devices_by_default(window):
    assert combo_items(window.route.input.device) == ["Microphone (USB Audio)"]
    assert combo_items(window.route.output.device) == ["Speakers (Realtek)", "CABLE Input (VB-Audio Virtual Cable)"]


def test_show_all_devices_lists_every_host_api_and_names_it(window):
    window.route.show_all_devices_checkbox.setChecked(True)
    assert combo_items(window.route.input.device) == [
        "Microphone (MME) [MME]",
        "Microphone (USB Audio) [Windows WASAPI]",
    ]
    assert len(combo_items(window.route.output.device)) == 3


def test_without_wasapi_the_lists_show_every_device(qapp, fake_pyaudio):
    # macOS has Core Audio alone: nothing is left out, so nothing needs telling apart.
    fake_pyaudio.host_apis = [{"index": 0, "name": "Core Audio"}]
    fake_pyaudio.devices = [
        device("MacBook Pro Microphone", 0, inputs=1, outputs=0),
        device("MacBook Pro Speakers", 0, inputs=0, outputs=2),
        device("BlackHole 2ch", 0, inputs=2, outputs=2),
    ]
    w = MainWindow()

    assert combo_items(w.route.input.device) == ["MacBook Pro Microphone", "BlackHole 2ch"]
    assert combo_items(w.route.output.device) == ["MacBook Pro Speakers", "BlackHole 2ch"]
    w.close()


def test_changing_the_filter_keeps_the_selected_device(window):
    window.route.output.device.setCurrentIndex(1)
    assert window.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"

    window.route.show_all_devices_checkbox.setChecked(True)
    assert window.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable) [Windows WASAPI]"
    assert window.route.output.device.currentData() == 4

    window.route.show_all_devices_checkbox.setChecked(False)
    assert window.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    assert window.status_label.text() == "Status: Stopped"  # nothing changed, so nothing is said


def test_hiding_the_other_host_apis_says_which_selected_device_went(window):
    window.route.show_all_devices_checkbox.setChecked(True)
    window.route.input.device.setCurrentIndex(0)
    assert window.route.input.device.currentText() == "Microphone (MME) [MME]"

    window.route.show_all_devices_checkbox.setChecked(False)

    assert window.route.input.device.currentText() == "Microphone (USB Audio)"
    assert window.status_label.text() == (
        'Status: Fewer devices are listed now (the input device, "Microphone (MME) [MME]", '
        'is not listed any more: "Microphone (USB Audio)" is selected in its place)'
    )


def test_the_window_uses_the_instance_the_engine_uses(window):
    assert len(FakePyAudio.instances) == 1
    window.route.show_all_devices_checkbox.setChecked(True)
    window.on_start()
    window.on_stop()
    assert len(FakePyAudio.instances) == 1


def plug_in_headset() -> None:
    """A headset appears, listed ahead of the devices that were already there."""
    FakePyAudio.devices = [
        device("Headset Microphone", WASAPI, inputs=1, outputs=0),
        device("Headset Earphone", WASAPI, inputs=0, outputs=2),
        *FakePyAudio.devices,
    ]


def test_a_device_plugged_in_later_is_not_listed_until_refresh(window):
    plug_in_headset()
    window.route.show_all_devices_checkbox.setChecked(True)
    window.route.show_all_devices_checkbox.setChecked(False)
    assert combo_items(window.route.input.device) == ["Microphone (USB Audio)"]


def test_refresh_finds_a_device_plugged_in_later(window):
    plug_in_headset()

    window.route.refresh_devices_button.click()

    assert combo_items(window.route.input.device) == ["Headset Microphone", "Microphone (USB Audio)"]
    assert combo_items(window.route.output.device) == [
        "Headset Earphone",
        "Speakers (Realtek)",
        "CABLE Input (VB-Audio Virtual Cable)",
    ]
    assert window.status_label.text() == "Status: Found 2 input and 3 output devices"


def test_refresh_keeps_the_selection_even_though_its_index_moved(window):
    window.route.output.device.setCurrentIndex(1)
    assert window.route.output.device.currentData() == 4
    plug_in_headset()

    window.route.refresh_devices_button.click()

    assert window.route.input.device.currentText() == "Microphone (USB Audio)"
    assert window.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    assert window.route.output.device.currentData() == 6


def test_start_after_refresh_opens_the_device_that_is_shown(window):
    window.route.output.device.setCurrentIndex(1)
    plug_in_headset()
    window.route.refresh_devices_button.click()

    window.on_start()

    engine = window.audio_processor
    stream = engine.pa.streams[0]
    assert engine.pa.get_device_info_by_index(stream.kwargs["input_device_index"])["name"] == "Microphone (USB Audio)"
    assert engine.pa.get_device_info_by_index(stream.kwargs["output_device_index"])["name"] == (
        "CABLE Input (VB-Audio Virtual Cable)"
    )


def test_refresh_falls_back_to_the_first_device_when_the_selected_one_is_gone(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = [d for d in FakePyAudio.devices if "CABLE" not in d["name"]]

    window.route.refresh_devices_button.click()

    assert combo_items(window.route.output.device) == ["Speakers (Realtek)"]
    assert window.route.output.device.currentText() == "Speakers (Realtek)"
    # The route now plays somewhere else, so the status line says so.
    assert window.status_label.text() == (
        'Status: Found 1 input and 1 output devices (the output device, "CABLE Input (VB-Audio Virtual Cable)", '
        'is not listed any more: "Speakers (Realtek)" is selected in its place)'
    )


def test_refresh_says_when_no_device_is_left_for_a_route(window):
    FakePyAudio.devices = [d for d in FakePyAudio.devices if d["maxOutputChannels"] == 0]

    window.route.refresh_devices_button.click()

    assert combo_items(window.route.output.device) == []
    assert window.status_label.text() == (
        'Status: Found 1 input and 0 output devices (the output device, "Speakers (Realtek)", '
        "is not listed any more: no other output device was found)"
    )


def test_a_refresh_that_cannot_look_for_devices_says_why_and_the_next_one_recovers(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    window.route.refresh_devices_button.click()

    assert combo_items(window.route.input.device) == []
    assert combo_items(window.route.output.device) == []
    assert window.status_label.text() == (
        "Status: Found 0 input and 0 output devices (no devices could be listed: PortAudio could not be started "
        '(Unanticipated host error); the input device, "Microphone (USB Audio)", is not listed any more: '
        'no other input device was found; the output device, "CABLE Input (VB-Audio Virtual Cable)", '
        "is not listed any more: no other output device was found)"
    )

    window.on_start()

    assert not window.audio_processor.running
    assert window.status_label.text() == (
        "Status: No devices could be listed: PortAudio could not be started (Unanticipated host error). "
        "Press Refresh to try again"
    )

    FakePyAudio.init_error = None
    window.route.refresh_devices_button.click()

    assert window.route.input.device.currentText() == "Microphone (USB Audio)"
    assert window.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    assert window.status_label.text() == (
        'Status: Found 1 input and 2 output devices (the input device, "Microphone (USB Audio)", is back and '
        'selected again; the output device, "CABLE Input (VB-Audio Virtual Cable)", is back and selected again)'
    )


NO_PORTAUDIO = (
    "Status: No devices could be listed: PortAudio could not be started (Unanticipated host error). "
    "Press Refresh to try again"
)


def test_portaudio_that_cannot_be_started_at_launch_still_opens_the_window_and_says_why(qapp):
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    w = MainWindow()

    assert w.audio_processor.pa is None
    assert combo_items(w.route.input.device) == []
    assert combo_items(w.route.output.device) == []
    assert w.status_label.text() == NO_PORTAUDIO

    w.status_label.setText("Status: Stopped")  # so that Start has to give the reason itself
    w.on_start()

    assert not w.audio_processor.running
    assert w.status_label.text() == NO_PORTAUDIO
    w.close()


def test_after_portaudio_failed_at_launch_refresh_selects_the_saved_devices_again(qapp):
    w = MainWindow()
    w.route.output.device.setCurrentIndex(1)
    w.close()
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    w = MainWindow()

    # Nothing could look for the saved devices, so they are not called missing: the reason says it all.
    assert w.status_label.text() == NO_PORTAUDIO

    FakePyAudio.init_error = None
    w.route.refresh_devices_button.click()

    assert w.route.input.device.currentText() == "Microphone (USB Audio)"
    assert w.route.output.device.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    assert w.status_label.text() == (
        'Status: Found 1 input and 2 output devices (the input device, "Microphone (USB Audio)", is back and '
        'selected again; the output device, "CABLE Input (VB-Audio Virtual Cable)", is back and selected again)'
    )
    w.on_start()
    assert w.audio_processor.running
    w.close()


def test_after_portaudio_failed_at_launch_other_restore_notes_follow_the_reason(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"preset": {"gain": 500}}]}))
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    w = MainWindow()

    assert w.status_label.text() == f"{NO_PORTAUDIO}. 'gain' was changed from 500 to 100 to fit its range"
    w.close()


def test_closing_while_portaudio_could_not_be_started_keeps_the_saved_devices(qapp, settings_path):
    w = MainWindow()
    w.route.output.device.setCurrentIndex(1)
    w.close()
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    w = MainWindow()
    w.close()

    route = json.loads(settings_path.read_text())["routes"][0]
    assert route["input_device"] == "Windows WASAPI: Microphone (USB Audio)"
    assert route["output_device"] == "Windows WASAPI: CABLE Input (VB-Audio Virtual Cable)"


def test_devices_cannot_be_changed_or_refreshed_while_running(window):
    window.on_start()
    assert not window.route.refresh_devices_button.isEnabled()
    assert not window.route.show_all_devices_checkbox.isEnabled()

    window.on_stop()
    assert window.route.refresh_devices_button.isEnabled()
    assert window.route.show_all_devices_checkbox.isEnabled()


def test_device_lists_fall_back_to_everything_without_wasapi(qapp):
    FakePyAudio.host_apis = [{"index": 0, "name": "ALSA"}]
    FakePyAudio.devices = [device("Mic", 0, inputs=1, outputs=0), device("Out", 0, inputs=0, outputs=2)]
    w = MainWindow()
    assert combo_items(w.route.input.device) == ["Mic"]
    assert combo_items(w.route.output.device) == ["Out"]
    w.close()


def test_device_entries_carry_the_portaudio_index(window):
    assert window.route.input.device.currentData() == 2
    assert window.route.output.device.itemData(1) == 4


# --- controls ------------------------------------------------------------------


def test_sliders_drive_the_engine(window):
    engine = window.audio_processor.effects

    window.route.gain_slider.setValue(6)
    window.route.bass_slider.setValue(-4)
    window.route.treble_slider.setValue(3)
    window.route.pitch_slider.setValue(-25)
    window.route.delay_slider.setValue(120)
    window.route.hp_checkbox.setChecked(True)
    window.route.hp_slider.setValue(150)
    window.route.lp_checkbox.setChecked(True)
    window.route.lp_slider.setValue(9000)

    assert engine.gain_target == pytest.approx(10 ** (6 / 20))
    assert engine.bass_gain == -4
    assert engine.treble_gain == 3
    assert engine.pitch_semitones == pytest.approx(-2.5)
    assert engine.delay_ms == 120
    assert engine.high_pass_enabled and engine.low_cut == 150
    assert engine.low_pass_enabled and engine.high_cut == 9000
    assert window.route.pitch_label.text() == "-2.5 st"


def test_dynamics_controls_drive_the_engine(window):
    engine = window.audio_processor.effects

    window.route.expander_checkbox.setChecked(True)
    window.route.expander_threshold_slider.setValue(5)
    window.route.expander_ratio_slider.setValue(45)
    window.route.compressor_checkbox.setChecked(True)
    window.route.compressor_threshold_slider.setValue(-24)
    window.route.compressor_ratio_slider.setValue(80)
    window.route.compressor_makeup_slider.setValue(6)
    window.route.deesser_checkbox.setChecked(True)
    window.route.deesser_threshold_slider.setValue(-30)
    window.route.deesser_reduction_slider.setValue(9)

    assert engine.expander_enabled
    assert engine.expander_threshold == pytest.approx(0.05)
    assert engine.expander_ratio == pytest.approx(4.5)
    assert engine.compressor_enabled
    assert engine.compressor_threshold_db == -24
    assert engine.compressor_ratio == pytest.approx(8.0)
    assert engine.compressor_makeup_db == 6
    assert engine.deesser_enabled
    assert engine.deesser_threshold_db == -30
    assert engine.deesser_reduction_db == 9


def test_effect_sliders_are_disabled_until_their_effect_is_enabled(window):
    assert not window.route.hp_slider.isEnabled()
    assert not window.route.compressor_ratio_slider.isEnabled()
    window.route.hp_checkbox.setChecked(True)
    window.route.compressor_checkbox.setChecked(True)
    assert window.route.hp_slider.isEnabled()
    assert window.route.compressor_ratio_slider.isEnabled()


def test_effects_checkbox_bypasses_the_chain(window):
    window.route.effects_checkbox.setChecked(False)
    assert not window.audio_processor.routes[0].effects_enabled
    assert window.route.effects_checkbox.text() == "Enable Effects"


def test_reset_restores_every_default(window):
    defaults = window.route.get_preset()
    window.route.apply_preset(LEGACY_PRESET)
    window.route.effects_checkbox.setChecked(False)
    assert window.route.get_preset() != defaults

    window.on_reset_defaults()

    assert window.route.get_preset() == defaults
    assert window.audio_processor.routes[0].effects_enabled
    assert window.status_label.text() == "Status: Settings reset to defaults"


def test_reset_while_running_says_the_stream_settings_wait_for_the_next_start(window):
    window.route.buffer_size_combo.setCurrentIndex(1)
    window.on_start()

    window.on_reset_defaults()

    assert window.route.buffer_size_combo.currentData() == 1024
    assert window.audio_processor.routes[0].chunk_size == 256
    assert window.status_label.text() == (
        "Status: Settings reset to defaults (buffer size and pitch voices take effect at the next start)"
    )


# --- presets -------------------------------------------------------------------


def test_preset_round_trip(window):
    window.route.apply_preset(LEGACY_PRESET)
    saved = window.route.get_preset()

    window.on_reset_defaults()
    window.route.apply_preset(saved)

    assert window.route.get_preset() == saved


def test_legacy_preset_loads_and_reaches_the_engine(window):
    window.route.apply_preset(LEGACY_PRESET)
    engine = window.audio_processor.effects

    assert {k: v for k, v in window.route.get_preset().items() if k in LEGACY_PRESET} == LEGACY_PRESET
    assert window.route.effects_checkbox.isChecked()
    assert engine.pitch_semitones == pytest.approx(-2.3)
    assert engine.delay_ms == 586
    assert engine.compressor_ratio == pytest.approx(11.4)
    assert engine.deesser_enabled
    assert window.audio_processor.routes[0].chunk_size == 4096
    assert engine.pitch_num_voices == 6


def test_partial_preset_changes_only_what_it_names(window):
    window.route.gain_slider.setValue(7)
    window.route.apply_preset({"pitch": 40})
    assert window.route.gain_slider.value() == 7
    assert window.route.pitch_slider.value() == 40


def test_save_and_load_preset_files(window, tmp_path, monkeypatch):
    path = tmp_path / "voice.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))

    window.route.apply_preset(LEGACY_PRESET)
    window.on_save_preset()
    assert json.loads(path.read_text()) == window.route.get_preset()
    assert window.status_label.text() == "Status: Preset saved"

    window.on_reset_defaults()
    window.on_load_preset()
    assert window.route.pitch_slider.value() == -23
    assert window.status_label.text() == "Status: Preset loaded"


def load_text(window, tmp_path, monkeypatch, text: str) -> str:
    """Load a preset file with the given content and return the status line."""
    path = tmp_path / "preset.json"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    window.on_load_preset()
    return window.status_label.text()


def test_loading_a_file_that_is_not_json_reports_failure(window, tmp_path, monkeypatch):
    status = load_text(window, tmp_path, monkeypatch, '{\n  "gain": 3,\n  not json')
    assert status == "Status: Could not load preset: the file is not valid JSON (line 3)"


def test_loading_a_file_too_large_to_be_a_preset_applies_nothing(window, tmp_path, monkeypatch):
    text = json.dumps({"gain": 7, "padding": "x" * presets.LARGEST_FILE})

    status = load_text(window, tmp_path, monkeypatch, text)

    assert status == "Status: Could not load preset: the file is too large to be a preset"
    assert window.route.gain_slider.value() == 0


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("[1, 2, 3]", "the file does not contain a preset"),
        ('"gain"', "the file does not contain a preset"),
        ('{"gain": "loud"}', "'gain' must be a whole number, not the text \"loud\""),
        ('{"gain": 2.5}', "'gain' must be a whole number, not 2.5"),
        ('{"gain": true}', "'gain' must be a whole number, not true"),
        ('{"gain": null}', "'gain' must be a whole number, not empty"),
        ('{"pitch": [1]}', "'pitch' must be a whole number, not a list"),
        ('{"buffer_size": "big"}', "'buffer_size' must be a whole number, not the text \"big\""),
        ('{"compressor_enabled": 1}', "'compressor_enabled' must be true or false, not 1"),
        ('{"effects_enabled": "yes"}', "'effects_enabled' must be true or false, not the text \"yes\""),
    ],
)
def test_preset_with_a_wrong_value_is_refused_and_nothing_is_applied(window, tmp_path, monkeypatch, text, problem):
    before = window.route.get_preset()
    # A valid setting alongside the bad one must not be applied either.
    text = text if not text.startswith("{") else '{"treble": 9, ' + text[1:]

    status = load_text(window, tmp_path, monkeypatch, text)

    assert status == f"Status: Could not load preset: {problem}"
    assert window.route.get_preset() == before


def test_out_of_range_values_are_brought_into_range_and_mentioned(window, tmp_path, monkeypatch):
    status = load_text(window, tmp_path, monkeypatch, '{"gain": 500, "pitch": -999, "treble": 4}')

    assert window.route.gain_slider.value() == 100
    assert window.route.pitch_slider.value() == -120
    assert window.route.treble_slider.value() == 4
    assert status == (
        "Status: Preset loaded ('gain' was changed from 500 to 100 to fit its range; "
        "'pitch' was changed from -999 to -120 to fit its range)"
    )


def test_unknown_buffer_size_is_left_unchanged_and_mentioned(window, tmp_path, monkeypatch):
    status = load_text(window, tmp_path, monkeypatch, '{"buffer_size": 1000, "gain": 2}')

    assert window.route.buffer_size_combo.currentData() == 1024
    assert window.route.gain_slider.value() == 2
    assert "'buffer_size' was left unchanged: 1000 is not one of 128, 256, 512, 1024, 2048, 4096" in status


def test_whole_numbers_written_as_decimals_are_accepted(window, tmp_path, monkeypatch):
    status = load_text(window, tmp_path, monkeypatch, '{"gain": 6.0}')
    assert status == "Status: Preset loaded"
    assert window.route.gain_slider.value() == 6


def test_settings_from_a_newer_version_are_ignored(window, tmp_path, monkeypatch):
    status = load_text(window, tmp_path, monkeypatch, '{"gain": 3, "reverb_size": 40, "future": {"a": 1}}')
    assert status == "Status: Preset loaded"
    assert window.route.gain_slider.value() == 3


def test_loading_a_missing_file_reports_failure(window, tmp_path, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(tmp_path / "gone.json"), ""))
    window.on_load_preset()
    assert window.status_label.text() == (
        "Status: Could not load preset: the file could not be read (no such file or directory)"
    )


def test_saving_to_a_place_that_cannot_be_written_reports_failure(window, tmp_path, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "missing" / "p.json"), ""))
    window.on_save_preset()
    assert window.status_label.text() == (
        "Status: Could not save preset: the file could not be written (no such file or directory)"
    )


def test_preset_loaded_while_running_does_not_touch_the_running_stream(window, tmp_path, monkeypatch):
    window.on_start()
    engine = window.audio_processor
    voices_before = engine.effects.pitch_read_pos

    status = load_text(window, tmp_path, monkeypatch, json.dumps(LEGACY_PRESET))

    # The controls show what the preset asks for...
    assert window.route.buffer_size_combo.currentData() == 4096
    assert window.route.pitch_voices_spin.value() == 6
    # ...but the running engine keeps what it started with.
    assert engine.routes[0].chunk_size == 1024
    assert engine.effects.pitch_num_voices == 4
    assert engine.effects.pitch_read_pos is voices_before
    assert status == "Status: Preset loaded (buffer size and pitch voices take effect at the next start)"
    # Everything else applies at once.
    assert engine.effects.pitch_semitones == pytest.approx(-2.3)


def test_stream_settings_from_a_preset_take_effect_at_the_next_start(window, tmp_path, monkeypatch):
    window.on_start()
    load_text(window, tmp_path, monkeypatch, json.dumps(LEGACY_PRESET))

    window.on_stop()
    assert window.audio_processor.routes[0].chunk_size == 4096
    assert window.route.effects.pitch_num_voices == 6

    window.on_start()
    assert window.audio_processor.pa.streams[-1].kwargs["frames_per_buffer"] == 4096
    assert len(window.route.effects.pitch_read_pos) == 6


def test_preset_loaded_while_running_says_nothing_if_stream_settings_are_unchanged(window, tmp_path, monkeypatch):
    window.on_start()
    status = load_text(window, tmp_path, monkeypatch, '{"gain": 4, "buffer_size": 1024, "pitch_voices": 4}')
    assert status == "Status: Preset loaded"


@pytest.mark.parametrize("typed", ["voice", "v1.2"])
def test_a_preset_saved_without_the_extension_gets_it(window, tmp_path, monkeypatch, typed):
    # Qt's own dialog, on Linux, gives the name as typed. Load Preset lists only *.json.
    folder = tmp_path / "shared"
    folder.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(folder / typed), ""))

    window.on_save_preset()

    assert [path.name for path in folder.iterdir()] == [f"{typed}.json"]
    assert json.loads((folder / f"{typed}.json").read_text()) == window.route.get_preset()
    assert window.status_label.text() == f"Status: Preset saved as {typed}.json"


def test_the_extension_never_leads_to_a_file_being_replaced_unasked(window, tmp_path, monkeypatch):
    # The dialog asked about "voice", which is not there, and not about "voice.json", which is.
    path = tmp_path / "voice.json"
    path.write_text("the preset that was there")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "voice"), ""))
    asked = []
    monkeypatch.setattr(window, "confirm", lambda title, question: asked.append(question) or False)

    window.on_save_preset()

    assert asked == ['Replace the file "voice.json"?']
    assert path.read_text() == "the preset that was there"
    assert window.status_label.text() == "Status: Stopped"

    monkeypatch.setattr(window, "confirm", lambda title, question: True)
    window.on_save_preset()

    assert json.loads(path.read_text()) == window.route.get_preset()


def test_cancelling_a_preset_dialog_changes_nothing(window, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    window.on_load_preset()
    window.on_save_preset()
    assert window.status_label.text() == "Status: Stopped"


# --- start and stop ------------------------------------------------------------


def test_start_and_stop_lock_and_unlock_the_stream_settings(window):
    window.on_start()

    assert window.audio_processor.running
    assert window.status_label.text() == "Status: Running"
    assert not window.start_button.isEnabled()
    assert window.stop_button.isEnabled()
    for widget in (window.route.input.device, window.route.output.device, window.route.buffer_size_combo, window.route.pitch_voices_spin):
        assert not widget.isEnabled()

    window.on_stop()

    assert not window.audio_processor.running
    assert window.status_label.text() == "Status: Stopped"
    assert window.start_button.isEnabled()
    assert not window.stop_button.isEnabled()
    for widget in (window.route.input.device, window.route.output.device, window.route.buffer_size_combo, window.route.pitch_voices_spin):
        assert widget.isEnabled()


def test_start_uses_the_selected_devices(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    stream = window.audio_processor.pa.streams[0]
    assert stream.kwargs["input_device_index"] == 2
    assert stream.kwargs["output_device_index"] == 4
    window.on_stop()


def test_start_without_devices_says_none_were_found(qapp):
    FakePyAudio.devices = []
    w = MainWindow()
    w.on_start()
    assert w.status_label.text() == (
        "Status: No input or output device was found. Connect one and press Refresh, or tick Show all devices"
    )
    assert not w.audio_processor.running
    w.close()


def test_start_without_an_output_says_which_kind_is_missing(qapp):
    FakePyAudio.devices = [device("Mic", WASAPI, inputs=1, outputs=0)]
    w = MainWindow()
    w.route.show_all_devices_checkbox.setChecked(True)

    w.on_start()

    assert w.status_label.text() == "Status: No output device was found. Connect one and press Refresh"
    assert not w.audio_processor.running
    w.close()


def test_failed_start_is_shown_and_leaves_the_window_ready_to_retry(window):
    FakePyAudio.open_error = OSError(-9996, "Invalid input device (no default output device)")

    window.on_start()

    assert window.status_label.text() == (
        "Status: Could not start audio: Invalid input device (no default output device)"
    )
    assert not window.audio_processor.running
    assert window.start_button.isEnabled()
    assert not window.stop_button.isEnabled()
    assert window.route.input.device.isEnabled()

    FakePyAudio.open_error = None
    window.on_start()
    assert window.status_label.text() == "Status: Running"


def test_processing_failure_stops_the_stream_and_is_shown(window):
    window.on_start()
    stream = window.audio_processor.pa.streams[0]

    def broken(data):
        raise RuntimeError("filter blew up")

    window.audio_processor.effects.process = broken
    out = stream.feed(b"\x01\x02" * 1024)

    assert out == b"\x00" * 2048
    assert window.status_label.text() == "Status: Stopped after an audio error: filter blew up"
    assert not window.audio_processor.running
    assert stream.closed
    assert window.start_button.isEnabled()
    assert not window.stop_button.isEnabled()


LOST = "Microphone (USB Audio) and Speakers (Realtek)"
CABLE = "CABLE Input (VB-Audio Virtual Cable)"
HEADSET = device("Headset Microphone", WASAPI, inputs=1, outputs=0)


def lose_device(window):
    """Leave the first stream as PortAudio leaves one whose device was unplugged, and let the window look."""
    window.audio_processor.streams[0].started = False
    window.watch_streams()


def without(name):
    return [d for d in DEFAULT_DEVICES if d["name"] != name]


def devices_of(window):
    """The input and output device of the one stream that runs, by name."""
    (stream,) = window.audio_processor.streams
    info = window.audio_processor.pa.get_device_info_by_index
    return info(stream.kwargs["input_device_index"])["name"], info(stream.kwargs["output_device_index"])["name"]


def test_a_device_that_goes_away_while_running_is_waited_for(qapp, window):
    window.stream_watch.setInterval(1)
    window.on_start()
    assert window.stream_watch.isActive()
    stream = window.audio_processor.pa.streams[0]

    stream.started = False  # as PortAudio leaves a stream whose device was unplugged
    deadline = time.monotonic() + 5.0
    while not window.reconnect_timer.isActive() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)

    assert window.status_label.text() == f"Status: {LOST} stopped responding. Trying to reconnect; press Stop to give up"
    assert not window.audio_processor.running
    assert stream.closed
    assert window.reconnect_timer.isActive()
    assert not window.stream_watch.isActive()
    # Still in use: Stop gives up, and nothing can be rewired meanwhile.
    assert not window.start_button.isEnabled()
    assert window.stop_button.isEnabled()
    assert not window.route.input.device.isEnabled()


def test_audio_starts_again_on_the_same_devices_once_they_are_back(window):
    window.on_start()
    lose_device(window)

    window.try_reconnect()

    assert window.audio_processor.running
    assert devices_of(window) == ("Microphone (USB Audio)", "Speakers (Realtek)")
    assert window.status_label.text() == f"Status: Running again after {LOST} stopped responding"
    assert not window.reconnect_timer.isActive()
    assert window.stream_watch.isActive()
    assert window.stop_button.isEnabled()
    assert not window.route.input.device.isEnabled()


def test_nothing_starts_until_the_device_that_went_away_is_listed_again(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)

    window.try_reconnect()

    assert not window.audio_processor.running
    assert window.reconnect_timer.isActive()
    assert window.status_label.text() == f'Status: Waiting for "{CABLE}" to come back; press Stop to give up'
    assert not window.route.output.device.isEnabled()

    # Back, at another place in the list, as after any refresh.
    FakePyAudio.devices = [device("Headset", WASAPI, inputs=1, outputs=2), *DEFAULT_DEVICES]
    window.try_reconnect()

    assert window.audio_processor.running
    assert devices_of(window) == ("Microphone (USB Audio)", CABLE)
    assert window.route.output.device.currentText() == CABLE


def test_a_reconnect_attempt_that_cannot_look_for_devices_says_why_and_keeps_waiting(window):
    window.on_start()
    lose_device(window)
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    window.try_reconnect()

    assert not window.audio_processor.running
    assert window.reconnect_timer.isActive()
    assert window.status_label.text() == (
        "Status: Could not look for the devices (PortAudio could not be started (Unanticipated host error)); "
        "trying again, press Stop to give up"
    )

    FakePyAudio.init_error = None
    window.try_reconnect()

    assert window.audio_processor.running
    assert devices_of(window) == ("Microphone (USB Audio)", "Speakers (Realtek)")


def test_stop_gives_up_waiting_and_says_what_is_missing(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)
    window.try_reconnect()

    window.on_stop()

    assert not window.reconnect_timer.isActive()
    assert window.status_label.text() == (
        f'Status: Stopped (the output device, "{CABLE}", is not back: "Speakers (Realtek)" is selected in its place)'
    )
    assert window.start_button.isEnabled()
    assert not window.stop_button.isEnabled()
    assert window.route.output.device.isEnabled()


def test_a_device_back_without_the_channel_it_used_is_named_as_such(window):
    output = window.route.output
    output.device.setCurrentIndex(1)
    output.channel.setCurrentIndex(output.channel.findData(1))  # Ch 2
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = [
        device(CABLE, WASAPI, inputs=0, outputs=1) if d["name"] == CABLE else d for d in DEFAULT_DEVICES
    ]

    window.try_reconnect()

    assert not window.audio_processor.running
    assert window.status_label.text() == (
        f'Status: Waiting for channel 2 of "{CABLE}" to come back; press Stop to give up'
    )

    window.on_stop()

    assert window.status_label.text() == f'Status: Stopped (the output device, "{CABLE}", is back without channel 2)'


def test_stop_while_waiting_puts_each_list_back_on_a_device_that_is_back(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)
    window.try_reconnect()
    assert window.route.output.device.currentText() == "Speakers (Realtek)"
    FakePyAudio.devices = list(DEFAULT_DEVICES)  # back since the last attempt

    window.on_stop()

    assert not window.audio_processor.running
    assert window.route.output.device.currentText() == CABLE
    assert window.status_label.text() == "Status: Stopped"


def test_stop_after_a_failed_start_says_why(window):
    window.on_start()
    lose_device(window)
    FakePyAudio.open_error = OSError(-9985, "Device unavailable")
    window.try_reconnect()
    assert not window.audio_processor.running

    window.on_stop()

    assert window.status_label.text() == "Status: Stopped (it could not be started: Device unavailable)"


def test_a_failed_reconnect_keeps_the_dropouts_shown_at_stop(window):
    window.on_start()
    window.audio_processor.pa.streams[0].feed(bytes(2048), status=pyaudio.paOutputUnderflow)
    lose_device(window)
    assert window.route.dropouts_label.text() == "1"
    FakePyAudio.open_error = OSError(-9985, "Device unavailable")
    window.try_reconnect()

    window.on_stop()

    assert window.route.dropouts_label.text() == "1"


def test_stop_before_the_first_attempt_says_what_is_missing(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)

    window.on_stop()

    assert window.status_label.text() == (
        f'Status: Stopped (the output device, "{CABLE}", is not back: "Speakers (Realtek)" is selected in its place)'
    )


def test_closing_while_waiting_remembers_the_device_that_went_away(window, settings_path):
    window.route.output.device.setCurrentIndex(1)
    chosen = window.route.output.identity()
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)
    window.try_reconnect()
    assert window.route.output.device.currentText() == "Speakers (Realtek)"

    window.close()

    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["routes"][0]["output_device"] == chosen
    assert saved["output_device"] == chosen


def test_waiting_ends_after_a_while(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)

    for _ in range(RECONNECT_ATTEMPTS):
        window.try_reconnect()

    seconds = RECONNECT_ATTEMPTS * RECONNECT_MS // 1000
    assert window.status_label.text() == (
        f"Status: Stopped: could not reconnect within {seconds} seconds after Microphone (USB Audio) and {CABLE} "
        f'stopped responding (the output device, "{CABLE}", is not back: "Speakers (Realtek)" is selected in its place)'
    )
    assert not window.reconnect_timer.isActive()
    assert not window.audio_processor.running
    assert window.start_button.isEnabled()


def test_a_device_that_is_listed_but_cannot_be_opened_yet_is_tried_again(window):
    window.on_start()
    lose_device(window)
    FakePyAudio.open_error = OSError(-9985, "Device unavailable")

    window.try_reconnect()

    assert not window.audio_processor.running
    assert window.reconnect_timer.isActive()
    assert window.status_label.text() == (
        "Status: Could not reconnect yet (Device unavailable); trying again, press Stop to give up"
    )

    FakePyAudio.open_error = None
    window.try_reconnect()

    assert window.audio_processor.running


def test_routes_cannot_be_changed_while_waiting_for_a_device(window):
    window.add_route()
    window.on_start()
    # The microphone, which both routes start from: with no route left running, the window
    # waits for every device. (Losing one route's output would leave the other playing.)
    processor = window.audio_processor
    (microphone,) = [i for i, ends in enumerate(processor.stream_ends) if ends.input_device is not None]
    processor.streams[microphone].started = False
    window.watch_streams()

    window.rename_route(0, "Discord")  # names the tabs again

    assert window.reconnect_timer.isActive()
    assert not window.add_route_button.isEnabled()
    for index in range(2):
        for side in (QTabBar.ButtonPosition.LeftSide, QTabBar.ButtonPosition.RightSide):
            button = window.tabs.tabBar().tabButton(index, side)
            assert button is None or not button.isEnabled()


def test_a_device_change_while_waiting_tries_at_once(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)
    window.try_reconnect()
    FakePyAudio.devices = list(DEFAULT_DEVICES)

    window.on_devices_changed()

    assert window.audio_processor.running
    assert devices_of(window) == ("Microphone (USB Audio)", CABLE)


def test_a_device_change_while_waiting_does_not_shorten_the_wait(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)
    for _ in range(RECONNECT_ATTEMPTS - 1):
        window.try_reconnect()

    window.on_devices_changed()  # something else was plugged in or removed

    assert window.reconnect_timer.isActive()
    assert window.status_label.text() == f'Status: Waiting for "{CABLE}" to come back; press Stop to give up'

    window.try_reconnect()

    assert not window.reconnect_timer.isActive()
    assert not window.audio_processor.running


def test_dropouts_are_shown_on_the_route_they_happen_on(window):
    assert window.route.dropouts_label.text() == "0"
    window.on_start()
    stream = window.audio_processor.pa.streams[0]
    for _ in range(2):
        stream.feed(bytes(2048), status=pyaudio.paOutputUnderflow)

    window.watch_streams()

    assert window.route.dropouts_label.text() == "2"


def test_dropouts_stay_shown_after_stop_and_count_from_zero_at_start(window):
    window.on_start()
    window.audio_processor.pa.streams[0].feed(bytes(2048), status=pyaudio.paInputOverflow)

    window.on_stop()
    assert window.route.dropouts_label.text() == "1"

    window.on_start()
    assert window.route.dropouts_label.text() == "0"


def test_a_device_plugged_in_while_stopped_is_listed_and_named(window):
    FakePyAudio.devices = [*DEFAULT_DEVICES, HEADSET]

    window.on_devices_changed()

    assert "Headset Microphone" in combo_items(window.route.input.device)
    assert window.route.input.device.currentText() == "Microphone (USB Audio)"
    assert window.status_label.text() == 'Status: Devices changed (plugged in: "Headset Microphone")'


def test_a_selected_device_removed_while_stopped_is_named_with_what_replaces_it(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = without(CABLE)

    window.on_devices_changed()

    assert window.status_label.text() == (
        f'Status: Devices changed (removed: "{CABLE}"; the output device, "{CABLE}", is not listed any more: '
        '"Speakers (Realtek)" is selected in its place)'
    )


EARPHONE = device("Headset Earphone", WASAPI, inputs=0, outputs=2)


def test_a_device_removed_and_plugged_in_again_while_stopped_is_selected_again(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = without(CABLE)
    window.on_devices_changed()
    assert window.route.output.device.currentText() == "Speakers (Realtek)"

    FakePyAudio.devices = list(DEFAULT_DEVICES)
    window.on_devices_changed()

    assert window.route.output.device.currentText() == CABLE
    assert window.status_label.text() == (
        f'Status: Devices changed (plugged in: "{CABLE}"; the output device, "{CABLE}", is back and selected again)'
    )


def test_a_removed_device_back_without_the_channel_it_used_is_named_as_such(window):
    output = window.route.output
    output.device.setCurrentIndex(1)
    output.channel.setCurrentIndex(output.channel.findData(1))  # Ch 2
    FakePyAudio.devices = without(CABLE)
    window.on_devices_changed()

    FakePyAudio.devices = [
        device(CABLE, WASAPI, inputs=0, outputs=1) if d["name"] == CABLE else d for d in DEFAULT_DEVICES
    ]
    window.on_devices_changed()

    assert output.device.currentText() == CABLE
    assert output.channel.currentData() is None
    assert window.status_label.text() == (
        f'Status: Devices changed (plugged in: "{CABLE}"; the output device, "{CABLE}", is back without channel 2)'
    )


def test_a_device_chosen_since_is_kept_when_the_removed_one_is_back(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = [*without(CABLE), EARPHONE]
    window.on_devices_changed()
    output = window.route.output.device
    output.setCurrentIndex(output.findText("Headset Earphone"))

    FakePyAudio.devices = [*DEFAULT_DEVICES, EARPHONE]
    window.on_devices_changed()

    assert output.currentText() == "Headset Earphone"
    assert window.status_label.text() == f'Status: Devices changed (plugged in: "{CABLE}")'


def test_hiding_what_replaced_a_device_does_not_forget_the_device(window):
    window.route.show_all_devices_checkbox.setChecked(True)
    assert window.route.input.select("Windows WASAPI: Microphone (USB Audio)")
    FakePyAudio.devices = [*without("Microphone (USB Audio)"), HEADSET]
    window.on_devices_changed()
    assert window.route.input.device.currentText() == "Microphone (MME) [MME]"

    # The filter hides the stand-in, so the list shows a third device, which nobody picked.
    window.route.show_all_devices_checkbox.setChecked(False)
    assert window.route.input.device.currentText() == "Headset Microphone"
    FakePyAudio.devices = [*DEFAULT_DEVICES, HEADSET]
    window.on_devices_changed()

    assert window.route.input.device.currentText() == "Microphone (USB Audio)"


def test_a_chosen_device_the_filter_hid_when_it_came_back_is_selected_once_shown(window):
    window.route.show_all_devices_checkbox.setChecked(True)
    window.route.input.device.setCurrentIndex(0)
    FakePyAudio.devices = without("Microphone (MME)")
    window.on_devices_changed()
    window.route.show_all_devices_checkbox.setChecked(False)
    FakePyAudio.devices = list(DEFAULT_DEVICES)
    window.on_devices_changed()  # back, but the filter hides it
    assert window.route.input.device.currentText() == "Microphone (USB Audio)"

    window.route.show_all_devices_checkbox.setChecked(True)

    assert window.route.input.device.currentText() == "Microphone (MME) [MME]"
    assert window.status_label.text() == (
        'Status: More devices are listed now (the input device, "Microphone (MME) [MME]", is back and selected again)'
    )


def test_the_filter_does_not_bring_back_a_device_the_user_replaced(window):
    line_in = device("Line In", MME, inputs=2, outputs=0)
    window.route.show_all_devices_checkbox.setChecked(True)
    assert window.route.input.select("MME: Microphone (MME)")
    FakePyAudio.devices = [*without("Microphone (MME)"), line_in]
    window.on_devices_changed()
    assert window.route.input.device.currentText() == "Microphone (USB Audio) [Windows WASAPI]"
    assert window.route.input.select("MME: Line In")  # the user picks another in its place

    # The filter hides that one, and the list is back on what stood in for the first.
    window.route.show_all_devices_checkbox.setChecked(False)
    assert window.route.input.device.currentText() == "Microphone (USB Audio)"
    FakePyAudio.devices = [*DEFAULT_DEVICES, line_in]
    window.on_devices_changed()
    window.route.show_all_devices_checkbox.setChecked(True)

    assert window.route.input.device.currentText() == "Microphone (USB Audio) [Windows WASAPI]"


def test_refresh_selects_a_removed_device_again_once_it_is_back(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = without(CABLE)
    window.route.refresh_devices_button.click()
    FakePyAudio.devices = list(DEFAULT_DEVICES)

    window.route.refresh_devices_button.click()

    assert window.route.output.device.currentText() == CABLE
    assert window.status_label.text() == (
        f'Status: Found 1 input and 2 output devices (the output device, "{CABLE}", is back and selected again)'
    )


def test_a_device_given_up_on_is_selected_again_once_it_is_back(window):
    window.route.output.device.setCurrentIndex(1)
    window.on_start()
    lose_device(window)
    FakePyAudio.devices = without(CABLE)
    window.on_stop()
    assert window.route.output.device.currentText() == "Speakers (Realtek)"

    FakePyAudio.devices = list(DEFAULT_DEVICES)
    window.on_devices_changed()

    assert window.route.output.device.currentText() == CABLE


def test_closing_remembers_a_removed_device_rather_than_what_replaced_it(window, settings_path):
    window.route.output.device.setCurrentIndex(1)
    chosen = window.route.output.identity()
    FakePyAudio.devices = without(CABLE)
    window.on_devices_changed()
    assert window.route.output.device.currentText() == "Speakers (Realtek)"

    window.close()

    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["routes"][0]["output_device"] == chosen


def test_starting_on_what_replaced_a_device_makes_it_the_choice(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = without(CABLE)
    window.on_devices_changed()
    window.on_start()
    window.on_stop()

    FakePyAudio.devices = list(DEFAULT_DEVICES)
    window.on_devices_changed()

    assert window.route.output.device.currentText() == "Speakers (Realtek)"


NO_LOOK = "no devices could be listed: PortAudio could not be started (Unanticipated host error)"


def test_a_device_change_that_cannot_look_names_no_device_as_removed(window):
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    window.on_devices_changed()

    # Nothing was unplugged: nothing could be listed, and the reason comes first.
    assert window.status_label.text() == (
        f'Status: Devices changed ({NO_LOOK}; the input device, "Microphone (USB Audio)", is not listed any more: '
        'no other input device was found; the output device, "Speakers (Realtek)", is not listed any more: '
        "no other output device was found)"
    )


def test_the_first_device_change_that_can_look_again_names_no_device_as_plugged_in(window):
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)
    window.on_devices_changed()
    FakePyAudio.init_error = None

    window.on_devices_changed()

    assert window.route.input.device.currentText() == "Microphone (USB Audio)"
    assert window.route.output.device.currentText() == "Speakers (Realtek)"
    assert window.status_label.text() == (
        'Status: Devices changed (the input device, "Microphone (USB Audio)", is back and selected again; '
        'the output device, "Speakers (Realtek)", is back and selected again)'
    )


def test_with_every_device_shown_a_device_change_names_devices_as_the_lists_do(window):
    window.route.show_all_devices_checkbox.setChecked(True)
    FakePyAudio.devices = [*DEFAULT_DEVICES, device("Headset Microphone", MME, inputs=1, outputs=0), HEADSET]

    window.on_devices_changed()

    assert window.status_label.text() == (
        'Status: Devices changed (plugged in: "Headset Microphone [MME]", "Headset Microphone [Windows WASAPI]")'
    )


def test_a_change_to_no_listed_device_is_not_mentioned(window):
    FakePyAudio.devices = [*DEFAULT_DEVICES, device("Line In (MME)", MME, inputs=2, outputs=0)]

    window.on_devices_changed()

    assert window.status_label.text() == "Status: Stopped"


def test_devices_that_change_while_running_are_listed_at_stop(window):
    window.on_start()
    FakePyAudio.devices = [*DEFAULT_DEVICES, HEADSET]

    window.on_devices_changed()

    assert window.audio_processor.running
    assert window.status_label.text() == "Status: Running"
    assert "Headset Microphone" not in combo_items(window.route.input.device)

    window.on_stop()

    assert "Headset Microphone" in combo_items(window.route.input.device)
    assert window.status_label.text() == 'Status: Stopped (plugged in: "Headset Microphone")'


def test_devices_that_change_while_running_are_named_after_an_audio_error(window):
    window.on_start()
    FakePyAudio.devices = [*DEFAULT_DEVICES, HEADSET]
    window.on_devices_changed()

    window.on_audio_error("filter blew up")

    assert not window.audio_processor.running
    assert "Headset Microphone" in combo_items(window.route.input.device)
    assert window.status_label.text() == (
        "Status: Stopped after an audio error: filter blew up. "
        'Devices changed while audio ran (plugged in: "Headset Microphone")'
    )


def test_streams_are_watched_only_while_running(window):
    assert not window.stream_watch.isActive()
    window.on_start()
    assert window.stream_watch.isActive()
    window.on_stop()
    assert not window.stream_watch.isActive()


def test_meters_follow_the_engine(window):
    window.on_start()
    window.audio_processor.levels_changed.emit(
        Levels(input_db=-12.4, output_db=-3.0, input_clipped=False, output_clipped=True, seconds=0.03)
    )

    assert window.route.input_meter.level_db == pytest.approx(-12.4)
    assert window.route.output_meter.level_db == pytest.approx(-3.0)
    assert not window.route.input_meter.clipped
    assert window.route.output_meter.clipped
    assert window.route.input_level_label.text() == "-12 dB"
    assert window.route.output_level_label.text() == "-3 dB"


def test_meters_show_silence_when_nothing_is_running(window):
    assert window.route.input_level_label.text() == "< -60 dB"
    window.on_start()
    window.audio_processor.levels_changed.emit(
        Levels(input_db=-5.0, output_db=-1.0, input_clipped=True, output_clipped=True, seconds=0.03)
    )

    window.on_stop()

    for meter in (window.route.input_meter, window.route.output_meter):
        assert meter.level_db == meter.FLOOR_DB
        assert meter.peak_db == meter.FLOOR_DB
        assert not meter.clipped
    assert window.route.input_level_label.text() == "< -60 dB"
    assert window.route.output_level_label.text() == "< -60 dB"


def test_levels_that_arrive_after_stop_are_not_shown(window):
    # The audio threads queue their levels, so some reach the window after Stop.
    window.on_start()
    window.on_stop()

    window.audio_processor.levels_changed.emit(
        Levels(input_db=-5.0, output_db=-1.0, input_clipped=True, output_clipped=True, seconds=0.03)
    )

    for meter in (window.route.input_meter, window.route.output_meter):
        assert meter.level_db == meter.FLOOR_DB
        assert not meter.clipped
    assert window.route.input_level_label.text() == "< -60 dB"


def test_meters_are_driven_by_real_audio(window):
    window.route.gain_slider.setValue(20)
    window.on_start()
    stream = window.audio_processor.pa.streams[0]
    pcm = to_pcm(sine(1000.0, 0.5, seconds=0.2))

    for start in range(0, 8 * 1024, 1024):
        stream.feed(pcm[start : start + 1024].tobytes())

    assert window.route.input_meter.level_db == pytest.approx(-6.02, abs=0.05)
    assert not window.route.input_meter.clipped
    assert window.route.output_meter.clipped
    assert window.route.input_level_label.text() == "-6 dB"


def test_closing_the_window_stops_audio(window):
    window.on_start()
    engine = window.audio_processor
    pa = engine.pa
    stream = pa.streams[0]

    window.close()

    assert not engine.running
    assert stream.closed
    assert pa.terminated


def test_a_closed_window_is_freed_as_soon_as_nothing_refers_to_it(qapp):
    # Not later by Python's garbage collector, which would free it whenever it next runs,
    # perhaps while Qt is delivering an event to one of the window's widgets.
    gc.disable()
    try:
        w = MainWindow()
        w.add_route()
        freed = weakref.ref(w)
        w.close()
        del w
        assert freed() is None
    finally:
        gc.enable()
