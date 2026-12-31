"""Main entry point for OpenVChange audio routing application."""

import argparse
import logging
import os
import shutil
import sys
import tempfile
import weakref
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QTabBar,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from openvchange import __version__, cables, instance, logs, presets, resources, scenes, settings
from openvchange.audio import AudioProcessor, AudioStartError, DeviceScanError, describe
from openvchange.builtin_presets import BUILT_IN, NEUTRAL, SESSION_DEFAULTS
from openvchange.devicewatch import DeviceWatcher
from openvchange.hotkey import HotkeyError
from openvchange.overview import End, Group, RouteRow, RoutesOverview
from openvchange.route_panel import DEVICE_IDENTITY_ROLE, RoutePanel
from openvchange.widgets import PresetList, StatusLine

logger = logging.getLogger(__name__)

# Longer names would crowd the tab bar.
ROUTE_NAME_MAX = 40

# What Add Route says while another route can be added.
ADD_ROUTE_TIP = "Another way through the app, starting as a copy of the route shown"

# How often the streams are checked while audio runs, in milliseconds.
STREAM_CHECK_MS = 500

# After a device stopped responding, it is looked for this often, in milliseconds, and
# this many times, before the window gives up.
RECONNECT_MS = 2000
RECONNECT_ATTEMPTS = 30

# How long --smoke lets the window run before it closes it, in milliseconds.
SMOKE_MS = 500

# Qt platforms that show nothing: a message box there waits for a click nobody can make.
HEADLESS_PLATFORMS = ("offscreen", "minimal")


def clean_route_name(text):
    """A route name on one line, without surrounding spaces, and not too long. Empty means none."""
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())[:ROUTE_NAME_MAX].strip()


def sentence(text):
    """Text with its first letter capitalised, to begin a sentence."""
    return text[:1].upper() + text[1:]


def cable_of(identity):
    """The product of the virtual cable a device is, from its identity ("<host API>: <name>"), or None."""
    if not isinstance(identity, str):
        return None
    _host_api, separator, name = identity.partition(": ")
    return cables.virtual_cable(name if separator else identity)


def overview_end(end):
    """An end of a route as route_ends() gives it, for the overview."""
    identity, channel, name, listed = end
    return End(name, channel, cable_of(identity), listed)


class MainWindow(QMainWindow):
    """Main application window: a tab per route, and what applies to all of them."""

    def __init__(self, settings_path=None, log_path=None, log_problem=""):
        super().__init__()
        self.settings_path = settings_path or settings.default_path()
        # The log file main() writes, or None, and then why there is none.
        self.log_path = Path(log_path) if log_path is not None else None
        self.log_problem = log_problem
        # False while the settings file holds what could not be restored and is still in
        # place: saving at close would write over it.
        self.save_on_close = True
        self.closed = False
        # The application whose end-of-session request saves the settings, while the window
        # listens for it (see the end of __init__).
        self.session_app = None
        self.setWindowTitle("OpenVChange - Virtual Audio Router")
        self.setMinimumWidth(500)  # the height follows from what is in the window

        self.audio_processor = AudioProcessor()
        self.audio_processor.levels_changed.connect(self.update_level_meters)
        self.audio_processor.route_failed.connect(self.on_route_failed)
        self.audio_processor.stream_lost.connect(self.on_stream_lost)

        # A stream whose device goes away just stops, without an error. This looks for
        # that while audio runs, and shows the dropouts of each route.
        self.stream_watch = QTimer(self)
        self.stream_watch.setInterval(STREAM_CHECK_MS)
        self.stream_watch.timeout.connect(self.watch_streams)

        # After a device went away: looks for it until it is back, then starts again.
        self.reconnect_timer = QTimer(self)
        self.reconnect_timer.setInterval(RECONNECT_MS)
        self.reconnect_timer.timeout.connect(self.try_reconnect)
        self.reconnect_attempts = 0
        self.reconnect_wanted = []  # per route, the device, channel and name on each side
        self.reconnect_notes = []  # why the last attempt could not start, every device being back
        self.wait_cause = ""  # what the wait is for, as messages say it: "<devices> stopped responding"

        # While other routes play on: the panels of routes whose device stopped responding,
        # each with what the wait is for. They are tried again every RECONNECT_MS, on the
        # devices they had (try_resume()), RECONNECT_ATTEMPTS times.
        self.resume_timer = QTimer(self)
        self.resume_timer.setInterval(RECONNECT_MS)
        self.resume_timer.timeout.connect(self.try_resume)
        self.resume_attempts = 0
        self.waiting = {}

        # Windows says when devices are plugged in or removed. While audio runs the lists
        # cannot be brought up to date, so that waits for Stop.
        self.device_watch = DeviceWatcher(self)
        self.device_watch.changed.connect(self.on_devices_changed)
        self.devices_changed = False
        # Why the last look for devices found none because PortAudio could not be started,
        # or None when it could (`look_for_devices()`). The first look is the engine's own,
        # when it was made.
        self.scan_problem = self.audio_processor.portaudio_problem

        # Per device list (DevicePicker), a device the user chose that went away while audio
        # was stopped, that a wait for a lost device gave up on, or that was saved but is not
        # listed at launch (restore_settings()): its identity, channel and
        # name, and the identity of the device the list selected in its place. It is selected
        # again once it is back, while the list still shows that stand-in.
        self.stand_ins = {}

        # One panel per route of the engine, in the same order.
        self.routes = []
        self.show_all_devices = False
        # The user's own presets, one file each, listed after the built-in ones.
        self.library_path = Path(self.settings_path).parent / presets.LIBRARY_FOLDER
        self.library = []
        self.reported_skipped = []
        self.last_library_name = ""
        # Where the preset file dialogs open: the folder used last.
        self.preset_folder = ""
        # Scenes: whole setups, one file each, loaded only when the user picks one.
        self.scenes_path = Path(self.settings_path).parent / scenes.SCENES_FOLDER
        self.scene_entries = []
        self.reported_scene_skipped = []
        self.last_scene_name = ""
        # What the device lists hold that the cable hints need (note_cables()): whether any
        # device is listed, whether one of them is a virtual cable, and the name of a cable
        # listed only under a host API that the device filter hides.
        self.devices_listed = False
        self.cable_listed = False
        self.cable_hidden = None

        self.init_ui()
        self.log_devices()
        self.add_route_panel(self.audio_processor.routes[0])
        skipped = self.refresh_library()
        self.restore_settings()
        if self.scan_problem is not None:
            self.say_no_devices_at_launch()
        if skipped:
            self.report_skipped(skipped, said=self.status_label.text())
        self.reported_skipped = skipped

        # Windows may end the process when it signs out or shuts down before the window gets
        # its close event, so the settings are saved when it asks first (on_session_ending()).
        self.session_app = QGuiApplication.instance()
        if self.session_app is not None:
            self.session_app.commitDataRequest.connect(self.on_session_ending)

    def init_ui(self):
        """Initialize the user interface."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)

        # Scenes: every route at once, saved and loaded by name (see scenes.py). The three
        # lists of scenes are filled each time the menu opens (refresh_scene_menus).
        self.scenes_menu = self.menuBar().addMenu("&Scenes")
        self.scenes_menu.addAction("&Save Scene...").triggered.connect(self.on_save_scene)
        self.scenes_menu.addSeparator()
        self.load_scene_menu = self.scenes_menu.addMenu("&Load Scene")
        self.rename_scene_menu = self.scenes_menu.addMenu("&Rename Scene")
        self.delete_scene_menu = self.scenes_menu.addMenu("&Delete Scene")
        self.scenes_menu.aboutToShow.connect(self.refresh_scene_menus)

        # Every route at a glance: which input goes to which outputs, and in what state.
        self.routes_menu = self.menuBar().addMenu("&Routes")
        self.routes_menu.addAction("&Overview...").triggered.connect(self.show_overview)
        self.overview = RoutesOverview(self)
        self.overview.route_chosen.connect(self.show_route)

        # A tab per route, each with tabs of its own
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self.remove_route)
        self.tabs.currentChanged.connect(self.on_route_shown)
        self.tabs.tabBarDoubleClicked.connect(self.on_tab_double_clicked)
        self.add_route_button = QPushButton("Add Route")
        self.add_route_button.setToolTip(ADD_ROUTE_TIP)
        self.add_route_button.clicked.connect(self.add_route)
        self.tabs.setCornerWidget(self.add_route_button, Qt.Corner.TopRightCorner)
        layout.addWidget(self.tabs)

        # Control buttons (outside tabs)
        button_layout = QHBoxLayout()
        self.start_button = QPushButton("Start")
        self.start_button.clicked.connect(self.on_start)
        button_layout.addWidget(self.start_button)

        self.stop_button = QPushButton("Stop")
        self.stop_button.clicked.connect(self.on_stop)
        self.stop_button.setEnabled(False)
        button_layout.addWidget(self.stop_button)

        self.reset_button = QPushButton("Reset to Defaults")
        self.reset_button.clicked.connect(self.on_reset_defaults)
        button_layout.addWidget(self.reset_button)

        layout.addLayout(button_layout)

        # Presets: the ones that come with the app, then the user's own (see refresh_library)
        preset_layout = QHBoxLayout()
        preset_layout.addWidget(QLabel("Preset:"))
        self.preset_combo = PresetList()
        self.preset_combo.addItems(list(BUILT_IN))
        self.preset_combo.setPlaceholderText(presets.CUSTOM)
        self.preset_combo.setToolTip(
            "Presets that come with OpenVChange, then your own below the line. Shows Custom once you change a setting."
        )
        preset_layout.addWidget(self.preset_combo, stretch=1)

        self.manage_preset_button = QToolButton()
        self.manage_preset_button.setText("...")
        self.manage_preset_button.setToolTip("Rename or remove the preset of yours that is shown")
        self.manage_preset_button.setAccessibleName("Rename or remove preset")
        self.manage_preset_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        manage_menu = QMenu(self.manage_preset_button)
        manage_menu.addAction("Rename...").triggered.connect(self.on_rename_preset)
        manage_menu.addAction("Remove...").triggered.connect(self.on_remove_preset)
        self.manage_preset_button.setMenu(manage_menu)
        self.manage_preset_button.setEnabled(False)
        preset_layout.addWidget(self.manage_preset_button)

        self.preset_combo.activated.connect(self.on_preset_chosen)
        self.preset_combo.about_to_open.connect(self.on_preset_list_opening)
        self.preset_combo.currentIndexChanged.connect(self.update_library_actions)

        self.save_preset_button = QPushButton("Save Preset")
        self.save_preset_button.setToolTip("Save the settings of the route shown to your presets, or to a file")
        save_menu = QMenu(self.save_preset_button)
        save_menu.addAction("Save to My Presets...").triggered.connect(self.on_save_to_library)
        save_menu.addAction("Save to File...").triggered.connect(self.on_save_preset)
        self.save_preset_button.setMenu(save_menu)
        preset_layout.addWidget(self.save_preset_button)

        self.load_preset_button = QPushButton("Load Preset")
        self.load_preset_button.setToolTip("Load a preset file from anywhere into the route shown")
        self.load_preset_button.clicked.connect(self.on_load_preset)
        preset_layout.addWidget(self.load_preset_button)

        layout.addLayout(preset_layout)

        # Status label
        # Plain text, with the whole message in its tooltip.
        self.status_label = StatusLine("Status: Stopped")
        layout.addWidget(self.status_label)

    # --- routes --------------------------------------------------------------------

    @property
    def route(self):
        """The panel of the route whose tab is shown."""
        return self.tabs.currentWidget()

    def add_route_panel(self, route):
        """A tab for a route of the engine."""
        panel = RoutePanel(self.audio_processor, route)
        panel.status.connect(self.status_label.setText)
        panel.controls_changed.connect(self.on_controls_changed)
        panel.show_all_toggled.connect(self.on_show_all_toggled)
        panel.refresh_requested.connect(self.on_refresh_devices)
        panel.open_log_requested.connect(self.on_open_log_folder)
        panel.muted_changed.connect(self.on_route_muted)
        panel.restart_requested.connect(self.on_restart_requested)
        # The overview and the cable hint follow what the tab shows.
        for picker in (panel.input, panel.output):
            picker.device.currentIndexChanged.connect(self.on_route_changed)
            picker.channel.currentIndexChanged.connect(self.on_route_changed)
        panel.volume_slider.valueChanged.connect(self.on_route_changed)
        panel.effects_checkbox.toggled.connect(self.on_route_changed)
        panel.show_log(self.log_path, self.log_problem)
        panel.shortcut_owner = self.shortcut_owner_for(panel)
        devices = self.devices()
        self.note_cables(devices)
        panel.populate_devices(devices, self.show_all_devices)
        panel.route_name = ""  # none: the route is known by its number
        self.routes.append(panel)
        self.tabs.addTab(panel, "")
        self.name_routes()
        return panel

    def add_route(self):
        """Add a route like the one shown, to an output no route uses yet, and show it.

        While the input list of the route shown has another device in place of the chosen
        one (`stand_ins`), the new route waits for the chosen one too.
        """
        model = self.route
        panel = self.add_route_panel(self.audio_processor.add_route())
        panel.apply_preset(model.get_preset())
        panel.input.restore(model.input.identity(), model.input.channel.currentData())
        chosen = self.stand_ins.get(model.input)
        if chosen is not None and chosen[3] == model.input.identity():
            self.stand_ins[panel.input] = chosen
        taken = {other.output.identity() for other in self.routes if other is not panel}
        for index in range(panel.output.device.count()):
            if panel.output.device.itemData(index, DEVICE_IDENTITY_ROLE) not in taken:
                panel.output.device.setCurrentIndex(index)
                break
        self.tabs.setCurrentWidget(panel)
        self.update_route_views()

    def remove_route(self, index):
        """Remove a route, unless it is the last one."""
        if len(self.routes) == 1:
            return
        panel = self.routes.pop(index)
        self.audio_processor.remove_route(panel.route)
        self.tabs.removeTab(index)
        panel.close_shortcut()
        for picker in (panel.input, panel.output):
            self.stand_ins.pop(picker, None)
        panel.deleteLater()
        self.name_routes()

    def name_routes(self):
        """Name or number the tabs, let only a route that is not the last be closed, and lock what audio needs.

        While audio is active, no route can be added or removed. Add Route also stops at
        settings.MOST_ROUTES: the settings and a scene with more would be refused when read.
        """
        full = len(self.routes) >= settings.MOST_ROUTES
        self.add_route_button.setEnabled(not full and not self.audio_active())
        self.add_route_button.setToolTip(f"OpenVChange runs at most {settings.MOST_ROUTES} routes" if full else ADD_ROUTE_TIP)
        for index, panel in enumerate(self.routes):
            title = self.route_title(index)
            if panel.mute_checkbox.isChecked():
                title += " (muted)"
            if panel in self.waiting:
                title += " (waiting)"
            elif self.audio_processor.running and panel.route.down:
                title += " (stopped)"
            # A single & would mark a keyboard shortcut on the tab, not show itself.
            self.tabs.setTabText(index, title.replace("&", "&&"))
            self.tabs.setTabToolTip(index, "Double-click to rename this route")
            for side in (QTabBar.ButtonPosition.RightSide, QTabBar.ButtonPosition.LeftSide):
                button = self.tabs.tabBar().tabButton(index, side)
                if button is not None:
                    button.setVisible(len(self.routes) > 1)
                    button.setEnabled(not self.audio_active())
        self.update_route_views()

    def route_title(self, index):
        """What the tab of a route says: its name, or its number."""
        return self.routes[index].route_name or f"Route {index + 1}"

    def route_label(self, index):
        """How messages refer to a route: route \"Discord\", or route 2."""
        name = self.routes[index].route_name
        return f'route "{name}"' if name else f"route {index + 1}"

    def route_labels(self, panels):
        """Routes as messages name them, in the order of the tabs: route 2 and route \"Discord\"."""
        return " and ".join(self.route_label(index) for index, panel in enumerate(self.routes) if panel in panels)

    def rename_route(self, index, name):
        """Give a route a name; an empty one gives it back its number."""
        self.routes[index].route_name = clean_route_name(name)
        self.name_routes()

    def on_tab_double_clicked(self, index):
        """Ask for a new name for the route whose tab was double-clicked."""
        if not 0 <= index < len(self.routes):
            return  # the empty part of the tab bar
        name, ok = QInputDialog.getText(
            self,
            "Rename Route",
            # By number: the name is in the field, and an & in a label marks a shortcut.
            f"Name of route {index + 1} (leave empty to number it):",
            QLineEdit.EchoMode.Normal,
            self.routes[index].route_name,
        )
        if ok:
            self.rename_route(index, name)

    def on_route_shown(self, index):
        self.show_matching_builtin_preset()

    def on_route_muted(self, muted):
        """A route was muted or unmuted: its tab says so."""
        self.name_routes()

    # --- the overview and the cable hints ----------------------------------------------

    def on_route_changed(self, _value=None):
        """A device, channel or volume of a route changed, or its effects were switched."""
        self.update_route_views()

    def update_route_views(self):
        """Bring the cable hint of every tab, and the overview while it is open, up to date."""
        for index, panel in enumerate(self.routes):
            panel.show_cable_hint(self.cable_hint(index))
        if self.overview.isVisible():
            self.overview.show_routes(self.route_groups(), self.overview_note())

    def show_overview(self):
        """Open the overview of the routes, or bring it to the front."""
        self.overview.show_routes(self.route_groups(), self.overview_note())
        self.overview.show()
        self.overview.raise_()
        self.overview.activateWindow()

    def show_route(self, index):
        """Show the tab of a route that was chosen in the overview."""
        if 0 <= index < len(self.routes):
            self.tabs.setCurrentIndex(index)
            self.raise_()
            self.activateWindow()

    def route_ends(self, index):
        """Each end of a route as the user chose it: {"input": (identity, channel, name, listed), ...}.

        While a lost device is waited for, or after one went away (`stand_ins`), a list may
        show another device in its place: the device the user chose is the one given, by
        the name its list showed for it. `listed` says whether its list holds it now.
        """
        panel = self.routes[index]
        ends = {}
        for side, picker in (("input", panel.input), ("output", panel.output)):
            stand_in = self.stand_ins.get(picker)
            if self.reconnect_timer.isActive():
                identity, channel, name = self.reconnect_wanted[index][side]
            elif stand_in is not None and stand_in[3] == picker.identity():
                identity, channel, name = stand_in[:3]
            else:
                identity, channel, name = picker.identity(), picker.channel.currentData(), picker.device.currentText()
            ends[side] = (identity, channel, name, identity is not None and picker.identity() == identity)
        return ends

    def route_states(self, index):
        """What matters about a route now, as the overview says it: whether it plays, then how."""
        panel = self.routes[index]
        if self.reconnect_timer.isActive():
            states = [f"waiting for its devices ({self.wait_cause})"]
        elif panel in self.waiting:
            states = [f"waiting for a device ({self.waiting[panel]})"]
        elif self.audio_processor.running:
            states = ["stopped (Restart Route starts it)" if panel.route.down else "running"]
        else:
            states = ["stopped"]
        if panel.mute_checkbox.isChecked():
            states.append("muted")
        volume = panel.volume_slider.value()
        if volume != settings.FULL_VOLUME:
            states.append(f"volume {volume} %")
        if not panel.effects_checkbox.isChecked():
            states.append("effects off")
        return states

    def route_groups(self):
        """The routes by input, for the overview: a Group per input device and channel, in the order of the tabs."""
        groups = {}
        for index in range(len(self.routes)):
            ends = self.route_ends(index)
            key = ends["input"][:2]
            if key not in groups:
                groups[key] = Group(overview_end(ends["input"]), [])
            output = overview_end(ends["output"])
            # The panel's id() is the key: it stays with the route while others are added or removed.
            row = RouteRow(index, self.route_title(index), output, self.route_states(index), id(self.routes[index]))
            groups[key].routes.append(row)
        return list(groups.values())

    def note_cables(self, devices):
        """Remember what the lists hold that the cable hints need. Only while no stream is open."""
        self.devices_listed = bool(devices)
        self.cable_listed = any(cables.virtual_cable(device.name) is not None for device in devices)
        self.cable_hidden = None
        if devices and not self.cable_listed and not self.show_all_devices:
            for device in self.audio_processor.list_devices(all_host_apis=True):
                if cables.virtual_cable(device.name) is not None:
                    self.cable_hidden = device.name
                    break

    def gone_cable(self, index):
        """The first end of a route that is a virtual cable not listed now: (side, name, product), or None.

        Nothing is gone while PortAudio could not look for devices: nothing is listed then.
        """
        if self.scan_problem is not None:
            return None
        for side, (identity, _channel, name, listed) in self.route_ends(index).items():
            product = cable_of(identity)
            if product is not None and not listed:
                return side, name, product
        return None

    def no_cable_note(self):
        """What to say while devices are listed but none is a virtual cable, or ""."""
        if self.scan_problem is not None or not self.devices_listed or self.cable_listed:
            return ""
        if self.cable_hidden is not None:
            return f'No virtual cable is listed, but "{self.cable_hidden}" is one: tick Show all devices to list it.'
        return cables.none_found()

    def cable_hint(self, index):
        """What the tab of a route says about virtual cables: its own cable if it is gone, else whether there is none."""
        gone = self.gone_cable(index)
        if gone is None:
            return self.no_cable_note()
        side, name, product = gone
        return (
            f'The {side} device of this route, "{name}", is a virtual cable ({product}) that is not listed now. '
            f"{cables.bring_back(product)}."
        )

    def overview_note(self):
        """What the overview says below the routes: why no device is listed, each cable that is gone, or that there is none."""
        if self.scan_problem is not None:
            return f"{self.no_devices_listed()}."
        notes = []
        for index in range(len(self.routes)):
            gone = self.gone_cable(index)
            if gone is not None:
                side, name, product = gone
                notes.append(
                    f'The {side} device of {self.route_label(index)}, "{name}", is a virtual cable ({product}) '
                    f"that is not listed now. {cables.bring_back(product)}."
                )
        no_cable = self.no_cable_note()
        if no_cable:
            notes.append(no_cable)
        return "\n".join(notes)

    def shortcut_owner_for(self, panel):
        """What a panel calls to learn which other route uses a shortcut.

        It holds the window and the panel weakly. A reference from the panel back to the
        window would put the window in a reference cycle, which only Python's garbage
        collector frees: whenever it next runs, which may be while Qt is delivering an
        event to that very window. Without one, a closed window is freed as soon as
        nothing refers to it.
        """
        window = weakref.ref(self)
        asking = weakref.ref(panel)

        def owner(sequence):
            found = window()
            return found.shortcut_owner(sequence, asking()) if found is not None else None

        return owner

    def shortcut_owner(self, sequence, asking):
        """Which other route uses a shortcut, by name, or None."""
        for index, panel in enumerate(self.routes):
            if panel is not asking and panel.hotkey.sequence == sequence:
                return self.route_label(index)
        return None

    def shortcut_kept_by(self, text, asking):
        """Which other route keeps this saved shortcut for the next start (`kept_shortcut`), by name, or None.

        The same text, or text Qt reads as the same keys.
        """
        wanted = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
        for index, panel in enumerate(self.routes):
            if panel is asking or not panel.kept_shortcut:
                continue
            kept = QKeySequence.fromString(panel.kept_shortcut, QKeySequence.SequenceFormat.PortableText)
            if panel.kept_shortcut == text or (not wanted.isEmpty() and kept == wanted):
                return self.route_label(index)
        return None

    def shortcut_to_save(self, index):
        """The shortcut saved for a route: the one in use, else one kept from the saved settings.

        A kept one that another route has come to use since is left out: both would ask for
        it at the next start, and the route that took it while the app ran would lose it.
        """
        panel = self.routes[index]
        text = panel.saved_shortcut()
        if text and panel.hotkey.sequence.isEmpty():
            kept = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
            if not kept.isEmpty() and self.shortcut_owner(kept, panel) is not None:
                return ""
        return text

    # --- devices -------------------------------------------------------------------

    def devices(self):
        return self.audio_processor.list_devices(all_host_apis=self.show_all_devices)

    def log_devices(self):
        """Write every device PortAudio found to the log, whatever the filter shows."""
        if not logger.isEnabledFor(logging.INFO):
            return
        found = []
        for device in self.audio_processor.list_devices(all_host_apis=True):
            cable = cables.virtual_cable(device.name)
            kind = f", virtual cable: {cable}" if cable is not None else ""
            found.append(f"{device.identity} ({device.input_channels} in, {device.output_channels} out{kind})")
        logger.info("Devices found: %s", "; ".join(found) or "none")

    def populate_devices(self):
        """Fill the device lists of every route, keeping each selection where it still exists.

        Where a selected device is not listed any more, its list selects the first device
        in its place. Returns a note for each of those, for the status line.
        """
        devices = self.devices()
        self.note_cables(devices)
        several = len(self.routes) > 1
        notes = []
        for index, panel in enumerate(self.routes):
            of_route = f" of {self.route_label(index)}" if several else ""
            for side, gone, now in panel.populate_devices(devices, self.show_all_devices):
                instead = f'"{now}" is selected in its place' if now else f"no other {side} device was found"
                notes.append(f'the {side} device{of_route}, "{gone}", is not listed any more: {instead}')
        self.update_route_views()
        return notes

    def set_show_all_devices(self, checked):
        """The device filter is one setting for every route. Returns notes as populate_devices does."""
        self.show_all_devices = checked
        return self.populate_devices()

    def on_show_all_toggled(self, checked):
        """Change the device filter, and say so if a selected device is no longer listed.

        A chosen device that is away (`stand_ins`) stays the choice when the filter hides
        the one shown in its place, and is selected again if the filter hid it as well. One
        the user has picked another device for since is forgotten, as in relist_devices():
        the filter may bring its list back to what stood in for it.
        """
        shown = {picker: picker.identity() for _, _, picker in self.device_pickers()}
        lost = self.set_show_all_devices(checked)
        back = []
        for index, side, picker in self.device_pickers():
            chosen = self.stand_ins.pop(picker, None)
            if chosen is not None and chosen[3] == shown[picker]:
                back += self.put_back(index, side, picker, chosen)
        self.update_route_views()
        if lost:
            self.status_label.setText(f"Status: Fewer devices are listed now ({'; '.join(lost + back)})")
        elif back:
            self.status_label.setText(f"Status: More devices are listed now ({'; '.join(back)})")

    def on_refresh_devices(self):
        """Look for devices that were plugged in or removed since the lists were built."""
        lost = self.relist_devices()
        devices = self.devices()
        inputs = sum(d.is_input for d in devices)
        outputs = sum(d.is_output for d in devices)
        status = f"Status: Found {inputs} input and {outputs} output devices"
        if lost:
            status += f" ({'; '.join(lost)})"
        self.status_label.setText(status)

    def rescan_devices(self):
        """Look for devices again. Returns notes on what changed, for the status line.

        Names the listed devices that were plugged in or removed, as the lists name them,
        then each selected device that is gone, as populate_devices does. While PortAudio
        could not look, before or now, nothing was listed to compare with: no device is
        named plugged in or removed, and the notes are those of relist_devices(), which
        begin with the reason when this look failed. Only while no stream is open.
        """
        could_look = self.scan_problem is None
        before = [device.identity for device in self.devices()]
        lost = self.relist_devices()
        if not could_look or self.scan_problem is not None:
            return lost
        after = [device.identity for device in self.devices()]
        notes = []
        added = [f'"{self.device_label(identity)}"' for identity in after if identity not in before]
        removed = [f'"{self.device_label(identity)}"' for identity in before if identity not in after]
        if added:
            notes.append(f"plugged in: {', '.join(added)}")
        if removed:
            notes.append(f"removed: {', '.join(removed)}")
        return notes + lost

    def device_label(self, identity):
        """What a device list would show for a device it does not list, from its identity.

        An identity is "<host API>: <name>" (`Device.identity`). The lists name the host API
        too while every device is shown.
        """
        host_api, separator, name = identity.partition(": ")
        if not separator:
            return identity
        return f"{name} [{host_api}]" if self.show_all_devices else name

    def no_devices_listed(self):
        """What to tell the user while PortAudio could not be started, so nothing is listed."""
        return f"No devices could be listed: {self.scan_problem}. Press Refresh to try again"

    def say_no_devices_at_launch(self):
        """Say that PortAudio could not be started when the app opened, then what restoring the settings said.

        The saved devices are then not listed either. restore_settings() has remembered them
        (`stand_ins`), without calling them not found, so the first look that works selects
        them again. Its other notes ("Stopped (...)") follow the reason as a sentence.
        """
        status = f"Status: {self.no_devices_listed()}"
        said = self.status_label.text().removeprefix("Status: ")
        if said.startswith("Stopped (") and said.endswith(")"):
            said = said[len("Stopped (") : -1]
        if said != "Stopped":
            status += f". {said[:1].upper()}{said[1:]}"
        self.status_label.setText(status)

    def look_for_devices(self):
        """Have the engine look for devices again. Returns a note on why it could not, or none.

        A look that fails leaves no device listed, and the next one tries again. Only while
        no stream is open.
        """
        try:
            self.audio_processor.refresh_devices()
        except DeviceScanError as e:
            self.scan_problem = str(e)
            return [f"no devices could be listed: {e}"]
        self.scan_problem = None
        return []

    def device_pickers(self):
        """Every device list: (route index, "input" or "output", its DevicePicker)."""
        for index, panel in enumerate(self.routes):
            for side, picker in (("input", panel.input), ("output", panel.output)):
                yield index, side, picker

    def put_back(self, index, side, picker, chosen):
        """Select a chosen device that went away again, if it is listed. Returns a note if it is, or none.

        `chosen` is its entry of `stand_ins`, already taken out. A device that is still away
        is remembered again, with what the list shows in its place now.
        """
        of_route = f" of {self.route_label(index)}" if len(self.routes) > 1 else ""
        if picker.restore(chosen[0], chosen[1]):
            return [f'the {side} device{of_route}, "{chosen[2]}", is back and selected again']
        if picker.identity() == chosen[0]:
            # Back, but without the channel that was picked: the list shows All.
            return [f'the {side} device{of_route}, "{chosen[2]}", is back without channel {chosen[1] + 1}']
        # Still away. What stands in for it may have changed too.
        self.stand_ins[picker] = (*chosen[:3], picker.identity())
        return []

    def relist_devices(self):
        """Look for devices again and fill the lists. Returns notes for the status line.

        A selected device that is not listed any more is replaced by the first one, as
        populate_devices does, and remembered in `stand_ins`. A remembered device that is
        listed again is selected again, as long as its list still shows what replaced it: a
        device the user picked since counts instead. One that is back without the channel
        that was picked is selected with All, and the note says so. If PortAudio cannot look,
        nothing is listed, the first note says why, and every selected device is remembered
        as one that went away. Only while no stream is open.
        """
        shown = {
            picker: (picker.identity(), picker.channel.currentData(), picker.device.currentText())
            for _, _, picker in self.device_pickers()
        }
        problem = self.look_for_devices()
        self.log_devices()
        notes = self.populate_devices()
        for index, side, picker in self.device_pickers():
            identity, channel, name = shown[picker]
            chosen = self.stand_ins.pop(picker, None)
            if chosen is not None and chosen[3] != identity:
                chosen = None  # the user picked another device since
            if chosen is None:
                if identity is not None and picker.identity() != identity:
                    self.stand_ins[picker] = (identity, channel, name, picker.identity())
                continue
            notes += self.put_back(index, side, picker, chosen)
        self.update_route_views()
        return problem + notes

    def on_devices_changed(self):
        """Windows says devices were plugged in or removed."""
        if self.closed:
            return
        logger.info("Windows reports that devices were plugged in or removed")
        if self.reconnect_timer.isActive():
            self.reconnect_timer.start()  # the next attempt counts from this one
            self.try_reconnect(counted=False)
            return
        if self.audio_processor.running:
            self.devices_changed = True  # PortAudio cannot look while a stream is open
            if self.waiting:
                self.resume_timer.start()  # the next attempt counts from this one
                self.try_resume(counted=False)
            return
        notes = self.rescan_devices()
        if notes:
            self.status_label.setText(f"Status: Devices changed ({'; '.join(notes)})")

    # --- presets -------------------------------------------------------------------

    def on_controls_changed(self):
        if self.sender() is self.route:
            self.show_matching_builtin_preset()

    def on_reset_defaults(self):
        """Reset all settings of the route shown to their default values, and say so."""
        self.apply_to_route({**NEUTRAL, **SESSION_DEFAULTS}, "Status: Settings reset to defaults")

    def on_preset_chosen(self, index):
        """Apply the preset picked from the list to the route shown: a built-in one, or one of the user's."""
        if index < len(BUILT_IN):
            name = self.preset_combo.itemText(index)
            self.route.apply_preset(BUILT_IN[name])
            self.status_label.setText(f"Status: Preset applied: {name}")
            return
        entry = self.library_entry(index)
        if entry is None:
            return
        try:
            # The file is read again, in case it was changed outside the app.
            self.apply_to_route(presets.load(entry.path), f"Status: Preset applied: {entry.name}")
        except presets.PresetError as e:
            status = f'Status: Could not apply preset "{entry.name}": {e}'
            # The file is left out of the list now, and that has just been said. Any other
            # file left out that has not been named yet is named with it.
            skipped = self.refresh_library()
            others = [
                note
                for note in skipped
                if note not in self.reported_skipped and not note.startswith(f"{entry.path.name}: ")
            ]
            if others:
                status += f". Left out of the preset list: {'; '.join(others)}"
            self.status_label.setText(status)
            self.reported_skipped = skipped
            return
        self.last_library_name = entry.name
        self.refresh_library(select=entry.name)

    def apply_to_route(self, preset, status):
        """Apply a preset to the route shown, and say so with whatever had to be changed.

        Raises PresetError, and then nothing is applied.
        """
        panel = self.route
        stream_settings = panel.stream_settings()
        notes = panel.apply_preset(preset)
        if self.audio_processor.running and panel.stream_settings() != stream_settings:
            notes.append("buffer size and pitch voices take effect at the next start")
        if notes:
            status += f" ({'; '.join(notes)})"
        self.status_label.setText(status)

    def show_matching_builtin_preset(self):
        """Show in the list which preset the route shown matches, built-in or the user's own, or Custom.

        The preset shown stays shown while it matches, since one of the user's may match a
        built-in one, or another of the user's.
        """
        if self.route is None:
            return
        current = self.route.get_preset()
        matching = []
        for index in range(self.preset_combo.count()):
            wanted = self.listed_effects(index)
            if wanted and all(current.get(name) == value for name, value in wanted.items()):
                matching.append(index)
        if self.preset_combo.currentIndex() not in matching:
            self.preset_combo.setCurrentIndex(matching[0] if matching else -1)

    def listed_effects(self, index):
        """The effect settings of the preset at an index of the list, or None for the line.

        Like a built-in preset, one of the user's is in use whatever the session settings
        (master switch, buffer size, pitch voices) are.
        """
        if index < len(BUILT_IN):
            return BUILT_IN[self.preset_combo.itemText(index)]
        entry = self.library_entry(index)
        if entry is None:
            return None
        return {name: value for name, value in entry.values.items() if name not in SESSION_DEFAULTS}

    # --- the user's presets ----------------------------------------------------------

    def library_entry(self, index):
        """The user's preset at an index of the list, or None for a built-in one, the line, or Custom."""
        offset = index - len(BUILT_IN) - 1
        return self.library[offset] if 0 <= offset < len(self.library) else None

    def refresh_library(self, select=None):
        """Read the presets folder again, and list its presets after the built-in ones, below a line.

        The user's preset shown stays shown while it is there, unless `select` names another.
        Returns a note for each file that is not listed.
        """
        shown = self.library_entry(self.preset_combo.currentIndex())
        wanted = select if select is not None else shown.name if shown else None
        self.library, skipped = presets.library(self.library_path, self.route.preset_fields())
        while self.preset_combo.count() > len(BUILT_IN):
            self.preset_combo.removeItem(self.preset_combo.count() - 1)
        if self.library:
            self.preset_combo.insertSeparator(len(BUILT_IN))
            self.preset_combo.addItems([entry.name for entry in self.library])
        names = [entry.name for entry in self.library]
        if wanted in names:
            self.preset_combo.setCurrentIndex(len(BUILT_IN) + 1 + names.index(wanted))
        self.show_matching_builtin_preset()
        self.update_library_actions()
        return skipped

    def report_skipped(self, skipped, said=None):
        """Say which files of the presets folder are not in the list, and why."""
        message = f"Left out of the preset list: {'; '.join(skipped)}"
        self.status_label.setText(f"{said}. {message}" if said else f"Status: {message}")

    def on_preset_list_opening(self):
        """Read the presets folder again before the list opens: files may have changed there."""
        skipped = self.refresh_library()
        if skipped and skipped != self.reported_skipped:
            self.report_skipped(skipped)
        self.reported_skipped = skipped

    def update_library_actions(self):
        """Rename and Remove are for the user's own presets, so only while one is shown."""
        self.manage_preset_button.setEnabled(self.library_entry(self.preset_combo.currentIndex()) is not None)

    def on_save_to_library(self):
        """Save the settings of the route shown among the user's presets, under a name.

        Like a built-in preset, it holds the effects only: choosing it later leaves the
        session settings (master switch, buffer size, pitch voices) as they are.
        """
        shown = self.library_entry(self.preset_combo.currentIndex())
        offered = shown.name if shown else self.last_library_name
        text, ok = QInputDialog.getText(self, "Save to My Presets", "Name:", QLineEdit.EchoMode.Normal, offered)
        if not ok:
            return
        try:
            name = presets.library_name(text)
            existing = presets.library_file(self.library_path, name)
        except presets.PresetError as e:
            self.status_label.setText(f"Status: Could not save preset: {e}")
            return
        if existing is not None:
            name = existing.stem.strip()
            question = f'Replace your preset "{name}" with the settings of the route shown?'
            if not self.confirm("Replace Preset", question):
                return
        effects = {key: value for key, value in self.route.get_preset().items() if key not in SESSION_DEFAULTS}
        try:
            presets.save_to_library(self.library_path, name, effects)
        except presets.PresetError as e:
            self.status_label.setText(f"Status: Could not save preset: {e}")
            return
        self.last_library_name = name
        self.refresh_library(select=name)
        self.status_label.setText(f"Status: Preset saved: {name}")

    def on_rename_preset(self):
        """Give the user's preset shown another name."""
        entry = self.library_entry(self.preset_combo.currentIndex())
        if entry is None:
            return
        text, ok = QInputDialog.getText(self, "Rename Preset", "New name:", QLineEdit.EchoMode.Normal, entry.name)
        if not ok:
            return
        try:
            name = presets.library_name(text)
            presets.rename(entry.path, name)
        except presets.PresetError as e:
            self.status_label.setText(f"Status: Could not rename preset: {e}")
            return
        if self.last_library_name == entry.name:
            self.last_library_name = name
        self.refresh_library(select=name)
        self.status_label.setText(f'Status: Preset "{entry.name}" renamed to "{name}"')

    def on_remove_preset(self):
        """Delete the user's preset shown, once the user has said so."""
        entry = self.library_entry(self.preset_combo.currentIndex())
        if entry is None:
            return
        question = f'Remove your preset "{entry.name}"? Its file is deleted. The settings of the routes stay as they are.'
        if not self.confirm("Remove Preset", question):
            return
        try:
            presets.remove(entry.path)
        except presets.PresetError as e:
            self.status_label.setText(f"Status: Could not remove preset: {e}")
            return
        if self.last_library_name == entry.name:
            self.last_library_name = ""
        self.refresh_library()
        self.status_label.setText(f"Status: Preset removed: {entry.name}")

    def confirm(self, title, question):
        """Ask the user a yes-or-no question. True for yes."""
        return QMessageBox.question(self, title, question) == QMessageBox.StandardButton.Yes

    def on_save_preset(self):
        """Save the settings of the route shown to a JSON file.

        Not every system's dialog adds the extension, and Load Preset lists only files that
        have it. Added here, it gives a name the dialog did not ask about, so a file of that
        name is only replaced once the user has said so.
        """
        path, _ = QFileDialog.getSaveFileName(self, "Save Preset", self.preset_folder, "JSON Files (*.json)")
        if not path:
            return
        path = Path(path)
        self.preset_folder = str(path.parent)
        saved = "Status: Preset saved"
        if path.suffix.lower() != presets.SUFFIX:
            path = path.with_name(path.name + presets.SUFFIX)
            saved += f" as {path.name}"
            if os.path.exists(path) and not self.confirm("Replace File", f'Replace the file "{path.name}"?'):
                return
        try:
            presets.save(path, self.route.get_preset())
        except presets.PresetError as e:
            self.status_label.setText(f"Status: Could not save preset: {e}")
            return
        self.status_label.setText(saved)

    def on_load_preset(self):
        """Load settings from a JSON file into the route shown."""
        path, _ = QFileDialog.getOpenFileName(self, "Load Preset", self.preset_folder, "JSON Files (*.json)")
        if not path:
            return
        self.preset_folder = str(Path(path).parent)
        try:
            self.apply_to_route(presets.load(path), "Status: Preset loaded")
        except presets.PresetError as e:
            self.status_label.setText(f"Status: Could not load preset: {e}")

    # --- scenes --------------------------------------------------------------------

    def refresh_scene_menus(self):
        """List the scenes of the folder under Load, Rename and Delete. Returns a note for each file left out.

        A file left out is named in the status line, once while the same files are left out.
        """
        self.scene_entries, skipped = scenes.listing(self.scenes_path)
        for menu, act in (
            (self.load_scene_menu, self.load_scene),
            (self.rename_scene_menu, self.on_rename_scene),
            (self.delete_scene_menu, self.on_delete_scene),
        ):
            menu.clear()
            for entry in self.scene_entries:
                # A single & would mark a keyboard shortcut, not show itself.
                action = menu.addAction(entry.name.replace("&", "&&"))
                action.setData(entry.name)
                action.triggered.connect(lambda _checked=False, name=entry.name, act=act: act(name))
            menu.menuAction().setEnabled(bool(self.scene_entries))
        if skipped and skipped != self.reported_scene_skipped:
            self.status_label.setText(f"Status: Left out of the scenes: {'; '.join(skipped)}")
        self.reported_scene_skipped = skipped
        return skipped

    def current_scene(self):
        """Every route as it is now, as a scene: the chosen devices, as save_settings() keeps them."""
        routes = []
        for index, panel in enumerate(self.routes):
            chosen = self.chosen_devices(index)
            routes.append(
                scenes.SceneRoute(
                    name=panel.route_name,
                    input_device=chosen["input"][0],
                    input_channel=chosen["input"][1],
                    output_device=chosen["output"][0],
                    output_channel=chosen["output"][1],
                    muted=panel.mute_checkbox.isChecked(),
                    preset={k: v for k, v in panel.get_preset().items() if k not in scenes.LEFT_OUT},
                    volume=panel.volume_slider.value(),
                )
            )
        return scenes.Scene(tuple(routes), self.show_all_devices)

    def on_save_scene(self):
        """Save every route under a name, asking first before replacing a scene of that name."""
        text, ok = QInputDialog.getText(
            self, "Save Scene", "Name of the scene:", QLineEdit.EchoMode.Normal, self.last_scene_name
        )
        if not ok:
            return
        try:
            name = scenes.scene_name(text)
            existing = scenes.scene_file(self.scenes_path, name)
        except scenes.SceneError as e:
            self.status_label.setText(f"Status: Could not save scene: {e}")
            return
        if existing is not None:
            name = existing.stem.strip()
            if not self.confirm("Replace Scene", f'Replace the scene "{name}" with the routes as they are now?'):
                return
        try:
            scenes.save(self.scenes_path, name, self.current_scene())
        except scenes.SceneError as e:
            self.status_label.setText(f"Status: Could not save scene: {e}")
            return
        self.last_scene_name = name
        self.status_label.setText(f"Status: Scene saved: {name}")

    def load_scene(self, name):
        """Replace every route with those of a scene, and say what could not be matched.

        The file is checked in full first: a scene that cannot be used changes nothing. While
        audio runs (or a lost device is waited for), the user is asked first; audio then
        stops as Stop stops it, and starts again on the scene's routes, unless a device of
        the scene is missing or a route of it names no device: the voice must not go
        somewhere the user did not choose.
        """
        try:
            path = scenes.scene_file(self.scenes_path, name)
            if path is None:
                raise scenes.SceneError("the file is not there any more")
            scene, notes = scenes.read(path, self.route.preset_fields())
        except scenes.SceneError as e:
            self.status_label.setText(f'Status: Could not load scene "{name}": {e}')
            return
        active = self.audio_active()
        if active:
            question = f'Audio is running. Stop it, load the scene "{name}" and start it again?'
            if not self.confirm("Load Scene", question):
                return
            # Its notes are about the routes that are about to be replaced. What it does
            # that matters is look for devices that changed while audio ran.
            self.stop_and_look()
        missing = self.apply_scene(scene)
        self.last_scene_name = name

        if missing:
            status = f'Status: Scene "{name}" loaded, but not every device was found'
        else:
            status = f"Status: Scene loaded: {name}"
        details = missing + notes
        if details:
            status += f" ({'; '.join(details)})"
        if not active:
            self.status_label.setText(status)
            return
        if missing:
            self.status_label.setText(f"{status}. Audio was not started again: press Start once the devices are right")
            return
        # A route that names no device keeps what its list shows, which nobody chose for it.
        unchosen = [
            f"no {side} device for {self.route_label(index)}"
            for index, route in enumerate(scene.routes)
            for side in ("input", "output")
            if getattr(route, f"{side}_device") is None
        ]
        if unchosen:
            self.status_label.setText(
                f"{status}. Audio was not started again: the scene chooses {' and '.join(unchosen)}. "
                "Press Start once the devices are right"
            )
            return
        for index, panel in enumerate(self.routes):
            if not panel.apply_devices():
                self.status_label.setText(f"{status}. Audio was not started again: {self.missing_device(index)}")
                return
            panel.apply_stream_settings()
        try:
            self.audio_processor.start()
        except AudioStartError as e:
            self.status_label.setText(f"{status}. Audio could not be started again: {e}")
            return
        self.show_running(f"{status}. Running again")

    def apply_scene(self, scene):
        """Make the routes those of a checked scene. Only while no stream is open.

        Returns a note for each device of the scene that is not listed, or listed without
        the channel the scene picks. A device that is not listed is remembered as one
        saved but missing at launch is (`stand_ins`), so it is selected again once it is back.
        """
        self.stand_ins.clear()  # the scene's devices are the choice now
        self.set_show_all_devices(scene.show_all_devices)
        while len(self.routes) > len(scene.routes):
            self.remove_route(len(self.routes) - 1)
        while len(self.routes) < len(scene.routes):
            self.add_route()
        # A setting the file leaves out (one written by hand, or saved before the setting
        # existed) takes its default, so a scene loads the same whatever the routes were.
        defaults = {k: v for k, v in {**NEUTRAL, **SESSION_DEFAULTS}.items() if k not in scenes.LEFT_OUT}
        for panel, route in zip(self.routes, scene.routes):
            panel.route_name = clean_route_name(route.name)
            panel.apply_preset({**defaults, **route.preset})  # checked by scenes.read()
            panel.mute_checkbox.setChecked(route.muted)
            panel.volume_slider.setValue(route.volume)
        self.name_routes()

        missing = [f"no devices could be listed: {self.scan_problem}"] if self.scan_problem is not None else []
        several = len(self.routes) > 1
        for index, (panel, route) in enumerate(zip(self.routes, scene.routes)):
            of_route = f" of {self.route_label(index)}" if several else ""
            for side, picker in (("input", panel.input), ("output", panel.output)):
                identity, channel = getattr(route, f"{side}_device"), getattr(route, f"{side}_channel")
                if picker.restore(identity, channel):
                    continue
                label = self.device_label(identity)
                if picker.identity() == identity:
                    missing.append(f'the {side} device{of_route}, "{label}", has no channel {channel + 1}: All is selected')
                    continue
                now = picker.device.currentText()
                instead = f'"{now}" is selected in its place' if now else f"no other {side} device was found"
                missing.append(f'the {side} device{of_route}, "{label}", was not found: {instead}')
                self.stand_ins[picker] = (identity, channel, label, picker.identity())
        self.tabs.setCurrentIndex(0)
        self.show_matching_builtin_preset()
        self.update_route_views()
        return missing

    def on_rename_scene(self, name):
        """Give a scene another name; never that of another scene."""
        text, ok = QInputDialog.getText(self, "Rename Scene", "New name:", QLineEdit.EchoMode.Normal, name)
        if not ok:
            return
        try:
            path = scenes.scene_file(self.scenes_path, name)
            if path is None:
                raise scenes.SceneError("its file is not there any more")
            new_name = scenes.scene_name(text)
            scenes.rename(path, new_name)
        except scenes.SceneError as e:
            self.status_label.setText(f'Status: Could not rename scene "{name}": {e}')
            return
        if self.last_scene_name == name:
            self.last_scene_name = new_name
        self.status_label.setText(f'Status: Scene "{name}" renamed to "{new_name}"')

    def on_delete_scene(self, name):
        """Delete a scene's file, once the user has said so. The routes stay as they are."""
        question = f'Delete the scene "{name}"? Its file is deleted. The routes stay as they are.'
        if not self.confirm("Delete Scene", question):
            return
        try:
            path = scenes.scene_file(self.scenes_path, name)
            if path is not None:
                scenes.remove(path)
        except scenes.SceneError as e:
            self.status_label.setText(f'Status: Could not delete scene "{name}": {e}')
            return
        if self.last_scene_name == name:
            self.last_scene_name = ""
        self.status_label.setText(f"Status: Scene deleted: {name}")

    # --- running -------------------------------------------------------------------

    def update_level_meters(self, levels):
        """Pass new levels from the engine to the route they belong to.

        Levels come from the audio threads through the event queue, so some arrive after
        Stop has shown silence, or after a route went down while the others play on. They
        are dropped: nothing would ever let the meters fall.
        """
        if not self.audio_processor.running or levels.route >= len(self.routes):
            return
        panel = self.routes[levels.route]
        if not panel.route.down:
            panel.update_levels(levels)

    def missing_device(self, index):
        """Why a route cannot start for want of a device.

        A device list that has devices always has one selected, so the usual reason is
        that none was found, or that PortAudio could not be started to look for any.
        """
        if self.scan_problem is not None:
            return self.no_devices_listed()
        panel = self.routes[index]
        absent = [side for side, picker in (("input", panel.input), ("output", panel.output)) if picker.device.count() == 0]
        if not absent:
            return f"Please select both devices for {self.route_label(index)}"
        hint = "press Refresh" if self.show_all_devices else "press Refresh, or tick Show all devices"
        return f"No {' or '.join(absent)} device was found. Connect one and {hint}"

    def on_start(self):
        """Start audio processing."""
        for index, panel in enumerate(self.routes):
            if not panel.apply_devices():
                self.status_label.setText(f"Status: {self.missing_device(index)}")
                return
            panel.apply_stream_settings()
        try:
            self.audio_processor.start()
        except AudioStartError as e:
            self.status_label.setText(f"Status: Could not start audio: {e}")
            return
        self.show_running("Status: Running")

    def show_running(self, status):
        """Show that audio runs: watch the streams, lock what cannot change, count dropouts from zero.

        Starting on what the lists show makes those devices the choice: no device that went
        away is put back in their place any more.
        """
        self.stand_ins.clear()
        self.resume_timer.stop()
        self.waiting.clear()
        self.stream_watch.start()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.set_locked(True)
        self.update_restart_buttons()
        for panel in self.routes:
            panel.show_dropouts(0)
        self.status_label.setText(status)

    def audio_active(self):
        """Whether audio runs, or is to run again once a lost device is back."""
        return self.audio_processor.running or self.reconnect_timer.isActive()

    def on_stop(self):
        """Stop audio processing, or stop waiting for a lost device to come back."""
        notes = self.stop_and_look()
        self.status_label.setText(f"Status: Stopped ({'; '.join(notes)})" if notes else "Status: Stopped")

    def stop_and_look(self):
        """Stop as Stop does, and return notes for the status line on what was found on the way.

        Giving up a wait looks for the devices once more, so that each list shows the device
        the user chose wherever it is back, and says which are not. Otherwise a list could
        keep another device in place of one that came back since the last attempt. Devices
        that changed while audio ran (`devices_changed`) are looked for now and named.
        """
        notes = []
        if self.reconnect_timer.isActive():
            missing, notes = self.find_chosen_devices()
            if not missing:
                notes = self.reconnect_notes  # every device is back, but starting failed
        self.stop_audio()
        if self.devices_changed:
            self.devices_changed = False
            notes = notes + self.rescan_devices()
        return notes

    def stop_audio(self):
        """Stop the streams and any wait for a lost device, and unlock the controls.

        Giving up a wait remembers each chosen device whose list shows another in its place,
        so that it is selected again once it is back (`relist_devices()`).
        """
        if self.reconnect_timer.isActive():
            for panel, wanted in zip(self.routes, self.reconnect_wanted):
                for side, picker in (("input", panel.input), ("output", panel.output)):
                    identity, channel, name = wanted[side]
                    if picker.identity() != identity:
                        self.stand_ins[picker] = (identity, channel, name, picker.identity())
        self.stream_watch.stop()
        self.reconnect_timer.stop()
        self.reconnect_notes = []
        self.resume_timer.stop()
        self.waiting.clear()
        self.audio_processor.stop()

        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.set_locked(False)
        self.update_restart_buttons()
        for panel in self.routes:
            panel.apply_stream_settings()
            panel.reset_level_meters()
            panel.show_dropouts(self.audio_processor.dropouts(panel.route))

    def watch_streams(self):
        """Show the dropouts of each route, and look for a stream that stopped by itself."""
        for panel in self.routes:
            panel.show_dropouts(self.audio_processor.dropouts(panel.route))
        self.audio_processor.check_streams()

    def on_stream_lost(self, devices, indexes):
        """A device stopped responding while audio ran: the routes on it wait for it while the others play on.

        When no route runs any more, every stream stops, and audio starts again once every
        device is back (`wait_for_devices()`).
        """
        cause = f"{devices} stopped responding"
        if self.audio_processor.failed:
            self.wait_for_devices(cause, f"Status: {cause}. Trying to reconnect; press Stop to give up")
            return
        for index in indexes:
            self.waiting[self.routes[index]] = cause
            self.routes[index].reset_level_meters()
        self.wait_for_routes()
        self.status_label.setText(
            f"Status: {cause}. Waiting to start {self.route_labels(self.waiting)} again; the other routes play on"
        )

    def wait_for_routes(self):
        """Try the routes in `waiting` again every RECONNECT_MS while the others play on, counting from now."""
        self.resume_attempts = 0
        self.resume_timer.start()
        self.name_routes()

    def try_resume(self, counted=True):
        """Start the routes that wait for a device again, on the devices they had, while the others play on.

        PortAudio cannot look for devices while a stream is open, so each device is tried
        where it was (`AudioProcessor.resume()`); one that came back as another device is
        found after Stop and Refresh. Gives up after RECONNECT_ATTEMPTS timed tries, and the
        routes then stay stopped until Restart Route. A try made at once on a device change
        does not count (`counted` False), as in try_reconnect().
        """
        processor = self.audio_processor
        if self.closed or not processor.running or not self.waiting:
            self.resume_timer.stop()
            return
        if counted:
            self.resume_attempts += 1
            logger.info(
                "Trying the devices of the waiting routes again (attempt %d of %d)",
                self.resume_attempts,
                RECONNECT_ATTEMPTS,
            )
        else:
            logger.info("Trying the devices of the waiting routes again after a device change")
        panels = list(self.waiting)
        running, problems = processor.resume([panel.route for panel in panels])
        back = [panel for panel in panels if panel.route in running]
        causes = []
        for panel in back:
            cause = self.waiting.pop(panel)
            if cause not in causes:
                causes.append(cause)
            panel.show_dropouts(processor.dropouts(panel.route))
        said = ""
        if back:
            verb = "is" if len(back) == 1 else "are"
            said = f"{sentence(self.route_labels(back))} {verb} running again"
        if not self.waiting:
            self.resume_timer.stop()
            self.name_routes()
            self.status_label.setText(f"Status: {said} after {' and '.join(causes)}")
            return

        why = f" ({'; '.join(problems)})" if problems else ""
        waiting = self.route_labels(self.waiting)
        if self.resume_attempts >= RECONNECT_ATTEMPTS:
            seconds = RECONNECT_ATTEMPTS * RECONNECT_MS // 1000
            self.resume_timer.stop()
            self.waiting.clear()
            status = (
                f"Gave up waiting to start {waiting} again after {seconds} seconds{why}. The other routes play on; "
                "press Restart Route to try again, or Stop and then Refresh to look for the devices anew"
            )
        else:
            status = f"Waiting to start {waiting} again{why}; the other routes play on"
        self.name_routes()
        self.status_label.setText(f"Status: {said}. {status}" if said else f"Status: {status}")

    def update_restart_buttons(self):
        """Restart Route is for a route whose audio runs."""
        running = self.audio_processor.running
        for panel in self.routes:
            panel.restart_button.setEnabled(running)

    def on_restart_requested(self):
        """Restart Route was pressed on the tab of a route."""
        panel = self.sender()
        if panel in self.routes:
            self.restart_route(self.routes.index(panel))

    def restart_route(self, index):
        """Start one route again while the others play on, and say which others paused with it.

        Its devices are opened again and its effects start clean, with the buffer size and
        pitch voices its controls show. A route that shares a device with it pauses for a
        moment. This is also how a route that stopped, after an audio error or a device that
        did not come back, starts again. If a device cannot be opened, the routes left
        without it wait for it while the others play on (`try_resume()`); when no route plays
        any more, the window waits for every device as after one that stopped responding.
        """
        processor = self.audio_processor
        if not processor.running or processor.failed:
            return  # nothing runs, or the window is about to stop or wait
        panel = self.routes[index]
        label = self.route_label(index)
        buffer_size, voices = panel.stream_settings()
        playing = [other for other in self.routes if not other.route.down]
        try:
            interrupted = processor.restart_route(panel.route, buffer_size, voices)
        except AudioStartError as e:
            cause = f"{label} could not be restarted"
            if processor.failed:
                self.wait_for_devices(
                    cause, f"Status: Could not restart {label}: {e}. Trying to start again; press Stop to give up"
                )
                return
            for other in self.routes:
                if other.route.down and (other is panel or other in playing):
                    self.waiting.setdefault(other, cause)
                    other.reset_level_meters()
            self.wait_for_routes()
            self.status_label.setText(
                f"Status: Could not restart {label}: {e}. Waiting to start {self.route_labels(self.waiting)} again; "
                "the other routes play on"
            )
            return
        self.waiting.pop(panel, None)
        if not self.waiting:
            self.resume_timer.stop()
        self.name_routes()
        panel.reset_level_meters()
        panel.show_dropouts(0)
        status = f"Status: Restarted {label}"
        paused = [self.route_label(i) for i, other in enumerate(self.routes) if other.route in interrupted]
        if paused:
            verb = "shares" if len(paused) == 1 else "share"
            status += f" ({' and '.join(paused)} {verb} a device with it and paused for a moment)"
        self.status_label.setText(status)

    def wait_for_devices(self, cause, status):
        """Stop the streams, and start again once every route has its own devices back.

        Until then the controls stay locked, as while running, and Stop gives up waiting.
        `cause` says what happened in the messages that follow ("Running again after <cause>"),
        such as "<devices> stopped responding"; `status` is said now.
        """
        self.stream_watch.stop()
        self.resume_timer.stop()
        self.waiting.clear()
        self.audio_processor.stop()
        for panel in self.routes:
            panel.reset_level_meters()
            panel.show_dropouts(self.audio_processor.dropouts(panel.route))
        self.reconnect_wanted = [
            {
                side: (picker.identity(), picker.channel.currentData(), picker.device.currentText())
                for side, picker in (("input", panel.input), ("output", panel.output))
            }
            for panel in self.routes
        ]
        self.wait_cause = cause
        self.reconnect_attempts = 0
        self.reconnect_notes = []
        self.devices_changed = False  # every attempt looks for devices again
        self.reconnect_timer.start()
        self.update_restart_buttons()
        self.name_routes()
        self.status_label.setText(status)

    def try_reconnect(self, counted=True):
        """Look for the devices again, and start once every route has its own devices back.

        A route is only started on the devices it had. A list that had to select another
        device in place of a lost one is set back as soon as that one is listed again, and
        until then nothing starts: the voice must not go somewhere the user did not choose.
        Gives up after RECONNECT_ATTEMPTS timed tries. A try made at once on a device change
        is extra (`counted` False): it does not count, so a burst of changes cannot end the
        wait before RECONNECT_ATTEMPTS * RECONNECT_MS.
        """
        if self.closed:
            return
        if counted:
            self.reconnect_attempts += 1
            logger.info("Looking for the devices again (attempt %d of %d)", self.reconnect_attempts, RECONNECT_ATTEMPTS)
        else:
            logger.info("Looking for the devices again after a device change")
        missing, notes = self.find_chosen_devices()

        problem = None
        if not missing:
            for panel in self.routes:
                panel.apply_devices()
                panel.apply_stream_settings()
            try:
                self.audio_processor.start()
            except AudioStartError as e:
                problem = str(e)
                notes = [f"it could not be started: {problem}"]
            else:
                self.reconnect_timer.stop()
                self.reconnect_notes = []
                self.show_running(f"Status: Running again after {self.wait_cause}")
                return

        # Stop names a missing device by looking again; only a failed start is kept for it.
        self.reconnect_notes = [] if missing else notes
        if self.reconnect_attempts >= RECONNECT_ATTEMPTS:
            seconds = RECONNECT_ATTEMPTS * RECONNECT_MS // 1000
            cause = self.wait_cause
            self.stop_audio()
            self.status_label.setText(
                f"Status: Stopped: could not reconnect within {seconds} seconds after {cause} ({'; '.join(notes)})"
            )
        elif self.scan_problem is not None:
            self.status_label.setText(
                f"Status: Could not look for the devices ({self.scan_problem}); trying again, press Stop to give up"
            )
        elif missing:
            waiting = ", ".join(dict.fromkeys(missing))
            self.status_label.setText(f"Status: Waiting for {waiting} to come back; press Stop to give up")
        else:
            self.status_label.setText(
                f"Status: Could not reconnect yet ({problem}); trying again, press Stop to give up"
            )

    def find_chosen_devices(self):
        """Look for devices again, and put each list back on the device and channel chosen before the loss.

        Returns what is not back, as the status line names it (`"<device>"`, or `channel 2
        of "<device>"` for a device that came back without the channel the route used), and
        a note on each, after one on why nothing could be listed if PortAudio could not look.
        Only while no stream is open.
        """
        notes = self.look_for_devices()
        self.populate_devices()
        several = len(self.routes) > 1
        missing = []
        for index, (panel, wanted) in enumerate(zip(self.routes, self.reconnect_wanted)):
            of_route = f" of {self.route_label(index)}" if several else ""
            for side, picker in (("input", panel.input), ("output", panel.output)):
                identity, channel, shown = wanted[side]
                if picker.restore(identity, channel):
                    continue
                if picker.identity() == identity:
                    # Listed again, but without the channel that was picked. Nothing starts
                    # on another channel in its place.
                    missing.append(f'channel {channel + 1} of "{shown}"')
                    notes.append(f'the {side} device{of_route}, "{shown}", is back without channel {channel + 1}')
                    continue
                missing.append(f'"{shown}"')
                now = picker.device.currentText()
                instead = f'"{now}" is selected in its place' if now else f"no other {side} device was found"
                notes.append(f'the {side} device{of_route}, "{shown}", is not back: {instead}')
        self.update_route_views()
        return missing, notes

    def set_locked(self, locked):
        """Lock what cannot change while audio is running: devices, stream settings, the routes."""
        for panel in self.routes:
            panel.set_locked(locked)
        # Add Route and the crosses on the tabs, by audio_active(), which agrees with `locked`.
        self.name_routes()

    def on_audio_error(self, message):
        """Stop after the engine has failed, and say why, and which devices changed while audio ran."""
        notes = self.stop_and_look()
        status = f"Status: Stopped after an audio error: {message}"
        if notes:
            status += f". Devices changed while audio ran ({'; '.join(notes)})"
        self.status_label.setText(status)

    def on_route_failed(self, index, message):
        """Processing failed on a route: it stops while the others play on. With none left playing, audio stops."""
        processor = self.audio_processor
        if not processor.running or not 0 <= index < len(self.routes):
            return  # a late report, after audio stopped
        if processor.failed:
            self.on_audio_error(message)
            return
        panel = self.routes[index]
        if not panel.route.down:
            return  # started again since
        self.waiting.pop(panel, None)
        panel.reset_level_meters()
        self.name_routes()
        self.status_label.setText(
            f"Status: {sentence(self.route_label(index))} stopped after an audio error: {message}. "
            "The other routes play on; press Restart Route on its tab to start it again"
        )

    # --- the log -------------------------------------------------------------------

    def on_open_log_folder(self):
        """Open the folder of the log file, and name the file in the status line."""
        if self.log_path is None:
            return
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.log_path.parent))):
            self.status_label.setText(f"Status: The log is {self.log_path}")
        else:
            self.status_label.setText(f"Status: Could not open the log folder. The log is {self.log_path}")

    def report_unhandled(self, error):
        """Say that something went wrong that nothing handled, and where the details are.

        Called by logs.UnhandledErrors once the exception is in the log.
        """
        if self.closed:
            return
        where = f" Details are in the log: {self.log_path}" if self.log_path is not None else ""
        self.status_label.setText(f"Status: Something went wrong: {error_summary(error)}.{where}")

    # --- settings ------------------------------------------------------------------

    def restore_settings(self):
        """Bring back the routes and their settings from the last session, where possible."""
        try:
            saved = settings.load(self.settings_path)
            if not saved:
                return
            show_all = saved.get("show_all_devices", False)
            if not isinstance(show_all, bool):
                raise settings.DamagedSettings('the file is damaged: "show_all_devices" is not true or false')
            routes = settings.routes(saved)
            # The whole file is checked before anything is applied.
            fields = self.route.preset_fields()
            checked = []
            for number, route in enumerate(routes, start=1):
                try:
                    checked.append(presets.check(route["preset"], fields))
                except presets.PresetError as e:
                    if "routes" not in saved:
                        raise  # a file from before there were routes has one preset
                    # Which route, as settings.routes() says for the rest of the file.
                    raise presets.PresetError(f"route {number}: {e}") from e
        except (settings.SettingsError, presets.PresetError) as e:
            logger.warning("Could not restore settings from %s: %s", self.settings_path, e)
            status = f"Status: Your saved settings could not be restored: {e}"
            kept = None
            if isinstance(e, (settings.DamagedSettings, presets.PresetError)):
                # Closing saves the settings in use, which would write over the file and lose
                # every route it held. Kept aside, it can be mended by hand. A file that could
                # not be read at all is left where it is: what it holds may be fine.
                try:
                    kept = settings.set_aside(self.settings_path)
                except settings.SettingsError as error:
                    logger.warning("Could not keep %s aside: %s", self.settings_path, error)
            if kept is not None:
                status += f". It was kept as {kept.name}"
            else:
                # The file is still where it was, so the save at close must not replace it:
                # one that could not be read may be readable again by then, and one that
                # could not be set aside is the only copy of what it held.
                self.save_on_close = False
                status += ". Nothing will be saved over it when the window closes"
            self.status_label.setText(status)
            return

        several = len(routes) > 1
        self.set_show_all_devices(show_all)
        folder = saved.get("preset_folder")
        if isinstance(folder, str):
            self.preset_folder = folder
        while len(self.routes) < len(routes):
            self.add_route()
        notes = []
        missing = []
        for number, (panel, route, (values, route_notes)) in enumerate(zip(self.routes, routes, checked), start=1):
            panel.route_name = clean_route_name(route["name"])
            label = self.route_label(number - 1)
            of_route = f" of {label}" if several else ""
            notes += [f"{label}: {note}" if several else note for note in route_notes]
            panel.apply_preset(values)
            panel.mute_checkbox.setChecked(route["muted"])  # true or false: settings.routes() checked it
            panel.volume_slider.setValue(route["volume"])  # 0 to 100: checked there too
            for side, picker in (("input", panel.input), ("output", panel.output)):
                identity, channel = route[f"{side}_device"], route[f"{side}_channel"]
                if picker.restore(identity, channel):
                    continue
                missing.append(f"the {side} device{of_route}")
                if isinstance(identity, str) and picker.identity() != identity:
                    # Not plugged in. It stays the choice, as after a refresh that lost it:
                    # selected again once it is back, and what the save at close keeps,
                    # unless the user picks another device or starts on the one shown.
                    self.stand_ins[picker] = (identity, channel, self.device_label(identity), picker.identity())
            shortcut = route["shortcut"]  # text or None: settings.routes() checked it
            if shortcut:
                wanted = QKeySequence.fromString(shortcut, QKeySequence.SequenceFormat.PortableText)
                try:
                    if wanted.isEmpty():
                        # Setting it would only remove the shortcut, without a word.
                        raise HotkeyError("it is not a shortcut this version knows")
                    panel.set_shortcut(wanted)
                except HotkeyError as e:
                    user = None if wanted.isEmpty() else self.shortcut_owner(wanted, panel)
                    keeper = self.shortcut_kept_by(shortcut, panel)
                    if user is None and keeper is None:
                        # Another application holds it, or a newer version wrote it: neither
                        # need last, and the save at close would lose it for good. One that
                        # another route uses or keeps is not kept: it would clash at every start.
                        panel.keep_shortcut(shortcut)
                        notes.append(
                            f"the shortcut {shortcut}{of_route} is kept for the next start, but cannot be used now: {e}"
                        )
                    elif user is None:
                        notes.append(f"the shortcut {shortcut}{of_route} cannot be used: {keeper} already keeps it")
                    else:
                        notes.append(f"the shortcut {shortcut}{of_route} cannot be used: {e}")
        self.name_routes()
        if missing and self.scan_problem is None:
            # While PortAudio could not be started nothing was looked for, so "not found" would
            # send the user to the cables. say_no_devices_at_launch() gives the reason instead.
            notes.append(f"{' and '.join(missing)} used last time was not found")
        selected = saved.get("selected_route")
        self.tabs.setCurrentIndex(selected if settings.is_count(selected) and selected < len(routes) else 0)
        if notes:
            self.status_label.setText(f"Status: Stopped ({'; '.join(notes)})")

    def chosen_devices(self, index):
        """The device and channel the user chose on each side of a route: {"input": (identity, channel), ...}.

        While a lost device is waited for, or after one went away (`stand_ins`), a list may
        show another device in its place: the device the user chose is the one given.
        """
        return {side: end[:2] for side, end in self.route_ends(index).items()}

    def save_settings(self):
        """Remember the routes and their settings for the next session.

        While a lost device is waited for, or after one went away (`stand_ins`), a list may
        show another device in its place: the devices the user chose are the ones remembered
        (`chosen_devices()`).
        """
        routes = []
        for index, panel in enumerate(self.routes):
            chosen = self.chosen_devices(index)
            routes.append(
                {
                    "name": panel.route_name,
                    "input_device": chosen["input"][0],
                    "input_channel": chosen["input"][1],
                    "output_device": chosen["output"][0],
                    "output_channel": chosen["output"][1],
                    # One kept from the saved settings, which could not be used, is saved again.
                    "shortcut": self.shortcut_to_save(index),
                    "muted": panel.mute_checkbox.isChecked(),
                    "volume": panel.volume_slider.value(),
                    "preset": panel.get_preset(),
                }
            )
        data = {
            "version": 2,
            "show_all_devices": self.show_all_devices,
            "routes": routes,
            "selected_route": self.tabs.currentIndex(),
            # Where the preset file dialogs open
            "preset_folder": self.preset_folder,
            # Versions from before there were routes read these four, and so still
            # find the first route.
            "input_device": routes[0]["input_device"],
            "output_device": routes[0]["output_device"],
            "effects_shortcut": routes[0]["shortcut"],
            "preset": routes[0]["preset"],
        }
        try:
            settings.save(self.settings_path, data)
        except settings.SettingsError as e:
            # Closing must not fail because of this, and there is nobody left to tell.
            logger.warning("Could not save settings to %s: %s", self.settings_path, e)

    def on_session_ending(self, _manager):
        """Save the settings now: Windows is about to sign out or shut down.

        Qt asks for this (`commitDataRequest`) while Windows asks whether the session may
        end. Once it has ended, Qt only posts the quit that would close the window, and
        Windows may stop the process before that is handled, so the save at close may never
        come. The window stays open, since the user may still cancel, and saves again at close.
        """
        if self.closed:
            return
        if self.save_on_close:
            self.save_settings()
        else:
            logger.warning("Not saving settings over %s, which could not be restored", self.settings_path)

    def closeEvent(self, event):
        """Handle window close event."""
        if not self.closed:
            self.closed = True
            if self.save_on_close:
                self.save_settings()
            else:
                logger.warning("Not saving settings over %s, which could not be restored", self.settings_path)
        if self.session_app is not None:
            self.session_app.commitDataRequest.disconnect(self.on_session_ending)
            self.session_app = None
        self.stream_watch.stop()
        self.reconnect_timer.stop()
        self.resume_timer.stop()
        self.device_watch.close()
        self.overview.close()
        for panel in self.routes:
            panel.close_shortcut()
        self.audio_processor.shut_down()
        event.accept()


def application_icon():
    """The icon for the windows and the taskbar."""
    icon = QIcon()
    for path in (resources.ICON_ICO, resources.ICON_PNG):
        if path.exists():
            icon.addFile(str(path))
    return icon


def identify_to_windows():
    """Tell Windows that this is an application of its own.

    Run from source, the process is python.exe, and the taskbar would otherwise show the
    Python icon and group the window with other Python programs.
    """
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OpenVChange")


def error_summary(error):
    """An exception in one line for the user: its type, then its message unless that is just the type."""
    text = describe(error)
    name = type(error).__name__
    return text if text == name else f"{name}: {text}"


def asked_style(qt_args, environ=None):
    """The widget style the command line or QT_STYLE_OVERRIDE asks Qt for, or None.

    Read as Qt reads it: `-style name` or `-style=name`, with one dash or two, the last one
    given winning, and the variable only when the command line names none. `qt_args` starts
    with the program.
    """
    environ = os.environ if environ is None else environ
    args = list(qt_args)[1:]
    given = ""
    index = 0
    while index < len(args):
        arg = args[index]
        option = arg[1:] if arg.startswith("--") else arg
        if option.startswith("-style="):
            given = option[len("-style=") :]
        elif option == "-style" and index + 1 < len(args):
            index += 1
            given = args[index]
        index += 1
    return given or environ.get("QT_STYLE_OVERRIDE") or None


def make_application(qt_args):
    """The QApplication, named and styled as OpenVChange.

    Its look is Fusion, unless the command line (`-style`) or QT_STYLE_OVERRIDE asks for a
    style Qt has: Qt has applied that one already, and it is kept.
    """
    identify_to_windows()
    asked = asked_style(qt_args)
    app = QApplication(qt_args)
    app.setApplicationName("OpenVChange")
    app.setApplicationVersion(__version__)
    # Nothing was asked for, or a style Qt does not have, in whose place it took its default.
    if asked is None or app.style().name().casefold() != asked.casefold():
        app.setStyle("Fusion")
    app.setWindowIcon(application_icon())
    return app


def parse_args(argv):
    """OpenVChange's own options, and the rest of the command line, which is Qt's.

    Qt has options of its own (`-style`, `-platform` and others), so options this parser
    does not know are passed on rather than refused. `argv` starts with the program.
    """
    parser = argparse.ArgumentParser(
        prog="openvchange",
        description="A real-time voice changer and audio router.",
        epilog="Options it does not know are Qt's and are passed on to it, such as -style windows or -platform offscreen.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help=(
            "start, show the window, close it again and exit: 0 if all went well, 1 if not. "
            "Needs no display and no input, opens no audio stream, and leaves your settings alone"
        ),
    )
    options, rest = parser.parse_known_args(argv[1:])
    return options, list(argv[:1]) + rest


def take_instance_lock(guard, tell):
    """Take the lock that keeps a second copy of the app from starting. False if another copy holds it.

    `tell` is then called with the message for the user. A lock that cannot be made (the
    settings folder cannot be written) does not stop the app: it runs without the guard, as
    it runs without a log.
    """
    try:
        guard.acquire()
    except instance.AlreadyRunning as e:
        logger.warning("Not starting: %s", e)
        tell(str(e))
        return False
    except instance.LockError as e:
        logger.warning("Starting without the guard against a second copy: %s", e)
    return True


def say(text, error=False):
    """Print a line where there is a console. The packaged app has none: sys.stdout is None there."""
    stream = sys.stderr if error else sys.stdout
    if stream is not None:
        print(text, file=stream)


def tell_already_running(message):
    """Say that another copy runs: on stderr where there is a console, and in a message box where there is a screen.

    On a platform that shows nothing (`HEADLESS_PLATFORMS`) the box would wait for a click
    forever and the second copy would never exit, so the line on stderr is all there is.
    """
    say(message, error=True)
    if QGuiApplication.platformName() not in HEADLESS_PLATFORMS:
        QMessageBox.warning(None, "OpenVChange", message)


def tell_cannot_start(error, log_path):
    """Say that the window could not be built, and where the details are.

    The packaged app has no console, so without the message box a start that fails would end
    without a word. As for a second copy, there is no box where the platform shows nothing.
    """
    where = f" Details are in the log: {log_path}" if log_path is not None else ""
    message = f"OpenVChange could not start: {error_summary(error)}.{where}"
    say(message, error=True)
    if QGuiApplication.platformName() not in HEADLESS_PLATFORMS:
        QMessageBox.critical(None, "OpenVChange", message)


def check_instance_lock(guard):
    """Take the single-copy lock and check that a second copy is refused. Problems, for --smoke."""
    guard.acquire()
    second = instance.InstanceLock(guard.path)
    try:
        second.acquire()
    except instance.AlreadyRunning:
        return []
    second.release()
    return ["a second copy could take the lock the first one holds, so it would start"]


def check_window(app, settings_path, log_path):
    """Build, show, run and close the window, then build it again from what it saved. Problems, for --smoke."""
    problems = []
    window = MainWindow(settings_path=settings_path, log_path=log_path)
    try:
        window.show()
        if not window.isVisible():
            problems.append("the window was not shown")
        # A moment of the event loop: the timers, and whatever was queued while it was built.
        QTimer.singleShot(SMOKE_MS, app.quit)
        app.exec()
    finally:
        window.close()  # saves the settings, as closing the window does
    try:
        saved = settings.load(settings_path)
    except settings.SettingsError as e:
        return [*problems, f"the settings saved at close could not be read back: {e}"]
    if not saved:
        return [*problems, "no settings were saved when the window closed"]
    again = MainWindow(settings_path=settings_path, log_path=log_path)
    try:
        # A file that could not be used is set aside or, where that fails, left in place
        # and not saved over at close. Either way it was not restored.
        damaged = settings_path.with_name(settings_path.name + settings.DAMAGED_SUFFIX)
        if damaged.exists() or not again.save_on_close:
            problems.append(f"the settings saved at close could not be restored: {again.status_label.text()}")
    finally:
        again.close()
    return problems


def smoke(qt_args=(), folder=None):
    """Start as the app does, close again, and return 0 if nothing went wrong, else 1.

    For CI, and for checking a machine. It needs no input and no display (Qt's offscreen
    platform, unless QT_QPA_PLATFORM names another), and opens no audio stream. Everything
    is written in a folder of its own, a new temporary one that is removed afterwards unless
    `folder` is given, so the user's settings, presets and log are neither read nor changed,
    and a copy of the app that is running is not in the way. It checks that the single-copy
    lock refuses a second holder, that the window is built and shown, that the settings
    it saves at close are restored by a new window without complaint, and that nothing
    raised meanwhile. Each problem is printed to stderr.
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    problems = []
    made = folder is None
    folder = Path(tempfile.mkdtemp(prefix="openvchange-smoke-")) if made else Path(folder)
    guard = instance.InstanceLock(folder / instance.FILE_NAME)
    errors = logs.UnhandledErrors()

    def report(error):
        problems.append(f"an error nothing handled: {type(error).__name__}: {describe(error)}")

    errors.report = report
    try:
        folder.mkdir(parents=True, exist_ok=True)
        log_path = None
        try:
            log_path = logs.start(folder / logs.FILE_NAME)
        except logs.LogError as e:
            problems.append(f"the log could not be started: {e}")
        errors.install()
        logger.info("OpenVChange %s smoke check (%s)", __version__, logs.describe_system())
        problems += check_instance_lock(guard)
        app = QApplication.instance() or make_application(list(qt_args) or ["openvchange"])
        problems += check_window(app, folder / settings.FILE_NAME, log_path)
    except Exception as e:
        logger.exception("The smoke check failed")
        problems.append(f"{type(e).__name__}: {describe(e)}")
    finally:
        errors.uninstall()
        guard.release()
        logs.stop()
        if made:
            shutil.rmtree(folder, ignore_errors=True)
    for problem in problems:
        say(f"Smoke check failed: {problem}", error=True)
    if problems:
        return 1
    say(f"Smoke check passed: OpenVChange {__version__} started, showed its window, saved its settings and closed.")
    return 0


def main(argv=None):
    """Application entry point. `argv` is the command line, sys.argv unless given."""
    options, qt_args = parse_args(sys.argv if argv is None else argv)
    if options.smoke:
        sys.exit(smoke(qt_args))

    # First of all, so that a failure while the window is built is in the log too. The
    # app runs without a log if its folder cannot be written.
    log_path, log_problem = None, ""
    try:
        log_path = logs.start()
    except logs.LogError as e:
        log_problem = str(e)
    errors = logs.UnhandledErrors()
    errors.install()
    logger.info("OpenVChange %s starting (%s)", __version__, logs.describe_system())

    app = make_application(qt_args)

    # Before the settings are read or a device is looked at: a second copy would save its
    # settings over those of the first when it closes.
    guard = instance.InstanceLock()
    if not take_instance_lock(guard, tell_already_running):
        sys.exit(1)

    # Given back however the session ends, also when the window cannot be built, so that
    # no lock file is left for the next start to find.
    try:
        try:
            window = MainWindow(log_path=log_path, log_problem=log_problem)
        except Exception as e:
            # The excepthook would log it too, but tell nobody: nothing reports to a window
            # that is not there.
            logger.exception("The window could not be built")
            tell_cannot_start(e, log_path)
            sys.exit(1)
        errors.report = window.report_unhandled
        window.show()
        code = app.exec()
    finally:
        guard.release()
    logger.info("OpenVChange closed")
    sys.exit(code)


if __name__ == "__main__":
    main()
