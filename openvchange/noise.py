"""Taking steady background noise, such as a fan or hiss, out of a voice.

`NoiseReducer` works on short overlapping frames. For every frequency it keeps an estimate
of how loud the noise is there, and turns the frequency down while there is little more
than noise in it. Unlike the expander, which turns everything down between words, it also
works while someone speaks, at the frequencies the voice leaves free.

Nobody has to record the noise first. A voice comes and goes at each frequency, while
steady noise is always there, so the quietest a frequency has been over the last second
and a half is the noise. A sound that holds still for longer than that is taken for noise.

The length of the frames is the buffer length the user sets. A long one tells frequencies
apart that lie close together, so noise is removed from between the harmonics of a voice,
but the output is one frame behind the input and sudden sounds are smeared over the frame.

Nothing here depends on Qt or on audio devices.
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt

from openvchange.frames import OVERLAP, FrameProcessor

# How far back the quietest moment is looked for, and in how many blocks. The oldest block
# is dropped as a whole, so what is really covered varies by one block.
MEMORY_SECONDS = 1.5
MEMORY_BLOCKS = 8

# The power of each frequency is averaged over about this many frames before its
# quietest moment is looked for: single frames of noise vary far too much. With long frames
# that would take so long that the voice before a short pause still counted during it, so
# it is never over more than this time.
AVERAGED_HOPS = 12
AVERAGED_SECONDS_MAX = 0.08

# How much of the previous frame's result goes into the estimate of how far a frequency is
# above the noise. Close to 1 keeps single frequencies from flickering, which is heard as
# "musical" noise.
STEADINESS = 0.98

# A hop whose samples all stay below this holds no sound at all: 16-bit audio cannot hold
# anything quieter but zero.
SILENCE = 1e-5


def frame_size(sample_rate: int, buffer_ms: float) -> int:
    """The number of samples nearest to `buffer_ms` that the frames can overlap by."""
    return max(1, round(sample_rate * buffer_ms / 1000 / OVERLAP)) * OVERLAP


def bias(hops: float, averaged: float) -> float:
    """How far the average of the noise lies above its quietest moment, as a factor.

    It grows with the number of frames the quietest is chosen from (`hops`), and shrinks
    with the number each value is averaged over. Fitted to measurements on white noise.
    """
    return max(1.0, 1 + (0.66 + 0.2 * math.log2(hops / 75)) * (12 / averaged) ** 0.93)


class NoiseReducer(FrameProcessor):
    """Turns down what is steady at each frequency, on a continuous stream."""

    def __init__(self, sample_rate: int, buffer_ms: float) -> None:
        super().__init__(sample_rate, frame_size(sample_rate, buffer_ms))
        self.buffer_ms = buffer_ms
        hops = MEMORY_SECONDS * sample_rate / self.hop
        self.block_hops = max(1, round(hops / MEMORY_BLOCKS))
        self.averaged = min(AVERAGED_HOPS, max(1, round(AVERAGED_SECONDS_MAX * sample_rate / self.hop)))
        self.averaging = math.exp(-1.0 / self.averaged)
        self.bias = bias(hops, self.averaged)

    def reset(self) -> None:
        """Forget everything heard so far, the noise too."""
        super().reset()
        bins = self.frame_size // 2 + 1
        self.power_sum = np.zeros(bins)  # weighted sum of the power of the frames so far
        self.weight = 0.0  # of the frames in that sum
        self.learned = 0  # frames learned from, counted up to `averaged`
        self.block_minimum = np.full(bins, np.inf)  # the quietest of the block being filled
        self.block_count = 0
        self.older_minima: list[npt.NDArray[np.float64]] = []  # of the blocks before it
        self.speech = np.zeros(bins)  # power left in the previous frame
        # Frames that still reach back into silence. The stream starts after silence.
        self.partly_silent = OVERLAP - 1

    def noise(self) -> npt.NDArray[np.float64] | None:
        """The power of the noise at each frequency, or None before anything was heard."""
        if self.learned == 0:
            return None
        if self.learned < self.averaged:
            # Too early to tell noise from voice: take what was heard so far for noise.
            return self.power_sum / self.weight
        return self.bias * np.minimum.reduce([self.block_minimum, *self.older_minima])

    def learn(self, power: npt.NDArray[np.float64]) -> None:
        """Take one more frame into account in the estimate of the noise."""
        # Divided by the weight, the sum is a true average from the first frame on.
        self.power_sum = self.averaging * self.power_sum + (1 - self.averaging) * power
        self.weight = self.averaging * self.weight + (1 - self.averaging)
        if self.learned < self.averaged:
            self.learned += 1
            if self.learned < self.averaged:
                return

        self.block_minimum = np.minimum(self.block_minimum, self.power_sum / self.weight)
        self.block_count += 1
        if self.block_count == self.block_hops:
            self.older_minima = [*self.older_minima, self.block_minimum][-(MEMORY_BLOCKS - 1) :]
            self.block_minimum = self.power_sum / self.weight
            self.block_count = 0

    def gains(self, power: npt.NDArray[np.float64], floor: float) -> npt.NDArray[np.float64]:
        """How much to scale each frequency, from `floor` for noise alone up to 1."""
        # Silence (a muted microphone) says nothing about the noise, and as the quietest
        # moment it would hide the noise until it is forgotten again.
        if np.max(np.abs(self.recent[-self.hop :])) < SILENCE:
            self.partly_silent = OVERLAP
        if self.partly_silent:
            self.partly_silent -= 1
        else:
            self.learn(power)

        noise = self.noise()
        if noise is None:
            return np.ones_like(power)
        noise = np.maximum(noise, 1e-20)

        # A Wiener filter. How far the voice is above the noise is taken mostly from the
        # frame before (the "decision-directed" estimate of Ephraim and Malah).
        ratio = STEADINESS * self.speech / noise + (1 - STEADINESS) * np.maximum(power / noise - 1, 0)
        gains = np.maximum(ratio / (1 + ratio), floor)
        self.speech = gains**2 * power
        return gains

    def process(self, data: npt.NDArray[np.floating], reduction_db: float) -> npt.NDArray[np.float32]:
        """Clean the next buffer. No frequency is turned down by more than `reduction_db`."""
        floor = 10 ** (-reduction_db / 20)
        return self.run(data, lambda spectrum: spectrum * self.gains(np.abs(spectrum) ** 2, floor))
