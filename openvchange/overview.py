"""The routes overview: which input goes to which outputs, and the state of each route.

The window works out what to show (`MainWindow.route_groups()`, `overview_note()`); this
only draws it, so it holds no state of its own about the routes.
"""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QPalette
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from openvchange import cables
from openvchange.route_panel import cable_icon
from openvchange.widgets import as_tooltip

# Where the row of a route keeps the position of its route, in the order of the tabs.
ROUTE_INDEX_ROLE = Qt.ItemDataRole.UserRole + 1
# Where it keeps the key of its route (RouteRow.key), which does not change when another
# route is added or removed.
ROUTE_KEY_ROLE = Qt.ItemDataRole.UserRole + 2


class End(NamedTuple):
    """One end of a route, as the user chose it."""

    name: str  # as its device list shows it, or would show it; "" for no device
    channel: int | None  # None for All
    cable: str | None  # the product of a virtual cable (cables.virtual_cable()), or None
    listed: bool  # whether its device list holds it now


class RouteRow(NamedTuple):
    """A route under its input: where it goes, and what matters about it now."""

    index: int
    title: str
    output: End
    states: list[str]
    key: int  # the same for this route on every redraw, while routes are added or removed


class Group(NamedTuple):
    """An input device (and channel), with the routes that leave it."""

    input: End
    routes: list[RouteRow]


def end_text(end: End, side: str) -> str:
    """An end of a route as the overview names it: the device, its channel, and whether it is listed."""
    if not end.name:
        return f"No {side} device"
    text = end.name if end.channel is None else f"{end.name}, Ch {end.channel + 1}"
    return text if end.listed else f"{text} (not listed)"


class RoutesOverview(QDialog):
    """Every route at a glance, grouped by input. Double-clicking a route shows its tab."""

    # The position of the route whose tab is to be shown.
    route_chosen = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Routes")
        self.resize(640, 320)
        self.icon: QIcon | None = None

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Each input, with the routes that take it, where each one goes, and its state. "
            "Double-click a route to show its tab."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Input and its routes", "Output", "State"])
        self.tree.itemActivated.connect(self.on_item_activated)
        layout.addWidget(self.tree, stretch=1)

        # What the user should know about the devices: none could be listed, no virtual
        # cable is there, or the cable of a route is gone. Hidden while there is nothing.
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)  # it names routes and devices: never markup
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.note.hide()
        layout.addWidget(self.note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def show_routes(self, groups: list[Group], note: str) -> None:
        """Show these routes, and the note below them ("" for none).

        The window calls this on every change while the overview is open (every 2 seconds
        while a route waits for a device), so the row chosen before is chosen again: the same
        route by its key, even when another route was removed, or the same input row by its
        position. The list stays where it was scrolled.
        """
        current = self.tree.currentItem()
        chosen = None if current is None else current.data(0, ROUTE_KEY_ROLE)
        chosen_input = self.tree.indexOfTopLevelItem(current) if current is not None and chosen is None else -1
        # Choosing the row again scrolls to it, which would pull the list back every redraw.
        scrolled = self.tree.verticalScrollBar().value()
        again = None
        self.tree.clear()
        for group in groups:
            top = QTreeWidgetItem([end_text(group.input, "input")])
            self.tree.addTopLevelItem(top)
            top.setFirstColumnSpanned(True)
            self.mark(top, 0, group.input, lists_inputs=True)
            for row in group.routes:
                states = ", ".join(row.states)
                item = QTreeWidgetItem([row.title, end_text(row.output, "output"), states])
                item.setData(0, ROUTE_INDEX_ROLE, row.index)
                item.setData(0, ROUTE_KEY_ROLE, row.key)
                item.setToolTip(0, "Double-click to show the tab of this route")
                item.setToolTip(2, as_tooltip(states))  # a state can name a route or a device
                top.addChild(item)
                self.mark(item, 1, row.output, lists_inputs=False)
                if row.key == chosen:
                    again = item
        self.tree.expandAll()
        if again is None and 0 <= chosen_input < self.tree.topLevelItemCount():
            again = self.tree.topLevelItem(chosen_input)
        if again is not None:
            self.tree.setCurrentItem(again)
        for column in (0, 1):
            self.tree.resizeColumnToContents(column)
        self.tree.verticalScrollBar().setValue(scrolled)
        self.note.setText(note)
        self.note.setVisible(bool(note))

    def mark(self, item: QTreeWidgetItem, column: int, end: End, lists_inputs: bool) -> None:
        """Mark a virtual cable as the device lists do: the plug icon, and what that end of it is for."""
        if end.cable is None:
            return
        if self.icon is None:
            self.icon = cable_icon(self.tree.palette().color(QPalette.ColorRole.Text))
        item.setIcon(column, self.icon)
        item.setToolTip(column, cables.tooltip(end.cable, lists_inputs))

    def on_item_activated(self, item: QTreeWidgetItem, _column: int) -> None:
        """A route was double-clicked (or Enter pressed on it): show its tab. An input row does nothing."""
        index = item.data(0, ROUTE_INDEX_ROLE)
        if isinstance(index, int):
            self.route_chosen.emit(index)
