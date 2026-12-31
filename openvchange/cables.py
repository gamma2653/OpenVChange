"""Virtual audio cables: which devices are one, and of what make. No Qt, no PyAudio.

A virtual cable is a driver that adds a pair of ends: whatever is played into one comes
out of the other. Made the output of an application, or the default output of the system,
it brings that application's audio to OpenVChange, whose route can send it to any device.
Made the output of a route, it hands the route's audio to another application as its
microphone.

Drivers give no sign that a device is virtual, so cables are recognised by the names their
drivers give them. On Windows the MME host API cuts names off at 31 characters, so the
VB-Audio cable is also recognised by the start of its name.
"""

from __future__ import annotations

import re
import sys

# The first pattern that matches a device name gives its product. A particular product
# comes before the family that includes it.
KNOWN: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), product)
    for pattern, product in (
        # Windows, and VB-Cable for macOS
        (r"\bvb-?audio\b.*\bmatrix\b|\bmatrix\b.*\bvb-?audio\b|\bvb-?matrix\b", "VB-Audio Matrix"),
        (r"\bvoicemeeter\b", "VB-Audio Voicemeeter"),
        (r"\bhi-?fi cable\b", "VB-Audio Hi-Fi Cable"),
        (r"\bvb-?audio (virtual )?cable\b|\bvb-?cable\b|^cable(-[a-d])? (input|output)\b", "VB-Audio Virtual Cable"),
        (r"\bvb-?audio\b", "VB-Audio"),
        (r"\bvirtual audio cable\b", "Virtual Audio Cable"),
        (r"\bvoicemod\b", "Voicemod"),
        # macOS
        (r"\bblackhole\b", "BlackHole"),
        (r"\bsoundflower\b", "Soundflower"),
        (r"\bloopback audio\b", "Loopback"),
        (r"\bbackground music\b", "Background Music"),
        # Linux. PortAudio names an ALSA device "<card>: <device> (hw:N,M)". The colon tells the
        # card from the Loopback inputs of audio interfaces, which are no cables.
        (r"^loopback: ", "ALSA Loopback"),
        (r"\bnull (output|sink)\b", "PulseAudio or PipeWire null sink"),
    )
)


def virtual_cable(name: str) -> str | None:
    """The product of the virtual cable a device of this name belongs to, or None if it is not one."""
    for pattern, product in KNOWN:
        if pattern.search(name):
            return product
    return None


def tooltip(product: str, lists_inputs: bool) -> str:
    """What a device list says about an end of a virtual cable: what that end is for."""
    if lists_inputs:
        return (
            f"A virtual cable ({product}). As an input it brings in what applications play into the "
            "cable: make the cable the output of an application, or the default output of the system, "
            "to route that application through here."
        )
    return (
        f"A virtual cable ({product}). What a route plays into it comes out of the other end of "
        "the cable, where another application can take it as its microphone."
    )


def get_one() -> str:
    """How to get a virtual cable on this system: the end of a sentence, without its full stop."""
    platform = sys.platform
    if platform == "win32":
        return (
            "install one, such as VB-Audio Virtual Cable (free, from https://vb-audio.com/Cable/), "
            "restart the computer, and press Refresh"
        )
    if platform == "darwin":
        return "install one, such as BlackHole (free, from https://existential.audio/blackhole/), and press Refresh"
    if platform.startswith("linux"):
        return "load the ALSA loopback card (sudo modprobe snd-aloop) and press Refresh"
    return "install one for this system and press Refresh"


def none_found() -> str:
    """What to say while devices are listed but none of them is a virtual cable."""
    return (
        "No virtual cable was found. To send a route to another application, or to route an application "
        f"through OpenVChange, {get_one()}. See Virtual cables in the README."
    )


def bring_back(product: str) -> str:
    """How to bring back a virtual cable that is not listed any more: a sentence, without its full stop."""
    if product == "ALSA Loopback":
        return (
            "The loopback card is gone after a restart unless the system loads it at boot: load it again "
            "(sudo modprobe snd-aloop) and press Refresh, or choose another device"
        )
    if product == "PulseAudio or PipeWire null sink":
        return "Create the null sink again under the same name and press Refresh, or choose another device"
    again = "install it again, restart the computer" if sys.platform == "win32" else "install it again"
    return f"If its driver was removed, {again} and press Refresh, or choose another device"
