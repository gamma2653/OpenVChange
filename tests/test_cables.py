"""Virtual cables: recognised by the names of their devices, and marked in the device lists and the log."""

import logging
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from openvchange import cables
from openvchange.__main__ import MainWindow
from openvchange.route_panel import DEVICE_CABLE_ROLE
from tests.fakes import WASAPI, device

VB_CABLE = "VB-Audio Virtual Cable"


@pytest.mark.parametrize(
    ("name", "product"),
    [
        # Windows
        ("CABLE Input (VB-Audio Virtual Cable)", VB_CABLE),
        ("CABLE Output (VB-Audio Virtual Cable)", VB_CABLE),
        ("CABLE Input (VB-Audio Virtual C", VB_CABLE),  # as MME cuts it off at 31 characters
        ("CABLE-A Input (VB-Audio Cable A)", VB_CABLE),
        ("CABLE-B Output (VB-Audio Cable B)", VB_CABLE),
        ("Hi-Fi Cable Input (VB-Audio Hi-Fi Cable)", "VB-Audio Hi-Fi Cable"),
        ("VoiceMeeter Input (VB-Audio VoiceMeeter VAIO)", "VB-Audio Voicemeeter"),
        ("VoiceMeeter Aux Output (VB-Audio VoiceMeeter AUX VAIO)", "VB-Audio Voicemeeter"),
        ("Voicemeeter Out B1 (VB-Audio Voicemeeter VAIO)", "VB-Audio Voicemeeter"),
        ("VAIO1 Input (VB-Audio Matrix VAIO1)", "VB-Audio Matrix"),
        ("VB-Matrix VASIO-8", "VB-Audio Matrix"),
        ("VB-Audio Point", "VB-Audio"),
        ("Line 1 (Virtual Audio Cable)", "Virtual Audio Cable"),
        ("Voicemod Virtual Audio Device (WDM)", "Voicemod"),
        # macOS
        ("VB-Cable", VB_CABLE),
        ("BlackHole 2ch", "BlackHole"),
        ("BlackHole 16ch", "BlackHole"),
        ("Soundflower (2ch)", "Soundflower"),
        ("Loopback Audio", "Loopback"),
        ("Background Music", "Background Music"),
        # Linux
        ("Loopback: PCM (hw:2,0)", "ALSA Loopback"),
        ("Null Output", "PulseAudio or PipeWire null sink"),
        ("Monitor of Null Output", "PulseAudio or PipeWire null sink"),
    ],
)
def test_a_virtual_cable_is_recognised_by_its_name(name, product):
    assert cables.virtual_cable(name) == product


@pytest.mark.parametrize(
    "name",
    [
        "Speakers (Realtek(R) Audio)",
        "Microphone (USB Audio)",
        "Stereo Mix (Realtek(R) Audio)",
        "Line In (Realtek(R) Audio)",
        "Headset (Matrix Gaming Headset)",
        # What an audio interface plays, offered as an input: nothing can be played into it.
        "Loopback (Focusrite USB Audio)",
        "Loopback 1 + 2 (Focusrite USB Audio)",
        "MacBook Pro Speakers",
        "HDA Intel PCH: ALC892 Analog (hw:0,0)",
        "pulse",
        "default",
    ],
)
def test_a_real_device_is_not_taken_for_a_cable(name):
    assert cables.virtual_cable(name) is None


def test_the_tooltip_says_what_each_end_of_a_cable_is_for():
    assert cables.tooltip("BlackHole", lists_inputs=True).startswith("A virtual cable (BlackHole). As an input")
    assert "as its microphone" in cables.tooltip("BlackHole", lists_inputs=False)


@pytest.fixture
def window(qapp, fake_pyaudio):
    fake_pyaudio.devices = [
        device("Microphone (USB Audio)", WASAPI, inputs=1, outputs=0),
        device("CABLE Output (VB-Audio Virtual Cable)", WASAPI, inputs=2, outputs=0),
        device("Speakers (Realtek)", WASAPI, inputs=0, outputs=2),
        device("CABLE Input (VB-Audio Virtual Cable)", WASAPI, inputs=0, outputs=2),
    ]
    w = MainWindow()
    yield w
    w.close()


def test_a_cable_is_marked_in_the_device_lists_and_keeps_its_name(window):
    inputs, outputs = window.route.input.device, window.route.output.device

    for combo in (inputs, outputs):
        assert [combo.itemData(i, DEVICE_CABLE_ROLE) for i in range(combo.count())] == [None, VB_CABLE]
        assert combo.itemIcon(0).isNull()
        assert not combo.itemIcon(1).isNull()
        assert combo.itemData(0, Qt.ItemDataRole.ToolTipRole) is None
    assert inputs.itemData(1, Qt.ItemDataRole.ToolTipRole) == cables.tooltip(VB_CABLE, lists_inputs=True)
    assert outputs.itemData(1, Qt.ItemDataRole.ToolTipRole) == cables.tooltip(VB_CABLE, lists_inputs=False)
    # The name is what messages use: it stays as the driver gives it.
    assert inputs.itemText(1) == "CABLE Output (VB-Audio Virtual Cable)"
    assert outputs.itemText(1) == "CABLE Input (VB-Audio Virtual Cable)"


def test_the_list_says_so_while_it_shows_a_cable(window):
    outputs = window.route.output.device
    outputs.setCurrentIndex(0)
    assert outputs.toolTip() == ""

    outputs.setCurrentIndex(1)
    assert outputs.toolTip() == cables.tooltip(VB_CABLE, lists_inputs=False)

    outputs.setCurrentIndex(0)
    assert outputs.toolTip() == ""


def test_a_cable_keeps_its_mark_after_a_refresh(window):
    window.route.output.device.setCurrentIndex(1)

    window.on_refresh_devices()

    outputs = window.route.output.device
    assert outputs.currentText() == "CABLE Input (VB-Audio Virtual Cable)"
    assert outputs.currentData(DEVICE_CABLE_ROLE) == VB_CABLE
    assert outputs.toolTip() == cables.tooltip(VB_CABLE, lists_inputs=False)


def test_the_log_names_the_cables_among_the_devices_found(qapp, caplog):
    caplog.set_level(logging.INFO)
    window = MainWindow()

    found = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Devices found: ")]
    assert found
    assert "CABLE Input (VB-Audio Virtual Cable) (0 in, 2 out, virtual cable: VB-Audio Virtual Cable)" in found[0]
    assert "Speakers (Realtek) (0 in, 2 out);" in found[0]
    window.close()


@pytest.mark.parametrize(
    ("platform", "words"),
    [
        ("win32", "VB-Audio Virtual Cable (free, from https://vb-audio.com/Cable/), restart the computer"),
        ("darwin", "BlackHole (free, from https://existential.audio/blackhole/)"),
        ("linux", "sudo modprobe snd-aloop"),
        ("freebsd14", "install one for this system"),
    ],
)
def test_the_hint_says_how_to_get_a_cable_on_each_system(monkeypatch, platform, words):
    monkeypatch.setattr(cables, "sys", SimpleNamespace(platform=platform))

    hint = cables.none_found()

    assert hint.startswith("No virtual cable was found. To send a route to another application")
    assert words in hint
    assert hint.endswith("and press Refresh. See Virtual cables in the README.")


def test_a_cable_that_is_gone_is_brought_back_as_its_system_needs(monkeypatch):
    monkeypatch.setattr(cables, "sys", SimpleNamespace(platform="win32"))
    assert "install it again, restart the computer and press Refresh" in cables.bring_back(VB_CABLE)

    monkeypatch.setattr(cables, "sys", SimpleNamespace(platform="darwin"))
    assert cables.bring_back("BlackHole") == (
        "If its driver was removed, install it again and press Refresh, or choose another device"
    )

    monkeypatch.setattr(cables, "sys", SimpleNamespace(platform="linux"))
    assert "sudo modprobe snd-aloop" in cables.bring_back("ALSA Loopback")
    assert "null sink again" in cables.bring_back("PulseAudio or PipeWire null sink")
