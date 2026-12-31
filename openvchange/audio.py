"""Audio streaming for OpenVChange: devices, the PortAudio streams, and the level meter."""

import logging
import math
import sys
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import pyaudio
from PySide6.QtCore import QObject, Signal

from openvchange.dsp import EffectsChain
from openvchange.routing import Link, limit

logger = logging.getLogger(__name__)

StreamCallback = Callable[[bytes | None, int, Mapping[str, float], int], tuple[bytes | None, int]]


class AudioStartError(Exception):
    """The audio streams could not be started. The message is meant to be shown to the user."""


class DeviceScanError(Exception):
    """PortAudio could not be started again to look for devices. The message is meant for the user."""


def sound_settings() -> str:
    """Where the user sets the sample rate of a device on this system, to end a sentence with."""
    if sys.platform == "win32":
        return "the Windows sound settings"
    if sys.platform == "darwin":
        return "Audio MIDI Setup"
    return "the sound settings of the system"


@dataclass(frozen=True)
class Device:
    """An audio device as PortAudio lists it."""

    index: int  # only valid until the next refresh
    name: str
    host_api: str
    input_channels: int
    output_channels: int

    @property
    def is_input(self) -> bool:
        return self.input_channels > 0

    @property
    def is_output(self) -> bool:
        return self.output_channels > 0

    @property
    def identity(self) -> str:
        """What stays the same about a device when the list is refreshed."""
        return f"{self.host_api}: {self.name}"


@dataclass(frozen=True)
class Levels:
    """What the meters show for one stretch of audio on one route."""

    input_db: float  # highest input peak, in dB below full scale
    output_db: float  # highest peak after the effects
    input_clipped: bool  # the input reached full scale
    output_clipped: bool  # the output would have exceeded full scale without the soft clipper
    seconds: float  # how much audio this covers
    route: int = 0  # position of the route in AudioProcessor.routes


@dataclass(frozen=True)
class StreamEnds:
    """What a stream was opened for: its devices, its channel count, and its buffer size."""

    input_device: int | None
    output_device: int | None
    channels: int
    frames: int


def to_db(level: float) -> float:
    """A linear level in decibels, with silence at -200 dB."""
    return 20.0 * math.log10(max(level, 1e-10))


def peak(data: npt.NDArray[np.floating]) -> float:
    return float(np.max(np.abs(data))) if len(data) else 0.0


def from_pcm(audio_data: bytes) -> npt.NDArray[np.float32]:
    """16-bit audio as floats from -1.0 to 1.0."""
    return np.frombuffer(audio_data, dtype=np.int16).astype(np.float32) / 32768.0


def to_pcm(data: npt.NDArray[np.floating]) -> bytes:
    """Floats as 16-bit audio, rounded to the nearest step.

    The scale is that of `from_pcm`, so audio that nothing changed comes back bit for bit.
    +1.0 is one step past the largest 16-bit value, and is held at that value.
    """
    return np.clip(np.rint(data * 32768), -32768, 32767).astype(np.int16).tobytes()


# The meters are told about levels this many times per second of audio. More would
# only keep the GUI busy: small buffers arrive hundreds of times per second.
METER_UPDATES_PER_SECOND = 30

# A 16-bit input sample at either end of its range.
INPUT_FULL_SCALE = 32767 / 32768

# Tried in this order. The first that every device in use supports is taken.
SAMPLE_RATES = (48000, 44100, 96000, 32000, 22050, 16000)

# The status flags with which PortAudio tells a callback that audio was lost on the way:
# input that came too late or was thrown away, output that ran dry or was thrown away.
# A buffer that carries any of them counts as one dropout. Priming the output is not one.
DROPOUT_FLAGS = (
    pyaudio.paInputUnderflow | pyaudio.paInputOverflow | pyaudio.paOutputUnderflow | pyaudio.paOutputOverflow
)


class Route:
    """One way through the app: an input, a chain of effects, and an output.

    The input and the output are devices, or one channel each of a device. Channels
    are counted from 0; None takes every channel of the input, mixed, and plays on
    every channel of the output.
    """

    def __init__(self, sample_rate: int) -> None:
        self.input_device: int | None = None
        self.input_channel: int | None = None
        self.output_device: int | None = None
        self.output_channel: int | None = None
        self.effects = EffectsChain(sample_rate)
        self.effects_enabled = True  # False passes the input on untouched
        # True sends silence on in place of the route's audio. The input is still metered,
        # and the effects still run, so that unmuting picks up at once.
        self.muted = False
        # How loud the route plays after its effects, from 0.0 (silent) to 1.0 (as they leave
        # it). Set from the GUI thread at any time. `applied_volume` is where the last buffer
        # ended, so that a change is spread over the next one instead of clicking.
        self.volume = 1.0
        self.applied_volume = 1.0
        self.chunk_size = 1024  # frames per buffer. A device shared with another route gets the larger

        # Carries the audio from the input stream to the output stream, while the
        # two are separate streams.
        self.link: Link | None = None

        # True while audio runs but this route does not: its processing failed, or a device
        # of it stopped responding. The callbacks skip it, so nothing of it is played, linked
        # or counted, and the other routes play on. Cleared when it starts again.
        self.down = False

        # Buffers PortAudio flagged as a dropout (DROPOUT_FLAGS) since the streams were
        # last started. AudioProcessor.dropouts() adds the gaps of the link.
        self.dropouts = 0
        self.reset_meters()

    def reset_meters(self) -> None:
        """Forget the levels gathered so far."""
        self.metered_samples = 0
        self.input_peak = 0.0
        self.output_peak = 0.0
        self.output_peak_unclipped = 0.0

    def scale(self, data: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
        """`data` at the volume of the route. Called once per buffer, by the thread that runs the route.

        A change of volume is spread over the buffer, from where the last one ended, so that
        moving the slider does not click. At full volume `data` itself comes back.
        """
        start, end = self.applied_volume, self.volume
        self.applied_volume = end
        if start == end:
            return data if end == 1.0 else (data * np.float32(end)).astype(np.float32)
        steps = np.arange(1, len(data) + 1, dtype=np.float32) / np.float32(max(len(data), 1))
        return (data * (start + (end - start) * steps)).astype(np.float32)


class AudioProcessor(QObject):
    """Runs audio along routes: from an input device, through effects, to an output device.

    Routes are independent. Two can take the same input and give it different effects
    on the way to different outputs, and two can arrive at the same output, which then
    plays their sum.

    A single route runs both devices as one stream, which keeps the delay as short as
    PortAudio can make it, where one stream can carry them: both opened with one channel,
    and both of one host API. Anything else opens one stream per device, and each route
    reaches its output through a link (`routing.Link`) that adds up to two buffers of
    delay and absorbs the difference between the device clocks.

    Routes are isolated from each other's failures as well: a route whose processing fails,
    or whose device stops responding, goes down on its own (`Route.down`) while the others
    play on, until it is started again (`resume()`, `restart_route()`).
    """

    # Levels for the meters, as a Levels object per route. Emitted from an audio thread.
    levels_changed = Signal(object)

    # Processing failed on a route while audio was running: its position in `routes` and
    # what went wrong. Emitted once per route, from an audio thread. That route is down and
    # sends silence until it is started again; the other routes play on.
    route_failed = Signal(int, str)

    # Streams stopped by themselves, as one does when its device is unplugged or changed.
    # Carries the names of their devices and the positions of the routes that went down with
    # them. Emitted once, from check_streams(), in the GUI thread. Those routes are silent
    # until they are started again; the other routes play on.
    stream_lost = Signal(str, list)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.running = False
        self.sample_rate = 44100
        self.streams: list[pyaudio.Stream] = []
        # The devices of each stream, by name, in the order of `streams`.
        self.stream_devices: list[str] = []
        # What each stream was opened for, in the order of `streams`. Restarting a route
        # reopens some of them and keeps the rest.
        self.stream_ends: list[StreamEnds] = []

        # What the app starts as: one input, its effects, one output.
        self.routes: list[Route] = []
        self.add_route()

        # True while a single route runs both of its devices as one stream (see start()).
        self.duplex = False
        self._failure_lock = threading.Lock()
        self._dropout_lock = threading.Lock()

        # Why PortAudio is not running while `pa` is None: it could not be started, here or by
        # the last refresh_devices(). Nothing is listed and nothing starts until a refresh works.
        self.portaudio_problem = None
        self.pa = None
        try:
            self.pa = pyaudio.PyAudio()
        except Exception as e:  # PortAudio raises several unrelated types
            # The window must still open, and say why there are no devices.
            logger.exception("Could not start PortAudio")
            self.portaudio_problem = f"PortAudio could not be started ({describe(e)})"

    @property
    def effects(self) -> EffectsChain:
        """The effects of the first route."""
        return self.routes[0].effects

    @property
    def failed(self) -> bool:
        """Whether audio runs but no route does: every one is down. Nothing but silence goes out."""
        return self.running and all(route.down for route in self.routes)

    # --- routes --------------------------------------------------------------------

    def add_route(self) -> Route:
        """A new route at the end of the list, with no devices yet."""
        self._require_stopped()
        route = Route(self.sample_rate)
        self.routes.append(route)
        return route

    def remove_route(self, route: Route) -> None:
        self._require_stopped()
        self.routes.remove(route)

    def _require_stopped(self) -> None:
        # The audio threads walk the list without a lock.
        if self.running or self.streams:
            raise RuntimeError("the routes cannot be changed while audio is running")

    # --- devices -------------------------------------------------------------------

    def list_devices(self, all_host_apis: bool = False) -> list[Device]:
        """The devices PortAudio found when it last looked.

        By default only WASAPI devices are listed, since that is the low-latency
        interface on Windows and the same hardware shows up once per interface. Where
        there is no WASAPI, everything is listed.

        Nothing is listed while PortAudio could not be started (`refresh_devices()`), or
        when it cannot count the devices. A device it cannot describe (one going away
        while the list is read) is left out. Either is logged.
        """
        if self.pa is None:
            return []
        try:
            host_apis = [
                str(self.pa.get_host_api_info_by_index(i)["name"]) for i in range(self.pa.get_host_api_count())
            ]
            count = self.pa.get_device_count()
        except (OSError, ValueError) as e:  # how PyAudio reports a PortAudio error
            logger.warning("PortAudio could not list the devices: %s", describe(e))
            return []
        wasapi = next((i for i, name in enumerate(host_apis) if "WASAPI" in name), None)

        devices = []
        for index in range(count):
            try:
                info = self.pa.get_device_info_by_index(index)
                host_api = int(info["hostApi"])
                found = Device(
                    index=index,
                    name=str(info["name"]),
                    host_api=host_apis[host_api] if 0 <= host_api < len(host_apis) else "",
                    input_channels=int(info["maxInputChannels"]),
                    output_channels=int(info["maxOutputChannels"]),
                )
            except (OSError, ValueError) as e:  # PortAudio's error, or a value that is not a number
                logger.warning("Leaving out device %d, which PortAudio could not describe: %s", index, describe(e))
                continue
            if not all_host_apis and wasapi is not None and host_api != wasapi:
                continue
            devices.append(found)
        return devices

    def shut_down(self) -> None:
        """Stop the streams and release PortAudio. Safe to call more than once, and never raises.

        The window calls it as it closes. PortAudio that fails to shut down is logged and let
        go, as in refresh_devices(): trying again could only fail again.
        """
        self.stop()
        previous, self.pa = self.pa, None
        if previous is not None:
            try:
                previous.terminate()
            except Exception:  # PortAudio raises several unrelated types
                logger.exception("Could not shut PortAudio down")

    def refresh_devices(self) -> None:
        """Look for devices again, to find ones plugged in since the last look.

        PortAudio only scans when it starts up, so it is shut down and started again.
        That invalidates every device index, and cannot be done while a stream is open.

        Raises DeviceScanError if PortAudio cannot be started again, with the reason that is
        then also in `portaudio_problem`. Nothing is listed then, and nothing can start, until
        a later refresh succeeds: each one tries again. This is also how PortAudio that could
        not be started when the processor was made is started at last.
        """
        if self.running or self.streams:
            raise RuntimeError("devices cannot be refreshed while audio is running")
        for route in self.routes:
            route.input_device = None
            route.output_device = None
        previous, self.pa = self.pa, None
        if previous is not None:
            try:
                previous.terminate()
            except Exception:  # starting again is still worth a try
                logger.exception("Could not shut PortAudio down before looking for devices again")
        try:
            self.pa = pyaudio.PyAudio()
        except Exception as e:  # PortAudio raises several unrelated types
            logger.exception("Could not start PortAudio again to look for devices")
            self.portaudio_problem = f"PortAudio could not be started ({describe(e)})"
            raise DeviceScanError(self.portaudio_problem) from e
        self.portaudio_problem = None

    def supports(self, device: int, is_input: bool, channels: int, rate: int) -> bool:
        """Whether a device can be opened with this many channels at this sample rate."""
        return self.refusal(device, is_input, channels, rate) is None

    def refusal(self, device: int, is_input: bool, channels: int, rate: int) -> str | None:
        """Why a device cannot be opened with this many channels at this rate, or None if it can.

        PortAudio gives the same answer for a wrong rate as for a device that is held by
        another program or has gone, and says which in its message.
        """
        side = "input" if is_input else "output"
        try:
            supported = self.pa.is_format_supported(
                rate,
                **{f"{side}_device": device, f"{side}_channels": channels, f"{side}_format": pyaudio.paInt16},
            )
        except ValueError as e:
            return describe(e)
        return None if supported else "Format not supported"

    def stream_channels(self, device: int, is_input: bool, wanted: set[int | None]) -> int:
        """How many channels to open a device with, given the channels that are used.

        One, when nobody asks for a particular channel: the device then mixes its
        channels down, or plays the one on all of them, as it sees fit. Otherwise all it
        has, and the picking is done here. Some devices with more than two channels
        refuse to be opened with one; those are opened with all of theirs as well.

        One channel is tried at the usual rates and at the rate the device is set to,
        which may be the only one it takes (WASAPI in shared mode).
        """
        info = self.pa.get_device_info_by_index(device)
        available = int(info["maxInputChannels" if is_input else "maxOutputChannels"])
        for channel in wanted:
            if channel is not None and channel >= available:
                side = "input" if is_input else "output"
                raise AudioStartError(f"{info['name']} has no {side} channel {channel + 1}.")
        rates = dict.fromkeys([*SAMPLE_RATES, round(float(info["defaultSampleRate"]))])
        if wanted == {None} and any(self.supports(device, is_input, 1, rate) for rate in rates):
            return 1
        return max(available, 1)

    def find_common_sample_rate(self, inputs: Mapping[int, int], outputs: Mapping[int, int]) -> int:
        """A sample rate that every device supports. Both map a device to its channel count.

        The usual rates are tried first, in the order of SAMPLE_RATES, then the rate each
        device is set to. A WASAPI device in shared mode takes only the rate it is set to
        in Windows, which may be none of the usual ones (88200 or 192000 Hz, say).

        Raises AudioStartError if there is none: naming a device that cannot be opened
        even at its own rate, with PortAudio's reason, or else the rate of each device.
        """
        own = {
            device: round(float(self.pa.get_device_info_by_index(device)["defaultSampleRate"]))
            for device in dict.fromkeys([*inputs, *outputs])
        }
        for rate in dict.fromkeys([*SAMPLE_RATES, *own.values()]):
            if all(self.supports(device, True, channels, rate) for device, channels in inputs.items()) and all(
                self.supports(device, False, channels, rate) for device, channels in outputs.items()
            ):
                return rate

        # A device that refuses even the rate it is set to has another problem than the
        # rate (held by another program, gone): say so rather than blame a mismatch.
        for sides, is_input in ((inputs, True), (outputs, False)):
            for device, channels in sides.items():
                problem = self.refusal(device, is_input, channels, own[device])
                if problem is not None:
                    name = self.pa.get_device_info_by_index(device)["name"]
                    raise AudioStartError(f"{name} cannot be opened: {problem}")

        rates = ", ".join(f"{self.pa.get_device_info_by_index(d)['name']}: {rate} Hz" for d, rate in own.items())
        raise AudioStartError(
            f"The devices in use have no sample rate in common ({rates}). "
            f"Set them to the same rate in {sound_settings()}."
        )

    # --- processing ----------------------------------------------------------------

    def run(self, route: Route, data: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
        """One buffer through the effects of a route.

        A bypassed route at full volume gets `data` itself back, and a muted one silence.
        """
        input_peak = peak(data)

        # Bypass - return input untouched, but drop what the effects remember (filter and
        # envelope state, the delay and pitch lines) so re-enabling the chain does not
        # click or play back audio from before the bypass.
        if not route.effects_enabled:
            route.effects.reset_effect_states()
            processed, unclipped = data, input_peak
        else:
            processed = route.effects.process(data)
            unclipped = route.effects.peak_before_clipping

        # Muted: the effects have run, so unmuting picks up where the voice is, but none of
        # it goes out. The output meter shows the silence that does.
        if route.muted:
            # The volume is followed meanwhile, or unmuting would begin at the one from before.
            route.applied_volume = route.volume
            self.measure(route, len(data), input_peak, 0.0, 0.0)
            return np.zeros(len(data), dtype=np.float32)
        # The volume comes after the soft clipper, so it never pushes the route past full
        # scale; the clip light still says whether the effects drove the clipper.
        processed = route.scale(processed)
        self.measure(route, len(processed), input_peak, peak(processed), unclipped)
        return processed

    def apply_filters(self, audio_data: bytes, route: Route | None = None) -> bytes:
        """Run one buffer of 16-bit audio through the effects of a route, by default the first."""
        data = from_pcm(audio_data)
        processed = self.run(route or self.routes[0], data)
        return audio_data if processed is data else to_pcm(processed)

    def reset_meters(self) -> None:
        """Forget the levels gathered so far."""
        for route in self.routes:
            route.reset_meters()

    def measure(
        self, route: Route, samples: int, input_peak: float, output_peak: float, output_peak_unclipped: float
    ) -> None:
        """Gather the levels of a route, and pass them on once enough audio has gone by."""
        route.metered_samples += samples
        route.input_peak = max(route.input_peak, input_peak)
        route.output_peak = max(route.output_peak, output_peak)
        route.output_peak_unclipped = max(route.output_peak_unclipped, output_peak_unclipped)

        if route.metered_samples * METER_UPDATES_PER_SECOND < self.sample_rate:
            return
        levels = Levels(
            input_db=to_db(route.input_peak),
            output_db=to_db(route.output_peak),
            input_clipped=route.input_peak >= INPUT_FULL_SCALE,
            output_clipped=route.output_peak_unclipped >= 1.0,
            seconds=route.metered_samples / self.sample_rate,
            route=self.routes.index(route),
        )
        route.reset_meters()
        self.levels_changed.emit(levels)

    def fail(self, routes: list[Route], error: BaseException) -> None:
        """Take these routes down and report the error for each that was still running.

        Called from the audio threads. A route that is down already (an earlier failure, or
        a device that stopped responding) is not reported again. The other routes play on.
        """
        with self._failure_lock:
            failing = [route for route in routes if not route.down]
            for route in failing:
                route.down = True
        for route in failing:
            self.route_failed.emit(self.routes.index(route), describe(error))

    def count_dropouts(self, routes: list[Route], status: int) -> None:
        """Count a dropout on each of these routes if PortAudio's status flags report one.

        Called from the audio threads. The input and the output stream of a route run in
        threads of their own, so the count is kept under a lock, which is only taken when
        a flag is set.
        """
        if not status & DROPOUT_FLAGS or not self.running:
            return
        with self._dropout_lock:
            for route in routes:
                if not route.down:  # a route that does not run loses nothing
                    route.dropouts += 1

    def dropouts(self, route: Route) -> int:
        """How many times the audio of a route skipped since the streams were last started."""
        link = route.link
        return route.dropouts + (link.gaps if link is not None else 0)

    def duplex_callback(self, route: Route) -> StreamCallback:
        """The callback of a stream that takes a route in and plays it straight back out."""
        routes = [route]

        def callback(
            in_data: bytes | None, frame_count: int, time_info: Mapping[str, float], status: int
        ) -> tuple[bytes, int]:
            self.count_dropouts(routes, status)
            silence = bytes(frame_count * 2)
            if not self.running or route.down or in_data is None:
                return (silence, pyaudio.paContinue)

            try:
                processed = self.apply_filters(in_data, route)
            except Exception as e:  # the audio thread must never raise
                # Never fall back to the input: that would send the unprocessed voice out.
                logger.exception("Audio processing failed")
                self.fail(routes, e)
                return (silence, pyaudio.paContinue)
            return (processed, pyaudio.paContinue)

        return callback

    def input_callback(self, routes: list[Route], channels: int) -> StreamCallback:
        """The callback of an input stream, for the routes that start at its device."""

        def callback(
            in_data: bytes | None, frame_count: int, time_info: Mapping[str, float], status: int
        ) -> tuple[None, int]:
            self.count_dropouts(routes, status)
            if not self.running or in_data is None:
                return (None, pyaudio.paContinue)

            try:
                frames = from_pcm(in_data).reshape(-1, channels)
            except Exception as e:  # the audio thread must never raise
                # The device's audio cannot be read: no route that starts here can run.
                logger.exception("Audio processing failed")
                self.fail(routes, e)
                return (None, pyaudio.paContinue)
            for route in routes:
                # A route that is down is skipped. One may go down, or audio stop, on the way.
                if route.down or not self.running:
                    continue
                try:
                    if route.input_channel is not None:
                        data = frames[:, route.input_channel]
                    elif channels == 1:
                        data = frames[:, 0]
                    else:
                        data = frames.mean(axis=1)
                    route.link.write(self.run(route, data))
                except Exception as e:  # the audio thread must never raise
                    # Only this route stops: the others on this device play on.
                    logger.exception("Audio processing failed on route %d", self.routes.index(route) + 1)
                    self.fail([route], e)
            return (None, pyaudio.paContinue)

        return callback

    def output_callback(self, routes: list[Route], channels: int, crowded: npt.NDArray[np.bool_]) -> StreamCallback:
        """The callback of an output stream, for the routes that end at its device.

        `crowded` marks the channels of the stream that more than one route arrives on,
        whose sum can exceed full scale.
        """

        def callback(
            in_data: bytes | None, frame_count: int, time_info: Mapping[str, float], status: int
        ) -> tuple[bytes, int]:
            self.count_dropouts(routes, status)
            silence = bytes(frame_count * channels * 2)
            if not self.running:
                return (silence, pyaudio.paContinue)

            try:
                frames = np.zeros((frame_count, channels), dtype=np.float32)
                for route in routes:
                    # A route that is down is not read, so its link counts no gaps.
                    if route.down or not self.running:
                        continue
                    try:
                        if route.output_channel is None:
                            frames += route.link.read(frame_count)[:, np.newaxis]
                        else:
                            frames[:, route.output_channel] += route.link.read(frame_count)
                    except Exception as e:  # the audio thread must never raise
                        logger.exception("Audio processing failed on route %d", self.routes.index(route) + 1)
                        self.fail([route], e)
                # A single route is below full scale already, and is left as it is.
                if crowded.any():
                    frames[:, crowded] = limit(frames[:, crowded])
                played = to_pcm(frames)
            except Exception as e:  # the audio thread must never raise
                # The mix of this device failed: no route that ends here can play.
                logger.exception("Audio processing failed")
                self.fail(routes, e)
                return (silence, pyaudio.paContinue)
            return (played, pyaudio.paContinue)

        return callback

    # --- starting and stopping -----------------------------------------------------

    def start(self) -> None:
        """Start audio processing. Raises AudioStartError if a stream cannot be started."""
        self.stop()
        if self.pa is None:
            raise AudioStartError("No devices are listed: PortAudio could not be started. Press Refresh to try again.")
        if any(r.input_device is None or r.output_device is None for r in self.routes):
            raise AudioStartError("Select an input and an output device first.")

        # A start that fails leaves the counts of the last run as they were: the window
        # still shows them, and tries again while it waits for a lost device.
        counted = [route.dropouts for route in self.routes]
        try:
            # How many channels each device in use is opened with.
            inputs = {
                device: self.stream_channels(
                    device, True, {r.input_channel for r in self.routes if r.input_device == device}
                )
                for device in dict.fromkeys(r.input_device for r in self.routes)
            }
            outputs = {
                device: self.stream_channels(
                    device, False, {r.output_channel for r in self.routes if r.output_device == device}
                )
                for device in dict.fromkeys(r.output_device for r in self.routes)
            }

            self.sample_rate = self.find_common_sample_rate(inputs, outputs)
            for route in self.routes:
                route.effects.set_sample_rate(self.sample_rate)
                route.effects.reset()
                route.reset_meters()
                route.dropouts = 0
                route.applied_volume = route.volume  # the first buffer starts where the slider is

            one_channel = {*inputs.values(), *outputs.values()} == {1}
            if len(self.routes) == 1 and one_channel and self.shares_host_api(self.routes[0]):
                (route,) = self.routes
                self.open_stream(
                    self.duplex_callback(route),
                    channels=1,
                    frames=route.chunk_size,
                    input_device=route.input_device,
                    output_device=route.output_device,
                )
                self.duplex = True
            else:
                self.open_streams(inputs, outputs)
            self.running = True
            if self.duplex:
                self.streams[0].start_stream()
            else:
                for stream, devices in zip(self.streams, self.stream_devices):
                    with naming(devices):
                        stream.start_stream()
            logger.info("Audio started at %d Hz on %s", self.sample_rate, "; ".join(self.stream_devices))
        except AudioStartError:
            self.stop()
            self._keep_dropouts(counted)
            raise
        except Exception as e:  # PortAudio raises several unrelated types
            logger.exception("Could not start the audio streams")
            self.stop()
            self._keep_dropouts(counted)
            raise AudioStartError(describe(e)) from e

    def shares_host_api(self, route: Route) -> bool:
        """Whether both devices of a route belong to one host API. PortAudio opens no stream across two."""
        ends = (route.input_device, route.output_device)
        return len({self.pa.get_device_info_by_index(device)["hostApi"] for device in ends}) == 1

    def _keep_dropouts(self, counted: list[int]) -> None:
        """Put back the dropout counts a start that failed had already set to zero."""
        for route, count in zip(self.routes, counted):
            route.dropouts = count

    def restart_route(
        self, route: Route, chunk_size: int | None = None, pitch_voices: int | None = None
    ) -> list[Route]:
        """Start one route again while the others run on. Returns the other routes it paused.

        Streams belong to devices, not to routes, so the streams of the route's input and
        output are closed and opened again, at the sample rate every other stream runs at.
        A device of the route that has no stream any more (it stopped responding, or an
        earlier restart could not open it) is opened afresh, so this also starts a route
        that is down (`Route.down`). Every other running route on one of those devices goes
        silent while that happens and its link starts afresh; those routes are returned. The
        route itself starts as a start would leave it: its effects clean, its meters and
        dropouts from zero, and the buffer size and number of pitch voices given here in use.

        Raises AudioStartError, with a message for the status line, if a device refuses the
        rate or its stream cannot be opened or started again. Only the routes on that device
        are down then: every stream that could be opened runs, and so does every route that
        has both of its devices. The route keeps the dropouts it had counted, as after a
        start that fails.
        """
        if not self.running:
            raise RuntimeError("a route can only be restarted while audio is running")
        if route not in self.routes:
            raise ValueError("the route is not one of this engine's")

        mine = [index for index, ends in enumerate(self.stream_ends) if uses(route, ends)]
        paused = [
            other
            for other in self.routes
            if other is not route and not other.down and any(uses(other, self.stream_ends[i]) for i in mine)
        ]
        # Nothing counts for the route now. A restart that fails puts this back.
        counted = self.dropouts(route)
        self.take_down([route, *paused])
        self.drop_streams(mine)

        # The route is down and its streams are closed, so nothing runs its effects: the one
        # time its stream settings can change.
        if chunk_size is not None:
            route.chunk_size = chunk_size
        if pitch_voices is not None:
            route.effects.set_pitch_num_voices(pitch_voices)
        route.effects.reset()
        route.reset_meters()
        with self._dropout_lock:
            route.dropouts = 0

        opened = len(self.streams)
        if self.duplex:
            problem = self.open_alone(route)
            problems = [] if problem is None else [problem]
        else:
            problems = self.open_missing([route])
        running = self.bring_up([route, *paused], afresh=route)
        if route not in running:
            route.link = None  # its streams are closed, so nothing reads or writes it
            with self._dropout_lock:
                route.dropouts = counted
            raise AudioStartError("; ".join(problems) or "Its devices could not be opened again.")
        logger.info("Route %d restarted on %s", self.routes.index(route) + 1, "; ".join(self.stream_devices[opened:]))
        return [other for other in running if other is not route]

    def resume(self, routes: list[Route]) -> tuple[list[Route], list[str]]:
        """Start routes that are down again, on the devices they had, while the others play on.

        For routes whose device stopped responding. Only the streams they lack are opened,
        at the rate in use; a stream that runs is kept, since its callbacks skipped them while
        they were down. PortAudio cannot look for devices while a stream is open, so a device
        is only tried where it was in the list it made at its last start. Each route that
        comes back starts with its effects clean and goes on counting its dropouts.

        Returns the routes that run again, and why the others could not, a line per device.
        """
        if not self.running:
            raise RuntimeError("routes can only be started again while audio is running")
        waiting = [route for route in routes if route.down]
        if self.duplex:
            problem = None if self.streams else self.open_alone(self.routes[0])
            problems = [] if problem is None else [problem]
        else:
            problems = self.open_missing(waiting)
        for route in waiting:
            # Down, so nothing runs its effects: they start clean, as at a start.
            route.effects.reset()
            route.reset_meters()
        running = self.bring_up(waiting)
        if running:
            logger.info("Running again: route %s", ", ".join(str(self.routes.index(r) + 1) for r in running))
        return running, problems

    def check_reopen(self, ends: StreamEnds) -> None:
        """Raise AudioStartError if a device of a stream cannot be opened again at the rate in use."""
        for device, is_input in ((ends.input_device, True), (ends.output_device, False)):
            if device is None:
                continue
            problem = self.refusal(device, is_input, ends.channels, self.sample_rate)
            if problem is not None:
                name = self.pa.get_device_info_by_index(device)["name"]
                raise AudioStartError(f"{name} cannot be opened at {self.sample_rate} Hz: {problem}")

    def take_down(self, routes: list[Route]) -> None:
        """Stop these routes while the others run on. The callbacks skip them from now on."""
        with self._failure_lock:
            for route in routes:
                route.down = True

    def has_stream(self, device: int | None, is_input: bool) -> bool:
        """Whether a stream is open for this device, on this side."""
        return device is not None and any(
            (ends.input_device if is_input else ends.output_device) == device for ends in self.stream_ends
        )

    def drop_streams(self, indexes: Iterable[int]) -> None:
        """Close these streams (by position in `streams`) and forget them, keeping the others in order."""
        dropping = set(indexes)
        closing = [stream for index, stream in enumerate(self.streams) if index in dropping]
        kept = [index for index in range(len(self.streams)) if index not in dropping]
        self.streams = [self.streams[index] for index in kept]
        self.stream_devices = [self.stream_devices[index] for index in kept]
        self.stream_ends = [self.stream_ends[index] for index in kept]
        for stream in closing:
            close_stream(stream)

    def open_missing(self, routes: list[Route]) -> list[str]:
        """Open a stream for each device of these routes that has none. Returns why any could not be, one line each.

        Outputs first, so that nothing is captured before there is somewhere for it to go.
        Each device on its own: one that fails leaves the others open.
        """
        sides = [
            *dict.fromkeys((route.output_device, False) for route in routes),
            *dict.fromkeys((route.input_device, True) for route in routes),
        ]
        problems = []
        for device, is_input in sides:
            if self.has_stream(device, is_input):
                continue
            problem = self.open_device(device, is_input)
            if problem is not None:
                problems.append(problem)
        return problems

    def open_device(self, device: int, is_input: bool) -> str | None:
        """Open and start the stream of one device for every route on it, as a start does. Returns why not, or None.

        It is opened at the rate in use, with the channels and the largest buffer size of the
        routes on it. A stream that fails is closed again, and the device is left without one.
        """
        opened = len(self.streams)
        try:
            users = [r for r in self.routes if (r.input_device if is_input else r.output_device) == device]
            picked = {r.input_channel if is_input else r.output_channel for r in users}
            channels = self.stream_channels(device, is_input, picked)
            self.check_reopen(StreamEnds(device if is_input else None, None if is_input else device, channels, 0))
            if is_input:
                self.open_input(device, channels, buffer_frames(users))
            else:
                self.open_output(device, channels, buffer_frames(users))
            self.streams[-1].start_stream()
        except AudioStartError as e:  # check_reopen() has worded it for the status line
            return self.failed_open(opened, str(e))
        except Exception as e:  # PortAudio raises several unrelated types
            name = self.device_name(device)
            logger.exception("Could not open the stream of %s again", name)
            return self.failed_open(opened, f"{name}: {describe(e)}")
        return None

    def open_alone(self, route: Route) -> str | None:
        """Open and start the one stream that carries both devices of a single route, as start() does.

        Returns why it could not be, or None. A stream that fails is closed again.
        """
        opened = len(self.streams)
        try:
            self.check_reopen(StreamEnds(route.input_device, route.output_device, 1, route.chunk_size))
            self.open_stream(
                self.duplex_callback(route),
                channels=1,
                frames=route.chunk_size,
                input_device=route.input_device,
                output_device=route.output_device,
            )
            self.streams[-1].start_stream()
        except AudioStartError as e:  # check_reopen() has worded it for the status line
            return self.failed_open(opened, str(e))
        except Exception as e:  # PortAudio raises several unrelated types
            names = self.device_names(route.input_device, route.output_device)
            logger.exception("Could not open the stream of %s again", names)
            return self.failed_open(opened, f"{names}: {describe(e)}")
        return None

    def failed_open(self, opened: int, problem: str) -> str:
        """Close the streams opened from position `opened` on, after an open failed. Returns `problem`.

        `problem` is why, for the status line. The `except` that caught the error logs its traceback
        itself, so that a broad `except` is seen to handle what it catches.
        """
        self.drop_streams(range(opened, len(self.streams)))
        logger.warning("Could not open a stream again: %s", problem)
        return problem

    def device_name(self, device: int) -> str:
        """The name of a device for a message, or its number when PortAudio cannot describe it."""
        try:
            return str(self.pa.get_device_info_by_index(device)["name"])
        except (OSError, ValueError, KeyError, IndexError):
            return f"device {device}"

    def device_names(self, *devices: int | None) -> str:
        """The devices of a stream for a message. One that is both its input and its output is named once."""
        return " and ".join(dict.fromkeys(self.device_name(device) for device in devices if device is not None))

    def bring_up(self, routes: list[Route], afresh: Route | None = None) -> list[Route]:
        """Let these routes run again where both of their devices have a stream. Returns those that do.

        Each gets a new link before it runs, sized for the larger buffer of its two streams
        as at a start; the gaps of its old link are added to its dropouts, except for
        `afresh`, whose count starts from zero. A single route on one stream needs no link.
        """
        frames_in = {ends.input_device: ends.frames for ends in self.stream_ends if ends.input_device is not None}
        frames_out = {ends.output_device: ends.frames for ends in self.stream_ends if ends.output_device is not None}
        running = []
        for route in routes:
            if route.input_device not in frames_in or route.output_device not in frames_out:
                continue
            old = route.link
            if self.duplex:
                route.link = None
            else:
                block = max(frames_in[route.input_device], frames_out[route.output_device])
                route.link = Link(block, self.sample_rate)
            if old is not None and route is not afresh:
                # The count outlives the link, as at stop.
                with self._dropout_lock:
                    route.dropouts += old.gaps
            route.applied_volume = route.volume
            route.down = False
            running.append(route)
        return running

    def open_streams(self, inputs: Mapping[int, int], outputs: Mapping[int, int]) -> None:
        """Open a stream per device, with a link along each route.

        A device in use by several routes is opened with the largest of their buffer
        sizes: a larger buffer is the safer choice for all of them. Raises AudioStartError
        naming the device whose stream cannot be opened.
        """
        frames_in = {device: buffer_frames([r for r in self.routes if r.input_device == device]) for device in inputs}
        frames_out = {
            device: buffer_frames([r for r in self.routes if r.output_device == device]) for device in outputs
        }
        for route in self.routes:
            block = max(frames_in[route.input_device], frames_out[route.output_device])
            route.link = Link(block, self.sample_rate)

        # Outputs first, so that nothing is captured before there is somewhere for it to go.
        for device, channels in outputs.items():
            with naming(self.device_name(device)):
                self.open_output(device, channels, frames_out[device])
        for device, channels in inputs.items():
            with naming(self.device_name(device)):
                self.open_input(device, channels, frames_in[device])

    def open_output(self, device: int, channels: int, frames: int) -> None:
        """Open the stream of an output device, for the routes that end there."""
        arriving = [r for r in self.routes if r.output_device == device]
        sources = np.zeros(channels, dtype=int)
        for route in arriving:
            sources[slice(None) if route.output_channel is None else route.output_channel] += 1
        callback = self.output_callback(arriving, channels, sources > 1)
        self.open_stream(callback, channels, frames, output_device=device)

    def open_input(self, device: int, channels: int, frames: int) -> None:
        """Open the stream of an input device, for the routes that start there."""
        starting = [r for r in self.routes if r.input_device == device]
        self.open_stream(self.input_callback(starting, channels), channels, frames, input_device=device)

    def open_stream(
        self,
        callback: StreamCallback,
        channels: int,
        frames: int,
        input_device: int | None = None,
        output_device: int | None = None,
    ) -> None:
        devices = self.device_names(input_device, output_device)
        self.streams.append(
            self.pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=self.sample_rate,
                input=input_device is not None,
                output=output_device is not None,
                input_device_index=input_device,
                output_device_index=output_device,
                frames_per_buffer=frames,
                stream_callback=callback,
            )
        )
        self.stream_devices.append(devices)
        self.stream_ends.append(StreamEnds(input_device, output_device, channels, frames))

    def check_streams(self) -> None:
        """Report streams that have stopped by themselves, as one does when its device goes away.

        PortAudio calls no callback and raises nothing when that happens: the stream just
        stops. Called from the GUI thread while audio runs. Those streams are closed, the
        routes on their devices go down, and `stream_lost` names the devices and those routes,
        once. The other routes play on. It is not an error: the window waits for the devices.
        """
        if not self.running:
            return
        lost = []
        for index, (stream, devices) in enumerate(zip(self.streams, self.stream_devices)):
            try:
                active = stream.is_active()
            except Exception:  # a stream whose device has gone may not even answer
                logger.exception("Could not ask whether the audio stream of %s runs", devices)
                active = False
            if not active:
                logger.warning("The audio stream of %s stopped by itself", devices)
                lost.append(index)
        if not lost:
            return
        # The input and the output stream of one device carry the same name: it is said once.
        names = " and ".join(dict.fromkeys(self.stream_devices[index] for index in lost))
        stopped = [
            route
            for route in self.routes
            if not route.down and any(uses(route, self.stream_ends[index]) for index in lost)
        ]
        self.take_down(stopped)
        self.drop_streams(lost)
        if stopped:
            self.stream_lost.emit(names, [self.routes.index(route) for route in stopped])

    def stop(self) -> None:
        """Stop audio processing."""
        was_running, self.running = self.running, False

        streams, self.streams = self.streams, []
        self.stream_devices = []
        self.stream_ends = []
        self.duplex = False
        if streams or was_running:
            logger.info("Audio stopped")
        for stream in streams:
            close_stream(stream)
        for route in self.routes:
            # The count outlives the link, so that it can still be shown after a stop.
            if route.link is not None:
                route.dropouts += route.link.gaps
            route.link = None
            route.down = False


@contextmanager
def naming(devices: str) -> Iterator[None]:
    """Turn an error from opening or starting a stream into an AudioStartError that names its devices."""
    try:
        yield
    except Exception as e:  # PortAudio raises several unrelated types
        logger.exception("Could not start the audio stream of %s", devices)
        raise AudioStartError(f"{devices}: {describe(e)}") from e


def close_stream(stream: pyaudio.Stream) -> None:
    """Stop a stream and close it.

    Closing is tried even when stopping fails, as it may for a stream that failed to start
    or whose device has gone. Otherwise the stream would stay open.
    """
    try:
        stream.stop_stream()
    except Exception:
        logger.exception("Could not stop an audio stream cleanly")
    try:
        stream.close()
    except Exception:
        logger.exception("Could not close an audio stream")


def buffer_frames(routes: list[Route]) -> int:
    """The buffer size of a device that these routes use: the largest of theirs."""
    return max(r.chunk_size for r in routes)


def uses(route: Route, ends: StreamEnds) -> bool:
    """Whether a route runs through a stream: its input is the stream's input, or its output the stream's output."""
    return (ends.input_device is not None and ends.input_device == route.input_device) or (
        ends.output_device is not None and ends.output_device == route.output_device
    )


def describe(error: BaseException) -> str:
    """A one-line description of an error, for the status bar."""
    # PortAudio errors arrive as OSError(code, text) or OSError(text, code).
    parts = [str(arg) for arg in error.args if isinstance(arg, str) and arg.strip()]
    text = parts[0] if parts else str(error)
    text = " ".join(text.split())
    return text or type(error).__name__
