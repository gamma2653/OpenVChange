"""Your own presets: a folder of preset files, listed after the built-in presets."""

import json
import os
import re
import sys
import unicodedata

import pytest
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from openvchange import presets
from openvchange.__main__ import MainWindow
from openvchange.builtin_presets import BUILT_IN, SESSION_DEFAULTS
from openvchange.presets import Choice, Number, PresetError, Toggle
from openvchange.widgets import PresetList

FIELDS = {"enabled": Toggle(), "gain": Number(-100, 100), "pitch": Number(-120, 120)}
MINE = {"gain": 9, "pitch": 40}


def write(folder, file_name, content):
    """Put a file in a folder, as a user copying it there would."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return path


def files(folder):
    return sorted(path.name for path in folder.iterdir())


def unlistable(monkeypatch, folder):
    """Make one folder refuse to be listed, as a folder the user may not read does."""
    listing = type(folder).iterdir

    def iterdir(path):
        if path == folder:
            raise PermissionError(13, "Permission denied")
        return listing(path)

    monkeypatch.setattr(type(folder), "iterdir", iterdir)


# --- the folder ----------------------------------------------------------------


def test_a_missing_folder_is_an_empty_library(tmp_path):
    assert presets.library(tmp_path / "nothing", FIELDS) == ([], [])


def test_presets_are_listed_by_name_whatever_the_case(tmp_path):
    write(tmp_path, "b.json", {"gain": 2})
    write(tmp_path, "A.json", {"gain": 1})
    write(tmp_path, "c.JSON", {"gain": 3})
    write(tmp_path, "notes.txt", "not a preset")
    write(tmp_path, "d.json.part", {"gain": 4})

    entries, skipped = presets.library(tmp_path, FIELDS)

    assert [entry.name for entry in entries] == ["A", "b", "c"]
    assert [entry.values for entry in entries] == [{"gain": 1}, {"gain": 2}, {"gain": 3}]
    assert entries[2].path == tmp_path / "c.JSON"
    assert skipped == []


def test_files_that_are_not_presets_are_left_out_and_named(tmp_path):
    write(tmp_path, "good.json", {"gain": 3})
    write(tmp_path, "broken.json", "{ broken")
    write(tmp_path, "list.json", "[1, 2]")
    write(tmp_path, "wrong.json", {"gain": "loud"})
    write(tmp_path, "empty.json", {"reverb": 4})
    write(tmp_path, "Neutral.json", {"gain": 1})
    (tmp_path / "folder.json").mkdir()

    entries, skipped = presets.library(tmp_path, FIELDS)

    assert [entry.name for entry in entries] == ["good"]
    assert skipped == [
        "broken.json: the file is not valid JSON (line 1)",
        "empty.json: the file holds no setting this version knows",
        "list.json: the file does not contain a preset",
        'Neutral.json: "Neutral" is the name of a built-in preset',
        "wrong.json: 'gain' must be a whole number, not the text \"loud\"",
    ]


def test_a_file_with_only_session_settings_is_left_out(tmp_path):
    fields = {**FIELDS, "effects_enabled": Toggle(), "buffer_size": Choice((512, 1024))}
    write(tmp_path, "session.json", {"effects_enabled": False, "buffer_size": 512})
    write(tmp_path, "both.json", {"gain": 2, "buffer_size": 512})

    entries, skipped = presets.library(tmp_path, fields)

    assert [entry.name for entry in entries] == ["both"]
    assert skipped == [
        "session.json: the file holds no effect setting, only Enable Effects, buffer size or pitch voices"
    ]


def test_a_file_too_large_to_be_a_preset_is_not_read(tmp_path):
    write(tmp_path, "huge.json", {"gain": 1, "padding": "x" * presets.LARGEST_FILE})
    assert presets.library(tmp_path, FIELDS) == ([], ["huge.json: the file is too large to be a preset"])


def test_lists_nested_too_deep_for_python_are_left_out(tmp_path):
    write(tmp_path, "deep.json", "[" * 20000 + "]" * 20000)
    assert presets.library(tmp_path, FIELDS) == ([], ["deep.json: the file does not contain a preset"])


@pytest.mark.skipif(not hasattr(sys, "get_int_max_str_digits"), reason="this Python reads numbers of any length")
def test_a_number_too_long_for_python_is_left_out(tmp_path):
    write(tmp_path, "long.json", '{"gain": ' + "9" * 5000 + "}")
    assert presets.library(tmp_path, FIELDS) == ([], ["long.json: the file does not contain a preset"])


def test_out_of_range_values_are_brought_into_range(tmp_path):
    write(tmp_path, "loud.json", {"gain": 500})
    entries, skipped = presets.library(tmp_path, FIELDS)
    assert entries[0].values == {"gain": 100}
    assert skipped == []


def test_a_second_file_with_the_same_name_is_left_out(tmp_path):
    write(tmp_path, " Dup.json", {"gain": 1})
    write(tmp_path, "Dup.json", {"gain": 2})

    entries, skipped = presets.library(tmp_path, FIELDS)

    assert [(entry.name, entry.path.name) for entry in entries] == [("Dup", " Dup.json")]
    assert skipped == ['Dup.json: another file has the preset name "Dup"']
    # Saving under the name replaces the file that is listed.
    assert presets.save_to_library(tmp_path, "dup", {"gain": 3}) == tmp_path / " Dup.json"
    assert presets.load(tmp_path / " Dup.json") == {"gain": 3}
    assert presets.load(tmp_path / "Dup.json") == {"gain": 2}


def test_a_file_the_system_will_not_describe_is_not_passed_over(tmp_path, monkeypatch):
    # Path.is_file() raises for it or says False, depending on the version of Python.
    locked = write(tmp_path, "Locked.json", {"gain": 1})
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        if str(path) == str(locked):
            raise PermissionError(13, "Permission denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    entries, skipped = presets.library(tmp_path, FIELDS)
    found = presets.library_file(tmp_path, "locked")
    monkeypatch.undo()

    assert [entry.name for entry in entries] == ["Locked"]
    assert skipped == []
    assert found == locked


def test_a_folder_that_is_a_file_is_reported(tmp_path):
    write(tmp_path, "Presets", "not a folder")
    entries, skipped = presets.library(tmp_path / "Presets", FIELDS)
    assert entries == []
    assert len(skipped) == 1
    assert skipped[0].startswith("the folder could not be read (")


def test_a_folder_that_cannot_be_listed_is_reported(tmp_path, monkeypatch):
    write(tmp_path, "Mine.json", MINE)
    unlistable(monkeypatch, tmp_path)
    assert presets.library(tmp_path, FIELDS) == ([], ["the folder could not be read (permission denied)"])


@pytest.mark.parametrize(
    ("text", "name"),
    [("Robot", "Robot"), ("  Deep & dark  ", "Deep & dark"), ("v1.2 final", "v1.2 final"), ("COM10", "COM10")],
)
def test_names_a_preset_can_have(text, name):
    assert presets.library_name(text) == name


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "a preset needs a name"),
        ("   ", "a preset needs a name"),
        ("a/b", "a preset name cannot contain any of " + " ".join(presets.FORBIDDEN)),
        ('say "hi"', "a preset name cannot contain any of " + " ".join(presets.FORBIDDEN)),
        ("tab\there", "a preset name cannot contain control characters"),
        ("x" * 61, "a preset name can be at most 60 characters long"),
        ("the end.", "a preset name cannot end with a full stop"),
        ("con", 'Windows does not allow "con" as a file name'),
        ("COM1.old", 'Windows does not allow "COM1.old" as a file name'),
        ("COM0", 'Windows does not allow "COM0" as a file name'),
        ("LPT0", 'Windows does not allow "LPT0" as a file name'),
        ("com²", 'Windows does not allow "com²" as a file name'),
        ("LPT³.txt", 'Windows does not allow "LPT³.txt" as a file name'),
        ("neutral", '"neutral" is the name of a built-in preset'),
        ("custom", '"custom" is what the list shows when no preset is in use'),
    ],
)
def test_names_a_preset_cannot_have(text, problem):
    with pytest.raises(PresetError, match=re.escape(problem)):
        presets.library_name(text)


@pytest.mark.parametrize("port", ["COM", "lpt"])
@pytest.mark.parametrize("digit", [*"0123456789", "¹", "²", "³"])
@pytest.mark.parametrize("extension", ["", ".txt", ".json"])
def test_no_port_can_name_a_preset(port, digit, extension):
    name = f"{port}{digit}{extension}"
    with pytest.raises(PresetError, match=re.escape(f'Windows does not allow "{name}" as a file name')):
        presets.library_name(name)


def test_saving_into_the_library_makes_the_folder(tmp_path):
    folder = tmp_path / "config" / "Presets"
    path = presets.save_to_library(folder, "Robot", {"gain": 2})
    assert path == folder / "Robot.json"
    assert presets.load(path) == {"gain": 2}


def test_saving_under_a_name_in_use_replaces_that_file(tmp_path):
    write(tmp_path, "Deep.json", {"gain": 1})
    path = presets.save_to_library(tmp_path, "deep", {"gain": 2})
    assert path.name == "Deep.json"
    assert files(tmp_path) == ["Deep.json"]
    assert presets.load(path) == {"gain": 2}


def test_a_missing_folder_holds_no_preset_file(tmp_path):
    assert presets.library_file(tmp_path / "nothing", "Mine") is None


def test_a_folder_that_cannot_be_listed_has_nothing_replaced(tmp_path, monkeypatch):
    write(tmp_path, "Deep.json", {"gain": 1})
    mine = write(tmp_path, "Mine.json", MINE)
    unlistable(monkeypatch, tmp_path)
    problem = re.escape("the presets folder could not be read (permission denied)")

    with pytest.raises(PresetError, match=problem):
        presets.save_to_library(tmp_path, "deep", {"gain": 2})
    with pytest.raises(PresetError, match=problem):
        presets.rename(mine, "Deep")

    monkeypatch.undo()
    assert files(tmp_path) == ["Deep.json", "Mine.json"]
    assert presets.load(tmp_path / "Deep.json") == {"gain": 1}


def test_a_folder_that_cannot_be_made_is_reported(tmp_path):
    write(tmp_path, "config", "a file where the folder should be")
    with pytest.raises(PresetError, match="the presets folder could not be made"):
        presets.save_to_library(tmp_path / "config" / "Presets", "Robot", {"gain": 2})


def test_rename(tmp_path):
    path = write(tmp_path, "Mine.json", MINE)
    assert presets.rename(path, "Robot") == tmp_path / "Robot.json"
    assert files(tmp_path) == ["Robot.json"]
    assert presets.load(tmp_path / "Robot.json") == MINE


def test_rename_can_change_only_the_case(tmp_path):
    path = write(tmp_path, "mine.json", MINE)
    presets.rename(path, "Mine")
    assert files(tmp_path) == ["Mine.json"]


def test_rename_to_the_same_name_changes_nothing(tmp_path):
    path = write(tmp_path, "Mine.json", MINE)
    assert presets.rename(path, "Mine") == path
    assert files(tmp_path) == ["Mine.json"]


def test_a_name_is_one_name_however_its_accent_is_stored(tmp_path):
    # macOS takes both for one file, so saving under one would replace the other unasked.
    typed, stored = unicodedata.normalize("NFC", "Café"), unicodedata.normalize("NFD", "Café")
    write(tmp_path, f"{stored}.json", {"gain": 1})
    mine = write(tmp_path, "Mine.json", MINE)

    assert typed != stored
    assert presets.library_file(tmp_path, typed) is not None
    with pytest.raises(PresetError, match="there is already a preset named"):
        presets.rename(mine, typed)
    presets.save_to_library(tmp_path, typed, {"gain": 2})

    assert len(files(tmp_path)) == 2


def test_rename_never_replaces_another_preset(tmp_path):
    path = write(tmp_path, "Mine.json", MINE)
    write(tmp_path, "Other.json", {"gain": 1})
    with pytest.raises(PresetError, match='there is already a preset named "Other"'):
        presets.rename(path, "other")
    assert files(tmp_path) == ["Mine.json", "Other.json"]
    assert presets.load(tmp_path / "Other.json") == {"gain": 1}


def test_a_folder_with_the_name_of_a_preset_file_is_never_written_over(tmp_path):
    (tmp_path / "Robot.json").mkdir()
    mine = write(tmp_path, "Mine.json", MINE)
    problem = re.escape('the presets folder holds a folder named "Robot.json"')

    with pytest.raises(PresetError, match=problem):
        presets.library_file(tmp_path, "robot")
    with pytest.raises(PresetError, match=problem):
        presets.save_to_library(tmp_path, "Robot", {"gain": 2})
    with pytest.raises(PresetError, match=problem):
        presets.rename(mine, "Robot")

    assert files(tmp_path) == ["Mine.json", "Robot.json"]
    assert (tmp_path / "Robot.json").is_dir()
    assert presets.load(mine) == MINE


def test_a_file_that_cannot_be_renamed_is_reported(tmp_path):
    with pytest.raises(PresetError, match="the file could not be renamed"):
        presets.rename(tmp_path / "Gone.json", "Robot")
    assert files(tmp_path) == []


def test_remove(tmp_path):
    path = write(tmp_path, "Mine.json", MINE)
    presets.remove(path)
    presets.remove(path)  # already gone is not an error
    assert files(tmp_path) == []


def test_a_file_that_cannot_be_removed_is_reported(tmp_path):
    (tmp_path / "Mine.json").mkdir()
    with pytest.raises(PresetError, match="the file could not be removed"):
        presets.remove(tmp_path / "Mine.json")
    assert files(tmp_path) == ["Mine.json"]


# --- the window ----------------------------------------------------------------


@pytest.fixture
def folder(settings_path):
    """The presets folder of a window, beside the settings the tests use."""
    return settings_path.parent / presets.LIBRARY_FOLDER


@pytest.fixture
def window(qapp, folder):
    write(folder, "Mine.json", MINE)
    write(folder, "Other.json", {"gain": -6, "treble": 2})
    w = MainWindow()
    yield w
    w.close()


def names(window):
    return [window.preset_combo.itemText(i) for i in range(window.preset_combo.count())]


def choose(window, name):
    """Pick a preset the way a user does."""
    index = window.preset_combo.findText(name)
    window.preset_combo.setCurrentIndex(index)
    window.preset_combo.activated.emit(index)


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


def test_your_presets_are_listed_after_the_built_in_ones_below_a_line(window):
    assert names(window) == [*BUILT_IN, "", "Mine", "Other"]
    assert window.preset_combo.currentText() == "Neutral"
    assert window.status_label.text() == "Status: Stopped"


def test_choosing_your_preset_applies_it_and_shows_it(window):
    choose(window, "Mine")

    assert window.route.gain_slider.value() == 9
    assert window.route.effects.pitch_semitones == pytest.approx(4.0)
    assert window.preset_combo.currentText() == "Mine"
    assert window.status_label.text() == "Status: Preset applied: Mine"
    assert window.manage_preset_button.isEnabled()


def test_changing_a_setting_shows_custom_and_changing_it_back_shows_your_preset(window):
    choose(window, "Mine")

    window.route.gain_slider.setValue(3)
    assert window.preset_combo.currentIndex() == -1
    assert not window.manage_preset_button.isEnabled()

    window.route.gain_slider.setValue(9)
    assert window.preset_combo.currentText() == "Mine"


def test_session_settings_do_not_make_your_preset_custom(window, folder):
    write(folder, "Full.json", {**MINE, "effects_enabled": True, "buffer_size": 2048})
    window.on_preset_list_opening()
    choose(window, "Full")
    assert window.route.buffer_size_combo.currentData() == 2048

    window.route.effects_checkbox.setChecked(False)
    window.route.buffer_size_combo.setCurrentIndex(0)

    assert window.preset_combo.currentText() == "Full"


def test_your_preset_that_matches_a_built_in_one_stays_shown(window, folder):
    write(folder, "Low.json", BUILT_IN["Deep voice"])
    window.on_preset_list_opening()

    choose(window, "Low")
    assert window.preset_combo.currentText() == "Low"

    choose(window, "Deep voice")
    assert window.preset_combo.currentText() == "Deep voice"


def test_a_value_out_of_range_is_mentioned_when_chosen(window, folder):
    write(folder, "Loud.json", {"gain": 500})
    window.on_preset_list_opening()

    choose(window, "Loud")

    assert window.route.gain_slider.value() == 100
    assert window.status_label.text() == (
        "Status: Preset applied: Loud ('gain' was changed from 500 to 100 to fit its range)"
    )
    assert window.preset_combo.currentText() == "Loud"


def test_a_preset_whose_file_went_bad_is_not_applied(window, folder):
    write(folder, "Mine.json", "{ broken")

    choose(window, "Mine")

    assert window.route.gain_slider.value() == 0
    assert window.status_label.text() == (
        'Status: Could not apply preset "Mine": the file is not valid JSON (line 1)'
    )
    assert names(window) == [*BUILT_IN, "", "Other"]
    assert window.preset_combo.currentText() == "Neutral"

    # It has been said, and is not said again each time the list opens.
    window.status_label.setText("Status: Running")
    window.on_preset_list_opening()
    assert window.status_label.text() == "Status: Running"


def test_a_failed_choice_also_names_other_files_left_out(window, folder):
    write(folder, "Mine.json", "{ broken")
    write(folder, "bad.json", "[1]")

    choose(window, "Mine")

    assert window.status_label.text() == (
        'Status: Could not apply preset "Mine": the file is not valid JSON (line 1).'
        " Left out of the preset list: bad.json: the file does not contain a preset"
    )
    window.status_label.setText("Status: Running")
    window.on_preset_list_opening()
    assert window.status_label.text() == "Status: Running"


def test_a_preset_whose_file_grew_too_large_is_not_applied(window, folder):
    # The list was read while the file was small; it is read again when chosen.
    write(folder, "Mine.json", {**MINE, "padding": "x" * presets.LARGEST_FILE})

    choose(window, "Mine")

    assert window.route.gain_slider.value() == 0
    assert window.status_label.text() == 'Status: Could not apply preset "Mine": the file is too large to be a preset'
    assert names(window) == [*BUILT_IN, "", "Other"]


def test_files_that_cannot_be_used_are_reported_at_startup(qapp, folder):
    write(folder, "Mine.json", MINE)
    write(folder, "broken.json", "{ broken")

    w = MainWindow()

    assert names(w) == [*BUILT_IN, "", "Mine"]
    assert w.status_label.text() == (
        "Status: Stopped. Left out of the preset list: broken.json: the file is not valid JSON (line 1)"
    )
    w.close()


def test_the_status_tooltip_shows_names_and_notes_as_written(qapp, settings_path, folder):
    write(folder, "bad.json", {"gain": "<i>loud</i>"})
    name = "A<b>B</b>"
    settings_path.write_text(json.dumps({"routes": [{}, {"name": name, "preset": {"gain": 500}}]}))

    w = MainWindow()

    expected = (
        f"Status: Stopped (route \"{name}\": 'gain' was changed from 500 to 100 to fit its range)."
        " Left out of the preset list: bad.json: 'gain' must be a whole number, not the text \"<i>loud</i>\""
    )
    assert w.status_label.text() == expected
    # Read the tooltip as Qt reads it: as rich text.
    shown = QTextDocument()
    shown.setHtml(w.status_label.toolTip())
    assert shown.toPlainText() == expected
    w.close()


def test_the_status_tooltip_never_shows_an_earlier_message(qapp, folder):
    write(folder, "broken.json", "{ broken")
    w = MainWindow()
    assert "broken.json" in w.status_label.toolTip()

    w.route.status.emit("Status: Shortcut removed")

    shown = QTextDocument()
    shown.setHtml(w.status_label.toolTip())
    assert shown.toPlainText() == "Status: Shortcut removed"
    w.close()


def test_the_folder_is_read_again_when_the_list_opens(window, folder):
    write(folder, "Later.json", {"gain": 4})
    write(folder, "bad.json", "[1]")

    window.preset_combo.showPopup()
    window.preset_combo.hidePopup()

    assert names(window) == [*BUILT_IN, "", "Later", "Mine", "Other"]
    assert window.status_label.text() == (
        "Status: Left out of the preset list: bad.json: the file does not contain a preset"
    )

    window.status_label.setText("Status: Running")
    window.preset_combo.showPopup()
    window.preset_combo.hidePopup()
    assert window.status_label.text() == "Status: Running"


def test_the_list_says_when_it_opens(qapp):
    combo = PresetList()
    combo.addItems(["a", "b"])
    opened = []
    combo.about_to_open.connect(lambda: opened.append(True))

    combo.showPopup()
    combo.hidePopup()

    assert opened == [True]


def test_save_to_your_presets(window, folder, monkeypatch):
    offered = type_name(monkeypatch, "  Robot ")
    window.route.gain_slider.setValue(7)

    window.on_save_to_library()

    assert offered == [""]
    effects = {name: value for name, value in window.route.get_preset().items() if name not in SESSION_DEFAULTS}
    assert json.loads((folder / "Robot.json").read_text(encoding="utf-8")) == effects
    assert window.preset_combo.currentText() == "Robot"
    assert window.status_label.text() == "Status: Preset saved: Robot"


def test_your_saved_preset_leaves_the_session_settings_alone(window, monkeypatch):
    type_name(monkeypatch, "Robot")
    window.route.gain_slider.setValue(7)
    window.route.effects_checkbox.setChecked(False)
    window.on_save_to_library()
    window.route.effects_checkbox.setChecked(True)
    window.route.gain_slider.setValue(0)

    choose(window, "Robot")

    assert window.route.gain_slider.value() == 7
    assert window.route.effects_checkbox.isChecked()


def test_saving_again_offers_the_name_of_your_preset_and_asks_before_replacing(window, folder, monkeypatch):
    choose(window, "Other")
    window.route.treble_slider.setValue(5)
    assert window.preset_combo.currentIndex() == -1
    offered = type_name(monkeypatch, "other")
    asked = reply(monkeypatch, yes=False)

    window.on_save_to_library()

    assert offered == ["Other"]
    assert asked == ['Replace your preset "Other" with the settings of the route shown?']
    assert json.loads((folder / "Other.json").read_text(encoding="utf-8")) == {"gain": -6, "treble": 2}

    reply(monkeypatch, yes=True)
    window.on_save_to_library()

    assert files(folder) == ["Mine.json", "Other.json"]
    assert json.loads((folder / "Other.json").read_text(encoding="utf-8"))["treble"] == 5
    assert window.preset_combo.currentText() == "Other"
    assert window.status_label.text() == "Status: Preset saved: Other"


def test_a_name_that_cannot_be_used_is_refused(window, folder, monkeypatch):
    type_name(monkeypatch, "Neutral")
    window.on_save_to_library()
    assert window.status_label.text() == 'Status: Could not save preset: "Neutral" is the name of a built-in preset'
    assert files(folder) == ["Mine.json", "Other.json"]


def test_a_folder_in_the_place_of_a_preset_is_reported_and_left_alone(window, folder, monkeypatch):
    (folder / "Robot.json").mkdir()
    type_name(monkeypatch, "Robot")
    asked = reply(monkeypatch, yes=True)

    window.on_save_to_library()

    assert asked == []
    assert window.status_label.text() == (
        'Status: Could not save preset: the presets folder holds a folder named "Robot.json"'
    )
    assert (folder / "Robot.json").is_dir()


def test_saving_when_the_folder_cannot_be_listed_replaces_nothing(window, folder, monkeypatch):
    type_name(monkeypatch, "mine")
    asked = reply(monkeypatch, yes=True)
    unlistable(monkeypatch, folder)
    window.route.gain_slider.setValue(1)

    window.on_save_to_library()

    assert asked == []
    assert window.status_label.text() == (
        "Status: Could not save preset: the presets folder could not be read (permission denied)"
    )
    monkeypatch.undo()
    assert files(folder) == ["Mine.json", "Other.json"]
    assert presets.load(folder / "Mine.json") == MINE


def test_a_folder_that_cannot_be_listed_is_reported_when_the_list_opens(window, folder, monkeypatch):
    unlistable(monkeypatch, folder)

    window.on_preset_list_opening()

    assert names(window) == list(BUILT_IN)
    assert window.status_label.text() == (
        "Status: Left out of the preset list: the folder could not be read (permission denied)"
    )


def test_cancelling_the_name_saves_nothing(window, folder, monkeypatch):
    type_name(monkeypatch, "Robot", ok=False)
    window.on_save_to_library()
    assert files(folder) == ["Mine.json", "Other.json"]
    assert window.status_label.text() == "Status: Stopped"


def test_the_first_preset_saved_makes_the_folder(qapp, folder, monkeypatch):
    w = MainWindow()
    assert names(w) == list(BUILT_IN)
    type_name(monkeypatch, "Robot")
    w.route.pitch_slider.setValue(-30)

    w.on_save_to_library()

    assert files(folder) == ["Robot.json"]
    assert names(w) == [*BUILT_IN, "", "Robot"]
    w.close()


def test_rename_your_preset(window, folder, monkeypatch):
    choose(window, "Mine")
    offered = type_name(monkeypatch, "Robot")

    window.on_rename_preset()

    assert offered == ["Mine"]
    assert files(folder) == ["Other.json", "Robot.json"]
    assert names(window) == [*BUILT_IN, "", "Other", "Robot"]
    assert window.preset_combo.currentText() == "Robot"
    assert window.status_label.text() == 'Status: Preset "Mine" renamed to "Robot"'


def test_rename_never_replaces_another_of_your_presets(window, folder, monkeypatch):
    choose(window, "Mine")
    type_name(monkeypatch, "other")

    window.on_rename_preset()

    assert window.status_label.text() == 'Status: Could not rename preset: there is already a preset named "Other"'
    assert files(folder) == ["Mine.json", "Other.json"]


def test_remove_your_preset_after_asking(window, folder, monkeypatch):
    choose(window, "Mine")
    asked = reply(monkeypatch, yes=False)

    window.on_remove_preset()

    assert asked == ['Remove your preset "Mine"? Its file is deleted. The settings of the routes stay as they are.']
    assert files(folder) == ["Mine.json", "Other.json"]

    reply(monkeypatch, yes=True)
    window.on_remove_preset()

    assert files(folder) == ["Other.json"]
    assert names(window) == [*BUILT_IN, "", "Other"]
    assert window.route.gain_slider.value() == 9
    assert window.preset_combo.currentIndex() == -1
    assert window.status_label.text() == "Status: Preset removed: Mine"
    assert not window.manage_preset_button.isEnabled()


def test_a_preset_that_cannot_be_removed_stays_listed(window, folder, monkeypatch):
    choose(window, "Mine")
    reply(monkeypatch, yes=True)

    def refuse(path, missing_ok=False):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(type(folder), "unlink", refuse)

    window.on_remove_preset()

    assert window.status_label.text() == (
        "Status: Could not remove preset: the file could not be removed (permission denied)"
    )
    monkeypatch.undo()
    assert files(folder) == ["Mine.json", "Other.json"]
    assert names(window) == [*BUILT_IN, "", "Mine", "Other"]
    assert window.preset_combo.currentText() == "Mine"


def test_rename_and_remove_are_only_for_your_presets(window):
    assert not window.manage_preset_button.isEnabled()
    choose(window, "Mine")
    assert window.manage_preset_button.isEnabled()
    choose(window, "Giant")
    assert not window.manage_preset_button.isEnabled()


def test_your_preset_is_shown_again_after_a_restart(window):
    choose(window, "Mine")
    window.close()

    w = MainWindow()

    assert w.preset_combo.currentText() == "Mine"
    w.close()


# --- the file dialogs ----------------------------------------------------------


def test_file_dialogs_open_in_the_folder_used_last_even_after_a_restart(qapp, tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    opened_in = []

    def dialog(*args, **kwargs):
        opened_in.append(args[2])
        return str(shared / "voice.json"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", dialog)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", dialog)

    w = MainWindow()
    w.on_save_preset()
    w.on_load_preset()
    w.close()
    w = MainWindow()
    w.on_load_preset()
    w.close()

    assert opened_in == ["", str(shared), str(shared)]


def test_a_damaged_folder_setting_is_ignored(qapp, settings_path, monkeypatch):
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps({"preset_folder": 3}))
    opened_in = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: opened_in.append(a[2]) or ("", ""))

    w = MainWindow()
    w.on_load_preset()

    assert opened_in == [""]
    assert w.status_label.text() == "Status: Stopped"
    w.close()
