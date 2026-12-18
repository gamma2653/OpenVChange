"""Each route on its own: muting it, turning it down, and restarting it while the other routes play on."""

import json

import numpy as np
import pyaudio
import pytest

from openvchange import settings
from openvchange.__main__ import MainWindow
from openvchange.audio import AudioProcessor, AudioStartError
from openvchange.settings import DamagedSettings
from tests.fakes import WASAPI, FakeStream, device
from tests.helpers import from_pcm, rms, sine, to_pcm

MIC_A, MIC_B, SPEAKERS, CABLE = range(4)
BLOCK = 1024

# Where the default fake devices (tests/fakes.py) are, for the window.
REALTEK = 3


@pytest.fixture
def devices(fake_pyaudio):
    """Two microphones and two outputs, for the engine on its own."""
    fake_pyaudio.devices = [
        device("Mic A", WASAPI, inputs=1, outputs=0),
        device("Mic B", WASAPI, inputs=1, outputs=0),
        device("Speakers", WASAPI, inputs=0, outputs=2),
        device("Cable", WASAPI, inputs=0, outputs=2),
    ]


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.close()


def engine(*routes: tuple[int, int]) -> AudioProcessor:
    """An engine with a route per (input device, output device)."""
    p = AudioProcessor()
    p.remove_route(p.routes[0])
    for input_device, output_device in routes:
        route = p.add_route()
        route.input_device = input_device
        route.output_device = output_device
    return p


def capturing(p: AudioProcessor, input_device: int) -> FakeStream:
    (stream,) = (s for s in p.streams if s.kwargs["input"] and s.kwargs["input_device_index"] == input_device)
    return stream


def playing(p: AudioProcessor, output_device: int) -> FakeStream:
    (stream,) = (s for s in p.streams if s.kwargs["output"] and s.kwargs["output_device_index"] == output_device)
    return stream


def pump(p: AudioProcessor, captured: dict[int, np.ndarray], blocks: int = 40) -> dict[int, np.ndarray]:
    """Run the streams in turn, as devices with one clock would. Every stream has one channel."""
    played = {s.kwargs["output_device_index"]: [] for s in p.streams if s.kwargs["output"]}
    for block in range(blocks):
        for input_device, x in captured.items():
            capturing(p, input_device).feed(to_pcm(x[block * BLOCK : (block + 1) * BLOCK]).tobytes())
        for output_device, heard in played.items():
            pcm = np.frombuffer(playing(p, output_device).pull(BLOCK), dtype=np.int16)
            heard.append(from_pcm(pcm))
    return {output_device: np.concatenate(heard) for output_device, heard in played.items()}


def tone(freq: float, amplitude: float = 0.25) -> np.ndarray:
    return sine(freq, amplitude, seconds=1.0)


def tab_titles(window) -> list[str]:
    return [window.tabs.tabText(i) for i in range(window.tabs.count())]


# --- muting, in the engine ----------------------------------------------------------


def test_a_muted_route_sends_silence_and_still_meters_its_input(qapp, devices):
    p = engine((MIC_A, SPEAKERS))
    p.routes[0].muted = True
    p.start()
    seen = []
    p.levels_changed.connect(seen.append)
    (stream,) = p.streams
    x = tone(300.0, 0.5)

    out = [stream.feed(to_pcm(x[i * BLOCK : (i + 1) * BLOCK]).tobytes()) for i in range(8)]

    assert all(buffer == bytes(2 * BLOCK) for buffer in out)
    assert seen
    assert {round(levels.input_db) for levels in seen} == {-6}
    assert all(levels.output_db < -150 and not levels.output_clipped for levels in seen)


def test_muting_one_route_leaves_the_others_playing(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_A, CABLE))
    p.routes[1].muted = True
    p.start()

    played = pump(p, {MIC_A: tone(300.0)})

    assert rms(played[SPEAKERS][-8192:]) > 0.05
    assert not played[CABLE].any()


def test_an_unmuted_route_plays_again_without_a_restart(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_A, CABLE))
    p.routes[1].muted = True
    p.start()
    pump(p, {MIC_A: tone(300.0)}, blocks=8)

    p.routes[1].muted = False
    played = pump(p, {MIC_A: tone(300.0)})

    assert rms(played[CABLE][-8192:]) > 0.05
    assert p.running


def test_a_muted_route_adds_nothing_to_a_shared_output(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_B, SPEAKERS))
    for route in p.routes:
        route.effects_enabled = False
    p.routes[1].muted = True
    p.start()
    a, b = tone(300.0), tone(1000.0)

    played = pump(p, {MIC_A: a, MIC_B: b})[SPEAKERS]

    assert np.allclose(played[BLOCK:], a[: len(played) - BLOCK], atol=2 / 32768)


# --- volume, in the engine ----------------------------------------------------------


def test_a_routes_volume_scales_what_it_plays(qapp, devices):
    p = engine((MIC_A, SPEAKERS))
    p.routes[0].effects_enabled = False
    p.routes[0].volume = 0.5
    p.start()
    (stream,) = p.streams
    sent = to_pcm(tone(300.0, 0.5)[:BLOCK])

    out = np.frombuffer(stream.feed(sent.tobytes()), dtype=np.int16)

    # Already at its volume when audio starts: nothing fades in.
    assert np.allclose(from_pcm(out), from_pcm(sent) * 0.5, atol=1 / 32768)


def test_a_change_of_volume_is_spread_over_one_buffer(qapp, devices):
    p = engine((MIC_A, SPEAKERS))
    p.routes[0].effects_enabled = False
    p.start()
    (stream,) = p.streams
    steady = to_pcm(np.full(BLOCK, 0.5)).tobytes()
    assert stream.feed(steady) == steady  # at full volume, untouched

    p.routes[0].volume = 0.0
    faded = from_pcm(np.frombuffer(stream.feed(steady), dtype=np.int16))

    assert faded[0] > 0.49
    assert faded[-1] == 0
    assert np.all(np.diff(faded) <= 0)
    assert stream.feed(steady) == bytes(2 * BLOCK)


def test_turning_one_route_down_leaves_the_others_as_they_were(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_A, CABLE))
    for route in p.routes:
        route.effects_enabled = False
    p.routes[1].volume = 0.25
    p.start()

    played = pump(p, {MIC_A: tone(300.0)})

    loud, quiet = rms(played[SPEAKERS][-8192:]), rms(played[CABLE][-8192:])
    assert loud > 0.15
    assert quiet == pytest.approx(loud * 0.25, rel=0.01)


# --- restarting, in the engine ------------------------------------------------------


def test_restarting_a_route_reopens_only_the_streams_of_its_devices(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_B, CABLE))
    p.start()
    mic_a, speakers = capturing(p, MIC_A), playing(p, SPEAKERS)
    mic_b, cable = capturing(p, MIC_B), playing(p, CABLE)

    assert p.restart_route(p.routes[1]) == []

    assert p.running
    assert len(p.streams) == 4
    assert capturing(p, MIC_A) is mic_a and playing(p, SPEAKERS) is speakers
    assert mic_a.started and speakers.started and not mic_a.closed and not speakers.closed
    assert mic_b.closed and cable.closed
    assert capturing(p, MIC_B) is not mic_b and capturing(p, MIC_B).started
    assert playing(p, CABLE) is not cable and playing(p, CABLE).started
    assert {s.kwargs["rate"] for s in p.streams} == {48000}
    assert len(p.stream_devices) == len(p.stream_ends) == 4


def test_a_restarted_route_plays_again(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_B, CABLE))
    p.start()
    pump(p, {MIC_A: tone(300.0), MIC_B: tone(1000.0)}, blocks=8)

    p.restart_route(p.routes[1])
    played = pump(p, {MIC_A: tone(300.0), MIC_B: tone(1000.0)})

    assert rms(played[SPEAKERS][-8192:]) > 0.05
    assert rms(played[CABLE][-8192:]) > 0.05


def test_restarting_a_route_pauses_the_routes_that_share_its_devices(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_A, CABLE), (MIC_B, CABLE))
    p.start()
    cable, mic_b = playing(p, CABLE), capturing(p, MIC_B)

    interrupted = p.restart_route(p.routes[0])

    # The second route starts at the same microphone; the third shares nothing with the first.
    assert interrupted == [p.routes[1]]
    assert playing(p, CABLE) is cable and capturing(p, MIC_B) is mic_b
    assert cable.started and not cable.closed
    played = pump(p, {MIC_A: tone(300.0), MIC_B: tone(1000.0)})
    assert rms(played[SPEAKERS][-8192:]) > 0.05
    assert rms(played[CABLE][-8192:]) > 0.05


def test_a_restart_starts_the_route_afresh_and_leaves_the_others_as_they_were(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_A, CABLE))
    p.start()
    capturing(p, MIC_A).feed(bytes(2 * BLOCK), status=pyaudio.paInputOverflow)
    assert [p.dropouts(route) for route in p.routes] == [1, 1]
    for route in p.routes:
        route.effects.delay_buffer[:] = 0.5

    p.restart_route(p.routes[0])

    assert [p.dropouts(route) for route in p.routes] == [0, 1]
    assert not p.routes[0].effects.delay_buffer.any()
    assert p.routes[1].effects.delay_buffer.all()


def test_a_restart_takes_the_new_buffer_size_and_pitch_voices_of_the_route(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_A, CABLE))
    p.start()

    p.restart_route(p.routes[0], chunk_size=2048, pitch_voices=6)

    assert p.routes[0].chunk_size == 2048
    assert p.routes[0].effects.pitch_num_voices == 6
    assert p.routes[1].effects.pitch_num_voices == 4
    assert capturing(p, MIC_A).kwargs["frames_per_buffer"] == 2048  # shared: the larger
    assert playing(p, SPEAKERS).kwargs["frames_per_buffer"] == 2048
    assert playing(p, CABLE).kwargs["frames_per_buffer"] == 1024  # kept running as it was
    assert p.routes[0].link.target == 2 * 2048
    assert p.routes[1].link.target == 2 * 2048  # sized for its reopened end


def test_a_single_route_gets_its_one_stream_opened_again(qapp, devices):
    p = engine((MIC_A, SPEAKERS))
    p.start()
    (old,) = p.streams

    assert p.restart_route(p.routes[0], chunk_size=512) == []

    (new,) = p.streams
    assert old.closed
    assert new is not old and new.started
    assert new.kwargs["input"] and new.kwargs["output"]
    assert new.kwargs["frames_per_buffer"] == 512
    assert p.routes[0].link is None
    assert p.running


def test_a_device_that_refuses_the_rate_on_a_restart_stops_every_stream_and_is_named(qapp, devices, fake_pyaudio):
    p = engine((MIC_A, SPEAKERS), (MIC_B, CABLE))
    p.start()
    streams = list(p.streams)
    p.pa.get_device_info_by_index(CABLE)["unavailable"] = True  # another program took it

    with pytest.raises(AudioStartError, match="^Cable cannot be opened at 48000 Hz: Device unavailable$"):
        p.restart_route(p.routes[1])

    assert not p.running
    assert p.streams == [] and p.stream_ends == []
    assert all(s.closed for s in streams)
    assert all(route.link is None for route in p.routes)


@pytest.mark.parametrize("failure", ["open_error", "start_error"])
def test_a_stream_that_fails_on_a_restart_stops_every_stream_with_portaudios_reason(
    qapp, devices, fake_pyaudio, failure
):
    p = engine((MIC_A, SPEAKERS), (MIC_B, CABLE))
    p.start()
    setattr(fake_pyaudio, failure, OSError(-9985, "Device unavailable"))

    with pytest.raises(AudioStartError, match="^Device unavailable$"):
        p.restart_route(p.routes[1])

    assert not p.running
    assert p.streams == []
    assert all(s.closed for s in p.pa.streams)


def test_a_restart_that_fails_keeps_the_dropouts_the_route_had(qapp, devices):
    p = engine((MIC_A, SPEAKERS), (MIC_B, CABLE))
    p.start()
    capturing(p, MIC_B).feed(bytes(2 * BLOCK), status=pyaudio.paInputOverflow)
    assert p.dropouts(p.routes[1]) == 1
    p.pa.get_device_info_by_index(CABLE)["unavailable"] = True

    with pytest.raises(AudioStartError):
        p.restart_route(p.routes[1])

    # The route never started again, so what it had counted is still what is shown.
    assert [p.dropouts(route) for route in p.routes] == [0, 1]


def test_only_a_running_route_can_be_restarted(devices):
    p = engine((MIC_A, SPEAKERS))
    with pytest.raises(RuntimeError, match="while audio is running"):
        p.restart_route(p.routes[0])
    assert p.streams == []


# --- the window -----------------------------------------------------------------------


def test_the_mute_box_mutes_its_route_and_marks_its_tab(window):
    window.add_route()

    window.routes[1].mute_checkbox.setChecked(True)

    assert [route.muted for route in window.audio_processor.routes] == [False, True]
    assert tab_titles(window) == ["Route 1", "Route 2 (muted)"]
    window.rename_route(1, "Discord")
    assert tab_titles(window) == ["Route 1", "Discord (muted)"]

    window.routes[1].mute_checkbox.setChecked(False)

    assert not window.audio_processor.routes[1].muted
    assert tab_titles(window) == ["Route 1", "Discord"]


def test_a_route_can_be_muted_while_audio_runs(window):
    window.on_start()
    assert window.route.mute_checkbox.isEnabled()

    window.route.mute_checkbox.setChecked(True)

    (stream,) = window.audio_processor.streams
    assert stream.feed(b"\x01\x02" * 1024) == b"\x00" * 2048
    assert window.audio_processor.running


def test_a_new_route_is_not_muted_and_reset_leaves_the_mute_alone(window):
    window.route.mute_checkbox.setChecked(True)

    window.add_route()

    assert not window.routes[1].mute_checkbox.isChecked()
    window.tabs.setCurrentIndex(0)
    window.on_reset_defaults()
    assert window.routes[0].mute_checkbox.isChecked()
    assert "muted" not in window.route.get_preset()


def test_mute_is_remembered_between_launches(qapp, settings_path):
    w = MainWindow()
    w.add_route()
    w.routes[1].mute_checkbox.setChecked(True)
    w.close()

    saved = json.loads(settings_path.read_text())
    assert [route["muted"] for route in saved["routes"]] == [False, True]

    w = MainWindow()

    assert [panel.mute_checkbox.isChecked() for panel in w.routes] == [False, True]
    assert [route.muted for route in w.audio_processor.routes] == [False, True]
    assert tab_titles(w) == ["Route 1", "Route 2 (muted)"]
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_a_mute_that_is_not_true_or_false_refuses_the_file(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{}, {"muted": "yes", "preset": {"gain": 5}}]}))

    w = MainWindow()

    assert w.status_label.text() == (
        'Status: Your saved settings could not be restored: the file is damaged: the "muted" of route 2 '
        "is not true or false. It was kept as settings.json.bad"
    )
    assert len(w.routes) == 1
    assert not w.route.mute_checkbox.isChecked()
    w.close()


def test_a_route_is_not_muted_unless_the_file_says_so():
    found = settings.routes({"routes": [{}, {"muted": True}, {"muted": False}]})
    assert [route["muted"] for route in found] == [False, True, False]
    assert settings.routes({"input_device": "Windows WASAPI: Microphone"})[0]["muted"] is False


@pytest.mark.parametrize("value", ["yes", 1, None, [True]])
def test_a_mute_that_is_not_true_or_false_is_named_with_its_route(value):
    with pytest.raises(DamagedSettings) as refused:
        settings.routes({"routes": [{}, {"muted": value}]})
    assert str(refused.value) == 'the file is damaged: the "muted" of route 2 is not true or false'


def test_the_volume_slider_sets_the_volume_of_its_route_alone(window):
    window.add_route()

    window.routes[1].volume_slider.setValue(40)

    assert [route.volume for route in window.audio_processor.routes] == [1.0, 0.4]
    assert window.routes[1].volume_label.text() == "40 %"
    assert window.routes[0].volume_label.text() == "100 %"


def test_volume_is_no_preset_setting_and_a_new_route_starts_at_full_volume(window):
    window.route.volume_slider.setValue(30)
    assert window.preset_combo.currentText() == "Neutral"  # not a change of the preset
    assert "volume" not in window.route.get_preset()

    window.add_route()

    assert window.routes[1].volume_slider.value() == 100
    window.tabs.setCurrentIndex(0)
    window.on_reset_defaults()
    assert window.routes[0].volume_slider.value() == 30


def test_volume_is_remembered_between_launches(qapp, settings_path):
    w = MainWindow()
    w.add_route()
    w.routes[1].volume_slider.setValue(25)
    w.close()

    saved = json.loads(settings_path.read_text())
    assert [route["volume"] for route in saved["routes"]] == [100, 25]

    w = MainWindow()

    assert [panel.volume_slider.value() for panel in w.routes] == [100, 25]
    assert [route.volume for route in w.audio_processor.routes] == [1.0, 0.25]
    assert w.status_label.text() == "Status: Stopped"
    w.close()


def test_a_route_plays_at_full_volume_unless_the_file_says_otherwise():
    found = settings.routes({"routes": [{}, {"volume": 0}, {"volume": 55}]})
    assert [route["volume"] for route in found] == [100, 0, 55]
    assert settings.routes({"input_device": "Windows WASAPI: Microphone"})[0]["volume"] == 100


@pytest.mark.parametrize("value", [101, -1, 50.5, "loud", None, True])
def test_a_volume_that_is_not_a_whole_number_from_0_to_100_is_named_with_its_route(value):
    with pytest.raises(DamagedSettings) as refused:
        settings.routes({"routes": [{}, {"volume": value}]})
    assert str(refused.value) == 'the file is damaged: the "volume" of route 2 is not a whole number from 0 to 100'


def test_restart_route_is_only_enabled_while_audio_runs(window):
    assert not window.route.restart_button.isEnabled()

    window.on_start()
    assert window.route.restart_button.isEnabled()

    window.on_stop()
    assert not window.route.restart_button.isEnabled()

    window.on_start()
    window.audio_processor.streams[0].started = False  # its device was unplugged
    window.watch_streams()
    assert window.reconnect_timer.isActive()
    assert not window.route.restart_button.isEnabled()


def test_restart_route_opens_the_devices_again_with_the_routes_buffer_size(window):
    window.on_start()
    (old,) = window.audio_processor.streams
    window.route.buffer_size_combo.setCurrentIndex(1)  # 256, as a preset applied while running sets it

    window.route.restart_button.click()

    (new,) = window.audio_processor.streams
    assert old.closed
    assert new.started and new.kwargs["frames_per_buffer"] == 256
    assert window.status_label.text() == "Status: Restarted route 1"
    assert window.audio_processor.running
    assert window.stop_button.isEnabled() and not window.start_button.isEnabled()
    assert window.route.dropouts_label.text() == "0"


def test_restart_route_names_the_routes_that_paused_with_it(window):
    window.add_route()  # the same microphone, to the cable
    window.rename_route(0, "Discord")
    window.on_start()
    assert len(window.audio_processor.streams) == 3

    window.restart_route(1)

    assert window.status_label.text() == (
        'Status: Restarted route 2 (route "Discord" shares a device with it and paused for a moment)'
    )
    assert window.audio_processor.running
    assert len(window.audio_processor.streams) == 3
    assert all(stream.started for stream in window.audio_processor.streams)


def test_a_restart_that_cannot_open_a_device_waits_for_it_and_starts_again(window):
    window.on_start()
    window.audio_processor.pa.get_device_info_by_index(REALTEK)["unavailable"] = True

    window.restart_route(0)

    assert window.status_label.text() == (
        "Status: Could not restart route 1: Speakers (Realtek) cannot be opened at 48000 Hz: Device unavailable. "
        "Trying to start again; press Stop to give up"
    )
    assert not window.audio_processor.running
    assert window.reconnect_timer.isActive()
    assert window.stop_button.isEnabled()
    assert not window.route.restart_button.isEnabled()
    assert not window.route.input.device.isEnabled()

    # Looking again starts PortAudio afresh, and the device can be opened again.
    window.try_reconnect()

    assert window.audio_processor.running
    assert not window.reconnect_timer.isActive()
    assert window.route.restart_button.isEnabled()
    # Nothing stopped responding: the restart failed, and that is what is said.
    assert window.status_label.text() == "Status: Running again after route 1 could not be restarted"


def test_restart_does_nothing_while_audio_is_stopped(window):
    window.restart_route(0)

    assert window.audio_processor.streams == []
    assert window.status_label.text() == "Status: Stopped"
