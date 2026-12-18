"""Routes can be given a name, shown on their tab and in messages, and remembered."""

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QTextDocument
from PySide6.QtWidgets import QInputDialog

from openvchange import settings
from openvchange.__main__ import ROUTE_NAME_MAX, MainWindow, clean_route_name
from tests.fakes import WASAPI, device


def tab_titles(window) -> list[str]:
    return [window.tabs.tabText(i) for i in range(window.tabs.count())]


def keys(text: str) -> QKeySequence:
    return QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)


def as_shown(text: str) -> str:
    """A shortcut as messages write it: Qt's native text. On Windows and Linux that is `text`; macOS writes symbols."""
    return keys(text).toString(QKeySequence.SequenceFormat.NativeText)


def answer(monkeypatch, text, ok=True):
    asked = []

    def get_text(*args, **kwargs):
        asked.append(args)
        return text, ok

    monkeypatch.setattr(QInputDialog, "getText", get_text)
    return asked


def test_double_clicking_a_tab_names_its_route(qapp, monkeypatch):
    w = MainWindow()
    asked = answer(monkeypatch, "  Discord  ")

    w.tabs.tabBarDoubleClicked.emit(0)

    assert len(asked) == 1
    assert tab_titles(w) == ["Discord"]
    assert w.route.route_name == "Discord"
    w.close()


def test_cancelling_the_question_keeps_the_name(qapp, monkeypatch):
    w = MainWindow()
    w.rename_route(0, "Discord")
    answer(monkeypatch, "Something else", ok=False)

    w.tabs.tabBarDoubleClicked.emit(0)

    assert tab_titles(w) == ["Discord"]
    w.close()


def test_double_clicking_outside_the_tabs_asks_nothing(qapp, monkeypatch):
    w = MainWindow()
    asked = answer(monkeypatch, "Discord")

    w.tabs.tabBarDoubleClicked.emit(-1)

    assert asked == []
    assert tab_titles(w) == ["Route 1"]
    w.close()


def test_an_empty_name_gives_the_route_its_number_back(qapp):
    w = MainWindow()
    w.add_route()
    w.rename_route(1, "Headphones")
    assert tab_titles(w) == ["Route 1", "Headphones"]

    w.rename_route(1, "   ")

    assert tab_titles(w) == ["Route 1", "Route 2"]
    w.close()


def test_a_new_route_does_not_take_the_name_of_the_route_it_copies(qapp):
    w = MainWindow()
    w.rename_route(0, "Discord")

    w.add_route()

    assert tab_titles(w) == ["Discord", "Route 2"]
    w.close()


def test_closing_a_tab_keeps_the_names_and_renumbers_the_rest(qapp):
    w = MainWindow()
    w.add_route()
    w.add_route()
    w.rename_route(2, "Monitor")

    w.tabs.tabCloseRequested.emit(0)

    assert tab_titles(w) == ["Route 1", "Monitor"]
    w.close()


def test_a_route_can_be_renamed_while_audio_runs(qapp):
    w = MainWindow()
    w.on_start()
    assert w.audio_processor.running

    w.rename_route(0, "Discord")

    assert tab_titles(w) == ["Discord"]
    assert w.audio_processor.running
    w.on_stop()
    w.close()


def test_names_are_kept_on_one_line_and_short():
    assert clean_route_name("Voice\n  to\tcable") == "Voice to cable"
    assert clean_route_name("x" * 100) == "x" * ROUTE_NAME_MAX
    assert clean_route_name("") == ""
    assert clean_route_name(None) == ""


def test_an_ampersand_in_a_name_is_shown_and_not_taken_for_a_shortcut(qapp):
    w = MainWindow()
    w.routes[0].set_shortcut(keys("Ctrl+Alt+1"))
    w.rename_route(0, "Rock & Roll")
    w.add_route()

    # Qt shows "&&" as one "&"; a single one would underline the next letter.
    assert tab_titles(w) == ["Rock && Roll", "Route 2"]
    assert w.route_title(0) == "Rock & Roll"

    w.route.hotkey_edit.setKeySequence(keys("Ctrl+Alt+1"))
    w.route.hotkey_edit.editingFinished.emit()

    assert w.status_label.text() == f'Status: {as_shown("Ctrl+Alt+1")} cannot be used: route "Rock & Roll" already uses it'
    w.close()


def test_a_name_that_looks_like_markup_is_shown_as_typed(qapp):
    w = MainWindow()
    w.routes[0].set_shortcut(keys("Ctrl+Alt+1"))
    w.rename_route(0, "A<b>B</b>")
    w.add_route()

    w.route.hotkey_edit.setKeySequence(keys("Ctrl+Alt+1"))
    w.route.hotkey_edit.editingFinished.emit()

    assert w.status_label.text() == f'Status: {as_shown("Ctrl+Alt+1")} cannot be used: route "A<b>B</b>" already uses it'
    assert w.status_label.textFormat() == Qt.TextFormat.PlainText
    w.close()


def test_a_name_that_looks_like_markup_is_shown_as_typed_in_the_restore_tooltip(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    name = "A<b>B</b> & C"
    settings_path.write_text(json.dumps({"routes": [{}, {"name": name, "preset": {"gain": 500}}]}))

    w = MainWindow()

    expected = f"Status: Stopped (route \"{name}\": 'gain' was changed from 500 to 100 to fit its range)"
    assert w.status_label.text() == expected
    # Read the tooltip as Qt reads it: as rich text.
    shown = QTextDocument()
    shown.setHtml(w.status_label.toolTip())
    assert shown.toPlainText() == expected
    w.close()


def test_start_names_the_route_that_lacks_a_device_by_its_name(qapp):
    w = MainWindow()
    w.rename_route(0, "Discord")
    w.route.output.device.setCurrentIndex(-1)

    w.on_start()

    assert w.status_label.text() == 'Status: Please select both devices for route "Discord"'
    assert not w.audio_processor.running
    w.close()


def test_a_device_gone_at_refresh_is_reported_by_the_name_of_its_route(qapp, fake_pyaudio):
    w = MainWindow()
    w.add_route()  # plays on the cable, the output the first route does not use
    w.rename_route(1, "Discord")
    fake_pyaudio.devices = [
        device("Microphone (USB Audio)", WASAPI, inputs=1, outputs=0),
        device("Speakers (Realtek)", WASAPI, inputs=0, outputs=2),
    ]

    w.on_refresh_devices()

    assert w.status_label.text() == (
        'Status: Found 1 input and 1 output devices (the output device of route "Discord", '
        '"CABLE Input (VB-Audio Virtual Cable)", is not listed any more: "Speakers (Realtek)" is selected in its place)'
    )
    w.close()


def test_a_missing_device_is_reported_by_the_name_of_its_route(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps({"routes": [{}, {"name": "Monitor", "input_device": "Windows WASAPI: Nothing like it"}]})
    )

    w = MainWindow()

    assert w.status_label.text() == (
        'Status: Stopped (the input device of route "Monitor" used last time was not found)'
    )
    w.close()


def test_a_name_from_the_file_is_cleaned(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    long = "y" * 100
    settings_path.write_text(json.dumps({"routes": [{"name": "  Voice\n chat "}, {"name": long}]}))

    w = MainWindow()

    assert tab_titles(w) == ["Voice chat", "y" * ROUTE_NAME_MAX]
    w.close()


def test_routes_without_a_name_are_unnamed():
    assert settings.routes({"input_device": "Windows WASAPI: Microphone"})[0]["name"] == ""
    assert settings.routes({"routes": [{"name": None}, {}]})[0]["name"] == ""
    assert settings.routes({"routes": [{}]})[0]["name"] == ""
    assert settings.routes({"routes": [{"name": "Discord"}]})[0]["name"] == "Discord"


def test_every_tab_says_it_can_be_renamed(qapp):
    w = MainWindow()
    w.add_route()

    assert all("rename" in w.tabs.tabToolTip(i) for i in range(2))
    w.close()


def test_a_shortcut_another_route_uses_is_refused_by_its_name(qapp):
    w = MainWindow()
    w.routes[0].set_shortcut(keys("Ctrl+Alt+1"))
    w.rename_route(0, "Discord")
    w.add_route()

    w.route.hotkey_edit.setKeySequence(keys("Ctrl+Alt+1"))
    w.route.hotkey_edit.editingFinished.emit()

    assert w.status_label.text() == f'Status: {as_shown("Ctrl+Alt+1")} cannot be used: route "Discord" already uses it'
    w.close()


def test_names_survive_a_restart(qapp, settings_path):
    w = MainWindow()
    w.rename_route(0, "Discord")
    w.add_route()
    w.close()

    saved = json.loads(settings_path.read_text())
    assert [route["name"] for route in saved["routes"]] == ["Discord", ""]

    w = MainWindow()

    assert tab_titles(w) == ["Discord", "Route 2"]
    assert w.routes[0].route_name == "Discord"
    w.close()


def test_a_name_that_is_not_text_refuses_the_file(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{"name": 5, "preset": {"gain": 5}}]}))

    w = MainWindow()

    assert w.status_label.text() == (
        'Status: Your saved settings could not be restored: the file is damaged: the "name" of route 1 is not text. '
        "It was kept as settings.json.bad"
    )
    assert tab_titles(w) == ["Route 1"]
    assert w.route.gain_slider.value() == 0
    w.close()


def test_restore_notes_name_the_route_by_its_name(qapp, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"routes": [{}, {"name": "Monitor", "preset": {"gain": 500}}]}))

    w = MainWindow()

    assert w.status_label.text() == (
        "Status: Stopped (route \"Monitor\": 'gain' was changed from 500 to 100 to fit its range)"
    )
    assert tab_titles(w) == ["Route 1", "Monitor"]
    w.close()
