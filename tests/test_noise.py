"""Noise reduction, measured on synthetic voices in noise whose level is known."""

import numpy as np
import pytest

from openvchange.__main__ import MainWindow
from openvchange.dsp import EffectsChain
from openvchange.noise import NoiseReducer
from tests.helpers import SAMPLE_RATE, buzz, db, make_processor, process, rms, sine, voice_like, vowel

BUFFERS_MS = [10, 20, 40, 80]


def hiss(seconds: float, level: float = 0.01, sample_rate: int = SAMPLE_RATE, seed: int = 0) -> np.ndarray:
    return level * np.random.default_rng(seed).standard_normal(int(seconds * sample_rate))


def reduce(x: np.ndarray, buffer_ms: float = 20, amount: float = 20.0, chunk: int = 1024) -> np.ndarray:
    """The output, moved back by the delay so that it lines up with the input."""
    reducer = NoiseReducer(SAMPLE_RATE, buffer_ms)
    out = np.concatenate([reducer.process(x[i : i + chunk], amount) for i in range(0, len(x) - chunk + 1, chunk)])
    return out[reducer.latency :]


@pytest.fixture(scope="module")
def speech():
    """Vowels of about 0.7 s with pauses between, and where the voice is on and off."""
    n = 5 * SAMPLE_RATE
    voice = np.resize(vowel(buzz(150.0)), n)
    on = np.sin(2 * np.pi * 0.8 * np.arange(n) / SAMPLE_RATE) > -0.2
    envelope = np.convolve(on, np.ones(960) / 960, "same")
    return 0.1 * voice / rms(voice) * envelope, envelope > 0.999, envelope < 0.001


# --- the reducer on its own ------------------------------------------------------


@pytest.mark.parametrize("sample_rate", [16000, 22050, 44100, 48000, 96000])
@pytest.mark.parametrize("buffer_ms", BUFFERS_MS)
def test_the_delay_is_the_buffer_length(sample_rate, buffer_ms):
    reducer = NoiseReducer(sample_rate, buffer_ms)
    assert reducer.latency == reducer.frame_size == 4 * reducer.hop
    assert 1000 * reducer.latency / sample_rate == pytest.approx(buffer_ms, abs=0.15)


@pytest.mark.parametrize("buffer_ms", BUFFERS_MS)
def test_no_reduction_returns_the_input_delayed(buffer_ms):
    x = voice_like(1.0)
    out = reduce(x, buffer_ms, amount=0.0)
    assert np.max(np.abs(out - x[: len(out)])) < 1e-6


@pytest.mark.parametrize("buffer_ms", BUFFERS_MS)
@pytest.mark.parametrize("amount", [6.0, 12.0, 20.0])
def test_steady_noise_is_turned_down_by_the_amount(buffer_ms, amount):
    x = hiss(4.0)
    out = reduce(x, buffer_ms, amount)
    settled = slice(2 * SAMPLE_RATE, len(out))
    assert db(rms(out[settled]) / rms(x[settled])) == pytest.approx(-amount, abs=1.5)


@pytest.mark.parametrize("buffer_ms", BUFFERS_MS)
def test_a_voice_in_noise_keeps_its_level_and_loses_noise(speech, buffer_ms):
    voice, on, off = speech
    x = voice + hiss(5.0)
    out = reduce(x, buffer_ms)
    on, off = (part[: len(out)] & (np.arange(len(out)) > 2 * SAMPLE_RATE) for part in (on, off))
    voice, x = voice[: len(out)], x[: len(out)]

    assert db(rms(out[off]) / rms(x[off])) < -14.0
    assert db(rms(out[on]) / rms(voice[on])) == pytest.approx(0.0, abs=0.5)
    # Nearer to the clean voice than the input was, also while the voice is there.
    assert rms((out - voice)[on]) < rms((x - voice)[on])


def test_a_longer_buffer_cleans_better_between_the_harmonics(speech):
    voice, on, _ = speech
    x = voice + hiss(5.0)
    # The last vowel that is over before the end, without its first tenth of a second
    start = np.flatnonzero(np.diff(on.astype(int)) == 1)[-2] + SAMPLE_RATE // 10
    held = slice(start, start + SAMPLE_RATE * 2 // 5)
    window = np.blackman(held.stop - held.start)
    freqs = np.fft.rfftfreq(len(window), 1 / SAMPLE_RATE)
    between = (np.abs((freqs / 150.0) % 1 - 0.5) < 0.15) & (freqs > 300) & (freqs < 4000)

    def level(signal):
        return db(rms(np.abs(np.fft.rfft(window * signal[held]))[between]))

    changes = [level(reduce(x, buffer_ms)) - level(x) for buffer_ms in BUFFERS_MS]

    # Measured: about -1, -3, -7 and -12 dB.
    assert changes == sorted(changes, reverse=True)
    assert changes[0] > -2.0
    assert changes[-1] < -9.0


def test_noise_that_gets_louder_is_learned_again():
    x = np.concatenate([hiss(2.0, 0.003), hiss(4.0, 0.03, seed=1)])
    out = reduce(x)
    end = slice(5 * SAMPLE_RATE, len(out))
    assert db(rms(out[end]) / rms(x[end])) == pytest.approx(-20.0, abs=1.5)


def test_noise_is_known_at_once_after_a_silence():
    # As from a microphone that is muted and unmuted: the silence is not the noise.
    x = np.concatenate([hiss(3.0), np.zeros(SAMPLE_RATE), hiss(1.0, seed=1)])
    out = reduce(x)
    after = slice(4 * SAMPLE_RATE + SAMPLE_RATE // 10, len(out))
    assert db(rms(out[after]) / rms(x[after])) < -17.0


def test_silence_stays_silent():
    assert not reduce(np.zeros(20000)).any()


@pytest.mark.parametrize("chunk", [77, 128, 4096])
@pytest.mark.parametrize("buffer_ms", BUFFERS_MS)
def test_output_does_not_depend_on_the_buffer_size(chunk, buffer_ms):
    x = voice_like(1.0)
    reference = reduce(x, buffer_ms)
    out = reduce(x, buffer_ms, chunk=chunk)
    n = min(len(out), len(reference))
    assert np.array_equal(out[:n], reference[:n])


def test_reset_forgets_what_was_heard():
    x = voice_like(0.5)
    reducer = NoiseReducer(SAMPLE_RATE, 20)
    first = reducer.process(x, 12.0)
    reducer.reset()
    assert np.array_equal(reducer.process(x, 12.0), first)


# --- in the chain ------------------------------------------------------------------


def test_it_is_off_by_default_and_then_skipped_entirely():
    chain = EffectsChain(SAMPLE_RATE)
    x = voice_like(0.1).astype(np.float32)
    assert chain.apply_noise_reduction(x) is x


def test_the_buffer_length_can_change_while_audio_runs():
    chain = make_processor(noise_reduction_enabled=True, noise_reduction_buffer_ms=20.0).effects
    x = voice_like(0.1).astype(np.float32)
    chain.process(x)
    first = chain.noise_reducer
    chain.process(x)
    assert chain.noise_reducer is first

    chain.set_noise_reduction_buffer(40.0)
    assert len(chain.process(x)) == len(x)
    assert chain.noise_reducer.latency == 1920


def test_the_buffer_length_follows_the_sample_rate():
    chain = make_processor(noise_reduction_enabled=True).effects
    x = voice_like(0.1).astype(np.float32)
    chain.process(x)
    chain.set_sample_rate(96000)
    chain.process(x)
    assert chain.noise_reducer.latency == 1920


def test_switching_it_off_forgets_the_noise():
    chain = make_processor(noise_reduction_enabled=True).effects
    x = voice_like(0.1).astype(np.float32)
    chain.process(x)
    chain.set_noise_reduction_enabled(False)
    chain.process(x)
    assert chain.noise_reducer is None


def test_the_gate_does_not_hide_the_noise_from_it():
    # A gate that opens for the voice alone. Were it first, it would leave silence to learn from.
    x = hiss(4.0, 0.005)
    x[3 * SAMPLE_RATE :] += sine(1000.0, 0.3)
    settings = {"noise_reduction_enabled": True, "noise_reduction_db": 20.0}
    p = make_processor(expander_enabled=True, expander_threshold_percent=5.0, **settings)
    process(p, x[: 3 * SAMPLE_RATE])
    out = process(p, x[3 * SAMPLE_RATE :])[SAMPLE_RATE // 4 : SAMPLE_RATE // 2]

    spectrum = np.abs(np.fft.rfft(out * np.hanning(len(out))))
    raw = x[3 * SAMPLE_RATE + SAMPLE_RATE // 4 :][: len(out)]
    before = np.abs(np.fft.rfft(raw * np.hanning(len(out))))
    high = np.fft.rfftfreq(len(out), 1 / SAMPLE_RATE) > 6000
    assert db(rms(spectrum[high]) / rms(before[high])) < -15.0


# --- in the window -----------------------------------------------------------------


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.close()


def test_the_controls_drive_the_engine(window):
    route = window.route
    assert not route.effects.noise_reduction_enabled
    assert not route.noise_buffer_combo.isEnabled()

    route.noise_checkbox.setChecked(True)
    route.noise_amount_slider.setValue(25)
    route.noise_buffer_combo.setCurrentIndex(route.noise_buffer_combo.findData(40))

    assert route.noise_buffer_combo.isEnabled()
    assert route.effects.noise_reduction_enabled
    assert route.effects.noise_reduction_db == 25
    assert route.noise_amount_label.text() == "25 dB"
    assert route.effects.noise_reduction_buffer_ms == 40


def test_the_settings_are_part_of_a_preset(window):
    route = window.route
    settings = {"noise_reduction_enabled": True, "noise_reduction_amount": 30, "noise_reduction_buffer": 80}
    assert route.apply_preset(settings) == []
    assert settings.items() <= route.get_preset().items()

    window.on_reset_defaults()
    assert not route.noise_checkbox.isChecked()
    assert route.noise_buffer_combo.currentData() == 20


def test_an_unknown_buffer_length_is_left_out_with_a_note(window):
    notes = window.route.apply_preset({"noise_reduction_buffer": 33})
    assert window.route.noise_buffer_combo.currentData() == 20
    assert len(notes) == 1


def test_the_settings_survive_a_restart(qapp):
    w = MainWindow()
    w.route.noise_checkbox.setChecked(True)
    w.route.noise_buffer_combo.setCurrentIndex(w.route.noise_buffer_combo.findData(10))
    w.close()

    w = MainWindow()

    assert w.route.effects.noise_reduction_enabled
    assert w.route.effects.noise_reduction_buffer_ms == 10
    w.close()
