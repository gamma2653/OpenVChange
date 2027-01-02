"""Scenes: a whole setup of routes saved under a name, and loaded from the Scenes menu."""

import json
import os
import unicodedata
from pathlib import Path

import pytest
from PySide6.QtWidgets import QInputDialog, QMessageBox

from openvchange import scenes
from openvchange.__main__ import MainWindow
from openvchange.presets import Choice, Number, Toggle
from openvchange.scenes import Scene, SceneError, SceneRoute
from tests.fakes import WASAPI, device

FIELDS = {
    "gain": Number(-100, 100),
    "pitch": Number(-120, 120),
    "formant_preserve": Toggle(),
    "buffer_size": Choice((512, 1024)),
    "pitch_voices": Number(1, 8),
}

MIC = "Windows WASAPI: Microphone"
CABLE = "Windows WASAPI: Cable"


def write(folder, file_name, content):
    """Put a file in a folder, as a user copying it there would."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return path


def files(folder):
    return sorted(path.name for path in folder.iterdir())


def two_routes():
    return Scene(
        (
            SceneRoute("Headphones", MIC, None, "Windows WASAPI: Speakers", 1, False, {"gain": 3, "pitch_voices": 6}),
            SceneRoute("Discord", MIC, 0, CABLE, None, True, {"pitch": -40, "formant_preserve": True}, 40),
        ),
        show_all_devices=True,
    )


# --- the file ------------------------------------------------------------------


def test_a_scene_reads_back_as_it_was_written(tmp_path):
    path = tmp_path / "Stream.json"
    scenes.write(path, two_routes())

    assert scenes.read(path, FIELDS) == (two_routes(), [])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == scenes.VERSION == 1
    assert data["routes"][1] == {
        "name": "Discord",
        "input_device": MIC,
        "input_channel": 0,
        "output_device": CABLE,
        "output_channel": None,
        "muted": True,
        "volume": 40,
        "preset": {"pitch": -40, "formant_preserve": True},
    }
    assert data["routes"][0]["volume"] == 100
    assert files(tmp_path) == ["Stream.json"]  # no .part left behind


def test_a_scene_is_on_the_disk_before_it_replaces_the_file(tmp_path, monkeypatch):
    # Otherwise a power cut could leave the move done and the file empty.
    path = tmp_path / "Stream.json"
    events = []
    real_fsync, real_replace = os.fsync, Path.replace

    def fsync(fd):
        events.append("fsync")
        real_fsync(fd)

    def replace(self, target):
        events.append("replace")
        return real_replace(self, target)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(Path, "replace", replace)
    scenes.write(path, two_routes())
    monkeypatch.undo()

    assert events == ["fsync", "replace"]
    assert scenes.read(path, FIELDS) == (two_routes(), [])


def test_the_buffer_size_is_left_out_of_a_scene(tmp_path):
    path = tmp_path / "Stream.json"
    scenes.write(path, Scene((SceneRoute(preset={"gain": 1, "buffer_size": 512}),)))
    assert json.loads(path.read_text(encoding="utf-8"))["routes"][0]["preset"] == {"gain": 1}

    # A file written by hand that has one is read without it.
    write(tmp_path, "Hand.json", {"version": 1, "routes": [{"preset": {"gain": 2, "buffer_size": "big"}}]})
    scene, notes = scenes.read(tmp_path / "Hand.json", FIELDS)
    assert scene.routes[0].preset == {"gain": 2}
    assert notes == []


def test_values_a_route_leaves_out_take_their_defaults(tmp_path):
    write(tmp_path, "Bare.json", {"version": 1, "routes": [{}]})
    assert scenes.read(tmp_path / "Bare.json", FIELDS) == (Scene((SceneRoute(),)), [])


def test_values_out_of_range_are_brought_into_range_and_named_by_route(tmp_path):
    write(tmp_path, "Loud.json", {"version": 1, "routes": [{}, {"preset": {"gain": 500}}]})

    scene, notes = scenes.read(tmp_path / "Loud.json", FIELDS)

    assert scene.routes[1].preset == {"gain": 100}
    assert notes == ["route 2: 'gain' was changed from 500 to 100 to fit its range"]


ROUTE = {"input_device": MIC, "output_device": CABLE}


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("{ broken", "the file is not valid JSON (line 1)"),
        ("[1, 2]", "the file does not contain a scene"),
        # A short id: pytest puts the id in an environment variable, which Windows limits to 32767 characters.
        pytest.param("[" * 20000 + "]" * 20000, "the file does not contain a scene", id="lists nested 20000 deep"),
        ({"routes": [ROUTE]}, 'the file does not contain a scene: it has no "version"'),
        ({"version": "1", "routes": [ROUTE]}, '"version" must be a whole number, not the text "1"'),
        (
            {"version": 2, "routes": [ROUTE]},
            "the scene was saved by a newer version of OpenVChange (scene version 2, this version reads 1)",
        ),
        ({"version": 0, "routes": [ROUTE]}, "scene version 0 is not one this version reads"),
        ({"version": 1, "show_all_devices": "no", "routes": [ROUTE]}, '"show_all_devices" is not true or false'),
        ({"version": 1}, "the scene has no routes"),
        ({"version": 1, "routes": []}, "the scene has no routes"),
        ({"version": 1, "routes": {"a": ROUTE}}, '"routes" is not a list'),
        ({"version": 1, "routes": [ROUTE] * 65}, "the scene has 65 routes, more than the 64 this version opens"),
        ({"version": 1, "routes": [ROUTE, 5]}, "route 2 is not a JSON object"),
        ({"version": 1, "routes": [{"name": 4}]}, 'the "name" of route 1 is not text'),
        ({"version": 1, "routes": [ROUTE, {"input_device": 3}]}, 'the "input_device" of route 2 is not text'),
        ({"version": 1, "routes": [{"output_channel": -1}]}, 'the "output_channel" of route 1 is not a channel number'),
        ({"version": 1, "routes": [{"input_channel": True}]}, 'the "input_channel" of route 1 is not a channel number'),
        ({"version": 1, "routes": [{"muted": "yes"}]}, 'the "muted" of route 1 is not true or false'),
        ({"version": 1, "routes": [{"volume": 101}]}, 'the "volume" of route 1 is not a whole number from 0 to 100'),
        ({"version": 1, "routes": [ROUTE, {"volume": 0.5}]}, 'the "volume" of route 2 is not a whole number from 0 to 100'),
        ({"version": 1, "routes": [{"volume": True}]}, 'the "volume" of route 1 is not a whole number from 0 to 100'),
        ({"version": 1, "routes": [{"preset": []}]}, 'the "preset" of route 1 is not a JSON object'),
        (
            {"version": 1, "routes": [ROUTE, {"preset": {"gain": "loud"}}]},
            "route 2: 'gain' must be a whole number, not the text \"loud\"",
        ),
    ],
)
def test_a_file_that_is_not_a_usable_scene_is_refused_with_the_reason(tmp_path, content, problem):
    path = write(tmp_path, "Bad.json", content)
    with pytest.raises(SceneError) as caught:
        scenes.read(path, FIELDS)
    assert str(caught.value) == problem


def test_a_file_that_is_not_text_is_refused(tmp_path):
    path = tmp_path / "Bad.json"
    path.write_bytes(b"\x80\x81 not text")
    with pytest.raises(SceneError, match="^the file is not a text file$"):
        scenes.read(path, FIELDS)


def test_a_file_too_large_to_be_a_scene_is_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(scenes, "LARGEST_FILE", 100)
    path = write(tmp_path, "Huge.json", {"version": 1, "routes": [{"name": "x" * 200}]})
    with pytest.raises(SceneError, match="^the file is too large to be a scene$"):
        scenes.read(path, FIELDS)


def test_a_file_that_is_gone_is_said_to_be_gone(tmp_path):
    with pytest.raises(SceneError, match="^the file is not there any more$"):
        scenes.read(tmp_path / "Gone.json", FIELDS)


def test_a_utf16_file_is_read(tmp_path):
    path = tmp_path / "Wide.json"
    path.write_text(json.dumps({"version": 1, "routes": [{"name": "Wide"}]}), encoding="utf-16")
    assert scenes.read(path, FIELDS)[0].routes[0].name == "Wide"


# --- the folder ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("   ", "a scene needs a name"),
        ("x" * 61, "a scene name can be at most 60 characters long"),
        ("Live\tshow", "a scene name cannot contain control characters"),
        ("Live/show", 'a scene name cannot contain any of < > : " / \\ | ? *'),
        ("Live.", "a scene name cannot end with a full stop"),
        ("con.live", 'Windows does not allow "con.live" as a file name'),
    ],
)
def test_a_name_a_file_cannot_have_is_refused(text, problem):
    with pytest.raises(SceneError) as caught:
        scenes.scene_name(text)
    assert str(caught.value) == problem


def test_a_name_loses_its_surrounding_spaces():
    assert scenes.scene_name("  Late show  ") == "Late show"


def test_scenes_are_listed_by_name_whatever_the_case(tmp_path):
    write(tmp_path, "b.json", "anything: files are read when loaded")
    write(tmp_path, "A.json", {})
    write(tmp_path, "c.JSON", {})
    write(tmp_path, "notes.txt", "not a scene")
    write(tmp_path, "d.json.part", {})
    (tmp_path / "folder.json").mkdir()

    entries, skipped = scenes.listing(tmp_path)

    assert [entry.name for entry in entries] == ["A", "b", "c"]
    assert entries[2].path.name == "c.JSON"
    assert skipped == []


def test_a_missing_folder_holds_no_scenes(tmp_path):
    assert scenes.listing(tmp_path / "nothing") == ([], [])
    assert scenes.scene_file(tmp_path / "nothing", "Stream") is None


def test_a_second_file_with_the_same_name_is_left_out(tmp_path):
    write(tmp_path, " Dup.json", {})
    write(tmp_path, "Dup.json", {})

    entries, skipped = scenes.listing(tmp_path)

    assert [(entry.name, entry.path.name) for entry in entries] == [("Dup", " Dup.json")]
    assert skipped == ['Dup.json: another file has the scene name "Dup"']
    # Saving under the name replaces the file that is listed.
    assert scenes.save(tmp_path, "dup", two_routes()).name == " Dup.json"


def test_saving_makes_the_folder_and_replaces_a_scene_of_the_same_name(tmp_path):
    folder = tmp_path / "Scenes"
    scenes.save(folder, "Stream", two_routes())
    assert files(folder) == ["Stream.json"]

    one = Scene((SceneRoute("Solo"),))
    assert scenes.save(folder, "STREAM", one).name == "Stream.json"

    assert files(folder) == ["Stream.json"]
    assert scenes.read(folder / "Stream.json", FIELDS)[0] == one


def test_a_rename_never_replaces_another_scene(tmp_path):
    first = scenes.save(tmp_path, "First", two_routes())
    scenes.save(tmp_path, "Second", two_routes())

    with pytest.raises(SceneError, match='^there is already a scene named "Second"$'):
        scenes.rename(first, "second")
    assert scenes.rename(first, "Third").name == "Third.json"
    assert files(tmp_path) == ["Second.json", "Third.json"]


# The same name with its accent as part of the letter, as it is typed, and as a character of
# its own, as macOS may store it. macOS takes both for one file.
TYPED = unicodedata.normalize("NFC", "Café")
STORED = unicodedata.normalize("NFD", "Café")


def test_a_name_is_found_however_its_accent_is_stored(tmp_path):
    write(tmp_path, f"{STORED}.json", {})
    other = scenes.save(tmp_path, "Other", two_routes())

    assert TYPED != STORED
    assert scenes.scene_file(tmp_path, TYPED) is not None
    with pytest.raises(SceneError, match="^there is already a scene named"):
        scenes.rename(other, TYPED)
    scenes.save(tmp_path, TYPED, two_routes())

    assert len(files(tmp_path)) == 2  # replaced in its own file, not saved beside it


def test_a_file_the_system_will_not_describe_is_listed_and_counts_as_there(tmp_path, monkeypatch):
    locked = write(tmp_path, "Locked.json", {})
    other = write(tmp_path, "Other.json", {})
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        if str(path) == str(locked):
            raise PermissionError(13, "Permission denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    entries, skipped = scenes.listing(tmp_path)
    found = scenes.scene_file(tmp_path, "locked")
    with pytest.raises(SceneError, match='^there is already a scene named "Locked"$'):
        scenes.rename(other, "Locked")
    monkeypatch.undo()

    assert [entry.name for entry in entries] == ["Locked", "Other"]
    assert skipped == []
    assert found == locked


def test_deleting_a_scene_removes_its_file_and_a_gone_one_is_no_error(tmp_path):
    path = scenes.save(tmp_path, "Stream", two_routes())
    scenes.remove(path)
    scenes.remove(path)
    assert files(tmp_path) == []


# --- the window ----------------------------------------------------------------


@pytest.fixture(autouse=True)
def devices(fake_pyaudio):
    fake_pyaudio.devices = [
        device("Microphone", WASAPI, inputs=1, outputs=0),
        device("Line In", WASAPI, inputs=2, outputs=0),
        device("Speakers", WASAPI, inputs=0, outputs=2),
        device("Cable", WASAPI, inputs=0, outputs=2),
        device("Matrix", WASAPI, inputs=0, outputs=8),
    ]


@pytest.fixture
def folder(settings_path):
    """The scenes folder of a window, beside the settings the tests use."""
    return settings_path.parent / scenes.SCENES_FOLDER


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.close()


def tab_titles(window):
    return [window.tabs.tabText(i) for i in range(window.tabs.count())]


def wiring(window):
    return [(panel.input.device.currentText(), panel.output.device.currentText()) for panel in window.routes]


def type_name(monkeypatch, text, ok=True):
    """Answer every name dialog with `text`, and keep the name each one offered."""
    offered = []

    def dialog(*args, **kwargs):
        offered.append(args[4])
        return text, ok

    monkeypatch.setattr(QInputDialog, "getText", dialog)
    return offered


def reply(monkeypatch, yes):
    """Answer every question, and keep what was asked."""
    asked = []

    def question(*args, **kwargs):
        asked.append(args[2])
        return QMessageBox.StandardButton.Yes if yes else QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


def save_scene(window, monkeypatch, name):
    type_name(monkeypatch, name)
    window.on_save_scene()


def scenes_menu(window):
    """The Scenes menu, checked to be the menu bar's first menu, before Routes.

    Taken from the window, not through QAction.menu(), which gave back a QMenu already deleted.
    """
    assert [action.text() for action in window.menuBar().actions()] == ["&Scenes", "&Routes"]
    assert window.scenes_menu.menuAction() in window.menuBar().actions()
    return window.scenes_menu


def test_the_scenes_menu_lists_the_saved_scenes(window, monkeypatch, folder):
    menu = scenes_menu(window)
    assert [action.text() for action in menu.actions() if not action.isSeparator()] == [
        "&Save Scene...",
        "&Load Scene",
        "&Rename Scene",
        "&Delete Scene",
    ]
    menu.aboutToShow.emit()
    assert not window.load_scene_menu.menuAction().isEnabled()

    write(folder, "Rock & Roll.json", {"version": 1, "routes": [{"name": "Band"}]})
    save_scene(window, monkeypatch, "Stream")
    menu.aboutToShow.emit()

    for submenu in (window.load_scene_menu, window.rename_scene_menu, window.delete_scene_menu):
        assert submenu.menuAction().isEnabled()
        assert [action.text() for action in submenu.actions()] == ["Rock && Roll", "Stream"]
    window.load_scene_menu.actions()[0].trigger()
    assert window.status_label.text() == "Status: Scene loaded: Rock & Roll"
    assert tab_titles(window) == ["Band"]


def test_a_scene_brings_back_every_route_as_it_was_saved(window, monkeypatch, folder):
    window.add_route_button.click()
    first, second = window.routes
    window.rename_route(0, "Headphones")
    window.rename_route(1, "Discord")
    first.input.device.setCurrentIndex(1)  # Line In
    first.input.channel.setCurrentIndex(2)
    second.output.device.setCurrentIndex(2)  # Matrix
    second.output.channel.setCurrentIndex(3)
    second.gain_slider.setValue(6)
    second.pitch_slider.setValue(-40)
    second.pitch_voices_spin.setValue(6)
    second.effects_checkbox.setChecked(False)
    second.mute_checkbox.setChecked(True)
    second.volume_slider.setValue(40)

    save_scene(window, monkeypatch, "Stream")
    assert window.status_label.text() == "Status: Scene saved: Stream"
    assert files(folder) == ["Stream.json"]

    # Everything changes after the save.
    window.remove_route(1)
    window.rename_route(0, "")
    window.routes[0].input.device.setCurrentIndex(0)
    window.routes[0].gain_slider.setValue(-3)
    window.routes[0].volume_slider.setValue(70)

    window.load_scene("Stream")

    assert window.status_label.text() == "Status: Scene loaded: Stream"
    assert tab_titles(window) == ["Headphones", "Discord (muted)"]
    assert [panel.volume_slider.value() for panel in window.routes] == [100, 40]
    assert [route.volume for route in window.audio_processor.routes] == [1.0, 0.4]
    assert wiring(window) == [("Line In", "Speakers"), ("Microphone", "Matrix")]
    first, second = window.routes
    assert first.input.channel.currentText() == "Ch 2"
    assert second.output.channel.currentText() == "Ch 3"
    assert first.gain_slider.value() == 0
    assert second.gain_slider.value() == 6
    assert second.pitch_slider.value() == -40
    assert second.pitch_voices_spin.value() == 6
    assert not second.effects_checkbox.isChecked()
    assert second.route.muted
    assert len(window.audio_processor.routes) == 2
    assert window.tabs.currentIndex() == 0


def test_a_scene_with_fewer_routes_removes_the_others(window, monkeypatch):
    save_scene(window, monkeypatch, "Solo")
    window.add_route_button.click()
    window.add_route_button.click()

    window.load_scene("Solo")

    assert tab_titles(window) == ["Route 1"]
    assert len(window.audio_processor.routes) == 1


def test_a_scene_leaves_the_buffer_size_alone(window, monkeypatch, folder):
    window.route.buffer_size_combo.setCurrentIndex(1)  # 256
    save_scene(window, monkeypatch, "Stream")
    saved = json.loads((folder / "Stream.json").read_text(encoding="utf-8"))
    assert "buffer_size" not in saved["routes"][0]["preset"]
    assert saved["routes"][0]["input_device"] == MIC

    window.route.buffer_size_combo.setCurrentIndex(4)  # 2048
    window.load_scene("Stream")

    assert window.route.buffer_size_combo.currentData() == 2048


def test_saving_offers_the_last_name_and_asks_before_replacing(window, monkeypatch, folder):
    save_scene(window, monkeypatch, "Stream")
    window.route.gain_slider.setValue(6)

    offered = type_name(monkeypatch, "stream")
    asked = reply(monkeypatch, yes=False)
    window.on_save_scene()

    assert offered == ["Stream"]
    assert asked == ['Replace the scene "Stream" with the routes as they are now?']
    saved = json.loads((folder / "Stream.json").read_text(encoding="utf-8"))
    assert saved["routes"][0]["preset"]["gain"] == 0

    reply(monkeypatch, yes=True)
    window.on_save_scene()

    assert files(folder) == ["Stream.json"]
    saved = json.loads((folder / "Stream.json").read_text(encoding="utf-8"))
    assert saved["routes"][0]["preset"]["gain"] == 6
    assert window.status_label.text() == "Status: Scene saved: Stream"


def test_saving_asks_before_replacing_a_scene_whose_accent_is_stored_differently(window, monkeypatch, folder):
    path = write(folder, f"{STORED}.json", "the scene that was there")
    type_name(monkeypatch, TYPED)
    asked = reply(monkeypatch, yes=False)

    window.on_save_scene()

    assert len(asked) == 1
    assert path.read_text(encoding="utf-8") == "the scene that was there"
    assert len(files(folder)) == 1


def test_a_name_a_scene_cannot_have_is_refused(window, monkeypatch, settings_path):
    save_scene(window, monkeypatch, "CON")
    assert window.status_label.text() == 'Status: Could not save scene: Windows does not allow "CON" as a file name'
    assert not (settings_path.parent / scenes.SCENES_FOLDER).exists()


def test_a_scene_file_that_cannot_be_used_changes_nothing(window, folder):
    write(folder, "Broken.json", {"version": 1, "routes": [{"name": "New"}, {"preset": {"gain": "loud"}}]})
    window.route.gain_slider.setValue(5)

    window.load_scene("Broken")

    assert window.status_label.text() == (
        "Status: Could not load scene \"Broken\": route 2: 'gain' must be a whole number, not the text \"loud\""
    )
    assert tab_titles(window) == ["Route 1"]
    assert window.route.gain_slider.value() == 5


def test_a_scene_from_a_newer_version_is_refused(window, folder):
    write(folder, "Future.json", {"version": 7, "routes": [{}]})
    window.load_scene("Future")
    assert window.status_label.text() == (
        'Status: Could not load scene "Future": the scene was saved by a newer version of OpenVChange '
        "(scene version 7, this version reads 1)"
    )


def test_a_device_that_is_not_plugged_in_is_warned_of_and_selected_once_back(window, monkeypatch, fake_pyaudio):
    window.route.input.device.setCurrentIndex(1)  # Line In
    save_scene(window, monkeypatch, "Stream")
    fake_pyaudio.devices = [d for d in fake_pyaudio.devices if d["name"] != "Line In"]
    window.on_refresh_devices()

    window.load_scene("Stream")

    assert window.status_label.text() == (
        'Status: Scene "Stream" loaded, but not every device was found '
        '(the input device, "Line In", was not found: "Microphone" is selected in its place)'
    )
    assert window.route.input.device.currentText() == "Microphone"

    fake_pyaudio.devices = [*fake_pyaudio.devices, device("Line In", WASAPI, inputs=2, outputs=0)]
    window.on_refresh_devices()

    assert window.route.input.device.currentText() == "Line In"


def test_a_device_without_the_channel_of_the_scene_is_named(window, folder):
    write(
        folder,
        "Wide.json",
        {
            "version": 1,
            "routes": [
                {"name": "Mic", "input_device": MIC, "input_channel": 3},
                {"input_device": MIC, "output_device": CABLE},
            ],
        },
    )

    window.load_scene("Wide")

    assert window.status_label.text() == (
        'Status: Scene "Wide" loaded, but not every device was found '
        '(the input device of route "Mic", "Microphone", has no channel 4: All is selected)'
    )
    assert window.routes[0].input.channel.currentText() == "All"
    assert wiring(window)[1] == ("Microphone", "Cable")


def test_loading_while_audio_runs_asks_to_stop_then_runs_the_scene(window, monkeypatch):
    save_scene(window, monkeypatch, "Stream")
    window.on_start()
    window.route.gain_slider.setValue(6)

    asked = reply(monkeypatch, yes=False)
    window.load_scene("Stream")

    assert asked == ['Audio is running. Stop it, load the scene "Stream" and start it again?']
    assert window.route.gain_slider.value() == 6
    assert window.audio_processor.running

    reply(monkeypatch, yes=True)
    window.load_scene("Stream")

    assert window.route.gain_slider.value() == 0
    assert window.audio_processor.running
    assert not window.add_route_button.isEnabled()
    assert window.status_label.text() == "Status: Scene loaded: Stream. Running again"


def test_a_setting_a_scene_file_leaves_out_takes_its_default(window, folder):
    write(folder, "Hand.json", {"version": 1, "routes": [{"preset": {"gain": 4}}, {}]})
    window.route.pitch_slider.setValue(-40)
    window.route.pitch_voices_spin.setValue(6)
    window.route.effects_checkbox.setChecked(False)
    window.route.buffer_size_combo.setCurrentIndex(4)  # 2048

    window.load_scene("Hand")

    assert [panel.gain_slider.value() for panel in window.routes] == [4, 0]
    for panel in window.routes:
        assert panel.pitch_slider.value() == 0
        assert panel.pitch_voices_spin.value() == 4
        assert panel.effects_checkbox.isChecked()
        assert panel.buffer_size_combo.currentData() == 2048  # not part of a scene


def test_loading_while_a_lost_device_is_waited_for_runs_the_scene(window, monkeypatch):
    save_scene(window, monkeypatch, "Stream")
    window.on_start()
    window.audio_processor.streams[0].started = False  # as PortAudio leaves a stream whose device was unplugged
    window.watch_streams()
    assert window.reconnect_timer.isActive()
    reply(monkeypatch, yes=True)

    window.load_scene("Stream")

    assert not window.reconnect_timer.isActive()
    assert window.audio_processor.running
    assert window.status_label.text() == "Status: Scene loaded: Stream. Running again"


def test_a_scene_that_chooses_no_device_is_not_started_again(window, monkeypatch, folder):
    write(folder, "Bare.json", {"version": 1, "routes": [{"name": "Mic", "input_device": MIC}]})
    window.on_start()
    reply(monkeypatch, yes=True)

    window.load_scene("Bare")

    assert not window.audio_processor.running
    assert window.start_button.isEnabled()
    assert window.status_label.text() == (
        "Status: Scene loaded: Bare. Audio was not started again: the scene chooses no output device "
        'for route "Mic". Press Start once the devices are right'
    )


def test_a_scene_with_a_device_missing_is_not_started(window, monkeypatch, fake_pyaudio):
    window.route.input.device.setCurrentIndex(1)  # Line In
    save_scene(window, monkeypatch, "Stream")
    window.route.input.device.setCurrentIndex(0)
    fake_pyaudio.devices = [d for d in fake_pyaudio.devices if d["name"] != "Line In"]
    window.on_refresh_devices()
    window.on_start()
    reply(monkeypatch, yes=True)

    window.load_scene("Stream")

    assert not window.audio_processor.running
    assert window.start_button.isEnabled()
    assert window.status_label.text() == (
        'Status: Scene "Stream" loaded, but not every device was found '
        '(the input device, "Line In", was not found: "Microphone" is selected in its place). '
        "Audio was not started again: press Start once the devices are right"
    )


def test_a_scene_can_be_renamed_and_deleted(window, monkeypatch, folder):
    save_scene(window, monkeypatch, "Stream")

    offered = type_name(monkeypatch, "Late show")
    window.on_rename_scene("Stream")

    assert offered == ["Stream"]
    assert files(folder) == ["Late show.json"]
    assert window.status_label.text() == 'Status: Scene "Stream" renamed to "Late show"'

    asked = reply(monkeypatch, yes=False)
    window.on_delete_scene("Late show")
    assert asked == ['Delete the scene "Late show"? Its file is deleted. The routes stay as they are.']
    assert files(folder) == ["Late show.json"]

    reply(monkeypatch, yes=True)
    window.on_delete_scene("Late show")
    assert files(folder) == []
    assert window.status_label.text() == "Status: Scene deleted: Late show"


def test_a_rename_onto_another_scene_is_refused(window, monkeypatch, folder):
    save_scene(window, monkeypatch, "Stream")
    save_scene(window, monkeypatch, "Call")

    type_name(monkeypatch, "stream")
    window.on_rename_scene("Call")

    assert window.status_label.text() == 'Status: Could not rename scene "Call": there is already a scene named "Stream"'
    assert files(folder) == ["Call.json", "Stream.json"]


def test_no_scene_is_loaded_at_startup(qapp, folder, monkeypatch):
    write(folder, "Stream.json", {"version": 1, "routes": [{"name": "A"}, {"name": "B"}]})
    w = MainWindow()
    try:
        assert tab_titles(w) == ["Route 1"]
    finally:
        w.close()
