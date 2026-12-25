"""Working on the spectrum of a continuous stream, one short overlapping frame at a time.

What `FormantShifter` and `NoiseReducer` have in common: audio comes in as buffers of any
size, is cut into frames that each start a quarter of a frame after the one before, and the
changed frames are added together again on the way out.

Nothing here depends on Qt or on audio devices.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import numpy.typing as npt

# Each frame starts a quarter of a frame after the one before.
OVERLAP = 4


class FrameProcessor:
    """Runs a function over the spectrum of each frame of a stream.

    Audio can be fed in buffers of any size and the result does not depend on the
    size. The output is `latency` samples behind the input. Spectra that are left as
    they are give back the input.
    """

    def __init__(self, sample_rate: int, frame_size: int) -> None:
        self.sample_rate = sample_rate
        self.frame_size = frame_size
        self.hop = frame_size // OVERLAP
        self.latency = frame_size

        # The square root of a Hann window on the way in and again on the way out.
        # Their product is a Hann window, and Hann windows a quarter apart add up to
        # a constant, which is divided out here.
        hann = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame_size) / frame_size)
        self.window = np.sqrt(hann) / np.sqrt(OVERLAP / 2)
        self.reset()

    def reset(self) -> None:
        """Forget everything heard so far."""
        n = self.frame_size
        self.recent = np.zeros(n)  # the last frame's worth of input
        self.mix = np.zeros(n)  # frames being added together on their way out
        self.pending = np.zeros(0)  # input that does not fill a hop yet
        self.ready = np.zeros(self.hop)  # output waiting to be collected
        self.active = False

    def run(
        self,
        data: npt.NDArray[np.floating],
        change: Callable[[npt.NDArray[np.complex128]], npt.NDArray[np.complex128]],
    ) -> npt.NDArray[np.float32]:
        """Process the next buffer, passing the spectrum of each frame through `change`."""
        self.active = True
        n = len(data)
        hop = self.hop
        pending = np.concatenate([self.pending, data.astype(np.float64)])
        produced = [self.ready]

        for start in range(0, len(pending) - hop + 1, hop):
            self.recent = np.concatenate([self.recent[hop:], pending[start : start + hop]])
            spectrum = change(np.fft.rfft(self.recent * self.window))
            self.mix += np.fft.irfft(spectrum, n=self.frame_size) * self.window
            produced.append(self.mix[:hop].copy())
            self.mix = np.concatenate([self.mix[hop:], np.zeros(hop)])

        self.pending = pending[len(pending) - len(pending) % hop :]
        out = np.concatenate(produced)
        self.ready = out[n:]
        return out[:n].astype(np.float32)
