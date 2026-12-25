"""Signal processing for OpenVChange.

Everything here works on float32 NumPy arrays and knows nothing about Qt or audio
devices, so it can be tested and reused on its own. It needs NumPy and nothing else.
"""

import math

import numpy as np
import numpy.typing as npt

from openvchange import filters
from openvchange.formant import FormantShifter
from openvchange.noise import NoiseReducer


def follow(
    levels: list[float], state: float, rising: float, falling: float
) -> tuple[npt.NDArray[np.float64], float]:
    """Follow `levels` with a one-pole filter that reacts at different speeds up and down.

    `rising` is the coefficient used while the input is above the follower, `falling`
    while it is below. Closer to 1 is slower, and 0 follows the input at once. Returns
    the follower per sample and its final value.

    Each value depends on the one before, so this cannot be done on whole arrays. It
    runs on plain Python floats, which is several times faster than looping over NumPy
    scalars, and everything around it is vectorised.
    """
    rising_in = 1 - rising
    falling_in = 1 - falling
    state = float(state)
    out = []
    append = out.append
    for level in levels:
        if level > state:
            state = rising * state + rising_in * level
        else:
            state = falling * state + falling_in * level
        append(state)
    return np.array(out, dtype=np.float64), state


def time_coefficient(time_ms: float, sample_rate: int) -> float:
    """One-pole coefficient that covers about 63% of a step in `time_ms`."""
    return math.exp(-1.0 / (time_ms * sample_rate / 1000))


# How long the expander remembers a peak. Long enough to bridge the gap between the
# peaks of a low note, short enough that the gate still starts closing promptly.
EXPANDER_DETECTOR_RELEASE_MS = 50.0

# The de-esser works on the band from 5 to 8 kHz, where "s" and "sh" sounds sit.
DEESSER_CENTER_HZ = math.sqrt(5000.0 * 8000.0)
DEESSER_Q = DEESSER_CENTER_HZ / (8000.0 - 5000.0)
DEESSER_ATTACK_MS = 1.0
DEESSER_RELEASE_MS = 50.0

# Formant shifts smaller than this, about a twentieth of a semitone, are skipped.
FORMANT_RATIO_MIN = 0.003

# A grain of the pitch shifter may start anywhere within one cycle of this frequency, so any
# voice down to it can be lined up with. The reach to either side is capped, in samples, so
# that no voice reads past the ends of the line within the range of the pitch slider.
PITCH_ALIGN_LOWEST_HZ = 60.0
PITCH_ALIGN_REACH_MAX = 800

# How much audio is compared to line grains up, in samples: over a cycle of a low voice.
PITCH_ALIGN_SAMPLES = 1024

# The longest delay, in milliseconds. The delay slider goes this far.
DELAY_MAX_MS = 10000


def delay_buffer_size(sample_rate: int) -> int:
    """How many samples the delay line needs for the longest delay at a sample rate."""
    return int(DELAY_MAX_MS * sample_rate / 1000) + 1


def write_line(line: npt.NDArray[np.float32], position: int, data: npt.NDArray[np.floating]) -> int:
    """Write `data` into a circular line from `position` on. Returns where the next sample goes.

    Only the last `len(line)` samples can stay in the line, so only those are written.
    """
    size = len(line)
    n = len(data)
    kept = data[n - size :] if n > size else data
    start = (position + n - len(kept)) % size
    line[(start + np.arange(len(kept))) % size] = kept
    return (position + n) % size


# Gain of a fully closed gate. Low enough to be inaudible, and finite so that the
# gate takes the same time to open however long it has been closed.
EXPANDER_FLOOR_DB = -80.0

# A detected level at or below this is silence, which closes the gate fully. In a long
# silence the detector decays towards zero without reaching it, and dividing by a level
# that small would overflow. At the lowest threshold and ratio the controls offer, the
# gate reaches its floor at this level anyway.
EXPANDER_SILENCE = 1e-10


class EffectsChain:
    """The effects, in the order the signal passes through them.

    Noise reduction, expander, high-pass, low-pass, bass shelf, treble shelf, de-esser,
    compressor, pitch shift, formant shift, delay, gain, soft clip.

    State is carried between calls to `process`, so audio can be fed in buffers of any
    size without clicks.
    """

    def __init__(self, sample_rate: int = 44100) -> None:
        self.sample_rate = sample_rate

        # The filters in use, by name, each with the settings it was designed for.
        # A filter is dropped when it is switched off, so that it starts afresh.
        self.filter_states = {}

        # Highest level that reached the soft clipper in the last buffer. At 1.0 and
        # above the signal would have clipped outright without it.
        self.peak_before_clipping = 0.0

        # Filter parameters
        self.low_cut = 80
        self.high_cut = 16000
        self.low_pass_enabled = False
        self.high_pass_enabled = False

        # Bass and treble (in dB, 0 = no change)
        self.bass_gain = 0.0
        self.treble_gain = 0.0
        self.bass_freq = 250
        self.treble_freq = 4000

        # Delay (in milliseconds, 0 = no delay)
        self.delay_ms = 0
        # Sized for the sample rate, which changes it (set_sample_rate)
        self.delay_buffer_size = delay_buffer_size(sample_rate)
        self.delay_buffer = np.zeros(self.delay_buffer_size, dtype=np.float32)
        self.delay_write_pos = 0

        # Noise reduction. The buffer is the length of the frames it works on, and the
        # delay it adds. The reducer is made for one length (apply_noise_reduction).
        self.noise_reduction_enabled = False
        self.noise_reduction_db = 12.0  # The most any frequency is turned down
        self.noise_reduction_buffer_ms = 20.0
        self.noise_reducer: NoiseReducer | None = None

        # Expander/Gate (replaces simple noise gate)
        self.expander_enabled = False
        self.expander_threshold = 0.01  # Linear (0-1)
        self.expander_ratio = 2.0  # 2:1 = soft, 10:1 = hard gate
        self.expander_attack_ms = 5.0  # How fast the gate opens
        self.expander_release_ms = 100.0  # How fast it closes
        self.expander_level = 0.0  # Detected signal level
        self.expander_gain_db = 0.0  # Current gain

        # Compressor
        self.compressor_enabled = False
        self.compressor_threshold_db = -10.0  # dB
        self.compressor_ratio = 4.0  # 4:1
        self.compressor_attack_ms = 10.0
        self.compressor_release_ms = 100.0
        self.compressor_makeup_db = 0.0
        self.compressor_envelope_db = -60.0  # Envelope in dB

        # De-esser
        self.deesser_enabled = False
        self.deesser_threshold_db = -20.0
        self.deesser_reduction_db = 6.0
        self.deesser_envelope = 0.0

        # Parameter smoothing
        self.gain_target = 1.0
        self.gain_smoothed = 1.0
        self.param_smooth_coeff = 0.995  # Per-sample smoothing

        # Pitch shift (in semitones, 0 = no change)
        self.pitch_semitones = 0.0
        self.pitch_window_size = 2048
        self.pitch_buffer_size = 8192
        self.pitch_buffer = np.zeros(self.pitch_buffer_size, dtype=np.float32)
        self.pitch_write_pos = 0
        # Use 4 overlapping read pointers for smoother output
        self.pitch_num_voices = 4
        self.pitch_read_pos = [0.0] * self.pitch_num_voices
        self.pitch_fade_pos = [i / self.pitch_num_voices for i in range(self.pitch_num_voices)]
        # Set while the pitch is left alone. The line is still fed then, and the voices
        # are placed behind the newest audio again when the shift is next used.
        self.pitch_idle = False

        # Set by the bypass (reset_effect_states): the delay line and the pitch line hold
        # audio from before it, which must never be heard once the effects are back.
        self.lines_stale = False

        # Formants (in semitones). At 0 they are left where the pitch shifter puts
        # them, which is shifted along with the pitch. With `formant_preserve` they
        # are first moved back to where they were in the original voice.
        self.formant_semitones = 0.0
        self.formant_preserve = False
        self.formant_shifter = FormantShifter(sample_rate)

    def set_sample_rate(self, sample_rate: int) -> None:
        if sample_rate != self.sample_rate:
            self.noise_reducer = None
            self.formant_shifter = FormantShifter(sample_rate)
            # The delay line holds the longest delay in samples, so it follows the rate.
            self.delay_buffer_size = delay_buffer_size(sample_rate)
            self.delay_buffer = np.zeros(self.delay_buffer_size, dtype=np.float32)
            self.delay_write_pos = 0
        self.sample_rate = sample_rate

    def reset(self) -> None:
        """Return to a clean state, as when a stream starts. Settings are kept."""
        self.reset_effect_states()
        self.clear_lines()

    def clear_lines(self) -> None:
        """Empty the delay line and the pitch shifter's line, as when a stream starts."""
        self.delay_buffer = np.zeros(self.delay_buffer_size, dtype=np.float32)
        self.delay_write_pos = 0
        self.pitch_buffer = np.zeros(self.pitch_buffer_size, dtype=np.float32)
        self.pitch_write_pos = self.pitch_buffer_size // 2
        self.place_pitch_voices()
        self.lines_stale = False

    def place_pitch_voices(self) -> None:
        """Put every voice half the line behind the newest audio, with their fades spread out."""
        behind = float((self.pitch_write_pos - self.pitch_buffer_size // 2) % self.pitch_buffer_size)
        self.pitch_read_pos = [behind] * self.pitch_num_voices
        self.pitch_fade_pos = [i / self.pitch_num_voices for i in range(self.pitch_num_voices)]
        self.pitch_idle = False

    def reset_effect_states(self) -> None:
        """Forget what the effects remember, so that the chain restarts cleanly.

        The bypass calls this on every buffer, so it stays cheap: filter and envelope
        state are cleared at once, and the delay and pitch lines are only marked, for
        `process()` to empty before the next buffer it processes.
        """
        self.filter_states = {}
        self.noise_reducer = None
        self.formant_shifter.reset()
        self._rest_expander()
        self._rest_compressor()
        self._rest_deesser()
        self.gain_smoothed = self.gain_target
        self.lines_stale = True

    # What each dynamics effect starts from. An effect that is switched off goes back to
    # it, so switching it on again starts afresh and not from what it heard back then.
    def _rest_expander(self) -> None:
        self.expander_level = 0.0
        self.expander_gain_db = 0.0

    def _rest_compressor(self) -> None:
        self.compressor_envelope_db = -60.0

    def _rest_deesser(self) -> None:
        self.deesser_envelope = 0.0
        self.filter_states.pop("deesser_band", None)

    def set_gain(self, gain_db: float) -> None:
        self.gain_target = 10 ** (gain_db / 20)

    def set_low_cut(self, freq: float) -> None:
        self.low_cut = freq

    def set_high_cut(self, freq: float) -> None:
        self.high_cut = freq

    def set_bass(self, gain_db: float) -> None:
        self.bass_gain = gain_db

    def set_treble(self, gain_db: float) -> None:
        self.treble_gain = gain_db

    def set_high_pass_enabled(self, enabled: bool) -> None:
        self.high_pass_enabled = enabled

    def set_low_pass_enabled(self, enabled: bool) -> None:
        self.low_pass_enabled = enabled

    def set_expander_enabled(self, enabled: bool) -> None:
        self.expander_enabled = enabled

    def set_compressor_enabled(self, enabled: bool) -> None:
        self.compressor_enabled = enabled

    def set_deesser_enabled(self, enabled: bool) -> None:
        self.deesser_enabled = enabled

    def set_pitch_num_voices(self, num: int) -> None:
        """Set the number of pitch shift voices and place them all again."""
        self.pitch_num_voices = num
        self.place_pitch_voices()

    def set_delay(self, ms: float) -> None:
        """Set delay in milliseconds (0 to DELAY_MAX_MS)."""
        self.delay_ms = ms

    def set_formant(self, semitones: float) -> None:
        """Set formant shift in semitones (-12 to +12)."""
        self.formant_semitones = semitones

    def set_formant_preserve(self, enabled: bool) -> None:
        """Keep the formants of the original voice when the pitch is shifted."""
        self.formant_preserve = enabled

    def formant_ratio(self) -> float:
        """How far the formant shifter has to move the formants it is given."""
        semitones = self.formant_semitones
        if self.formant_preserve and abs(self.pitch_semitones) >= 0.1:
            # Undo what the pitch shifter did to them.
            semitones -= self.pitch_semitones
        return 2 ** (semitones / 12.0)

    def set_pitch(self, semitones: float) -> None:
        """Set pitch shift in semitones (-12 to +12)."""
        self.pitch_semitones = semitones

    # Noise reduction setters
    def set_noise_reduction_enabled(self, enabled: bool) -> None:
        self.noise_reduction_enabled = enabled

    def set_noise_reduction(self, db: float) -> None:
        """Set how far noise is turned down, in dB."""
        self.noise_reduction_db = db

    def set_noise_reduction_buffer(self, ms: float) -> None:
        """Set how much audio the noise reduction works on at a time, in milliseconds."""
        self.noise_reduction_buffer_ms = ms

    # Expander setters
    def set_expander_threshold(self, percent: float) -> None:
        self.expander_threshold = percent / 100.0

    def set_expander_ratio(self, ratio: float) -> None:
        self.expander_ratio = ratio

    def set_expander_attack(self, ms: float) -> None:
        self.expander_attack_ms = ms

    def set_expander_release(self, ms: float) -> None:
        self.expander_release_ms = ms

    # Compressor setters
    def set_compressor_threshold(self, db: float) -> None:
        self.compressor_threshold_db = db

    def set_compressor_ratio(self, ratio: float) -> None:
        self.compressor_ratio = ratio

    def set_compressor_attack(self, ms: float) -> None:
        self.compressor_attack_ms = ms

    def set_compressor_release(self, ms: float) -> None:
        self.compressor_release_ms = ms

    def set_compressor_makeup(self, db: float) -> None:
        self.compressor_makeup_db = db

    # De-esser setters
    def set_deesser_threshold(self, db: float) -> None:
        self.deesser_threshold_db = db

    def set_deesser_reduction(self, db: float) -> None:
        self.deesser_reduction_db = db

    def apply_noise_reduction(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.floating]:
        """Turn steady background noise down, frequency by frequency.

        While it is in use this adds `noise_reducer.latency` samples of delay. The buffer
        length may be changed by another thread at any time, so it is read once here. A
        new length starts afresh, and so does switching it on again.
        """
        if not self.noise_reduction_enabled:
            self.noise_reducer = None
            return data
        buffer_ms = self.noise_reduction_buffer_ms
        reducer = self.noise_reducer
        if reducer is None or reducer.buffer_ms != buffer_ms:
            reducer = self.noise_reducer = NoiseReducer(self.sample_rate, buffer_ms)
        return reducer.process(data, self.noise_reduction_db)

    def apply_expander(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.floating]:
        """Turn the signal down while it is quieter than the threshold.

        The level is measured by a peak detector, not read off single samples, so a
        signal above the threshold passes unchanged even as its waveform crosses zero.
        The gain then opens at the attack speed and closes at the release speed.
        """
        if not self.expander_enabled:
            self._rest_expander()
            return data

        threshold = self.expander_threshold
        ratio = self.expander_ratio
        samples = data.astype(np.float64)

        # Level detector: jumps to each new peak, then decays.
        level, self.expander_level = follow(
            np.abs(samples).tolist(),
            self.expander_level,
            rising=0.0,
            falling=time_coefficient(EXPANDER_DETECTOR_RELEASE_MS, self.sample_rate),
        )

        # Below the threshold the gain falls with the distance in dB, scaled by the
        # ratio (2:1 turns 1 dB below into 2 dB below), down to the floor. Silence
        # closes the gate fully, and a threshold of zero leaves nothing below it.
        target_db = np.full(len(samples), EXPANDER_FLOOR_DB)
        target_db[level >= threshold] = 0.0
        below = (level < threshold) & (level > EXPANDER_SILENCE)
        db_below = 20 * np.log10(threshold / level[below])
        target_db[below] = np.maximum(-db_below * (ratio - 1), EXPANDER_FLOOR_DB)

        # Smooth the gain in dB, which is how loudness is heard: opening uses the
        # attack, closing the release.
        gain_db, self.expander_gain_db = follow(
            target_db.tolist(),
            self.expander_gain_db,
            rising=time_coefficient(self.expander_attack_ms, self.sample_rate),
            falling=time_coefficient(self.expander_release_ms, self.sample_rate),
        )
        return (samples * 10 ** (gain_db / 20)).astype(data.dtype)

    def apply_deesser(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.floating]:
        """Turn down the sibilant band, and only that band, while it is too loud.

        The band is limited to the threshold: it is turned down by as much as it
        exceeds the threshold, up to the reduction setting. Everything outside the
        band passes unchanged.
        """
        if not self.deesser_enabled or DEESSER_CENTER_HZ >= 0.45 * self.sample_rate:
            # Off, or the band does not fit below half the sample rate.
            self._rest_deesser()
            return data

        samples = data.astype(np.float64)
        band = self.filtered("deesser_band", samples, filters.bandpass, DEESSER_CENTER_HZ, DEESSER_Q)

        # How loud the band is
        envelope, self.deesser_envelope = follow(
            np.abs(band).tolist(),
            self.deesser_envelope,
            rising=time_coefficient(DEESSER_ATTACK_MS, self.sample_rate),
            falling=time_coefficient(DEESSER_RELEASE_MS, self.sample_rate),
        )

        # The reduction follows the envelope, so it moves as smoothly as the envelope.
        envelope_db = 20 * np.log10(np.maximum(envelope, 1e-10))
        reduction_db = np.clip(envelope_db - self.deesser_threshold_db, 0.0, self.deesser_reduction_db)
        band_gain = 10 ** (-reduction_db / 20)

        # Take away the share of the band that has to go. The filter never turns the
        # phase by more than a quarter cycle, so this can only reduce, never boost.
        return (samples - (1 - band_gain) * band).astype(data.dtype)

    def apply_compressor(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.floating]:
        """Apply dynamic range compression with attack/release."""
        if not self.compressor_enabled:
            self._rest_compressor()
            return data

        attack_coeff = time_coefficient(self.compressor_attack_ms, self.sample_rate)
        release_coeff = time_coefficient(self.compressor_release_ms, self.sample_rate)

        threshold_db = self.compressor_threshold_db
        ratio = self.compressor_ratio
        makeup_linear = 10 ** (self.compressor_makeup_db / 20)

        # Convert to dB in the precision of the input, with a floor to avoid log(0)
        level = np.abs(data)
        silent = level < 1e-10
        level_db = (20 * np.log10(np.where(silent, 1.0, level).astype(data.dtype))).astype(np.float64)
        level_db[silent] = -200.0

        # Envelope follower in dB domain
        envelope_db, self.compressor_envelope_db = follow(
            level_db.tolist(), self.compressor_envelope_db, rising=attack_coeff, falling=release_coeff
        )

        # Calculate gain reduction
        gain_reduction_db = np.where(envelope_db > threshold_db, (envelope_db - threshold_db) * (1 - 1 / ratio), 0.0)

        # Apply gain reduction and makeup
        gain_linear = 10 ** (-gain_reduction_db / 20) * makeup_linear
        return (data.astype(np.float64) * gain_linear).astype(data.dtype)

    def apply_pitch_shift(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.floating]:
        """Apply pitch shift using multi-pointer delay line with crossfade.

        Multiple read pointers traverse a circular buffer at the shifted rate.
        Each pointer has an independent fade phase that controls its amplitude.
        When the fade of a pointer reaches zero, it resets to a new position, chosen so that
        the waves of the pointers line up (`_pitch_restart_position`).
        More pointers = smoother sound with less artifacts.

        Below a tenth of a semitone `data` is passed on as it is, but still written into
        the line, so that the voices read recent audio when the shift is used again.
        """
        if abs(self.pitch_semitones) < 0.1:
            self.pitch_write_pos = write_line(self.pitch_buffer, self.pitch_write_pos, data)
            self.pitch_idle = True
            return data
        if self.pitch_idle:
            self.place_pitch_voices()

        samples = data.astype(np.float32)
        output = np.empty(len(samples), dtype=np.float32)
        # A piece ends where a voice restarts, since where it does so depends on the audio up
        # to there. That also keeps it shorter than the line.
        start = 0
        while start < len(samples):
            piece = samples[start : start + self._pitch_samples_to_restart(len(samples) - start)]
            output[start : start + len(piece)] = self._pitch_shift_piece(piece)
            start += len(piece)
        return output

    def _pitch_shift_piece(self, piece: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
        """Shift a piece that fits in the line and in which a voice restarts at its last sample at most."""
        n = len(piece)
        size = self.pitch_buffer_size
        buf = self.pitch_buffer
        write_start = self.pitch_write_pos
        shift_factor = 2 ** (self.pitch_semitones / 12.0)

        # Write the whole piece first, keeping what it overwrites: a voice reading a
        # slot before its sample has been written must still see the old content.
        written = (write_start + np.arange(n)) % size
        overwritten = buf[written].copy()
        buf[written] = piece
        sample_index = np.arange(n)

        mixed = np.zeros(n, dtype=np.float64)
        total_weight = np.zeros(n, dtype=np.float64)
        for v in range(self.pitch_num_voices):
            positions, fades = self._pitch_voice_path(v, n, shift_factor)

            # Read with linear interpolation
            whole = positions.astype(np.int64)
            frac = positions - whole
            idx = whole % size
            sample = self._pitch_read(idx, sample_index, write_start, overwritten) * (1 - frac) + (
                self._pitch_read((idx + 1) % size, sample_index, write_start, overwritten) * frac
            )

            # Hann window for crossfade
            fade = 0.5 * (1.0 - np.cos(2.0 * np.pi * fades))
            mixed += sample * fade
            total_weight += fade

        self.pitch_write_pos = (write_start + n) % size
        for v in range(self.pitch_num_voices):
            if self.pitch_fade_pos[v] >= 1.0:
                self.pitch_fade_pos[v] -= 1.0
                self.pitch_read_pos[v] = self._pitch_restart_position(v)

        audible = total_weight > 0.001
        return np.where(audible, mixed / np.where(audible, total_weight, 1.0), 0.0).astype(np.float32)

    def _pitch_samples_to_restart(self, limit: int) -> int:
        """How many samples until the next voice completes its fade, at most `limit`."""
        fade_inc = 1.0 / self.pitch_window_size
        # The fades advance by repeated addition, so the last step is found the same way.
        steps = np.full(min(limit, int((1.0 - max(self.pitch_fade_pos)) / fade_inc) + 2) + 1, fade_inc)
        steps[0] = max(self.pitch_fade_pos)
        done = np.add.accumulate(steps)[1:] >= 1.0
        return int(np.argmax(done)) + 1 if done.any() else len(done)

    def _pitch_restart_position(self, v: int) -> float:
        """Where voice `v` starts its next grain: about half the line behind the newest sample.

        Voices that read the wave at different points of its cycle cancel each other out and
        put the rhythm of the grains in place of the pitch. So the grain starts, within
        `PITCH_ALIGN_LOWEST_HZ`'s cycle around that point, where the audio is most like what
        the voice that started last is about to read. A single voice carries on from itself.
        """
        size = self.pitch_buffer_size
        others = [u for u in range(self.pitch_num_voices) if u != v]
        last = min(others, key=self.pitch_fade_pos.__getitem__) if others else v
        anchor = int(self.pitch_read_pos[last])
        frac = self.pitch_read_pos[last] - anchor
        middle = self.pitch_write_pos - 1 - size // 2
        reach = min(int(self.sample_rate / PITCH_ALIGN_LOWEST_HZ / 2), PITCH_ALIGN_REACH_MAX)

        def read(start: int, count: int) -> npt.NDArray[np.float64]:
            return self.pitch_buffer[(start + np.arange(count)) % size].astype(np.float64)

        wanted = read(anchor, PITCH_ALIGN_SAMPLES)
        around = read(middle - reach, PITCH_ALIGN_SAMPLES + 2 * reach)
        energy = np.concatenate(([0.0], np.cumsum(around * around)))
        energy = np.maximum(energy[PITCH_ALIGN_SAMPLES:] - energy[:-PITCH_ALIGN_SAMPLES], 0.0)
        likeness = np.correlate(around, wanted, "valid") / (np.sqrt(energy * np.dot(wanted, wanted)) + 1e-9)
        # Of places that fit equally well, as in silence or a steady tone, take the middle one.
        likeness -= 0.01 * np.abs(np.arange(-reach, reach + 1)) / reach
        return float((middle - reach + int(np.argmax(likeness))) % size) + frac

    def _pitch_read(
        self,
        idx: npt.NDArray[np.int64],
        sample_index: npt.NDArray[np.int64],
        write_start: int,
        overwritten: npt.NDArray[np.float32],
    ) -> npt.NDArray[np.float64]:
        """Buffer content at `idx` as each sample would have seen it."""
        values = self.pitch_buffer[idx].astype(np.float64)
        # Slots this piece wrote to, counted from its first sample.
        slot = (idx - write_start) % self.pitch_buffer_size
        not_yet_written = (slot < len(overwritten)) & (slot > sample_index)
        values[not_yet_written] = overwritten[slot[not_yet_written]]
        return values

    def _pitch_voice_path(
        self, v: int, n: int, shift_factor: float
    ) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
        """Read position and fade phase of one voice for each of the next `n` samples.

        Both advance by repeated addition, which `np.add.accumulate` reproduces exactly.
        The run is cut wherever the read position wraps.
        """
        size = self.pitch_buffer_size
        steps = np.full(n + 1, 1.0 / self.pitch_window_size)
        steps[0] = self.pitch_fade_pos[v]
        fades = np.add.accumulate(steps)
        positions = np.empty(n, dtype=np.float64)
        read_pos = self.pitch_read_pos[v]

        done = 0
        while done < n:
            steps = np.full(n - done + 1, shift_factor)
            steps[0] = read_pos
            run = np.add.accumulate(steps)
            wrapped = run[1:] >= size
            count = int(np.argmax(wrapped)) + 1 if wrapped.any() else n - done
            positions[done : done + count] = run[:count]
            read_pos = float(run[count])
            if read_pos >= size:
                read_pos -= size
            done += count

        self.pitch_read_pos[v] = read_pos
        self.pitch_fade_pos[v] = float(fades[n])
        return positions, fades[:n]

    def apply_formant_shift(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.floating]:
        """Move the formants, unless they are to stay where they are.

        While it is in use this adds `formant_shifter.latency` samples of delay.
        """
        ratio = self.formant_ratio()
        if abs(ratio - 1.0) < FORMANT_RATIO_MIN:
            if self.formant_shifter.active:
                self.formant_shifter.reset()
            return data
        return self.formant_shifter.process(data, ratio)

    def apply_delay(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.float32]:
        """Delay the signal through a circular buffer."""
        size = self.delay_buffer_size
        delay_samples = min(int(self.delay_ms * self.sample_rate / 1000), size - 1)
        buf = self.delay_buffer
        write_pos = self.delay_write_pos
        samples = data.astype(np.float32)
        output = np.empty(len(samples), dtype=np.float32)

        # Work in pieces no longer than the buffer, so a piece never overwrites itself.
        for start in range(0, len(samples), size):
            piece = samples[start : start + size]
            n = len(piece)
            out = output[start : start + n]

            # The first `delay_samples` outputs are older than this piece, so read them
            # before the piece is written. The rest come from the piece itself.
            from_buffer = min(n, delay_samples)
            out[:from_buffer] = buf[(write_pos - delay_samples + np.arange(from_buffer)) % size]
            out[from_buffer:] = piece[: n - from_buffer]

            buf[(write_pos + np.arange(n)) % size] = piece
            write_pos = (write_pos + n) % size

        self.delay_write_pos = write_pos
        return output

    def apply_gain(self, data: npt.NDArray[np.floating]) -> npt.NDArray[np.floating]:
        """Apply the output gain, gliding towards a new setting instead of jumping."""
        target = self.gain_target
        gain = self.gain_smoothed
        step = 1 - self.param_smooth_coeff
        n = len(data)

        # Follow the glide sample by sample until it stops moving, which it has
        # already done unless the gain was changed a moment ago.
        gains = None
        for i in range(n):
            moved = gain + (target - gain) * step
            if moved == gain:
                break
            if gains is None:
                gains = np.empty(n, dtype=np.float64)
            gain = moved
            gains[i] = gain
        else:
            i = n
        self.gain_smoothed = gain

        # Multiply in double precision and round once, whatever the input type.
        samples = data.astype(np.float64)
        if gains is None:
            return (samples * gain).astype(data.dtype)
        gains[i:] = gain
        return (samples * gains).astype(data.dtype)

    def filtered(self, name: str, data: npt.NDArray[np.floating], design, freq: float, *params: float) -> npt.NDArray[np.float64]:
        """Run `data` through the filter called `name`.

        `design` is one of the functions in `filters`. The filter is designed again
        only when its settings or the sample rate change, and it keeps its state from
        buffer to buffer and across a redesign, so neither causes a click.
        """
        settings = (design, freq, self.sample_rate, *params)
        state = self.filter_states.get(name)
        if state is None:
            biquad = filters.Biquad(design(freq, self.sample_rate, *params), float(data[0]))
            self.filter_states[name] = (settings, biquad)
        elif state[0] != settings:
            biquad = state[1]
            biquad.set_coefficients(design(freq, self.sample_rate, *params))
            self.filter_states[name] = (settings, biquad)
        else:
            biquad = state[1]
        return biquad.process(data)

    def process(self, data: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
        """Run one buffer of samples in [-1, 1] through the chain."""
        if len(data) == 0:
            return data

        # The effects were bypassed: what the lines held from before must not come back.
        if self.lines_stale:
            self.clear_lines()

        # Noise reduction. First, since it learns the noise from the untouched input: a
        # gate before it would hide the noise between words.
        data = self.apply_noise_reduction(data)

        # Expander/Gate (smooth envelope-based)
        data = self.apply_expander(data)

        # High-pass filter (remove low frequencies)
        if self.high_pass_enabled and self.low_cut > 20:
            if self.low_cut < self.sample_rate / 2:
                data = self.filtered("highpass", data, filters.highpass, self.low_cut)
        else:
            self.filter_states.pop("highpass", None)

        # Low-pass filter (remove high frequencies)
        if self.low_pass_enabled and self.high_cut < (self.sample_rate / 2 - 100):
            data = self.filtered("lowpass", data, filters.lowpass, self.high_cut)
        else:
            self.filter_states.pop("lowpass", None)

        # Bass shelf filter
        if abs(self.bass_gain) > 0.5:
            data = self.filtered("bass", data, filters.shelf, self.bass_freq, self.bass_gain, False)
        else:
            self.filter_states.pop("bass", None)

        # Treble shelf filter. Left out, as the low-pass is, unless its frequency is more than
        # 100 Hz below half the sample rate: at 8000 Hz, which headsets run at during calls, 4 kHz is half
        # of it. Nothing lies above it there, the design does nothing, and its poles sit on
        # the unit circle, where a redesign (Biquad.set_coefficients) cannot carry it on.
        if abs(self.treble_gain) > 0.5 and self.treble_freq < self.sample_rate / 2 - 100:
            data = self.filtered("treble", data, filters.shelf, self.treble_freq, self.treble_gain, True)
        else:
            self.filter_states.pop("treble", None)

        # De-esser (before compressor)
        data = self.apply_deesser(data)

        # Compressor
        data = self.apply_compressor(data)

        # Apply pitch shift. Left alone, it passes the data on and keeps its line fed.
        data = self.apply_pitch_shift(data)

        # Apply formant shift
        data = self.apply_formant_shift(data)

        # Apply delay
        if self.delay_ms > 0:
            data = self.apply_delay(data)
        else:
            # Keep the line fed, so that a delay set later starts from recent audio.
            self.delay_write_pos = write_line(self.delay_buffer, self.delay_write_pos, data)

        # Apply gain (smoothed to prevent clicks)
        data = self.apply_gain(data)

        # Soft clipping using tanh for smoother limiting
        self.peak_before_clipping = float(np.max(np.abs(data)))
        return np.tanh(data)
