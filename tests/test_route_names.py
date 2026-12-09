"""Routes can be given a name, shown on their tab and in messages, and remembered."""

import json

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QInputDialog

from openvchange.__main__ import ROUTE_NAME_MAX, MainWindow, clean_route_name


def tab_titles(window) -> list[str]:
    return [window.tabs.tabText(i) for i in range(window.tabs.count())]


def keys(text: str) -> QKeySequence:
    return QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)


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

    assert w.status_label.text() == 'Status: Ctrl+Alt+1 cannot be used: route "Discord" already uses it'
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

    assert w.status_label.text() == "Status: Your saved settings could not be restored: the file is damaged"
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
