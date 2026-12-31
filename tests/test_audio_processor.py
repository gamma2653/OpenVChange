"""The engine's stream handling: devices, sample rates, the callback, and the level meter."""

import re
from types import SimpleNamespace

import numpy as np
import pyaudio
import pytest

from openvchange import audio
from openvchange.audio import AudioProcessor, AudioStartError, DeviceScanError, Levels
from tests.fakes import DEFAULT_DEVICES, WASAPI, FakePyAudio, device
from tests.helpers import rms, sine, to_pcm

# --- streams ---------------------------------------------------------------------

MIC = 2
SPEAKERS = 3


def started_processor() -> AudioProcessor:
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS
    p.start()
    return p


def test_start_opens_one_full_duplex_stream_on_the_selected_devices():
    p = started_processor()

    (stream,) = p.pa.streams
    assert stream.started
    assert p.running
    assert stream.kwargs["input"] and stream.kwargs["output"]
    assert stream.kwargs["input_device_index"] == MIC
    assert stream.kwargs["output_device_index"] == SPEAKERS
    assert stream.kwargs["format"] == pyaudio.paInt16
    assert stream.kwargs["channels"] == 1
    assert stream.kwargs["frames_per_buffer"] == 1024


def test_start_uses_the_configured_buffer_size():
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS
    p.routes[0].chunk_size = 256
    p.start()
    assert p.pa.streams[0].kwargs["frames_per_buffer"] == 256


def test_start_without_devices_is_refused():
    p = AudioProcessor()
    with pytest.raises(AudioStartError, match="Select an input and an output device"):
        p.start()
    assert not p.running
    assert p.pa.streams == []


def test_start_prefers_48_khz_when_both_devices_support_it():
    p = started_processor()
    assert p.sample_rate == 48000
    assert p.pa.streams[0].kwargs["rate"] == 48000


def test_start_picks_a_rate_both_devices_support():
    FakePyAudio.devices = [
        device("Mic", WASAPI, inputs=1, outputs=0, rates=(48000, 44100)),
        device("Speakers", WASAPI, inputs=0, outputs=2, rates=(44100, 96000)),
    ]
    p = AudioProcessor()
    p.routes[0].input_device = 0
    p.routes[0].output_device = 1
    p.start()
    assert p.sample_rate == 44100


def test_a_device_set_to_an_unusual_rate_is_opened_at_that_rate():
    # WASAPI in shared mode takes only the rate the device is set to in Windows.
    FakePyAudio.devices = [
        device("Mic", WASAPI, inputs=1, outputs=0, rates=(192000,)),
        device("Speakers", WASAPI, inputs=0, outputs=2, rates=(48000, 192000)),
    ]
    p = AudioProcessor()
    p.routes[0].input_device = 0
    p.routes[0].output_device = 1

    p.start()

    assert p.sample_rate == 192000
    assert p.pa.streams[0].kwargs["rate"] == 192000
    assert p.effects.sample_rate == 192000


def test_a_stereo_device_at_an_unusual_rate_still_gets_one_full_duplex_stream():
    # Whether a device can be opened with one channel is asked at its own rate too, so
    # it is not split into two linked streams for want of a usual rate.
    FakePyAudio.devices = [
        device("Mic", WASAPI, inputs=1, outputs=0, rates=(192000,)),
        device("Speakers", WASAPI, inputs=0, outputs=2, rates=(192000,)),
    ]
    p = AudioProcessor()
    p.routes[0].input_device = 0
    p.routes[0].output_device = 1

    p.start()

    (stream,) = p.pa.streams
    assert stream.kwargs["input"] and stream.kwargs["output"]
    assert stream.kwargs["channels"] == 1
    assert stream.kwargs["rate"] == 192000


MME_SPEAKERS = 1


def test_a_route_between_two_host_apis_gets_a_stream_per_device():
    # PortAudio refuses one stream for both, so each has its own, with a link between them.
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = MME_SPEAKERS
    p.routes[0].effects_enabled = False

    p.start()

    speakers, microphone = p.streams
    assert speakers.started and microphone.started
    assert speakers.kwargs["output_device_index"] == MME_SPEAKERS and not speakers.kwargs["input"]
    assert microphone.kwargs["input_device_index"] == MIC and not microphone.kwargs["output"]
    pcm = to_pcm(sine(300.0, 0.5, seconds=0.1))
    for start in (0, 1024):
        microphone.feed(pcm[start : start + 1024].tobytes())
    assert speakers.pull(1024) == pcm[:1024].tobytes()


def test_a_route_between_two_host_apis_can_be_restarted():
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = MME_SPEAKERS
    p.start()
    before = list(p.streams)

    assert p.restart_route(p.routes[0]) == []

    assert all(stream.closed for stream in before)
    assert len(p.streams) == 2
    assert all(stream.started for stream in p.streams)
    assert not p.routes[0].down


def test_devices_with_no_rate_in_common_are_refused_with_the_rate_of_each():
    FakePyAudio.devices = [
        device("Mic", WASAPI, inputs=1, outputs=0, rates=(88200,)),
        device("Speakers", WASAPI, inputs=0, outputs=2, rates=(192000,)),
    ]
    p = AudioProcessor()
    p.routes[0].input_device = 0
    p.routes[0].output_device = 1

    with pytest.raises(AudioStartError, match=r"no sample rate in common \(Mic: 88200 Hz, Speakers: 192000 Hz\)"):
        p.start()

    assert not p.running
    assert p.pa.streams == []


@pytest.mark.parametrize(
    ("platform", "where"),
    [
        ("win32", "the Windows sound settings"),
        ("darwin", "Audio MIDI Setup"),
        ("linux", "the sound settings of the system"),
    ],
)
def test_devices_with_no_rate_in_common_are_sent_where_the_system_sets_rates(monkeypatch, platform, where):
    FakePyAudio.devices = [
        device("Mic", WASAPI, inputs=1, outputs=0, rates=(88200,)),
        device("Speakers", WASAPI, inputs=0, outputs=2, rates=(192000,)),
    ]
    p = AudioProcessor()
    p.routes[0].input_device = 0
    p.routes[0].output_device = 1
    # Only the engine's own view of the system changes.
    monkeypatch.setattr(audio, "sys", SimpleNamespace(platform=platform))

    with pytest.raises(AudioStartError, match=re.escape(f"Set them to the same rate in {where}.")):
        p.start()


def test_a_device_that_cannot_be_opened_at_all_is_named_rather_than_blamed_on_the_rate():
    # Held by another program, it refuses every rate, although both are set to the same one.
    FakePyAudio.devices = [
        device("Mic", WASAPI, inputs=1, outputs=0, rates=(48000,), unavailable=True),
        device("Speakers", WASAPI, inputs=0, outputs=2, rates=(48000,)),
    ]
    p = AudioProcessor()
    p.routes[0].input_device = 0
    p.routes[0].output_device = 1

    with pytest.raises(AudioStartError, match=r"^Mic cannot be opened: Device unavailable$"):
        p.start()

    assert not p.running
    assert p.pa.streams == []


def test_stop_closes_the_stream():
    p = started_processor()
    stream = p.pa.streams[0]

    p.stop()

    assert not p.running
    assert not stream.started
    assert stream.closed
    assert p.streams == []


def test_stop_before_start_is_harmless():
    AudioProcessor().stop()


def test_stop_closes_a_stream_that_fails_to_stop():
    p = started_processor()
    stream = p.pa.streams[0]

    def refuse():
        raise OSError("Unanticipated host error", -9999)

    stream.stop_stream = refuse

    p.stop()

    assert stream.closed
    assert p.streams == []
    assert p.stream_devices == []


def test_start_reports_why_the_stream_could_not_be_opened():
    FakePyAudio.open_error = OSError(-9996, "Invalid input device (no default output device)")
    with pytest.raises(AudioStartError, match=r"^Invalid input device \(no default output device\)$"):
        started_processor()


def test_failed_open_leaves_the_engine_stopped():
    FakePyAudio.open_error = OSError("device unavailable")
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS

    with pytest.raises(AudioStartError, match="device unavailable"):
        p.start()

    assert not p.running
    assert p.streams == []


def test_stream_that_opens_but_will_not_start_is_closed():
    FakePyAudio.start_error = OSError("Unanticipated host error", -9999)
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS

    with pytest.raises(AudioStartError, match="Unanticipated host error"):
        p.start()

    assert not p.running
    assert p.streams == []
    assert p.pa.streams[0].closed


def test_engine_can_start_after_a_failed_attempt():
    FakePyAudio.open_error = OSError("device unavailable")
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS
    with pytest.raises(AudioStartError):
        p.start()

    FakePyAudio.open_error = None
    p.start()

    assert p.running


def test_starting_twice_does_not_leak_the_first_stream():
    p = started_processor()
    first = p.pa.streams[0]

    p.start()

    assert first.closed
    assert p.streams == [p.pa.streams[1]]


def test_callback_processes_audio_while_running():
    p = started_processor()
    p.effects.set_gain(-6.0)
    pcm = to_pcm(sine(300.0, 0.5, seconds=0.5))

    out = b"".join(p.pa.streams[0].feed(pcm[i : i + 1024].tobytes()) for i in range(0, 23 * 1024, 1024))

    processed = np.frombuffer(out, dtype=np.int16)
    assert len(processed) == 23 * 1024
    assert rms(processed[-4096:]) < rms(pcm[:4096])


def test_callback_returns_silence_when_stopped():
    p = started_processor()
    stream = p.pa.streams[0]
    p.running = False

    out = stream.feed(to_pcm(sine(300.0, 0.5, seconds=0.1))[:1024].tobytes())

    assert out == b"\x00" * 2048


def test_callback_returns_silence_when_there_is_no_input():
    p = started_processor()
    out, flag = p.pa.streams[0].callback(None, 512, {}, 0)
    assert out == b"\x00" * 1024
    assert flag == pyaudio.paContinue


# --- 16-bit samples ----------------------------------------------------------------


def test_every_16_bit_sample_survives_the_way_to_floats_and_back():
    pcm = np.arange(-32768, 32768).astype(np.int16).tobytes()
    assert audio.to_pcm(audio.from_pcm(pcm)) == pcm


def test_samples_are_rounded_to_the_nearest_step_and_held_within_range():
    steps = np.array([0.4, 0.6, -0.4, -0.6, 1000.7], dtype=np.float32) / 32768
    assert np.frombuffer(audio.to_pcm(steps), dtype=np.int16).tolist() == [0, 1, 0, -1, 1001]

    loud = np.array([1.0, -1.0, 1.5, -1.5], dtype=np.float32)
    assert np.frombuffer(audio.to_pcm(loud), dtype=np.int16).tolist() == [32767, -32768, 32767, -32768]


# --- levels for the meters ---------------------------------------------------


def metered(p: AudioProcessor, x: np.ndarray, buffer: int = 1024) -> list[Levels]:
    """Feed a signal through the engine and collect what it tells the meters."""
    p.sample_rate = 48000
    p.effects.set_sample_rate(48000)
    p.reset_meters()
    seen = []
    p.levels_changed.connect(seen.append)
    pcm = to_pcm(x)
    for start in range(0, len(pcm) - buffer + 1, buffer):
        p.apply_filters(pcm[start : start + buffer].tobytes())
    return seen


def test_levels_are_peaks_in_db(qapp):
    seen = metered(AudioProcessor(), sine(1000.0, 0.5))

    assert seen
    for levels in seen:
        assert levels.input_db == pytest.approx(-6.02, abs=0.01)
        # A neutral chain still passes through the soft clipper.
        assert levels.output_db == pytest.approx(20 * np.log10(np.tanh(0.5)), abs=0.01)
        assert not levels.input_clipped
        assert not levels.output_clipped


@pytest.mark.parametrize("buffer", [128, 1024, 4096])
def test_levels_are_reported_about_thirty_times_per_second_whatever_the_buffer_size(qapp, buffer):
    seen = metered(AudioProcessor(), sine(1000.0, 0.5, seconds=2.0), buffer)

    whole_buffers = (2 * 48000) // buffer
    per_update = max(1, -(-1600 // buffer))  # buffers needed to cover a thirtieth of a second
    assert len(seen) == whole_buffers // per_update
    assert len(seen) <= 60
    assert all(levels.seconds == pytest.approx(per_update * buffer / 48000) for levels in seen)


def test_a_peak_between_two_reports_is_not_lost(qapp):
    x = np.zeros(48000)
    x[300] = 0.8  # one loud sample, early in the first stretch
    seen = metered(AudioProcessor(), x, buffer=128)

    assert seen[0].input_db == pytest.approx(20 * np.log10(0.8), abs=0.01)
    assert seen[1].input_db < -100


def test_silence_reads_far_below_the_scale(qapp):
    seen = metered(AudioProcessor(), np.zeros(9600))
    assert seen[0].input_db == -200.0
    assert seen[0].output_db == -200.0


def test_input_that_reaches_full_scale_is_flagged(qapp):
    assert metered(AudioProcessor(), sine(1000.0, 1.0))[0].input_clipped
    assert not metered(AudioProcessor(), sine(1000.0, 0.98))[0].input_clipped


def test_output_pushed_past_full_scale_is_flagged(qapp):
    p = AudioProcessor()
    p.effects.set_gain(12.0)
    p.effects.reset()

    loud = metered(p, sine(1000.0, 0.5))[-1]

    assert loud.output_clipped
    assert not loud.input_clipped
    assert loud.output_db < 0.0  # the soft clipper keeps the output below full scale


def test_output_just_below_full_scale_is_not_flagged(qapp):
    p = AudioProcessor()
    p.effects.set_gain(5.0)  # 0.5 becomes 0.89
    p.effects.reset()
    assert not metered(p, sine(1000.0, 0.5))[-1].output_clipped


def test_bypassed_output_is_metered_as_the_input(qapp):
    p = AudioProcessor()
    p.effects.set_gain(30.0)
    p.routes[0].effects_enabled = False

    seen = metered(p, sine(1000.0, 0.25))

    assert seen[0].output_db == seen[0].input_db == pytest.approx(-12.04, abs=0.01)
    assert not seen[0].output_clipped


def test_meters_start_afresh_with_each_stream(qapp):
    p = started_processor()
    seen = []
    p.levels_changed.connect(seen.append)
    loud = to_pcm(sine(1000.0, 0.9, seconds=0.02))[:512].tobytes()
    p.pa.streams[0].feed(loud)  # not enough audio for a report yet
    assert not seen

    p.start()
    quiet = to_pcm(sine(1000.0, 0.1, seconds=0.1))
    for start in range(0, 4096, 1024):
        p.pa.streams[-1].feed(quiet[start : start + 1024].tobytes())

    assert seen[0].input_db == pytest.approx(-20.0, abs=0.05)


# --- failures while running ------------------------------------------------------


def failing_processor(qapp) -> tuple[AudioProcessor, list[str]]:
    p = started_processor()
    errors = []
    p.route_failed.connect(lambda route, message: errors.append(message))

    def broken(data):
        raise RuntimeError("filter blew up")

    p.effects.process = broken
    return p, errors


def test_processing_failure_outputs_silence_not_the_raw_voice(qapp):
    p, _ = failing_processor(qapp)
    voice = to_pcm(sine(300.0, 0.5, seconds=0.1))[:1024].tobytes()

    out = p.pa.streams[0].feed(voice)

    assert out == b"\x00" * len(voice)


def test_processing_failure_is_reported_once(qapp):
    p, errors = failing_processor(qapp)
    voice = to_pcm(sine(300.0, 0.5, seconds=0.1))[:1024].tobytes()

    for _ in range(5):
        assert p.pa.streams[0].feed(voice) == b"\x00" * len(voice)

    assert errors == ["filter blew up"]
    assert p.failed


def test_restart_clears_a_processing_failure(qapp):
    p, errors = failing_processor(qapp)
    voice = to_pcm(sine(300.0, 0.5, seconds=0.1))[:1024].tobytes()
    p.pa.streams[0].feed(voice)
    del p.effects.process  # the fault is gone

    p.start()
    out = p.pa.streams[-1].feed(voice)

    assert not p.failed
    assert np.frombuffer(out, dtype=np.int16).any()
    assert len(errors) == 1


# --- a device that goes away -------------------------------------------------------

DEVICES = "Microphone (USB Audio) and Speakers (Realtek)"


def watched_processor(qapp) -> tuple[AudioProcessor, list[str], list[str]]:
    p = started_processor()
    lost, errors = [], []
    p.stream_lost.connect(lambda devices, routes: lost.append(devices))
    p.route_failed.connect(lambda route, message: errors.append(message))
    return p, lost, errors


def test_streams_that_run_are_left_alone(qapp):
    p, lost, errors = watched_processor(qapp)
    p.check_streams()
    assert lost == []
    assert errors == []
    assert not p.failed


def test_a_stream_that_stops_by_itself_is_reported_once_with_its_devices(qapp):
    p, lost, errors = watched_processor(qapp)
    p.pa.streams[0].started = False  # as PortAudio leaves a stream whose device was unplugged

    p.check_streams()
    p.check_streams()

    assert lost == [DEVICES]
    assert errors == []  # not a processing error: the window waits for the device
    assert p.failed


def test_a_device_that_is_both_ends_of_a_route_is_named_once(qapp):
    FakePyAudio.devices = [device("USB Interface", WASAPI, inputs=1, outputs=2)]
    p = AudioProcessor()
    p.routes[0].input_device = p.routes[0].output_device = 0
    p.start()
    lost = []
    p.stream_lost.connect(lambda devices, routes: lost.append(devices))
    p.streams[0].started = False

    p.check_streams()

    assert lost == ["USB Interface"]


def test_a_lost_stream_leaves_everything_silent(qapp):
    p, _, _ = watched_processor(qapp)
    stream = p.pa.streams[0]
    stream.started = False
    p.check_streams()
    voice = to_pcm(sine(300.0, 0.5, seconds=0.1))[:1024].tobytes()

    assert stream.feed(voice) == b"\x00" * len(voice)


def test_a_stream_that_cannot_say_whether_it_runs_counts_as_stopped(qapp):
    p, lost, _ = watched_processor(qapp)

    def gone():
        raise OSError("Unanticipated host error", -9999)

    p.pa.streams[0].is_active = gone

    p.check_streams()

    assert lost == [DEVICES]


def test_streams_are_not_checked_while_stopped(qapp):
    p, lost, errors = watched_processor(qapp)
    stream = p.pa.streams[0]
    p.stop()

    p.check_streams()

    assert not stream.started
    assert lost == []
    assert errors == []


def test_a_stream_is_not_reported_lost_after_a_processing_failure(qapp):
    p, lost, errors = watched_processor(qapp)
    p.fail(p.routes, RuntimeError("filter blew up"))
    p.pa.streams[0].started = False

    p.check_streams()

    assert lost == []
    assert errors == ["filter blew up"]


# --- dropouts ----------------------------------------------------------------------

SILENT_BUFFER = bytes(2 * 1024)


@pytest.mark.parametrize(
    "flag", [pyaudio.paInputUnderflow, pyaudio.paInputOverflow, pyaudio.paOutputUnderflow, pyaudio.paOutputOverflow]
)
def test_a_buffer_portaudio_flags_as_a_dropout_is_counted(flag):
    p = started_processor()
    p.pa.streams[0].feed(SILENT_BUFFER, status=flag)
    assert p.dropouts(p.routes[0]) == 1


def test_a_buffer_with_several_flags_is_one_dropout():
    p = started_processor()
    p.pa.streams[0].feed(SILENT_BUFFER, status=pyaudio.paInputOverflow | pyaudio.paOutputUnderflow)
    assert p.dropouts(p.routes[0]) == 1


def test_priming_the_output_is_not_a_dropout():
    p = started_processor()
    p.pa.streams[0].feed(SILENT_BUFFER, status=pyaudio.paPrimingOutput)
    p.pa.streams[0].feed(SILENT_BUFFER)
    assert p.dropouts(p.routes[0]) == 0


def test_dropouts_add_up():
    p = started_processor()
    for _ in range(3):
        p.pa.streams[0].feed(SILENT_BUFFER, status=pyaudio.paOutputUnderflow)
    p.pa.streams[0].feed(SILENT_BUFFER)
    assert p.dropouts(p.routes[0]) == 3


def test_dropouts_are_not_counted_while_stopped_or_after_a_failure(qapp):
    p = started_processor()
    p.running = False
    p.pa.streams[0].feed(SILENT_BUFFER, status=pyaudio.paOutputUnderflow)
    assert p.dropouts(p.routes[0]) == 0

    p.running = True
    p.fail(p.routes, RuntimeError("filter blew up"))
    p.pa.streams[0].feed(SILENT_BUFFER, status=pyaudio.paOutputUnderflow)
    assert p.dropouts(p.routes[0]) == 0


def test_dropouts_are_kept_after_stop_and_count_from_zero_at_each_start():
    p = started_processor()
    p.pa.streams[0].feed(SILENT_BUFFER, status=pyaudio.paOutputUnderflow)

    p.stop()
    assert p.dropouts(p.routes[0]) == 1

    p.start()
    assert p.dropouts(p.routes[0]) == 0


@pytest.mark.parametrize("failure", ["open_error", "start_error"])
def test_a_start_that_fails_keeps_the_dropouts_of_the_last_run(failure):
    p = started_processor()
    p.pa.streams[0].feed(SILENT_BUFFER, status=pyaudio.paOutputUnderflow)
    p.stop()
    setattr(FakePyAudio, failure, OSError(-9985, "Device unavailable"))

    with pytest.raises(AudioStartError):
        p.start()

    assert p.dropouts(p.routes[0]) == 1


def test_bypass_still_passes_audio_through_untouched(qapp):
    p = started_processor()
    p.routes[0].effects_enabled = False
    voice = to_pcm(sine(300.0, 0.5, seconds=0.1))[:1024].tobytes()
    assert p.pa.streams[0].feed(voice) == voice


# --- devices ---------------------------------------------------------------------


def test_devices_are_listed_with_their_host_api():
    p = AudioProcessor()

    wasapi = p.list_devices()
    everything = p.list_devices(all_host_apis=True)

    assert [d.name for d in wasapi] == [
        "Microphone (USB Audio)",
        "Speakers (Realtek)",
        "CABLE Input (VB-Audio Virtual Cable)",
    ]
    assert {d.host_api for d in wasapi} == {"Windows WASAPI"}
    assert [d.index for d in everything] == [0, 1, 2, 3, 4]
    assert [d.is_input for d in everything] == [True, False, True, False, False]
    assert everything[0].identity == "MME: Microphone (MME)"


def test_where_there_is_no_wasapi_every_device_is_listed():
    # Linux has ALSA and perhaps JACK, macOS Core Audio alone: there is nothing to leave out.
    FakePyAudio.host_apis = [{"index": 0, "name": "ALSA"}, {"index": 1, "name": "JACK Audio Connection Kit"}]
    FakePyAudio.devices = [
        device("HDA Intel PCH: ALC892 Analog (hw:0,0)", 0, inputs=2, outputs=2),
        device("system", 1, inputs=2, outputs=2),
    ]
    p = AudioProcessor()

    listed = p.list_devices()

    assert [d.identity for d in listed] == [
        "ALSA: HDA Intel PCH: ALC892 Analog (hw:0,0)",
        "JACK Audio Connection Kit: system",
    ]
    assert listed == p.list_devices(all_host_apis=True)


def test_refresh_restarts_portaudio_to_scan_again():
    p = AudioProcessor()
    first = p.pa
    FakePyAudio.devices = [*FakePyAudio.devices, device("Headset", WASAPI, inputs=1, outputs=2)]
    assert len(p.list_devices(all_host_apis=True)) == 5

    p.refresh_devices()

    assert first.terminated
    assert p.pa is not first
    assert len(p.list_devices(all_host_apis=True)) == 6


def test_refresh_forgets_device_indexes_because_they_no_longer_mean_anything():
    p = AudioProcessor()
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS

    p.refresh_devices()

    with pytest.raises(AudioStartError, match="Select an input and an output device"):
        p.start()


def test_refresh_is_refused_while_running():
    p = started_processor()
    with pytest.raises(RuntimeError, match="while audio is running"):
        p.refresh_devices()
    assert not p.pa.terminated


def test_a_refresh_that_cannot_start_portaudio_says_why_and_lists_nothing():
    p = AudioProcessor()
    first = p.pa
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    with pytest.raises(DeviceScanError, match=r"^PortAudio could not be started \(Unanticipated host error\)$"):
        p.refresh_devices()

    assert first.terminated
    assert p.pa is None
    assert p.list_devices(all_host_apis=True) == []
    with pytest.raises(AudioStartError, match="PortAudio could not be started"):
        p.start()
    p.shut_down()  # nothing left to release, and no error


def test_portaudio_that_cannot_be_started_at_launch_lists_nothing_and_says_why():
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    p = AudioProcessor()

    assert p.pa is None
    assert p.portaudio_problem == "PortAudio could not be started (Unanticipated host error)"
    assert p.list_devices(all_host_apis=True) == []
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS
    with pytest.raises(AudioStartError, match="PortAudio could not be started"):
        p.start()
    assert not p.running
    p.shut_down()  # nothing to release, and no error


def test_a_refresh_after_portaudio_failed_at_launch_finds_the_devices():
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)
    p = AudioProcessor()
    FakePyAudio.init_error = None

    p.refresh_devices()

    assert p.portaudio_problem is None
    assert len(p.list_devices(all_host_apis=True)) == len(DEFAULT_DEVICES)
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS
    p.start()
    assert p.running
    p.shut_down()


def test_a_refresh_that_fails_keeps_its_reason():
    p = AudioProcessor()
    assert p.portaudio_problem is None
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)

    with pytest.raises(DeviceScanError):
        p.refresh_devices()

    assert p.portaudio_problem == "PortAudio could not be started (Unanticipated host error)"


def test_the_next_refresh_after_a_failed_one_finds_the_devices_again():
    p = AudioProcessor()
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)
    with pytest.raises(DeviceScanError):
        p.refresh_devices()
    FakePyAudio.init_error = None

    p.refresh_devices()

    assert len(p.list_devices(all_host_apis=True)) == len(DEFAULT_DEVICES)
    p.routes[0].input_device = MIC
    p.routes[0].output_device = SPEAKERS
    p.start()
    assert p.running
    p.shut_down()


def test_a_refresh_starts_portaudio_again_even_when_shutting_it_down_fails(monkeypatch):
    p = AudioProcessor()
    first = p.pa

    def refuse():
        raise OSError("Internal PortAudio error", -9986)

    monkeypatch.setattr(first, "terminate", refuse)

    p.refresh_devices()

    assert p.pa is not first
    assert len(p.list_devices(all_host_apis=True)) == len(DEFAULT_DEVICES)


def test_a_device_portaudio_cannot_describe_is_left_out():
    FakePyAudio.devices = [device("Going away", WASAPI, inputs=1, outputs=0, unreadable=True), *DEFAULT_DEVICES]
    p = AudioProcessor()

    listed = p.list_devices(all_host_apis=True)

    assert [d.name for d in listed] == [d["name"] for d in DEFAULT_DEVICES]
    assert [d.index for d in listed] == [1, 2, 3, 4, 5]


def test_devices_that_cannot_be_counted_are_not_listed(monkeypatch):
    p = AudioProcessor()

    def refuse():
        raise OSError("Internal PortAudio error", -9986)

    monkeypatch.setattr(p.pa, "get_device_count", refuse)

    assert p.list_devices() == []


def test_shut_down_lets_portaudio_go_even_when_shutting_it_down_fails(monkeypatch):
    p = started_processor()
    pa = p.pa
    stream = pa.streams[0]
    calls = []

    def refuse():
        calls.append("terminate")
        raise OSError("Internal PortAudio error", -9986)

    monkeypatch.setattr(pa, "terminate", refuse)

    p.shut_down()
    p.shut_down()  # nothing is tried again

    assert stream.closed
    assert p.pa is None
    assert calls == ["terminate"]


def test_shut_down_releases_portaudio_once():
    p = started_processor()
    pa = p.pa
    stream = pa.streams[0]

    p.shut_down()
    p.shut_down()

    assert stream.closed
    assert pa.terminated
    assert FakePyAudio.alive == 0
