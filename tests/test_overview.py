"""The routes overview, and what the window says when there is no virtual cable or a route's cable is gone."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument

from openvchange import cables
from openvchange.__main__ import RECONNECT_ATTEMPTS, MainWindow
from openvchange.overview import ROUTE_INDEX_ROLE
from tests.fakes import DEFAULT_DEVICES, MME, WASAPI, FakePyAudio, device

CABLE = "CABLE Input (VB-Audio Virtual Cable)"
CABLE_IDENTITY = f"Windows WASAPI: {CABLE}"
VB_CABLE = "VB-Audio Virtual Cable"
# Where the cable is among the default fake devices (tests/fakes.py).
CABLE_INDEX = 4

GONE = (
    f'The output device of this route, "{CABLE}", is a virtual cable ({VB_CABLE}) that is not listed now. '
    f"{cables.bring_back(VB_CABLE)}."
)


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.close()


def without_cables():
    return [d for d in DEFAULT_DEVICES if "CABLE" not in d["name"]]


def overview_rows(window):
    """The overview as text: [(input, [(route, output, state), ...]), ...]."""
    tree = window.overview.tree
    rows = []
    for i in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(i)
        routes = [tuple(top.child(j).text(column) for column in range(3)) for j in range(top.childCount())]
        rows.append((top.text(0), routes))
    return rows


def states(window):
    return [route[2] for _, routes in overview_rows(window) for route in routes]


def hint(panel):
    """What the tab of a route says about cables, or "" while it says nothing."""
    if panel.cable_hint.isHidden():
        return ""
    assert panel.cable_hint.text()
    return panel.cable_hint.text()


def note(window):
    if window.overview.note.isHidden():
        return ""
    return window.overview.note.text()


# --- the overview ---------------------------------------------------------------------


def test_the_routes_menu_opens_the_overview(window):
    assert [action.text() for action in window.menuBar().actions()] == ["&Scenes", "&Routes"]
    assert [action.text() for action in window.routes_menu.actions()] == ["&Overview..."]

    window.routes_menu.actions()[0].trigger()

    assert window.overview.isVisible()


def test_the_overview_shows_each_input_with_the_routes_that_leave_it(window):
    window.add_route()

    window.show_overview()

    assert overview_rows(window) == [
        (
            "Microphone (USB Audio)",
            [("Route 1", "Speakers (Realtek)", "stopped"), ("Route 2", CABLE, "stopped")],
        )
    ]
    top = window.overview.tree.topLevelItem(0)
    assert top.icon(0).isNull()
    assert top.child(0).icon(1).isNull()
    assert not top.child(1).icon(1).isNull()
    assert top.child(1).toolTip(1) == cables.tooltip(VB_CABLE, lists_inputs=False)
    assert note(window) == ""


def test_a_cable_an_application_plays_into_is_an_input_of_its_own(qapp, fake_pyaudio):
    fake_pyaudio.devices = [
        device("Microphone (USB Audio)", WASAPI, inputs=1, outputs=0),
        device("CABLE Output (VB-Audio Virtual Cable)", WASAPI, inputs=2, outputs=0),
        device("Speakers (Realtek)", WASAPI, inputs=0, outputs=2),
        device(CABLE, WASAPI, inputs=0, outputs=2),
    ]
    w = MainWindow()
    w.add_route()
    w.routes[1].input.device.setCurrentIndex(1)  # the application's cable
    w.add_route()  # like route 2: from the cable, to the speakers, since every output is in use

    w.show_overview()

    assert overview_rows(w) == [
        ("Microphone (USB Audio)", [("Route 1", "Speakers (Realtek)", "stopped")]),
        (
            "CABLE Output (VB-Audio Virtual Cable)",
            [("Route 2", CABLE, "stopped"), ("Route 3", "Speakers (Realtek)", "stopped")],
        ),
    ]
    cable = w.overview.tree.topLevelItem(1)
    assert not cable.icon(0).isNull()
    assert cable.toolTip(0) == cables.tooltip(VB_CABLE, lists_inputs=True)
    w.close()


def test_the_overview_follows_the_routes_while_it_is_open(window):
    window.add_route()
    window.show_overview()
    panel = window.routes[1]

    panel.mute_checkbox.setChecked(True)
    panel.volume_slider.setValue(40)
    panel.effects_checkbox.setChecked(False)
    panel.output.channel.setCurrentIndex(2)
    window.rename_route(1, "Discord")

    assert overview_rows(window)[0][1][1] == ("Discord", f"{CABLE}, Ch 2", "stopped, muted, volume 40 %, effects off")

    panel.mute_checkbox.setChecked(False)
    panel.volume_slider.setValue(100)

    assert overview_rows(window)[0][1][1] == ("Discord", f"{CABLE}, Ch 2", "stopped, effects off")


def test_the_overview_says_which_route_runs_and_which_waits_for_a_device(window):
    window.add_route()
    window.show_overview()

    window.on_start()
    assert states(window) == ["running", "running"]

    (cable,) = (s for s in window.audio_processor.streams if s.kwargs.get("output_device_index") == CABLE_INDEX)
    cable.started = False  # unplugged
    window.watch_streams()
    assert states(window) == ["running", f"waiting for a device ({CABLE} stopped responding)"]

    window.audio_processor.pa.get_device_info_by_index(CABLE_INDEX)["unavailable"] = True
    window.resume_attempts = RECONNECT_ATTEMPTS - 1
    window.try_resume()
    assert states(window) == ["running", "stopped (Restart Route starts it)"]

    window.on_stop()
    assert states(window) == ["stopped", "stopped"]


def test_the_row_chosen_in_the_overview_stays_chosen_as_it_keeps_up(window):
    window.add_route()
    window.show_overview()
    tree = window.overview.tree
    tree.setCurrentItem(tree.topLevelItem(0).child(1))

    window.routes[1].volume_slider.setValue(40)  # the overview is drawn again

    assert tree.currentItem().data(0, ROUTE_INDEX_ROLE) == 1
    assert tree.currentItem().text(2) == "stopped, volume 40 %"

    tree.setCurrentItem(tree.topLevelItem(0))
    window.rename_route(1, "Discord")

    assert tree.currentItem() is tree.topLevelItem(0)


def test_the_route_chosen_in_the_overview_stays_chosen_when_another_is_removed(window):
    window.add_route()
    window.add_route()
    window.rename_route(1, "Discord")
    window.show_overview()
    tree = window.overview.tree
    tree.setCurrentItem(tree.topLevelItem(0).child(1))

    window.remove_route(0)  # drawn again, with Discord first

    assert tree.currentItem() is not None
    assert tree.currentItem().text(0) == "Discord"
    assert tree.currentItem().data(0, ROUTE_INDEX_ROLE) == 0


def test_the_overview_stays_where_it_was_scrolled_as_it_keeps_up(qapp, window):
    for _ in range(20):
        window.add_route()
    window.show_overview()
    qapp.processEvents()
    tree = window.overview.tree
    tree.setCurrentItem(tree.topLevelItem(0).child(0))
    bar = tree.verticalScrollBar()
    assert bar.maximum() > 0  # more routes than fit
    bar.setValue(bar.maximum())
    bottom = bar.value()

    window.rename_route(0, "Discord")  # drawn again, with route 1 still chosen, out of sight

    assert tree.currentItem().text(0) == "Discord"
    assert bar.value() == bottom


def test_a_route_name_that_looks_like_markup_is_shown_as_written(window):
    name = "A<b>B</b>"
    window.rename_route(0, name)
    window.show_overview()
    window.on_start()
    window.audio_processor.pa.get_device_info_by_index(3)["unavailable"] = True  # the speakers

    window.restart_route(0)

    item = window.overview.tree.topLevelItem(0).child(0)
    assert item.text(2) == f'waiting for its devices (route "{name}" could not be restarted)'
    # Read the tooltip as Qt reads it: as rich text.
    shown = QTextDocument()
    shown.setHtml(item.toolTip(2))
    assert shown.toPlainText() == item.text(2)


def test_the_notes_that_name_routes_and_devices_are_plain_text(window):
    window.rename_route(0, "A<b>B</b>")
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = without_cables()
    window.on_refresh_devices()
    window.show_overview()

    assert 'route "A<b>B</b>"' in note(window)
    assert window.overview.note.textFormat() == Qt.TextFormat.PlainText
    assert window.route.cable_hint.textFormat() == Qt.TextFormat.PlainText


def test_double_clicking_a_route_shows_its_tab(window):
    window.add_route()
    window.tabs.setCurrentIndex(0)
    window.show_overview()
    tree = window.overview.tree

    tree.itemActivated.emit(tree.topLevelItem(0).child(1), 0)
    assert window.tabs.currentIndex() == 1

    tree.itemActivated.emit(tree.topLevelItem(0), 0)  # the input: no route of its own
    assert window.tabs.currentIndex() == 1


# --- the cable hints ------------------------------------------------------------------


def test_nothing_is_said_while_a_cable_is_listed(window):
    window.add_route()
    window.show_overview()

    assert [hint(panel) for panel in window.routes] == ["", ""]
    assert note(window) == ""


def test_every_route_says_how_to_get_a_cable_while_there_is_none(qapp):
    FakePyAudio.devices = without_cables()
    w = MainWindow()
    w.add_route()
    w.show_overview()

    assert [hint(panel) for panel in w.routes] == [cables.none_found(), cables.none_found()]
    assert note(w) == cables.none_found()
    w.close()


def test_a_cable_the_filter_hides_is_pointed_to(qapp):
    FakePyAudio.devices = [
        device("Microphone (USB Audio)", WASAPI, inputs=1, outputs=0),
        device("Speakers (Realtek)", WASAPI, inputs=0, outputs=2),
        device(CABLE, MME, inputs=0, outputs=2),
    ]
    w = MainWindow()

    assert hint(w.route) == f'No virtual cable is listed, but "{CABLE}" is one: tick Show all devices to list it.'

    w.route.show_all_devices_checkbox.setChecked(True)

    assert hint(w.route) == ""
    w.close()


def test_a_saved_cable_that_is_gone_at_launch_is_named_until_it_is_back(qapp):
    w = MainWindow()
    assert w.route.output.select(CABLE_IDENTITY)
    w.close()
    FakePyAudio.devices = without_cables()

    w = MainWindow()
    w.show_overview()

    assert hint(w.route) == GONE
    assert overview_rows(w) == [("Microphone (USB Audio)", [("Route 1", f"{CABLE} (not listed)", "stopped")])]
    assert note(w) == (
        f'The output device of route 1, "{CABLE}", is a virtual cable ({VB_CABLE}) that is not listed now. '
        f"{cables.bring_back(VB_CABLE)}.\n{cables.none_found()}"
    )

    FakePyAudio.devices = list(DEFAULT_DEVICES)
    w.on_refresh_devices()

    assert hint(w.route) == ""
    assert overview_rows(w) == [("Microphone (USB Audio)", [("Route 1", CABLE, "stopped")])]
    assert note(w) == ""
    w.close()


def test_a_chosen_cable_that_is_removed_is_named_after_a_refresh(window):
    window.route.output.device.setCurrentIndex(1)
    FakePyAudio.devices = [*without_cables(), device("Headphones", WASAPI, inputs=0, outputs=2)]

    window.on_refresh_devices()

    assert window.route.output.device.currentText() == "Speakers (Realtek)"  # what stands in for it
    assert hint(window.route) == GONE

    # The user takes another device: no cable is chosen now. (Picking the stand-in itself
    # changes nothing: while a list shows it, the device it stands in for is the choice.)
    window.route.output.device.setCurrentIndex(1)
    assert window.route.output.device.currentText() == "Headphones"
    assert hint(window.route) == cables.none_found()


def test_nothing_is_said_about_cables_while_no_device_can_be_listed(qapp):
    FakePyAudio.init_error = OSError("Unanticipated host error", -9999)
    w = MainWindow()
    w.show_overview()

    assert hint(w.route) == ""
    assert overview_rows(w) == [("No input device", [("Route 1", "No output device", "stopped")])]
    assert note(w) == f"{w.no_devices_listed()}."
    w.close()
