# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

OpenVChange is a real-time voice changer and audio router for Windows, written in Python. It captures audio from one or more input devices, runs it along routes that each have a chain of effects of their own, and plays the results on one or more output devices. The GUI is PySide6. It is distributed as a single executable built with PyInstaller.

It targets Windows, macOS and Linux. CI runs lint, the tests and the smoke check on Windows and Linux, not on macOS. Only Windows has been used by hand with real audio, and only Windows has a build. The system-wide shortcut (`hotkey.py`) and the device watch (`devicewatch.py`) are Windows only; elsewhere they do nothing and the window says so.

`CONTRIBUTING.md` holds the same rules for people: setup, the checks, the testing rules, the file formats that must not break, and changesets. When a rule here changes, change it there too.

## Commands

```bash
# Install dependencies
poetry install

# Run the application
poetry run openvchange

# Build a standalone one-file Windows executable (output: dist/OpenVChange-<version>.exe)
poetry run pyinstaller openvchange.spec

# Check the build: its version details, and that it starts and shows its window
poetry run python scripts/check_exe.py

# Lint, test, and start and close the app without a display (all three run in CI, `./scripts/ci.ps1`,
# on Windows, macOS and Linux)
poetry run ruff check .
poetry run pytest
poetry run openvchange --smoke

# Check the changesets, and that the version is the same everywhere (needs Node; runs in CI)
npx --yes https://github.com/gamma2653/workflows/releases/download/v1.1.0/release-tools-1.1.0.tgz check

# Time the effects chain against the real-time budget
poetry run python scripts/benchmark.py

# Draw the icon again after changing scripts/make_icon.py
poetry run python scripts/make_icon.py
```

Release builds and the `package` job of the CI use Python 3.12. CI runs lint, the tests and the smoke check on 3.12 and on 3.10, the oldest version `pyproject.toml` allows, so code that needs a newer Python (`tomllib` unguarded, `except*`, `typing.Self`) fails there first. The locked NumPy (1.26) has no wheels for Python 3.13, so there it is compiled from source, which takes several minutes. Moving to Python 3.13 there means upgrading to NumPy 2 first.

CI runs on the developer's computer, not on GitHub: `./scripts/ci.ps1` runs the jobs in `ci.json` on `HEAD`. When every job passes, it signs the commit: it adds the line `CI-Passed: <hash>` to the message, where the hash is the id of the commit's tree. A commit that was already pushed gets an empty signed commit on top instead. `./scripts/ci.ps1 -Verify` checks the line. It needs PowerShell 7 and Docker, and uv for the Windows jobs. The jobs: lint, the tests and the smoke check on Python 3.10 and 3.12, on Linux (`tests-*`, in the image of `ci/Dockerfile`) and on Windows (`tests-windows-*`); the version in every file that holds it (`versions`); and the executable (`package`). PyAudio has wheels only for Windows, so on Linux (`portaudio19-dev`) and macOS (`brew install portaudio`, with `CFLAGS`/`LDFLAGS` pointing at Homebrew's prefix) it is built from the locked sdist. The image also has the libraries Qt's GUI loads on the offscreen platform (EGL, OpenGL, xkbcommon, fontconfig, D-Bus).

## Testing

- Tests live in `tests/` and run headless; `tests/conftest.py` selects Qt's offscreen platform
- They run on Windows, macOS and Linux. Skip a test elsewhere (`skipif(sys.platform != "win32")`) only when what it tests exists on Windows alone: a message Windows posts to the thread, `RegisterHotKey`, the exe's version details. Anything else must pass on all three. Code that differs by system reads `sys.platform` when it is called; its tests replace the module's own `sys` (`monkeypatch.setattr(settings, "sys", SimpleNamespace(platform="darwin"))`), so every system's branch is checked wherever the tests run, and never patch `sys.platform` itself
- Messages write a shortcut in Qt's native text (`describe_shortcut()`), which macOS writes in symbols (⌥⌘1). Tests compare with `as_shown("Ctrl+Alt+1")`, never with the literal text
- `pyaudio.PyAudio` is replaced by `tests/fakes.py` for every test, so nothing opens a real audio device. Never open a real stream from a test: it would route the microphone to the speakers
- A fake stream is driven by hand: `feed()` pushes a buffer into a stream that captures, `pull()` asks an output stream for its next buffer. Routing through several streams is tested by calling them in turn (`tests/test_multiple_routes.py`)
- Clock drift between devices is tested by simulation, on `routing.Link` alone (`tests/test_routing.py`). It has not been measured on real hardware
- Effects are tested by feeding synthetic signals through the engine and measuring the result (`tests/helpers.py`). Settings are passed in engine units (dB, Hz, ms, semitones)
- Output must not depend on the buffer size; `test_output_does_not_depend_on_the_buffer_size` guards that
- `tests/reference_dsp.py` holds plain sample-by-sample implementations of the delay, the gain, the pitch shifter, the compressor, and a second-order filter. The fast code in `dsp.py` and `filters.py` must match them (`tests/test_matches_reference.py`, `tests/test_filters.py`), so an optimisation never changes the sound. When the behaviour of an effect is changed on purpose, change its reference too, or replace it by tests of the new behaviour
- Timing tests are loose on purpose (`tests/test_performance.py`): they catch a loop over every sample, not a slow machine
- Every script in `scripts/` has tests. The Python ones are loaded from their file by pytest (`tests/test_benchmark_script.py`, `tests/test_check_exe_script.py`; `make_icon.py` through the icon tests in `tests/test_packaging.py`).

## Packaging

- The tests run from source, so they cannot see a broken executable. The `package` job of the CI (`ci.json`) builds it on Windows and checks it with `scripts/check_exe.py`
- `scripts/check_exe.py` checks a build: the file is there, its version details (`VERSION_INFO` in the spec) name the project version, and it starts. `--smoke` starts and quits on its own, but on Qt's offscreen platform, which shows no window, so the check starts the exe as a user would instead, waits for a visible window titled `WINDOW_TITLE`, checks it is still up `SETTLE_SECONDS` later, and ends the process tree. `WINDOW_TITLE` must equal `MainWindow`'s title; a test fails if they part
- It starts the app with `APPDATA` pointed at a new temporary folder (defaults, nothing of the user's read or written), `TEMP`/`TMP` pointed at another folder beside it, and without `QT_QPA_PLATFORM`, since the offscreen platform shows no window. A one-file build unpacks itself under `TEMP` and removes that copy only when it exits on its own, which an app ended by `taskkill /F` never does; the check removes its whole folder afterwards (`remove()`, retried while the ended app's files are still locked). It therefore needs a desktop, which the GitHub Windows runners have
- `release.yml` runs the same check after the build and before it publishes

## Releases

Releases are made from changesets. `release.json` is the version source of truth and exists only for that purpose. Nothing needs installing: the shared workflow in `gamma2653/workflows` reads the changesets itself.

- User-facing changes should include a changeset file in `.changeset/` (frontmatter `"openvchange": patch|minor|major`, then a one-line summary)
- Never edit the version in `pyproject.toml` or `openvchange/__init__.py` by hand; the release workflow copies it from `release.json`, and CI fails if they differ
- The executable is not code-signed. That needs a certificate, which the project does not have
- `.github/workflows/release.yml` calls the shared workflow in `gamma2653/workflows`: it opens a "Version OpenVChange" pull request while changesets are pending, then, for a commit that is signed as having passed CI (or has a successful `local-ci` status), builds the exe, checks that it starts, and publishes a GitHub release tagged `v<version>` once that pull request is merged

## Architecture

The codebase is split by concern. The window, the audio stream, and the signal processing each have their own module, and the signal processing depends on neither of the others:

**`openvchange/__main__.py`** - GUI layer using PySide6/Qt
- `MainWindow`: a tab per route (`self.tabs`, one `RoutePanel` each, in `self.routes`, in the order of `AudioProcessor.routes`), and what applies to all routes: Start/Stop/Reset, the preset list and buttons, which act on the route whose tab is shown (`self.route`), and the status line
- A route may have a name (`panel.route_name`, empty for none), set by double-clicking its tab (`rename_route()`; `clean_route_name()` keeps it on one line and at most `ROUTE_NAME_MAX` characters). Tabs show `route_title()` (the name or `Route N`), and messages refer to a route with `route_label()` (`route "Name"` or `route N`). A new route starts unnamed. The tab text doubles every `&`, which Qt would otherwise take for a keyboard shortcut
- Add Route, in the corner of the tab bar, adds a route like the one shown with an output no route uses yet. The cross on a tab removes its route; the last one keeps no cross. Both are locked while audio runs (`name_routes()`, by `audio_active()`). Add Route also stops at `settings.MOST_ROUTES` (64) routes, the most `settings.routes()` and `scenes.from_data()` accept, so whatever the window saves loads again
- Show all devices and Refresh are on every route's Main tab but are one setting and one action for all of them; the window handles both
- Every look for devices goes through `look_for_devices()`, which calls `AudioProcessor.refresh_devices()`. If PortAudio cannot be started (`DeviceScanError`), nothing is listed, `scan_problem` holds why, and the notes of Refresh, a rescan and a reconnect attempt begin with it. Start then gives that reason too (`missing_device()`). `scan_problem` starts from `AudioProcessor.portaudio_problem`, so PortAudio that could not be started at launch is said in the status line (`say_no_devices_at_launch()`, followed by what restoring the settings said, which then does not call the saved devices not found: nothing could look for them) and the saved devices are remembered like any other that is not listed. Each chosen device is then remembered as one that went away, so the next look that works selects it again. While waiting for a lost device, the status line says the look failed
- A device list whose selected device is no longer listed selects the first device in its place (that is what `QComboBox` does). `populate_devices()` returns a note for each, and Refresh and the device filter put them in the status line. Refresh and every rescan go through `relist_devices()`, which remembers the chosen device (`stand_ins`, per `DevicePicker`) and selects it again once it is listed, while the list still shows what replaced it. A change of the device filter keeps what is remembered on the same condition, checked against what the list showed before the change, and forgets the rest (`on_show_all_toggled()`; both select a device that is back through `put_back()`), and Add Route copies the remembered input of the route shown. Giving up a wait for a lost device remembers the same way (`stop_audio()`), and so does a saved device that is not listed at launch (`restore_settings()`, named with `device_label()`; a device that is listed but lacks the saved channel is not remembered). A start forgets them all, since starting on what a list shows makes it the choice. `save_settings()` saves the remembered device in place of a stand-in that is still shown
- Levels reach the window through the event queue, so some arrive after Stop; `update_level_meters()` drops them while audio is not running, and those of a route that is down, or the meters would stay lit
- While audio runs, `watch_streams()` (every `STREAM_CHECK_MS`, `stream_watch`) shows each route's dropouts and calls `check_streams()`
- A lost stream (`stream_lost`, which names the routes that went down with it) stops only those routes; the others play on. `on_stream_lost()` puts their panels in `waiting` (with the cause, `"<devices> stopped responding"`), and their tabs add ` (waiting)` (`name_routes()`). `try_resume()` runs every `RECONNECT_MS` (`resume_timer`), at most `RECONNECT_ATTEMPTS` times counted from the last route that went down (`wait_for_routes()`), and at once on a device change, which does not count. It calls `AudioProcessor.resume()`, which can only reopen a device where it was: PortAudio cannot look for devices while a stream is open, so a device that comes back elsewhere in the list is found only after Stop and Refresh. When it gives up, those routes stay down and their tabs add ` (stopped)`; Restart Route tries them again. A route whose processing fails (`route_failed`, `on_route_failed()`) stops the same way but is not waited for: Restart Route starts it again. Stop, a start, and a full wait end the partial one
- When no route runs any more (`AudioProcessor.failed`), the window falls back to stopping: an audio error stops everything (`on_audio_error()`), and a lost stream stops every stream but leaves the window as if running (`wait_for_devices()`), which records each side of every route by identity and channel (`reconnect_wanted`). `try_reconnect()` runs every `RECONNECT_MS`, at most `RECONNECT_ATTEMPTS` times, and at once on a device change; that extra try restarts the timer and does not count, so the wait is never cut short. It refreshes, puts each list back on its device, and starts only when every route has its own devices back: a list that selected another device in place of a lost one never starts audio. Stop gives up waiting: it looks once more (`find_chosen_devices()`), so each list is back on the chosen device wherever that is listed, and names those that are not. While waiting, `save_settings()` remembers the chosen devices (`reconnect_wanted`), not what a list shows in their place. `audio_active()` (running or waiting) is what keeps the tab crosses locked
- Each route has **Mute** (`panel.mute_checkbox`, sets `Route.muted` at any time) and **Restart Route** (`panel.restart_button`) under its meters. A muted route's tab adds ` (muted)` (`name_routes()`); mute is no preset setting, so Add Route and Reset to Defaults leave it alone. `restart_route()` is enabled only while audio runs (`update_restart_buttons()`), passes the route's stream settings to `AudioProcessor.restart_route()`, and names the routes that paused with it. It also starts a route that is down. If that raises, the routes left down wait as after a lost device (`waiting`); only when no route runs any more does the window wait for every device as for a lost stream: `wait_for_devices()`, which `on_stream_lost()` uses too
- The **Routes** menu (`routes_menu`) has **Overview...** (`show_overview()`): `overview.RoutesOverview`, a window that lists the routes by input (`route_groups()`) with the state of each (`route_states()`), and a note (`overview_note()`). Both read the devices the user chose (`route_ends()`, which `chosen_devices()` uses too), so a stand-in or a device waited for shows as the chosen one, `(not listed)`. `update_route_views()` refreshes the overview while it is open and every tab's cable hint (`RoutePanel.cable_hint`, `show_cable_hint()`). It runs at the end of `name_routes()`, of the window's `populate_devices()`, `relist_devices()`, `find_chosen_devices()` and `apply_scene()`, and when a route's device, channel, volume or Enable Effects changes. A new place that changes what a route shows must reach it too
- The cable hint (`cable_hint()`): a cable the route chose that is not listed now (`gone_cable()`, never while PortAudio could not look), else, while devices are listed and none is a cable (`note_cables()`, when the lists are filled), how to get one (`cables.none_found()`), or to tick Show all devices for a cable the filter hides (`cable_hidden`). Status-line messages say nothing of cables; many tests compare them word for word
- The **Scenes** menu (`scenes_menu`, the first menu) saves, loads, renames and deletes scenes (see `scenes.py`). Its Load, Rename and Delete submenus are filled each time it opens (`refresh_scene_menus()`). `current_scene()` takes the chosen devices from `chosen_devices()`, which `save_settings()` uses too, so a stand-in or a device waited for is never what is saved. `load_scene()` reads and checks the whole file first; while audio is active it asks, stops through `stop_and_look()`, and starts again only when every device of the scene was found and every route of it names both devices. `apply_scene()` lays each route's values over the defaults (`NEUTRAL`, `SESSION_DEFAULTS`, without `scenes.LEFT_OUT`), so a setting a file leaves out is reset, not kept from before; it matches devices by identity and remembers one that is not listed in `stand_ins`, as `restore_settings()` does. Nothing loads a scene at startup
- `device_watch` (`DeviceWatcher`) reports devices plugged in or removed. While stopped, `on_devices_changed()` rescans and names what changed (`rescan_devices()`, which names devices as the lists do, and names none plugged in or removed when that look, or the one before it, could not list devices: nothing was listed to compare with). While running it waits for Stop or an audio error (`devices_changed`; both go through `stop_and_look()`, which names what changed). While waiting for a lost device it tries to reconnect at once
- `main()` reads the command line with `parse_args()`. `--smoke` is OpenVChange's only option; everything it does not know is passed on to `QApplication` (Qt's `-style`, `-platform` and so on). It starts the log, builds the app (`make_application()`), then takes the single-copy lock (`take_instance_lock()`, see `instance.py`) before the window reads settings or opens PortAudio, and gives it back in a `finally`, so a window that fails to build leaves no lock file. A second copy prints the message to stderr (`tell_already_running()`), shows it in a message box unless the platform shows nothing (`HEADLESS_PLATFORMS`: the box would wait forever there), and exits with 1. A window that cannot be built is logged with its traceback and said the same way (`tell_cannot_start()`, naming the log file), and `main()` exits with 1: the packaged app has no console, and the excepthook tells nobody before the window exists. `make_application()` sets the Fusion style unless the command line (`-style`) or `QT_STYLE_OVERRIDE` asks for a style Qt has (`asked_style()`, read as Qt reads it), which Qt has then applied already
- `smoke()` (`--smoke`) is the start-up check CI runs: Qt's offscreen platform unless `QT_QPA_PLATFORM` is set, a temporary folder of its own for settings, presets, the log and the lock, and no audio stream. It checks that the lock refuses a second holder (`check_instance_lock()`), builds, shows and runs the window for `SMOKE_MS`, closes it, and builds it again from what it saved (`check_window()`). A problem, an exception, or an error nothing handled (through `UnhandledErrors.report`) makes it print `Smoke check failed: ...` and return 1. Print through `say()`: the packaged app has no console, so `sys.stdout` is `None` there

**`openvchange/route_panel.py`** - One route's tabs
- `RoutePanel`: the Main, Dynamics, and Advanced Settings tabs of one route. Every control acts on the route's own `EffectsChain`, the meters show its own levels, and it has its own `GlobalHotkey`. `preset_controls()` maps each preset key to its control and is the single list that saving, loading, and checking all use. A new setting only needs an entry there
- `DevicePicker`: a device list with the list of the device's channels next to it. Devices are identified by `Device.identity`; `restore()` brings back a saved device and channel
- `apply_devices()` and `apply_stream_settings()` pass what the controls show to the route; the window calls them before each start
- A new panel pushes every control's value to its route once (`push_settings()`), since a control only reports a value that changes
- A row shows a new child widget at once (`row.show()`), because Qt would otherwise do so later and the height of the list is computed right away
- The shortcut field has no clear button of its own: Qt's empties the field without emitting `editingFinished`, so the shortcut stayed registered. **Remove** (`remove_shortcut_button`) takes it away
- The shortcut field is a `widgets.ShortcutEdit`, which records Shift with a digit as that digit (see `hotkey.py`)

**`openvchange/audio.py`** - Audio streaming
- `AudioProcessor`: Qt QObject with callback-based PyAudio streaming
- Holds `routes`. A `Route` is an input device (or one channel of it), its own `EffectsChain` and bypass, and an output device (or one channel of it). Routes are independent: two may share an input or an output. `.effects` is the chain of the first route
- A single route with no channel picked opens one full-duplex stream, as the app always did. Anything else opens one stream per device: input callbacks run the effects of the routes that start there and write each to its `Link`, output callbacks read the links of the routes that end there, sum them, and limit the sum where more than one route arrives
- Routes must not be added, removed, or rewired while streams are open: the audio threads use them without a lock
- A stream whose device goes away (unplugged, changed) stops without a callback or an error. `check_streams()` asks each stream whether it is still active, closes those that are not, takes down the routes on their devices, and reports them through `stream_lost`, once, with the names of the devices (`stream_devices`, parallel to `streams`) and the positions of those routes. The other routes play on. It is not an error: the window waits for the device to come back. The window calls it every `STREAM_CHECK_MS` while audio runs (`MainWindow.stream_watch`)
- Routes are isolated. A route is down (`Route.down`) while audio runs but it does not: its processing failed (`fail()`, `route_failed`) or a device of it stopped responding. Every callback skips a down route, so nothing of it is played, written to a link, or counted as a dropout, and its effects do not run; the other routes on the same streams play on. A route runs only while both of its devices have a stream (`has_stream()`). `resume()` opens the streams the given routes lack (`open_missing()`, a device at a time with `open_device()`, outputs first) at the rate in use, and lets run those that have both (`bring_up()`: a new link before it runs, the old link's gaps folded into the count). A device that fails is closed again and named, and the others stay open. `failed` is a property: audio runs and every route is down. `duplex` says the single route runs on one stream; it is opened again with `open_alone()`
- Dropouts: each callback counts PortAudio's status flags (`DROPOUT_FLAGS`; priming is not one) on the routes it serves, in `Route.dropouts`. The increment is under `_dropout_lock`, since the input and the output of a route run in different threads. `dropouts(route)` adds the gaps of the route's link. Counts start from zero at each start and are kept after stop, which folds the link's gaps in. A start that fails leaves them as they were, so a failed reconnect attempt does not lose them
- `Route.muted`: `run()` still runs the effects and meters the input, then returns silence, so unmuting picks up at once and nothing of a muted route reaches a stream or a link. A bypassed route that is muted is silent too
- `Route.volume` (0.0 to 1.0, set from the GUI thread at any time) is applied by `run()` after the effects and the bypass, through `Route.scale()`, which fades from where the last buffer ended (`applied_volume`) over one buffer and returns the buffer itself at full volume, so a bypassed route stays bit-exact. `start()` sets `applied_volume` to the volume. The panel's **Volume** slider (`volume_slider`, percent, `settings.FULL_VOLUME`) sets it; it is not in `preset_controls()`, so like Mute it is no preset setting. Settings and scenes keep it as `"volume"` (0 to 100, 100 when absent; `settings.is_volume()`)
- `restart_route()` closes and reopens the streams of one route's devices while the others run on, at the sample rate in use (`stream_ends`, parallel to `streams`, records what each was opened for). Only that route's effects, meters and dropouts are reset, and its new `chunk_size` and pitch voices are applied while its input has no stream, the only time that is safe. Every other route on those devices gets a new link (its gaps folded into its count) and is returned. A device of the route without a stream (lost, or a restart that failed) is opened afresh, so this also starts a down route. A device that refuses the rate (`check_reopen()`), or a stream that fails to open or start, is closed again and `AudioStartError` names it; only the routes left without both of their streams are down, every other stream runs on, and the route keeps the dropouts it had counted, as after a failed start
- `stop()` closes every stream even when stopping it fails
- Converts 16-bit PCM to float and back, emits the level meter signal per route, and handles the bypass of each route. `from_pcm()` and `to_pcm()` use the same scale and `to_pcm()` rounds, so a bypassed route is bit-exact through a link too
- A device is opened with one channel when no channel of it is picked, and with all of its channels otherwise, or when it refuses one (`stream_channels()`). PyAudio takes a single channel count per stream, which is why picking a channel rules out the full-duplex stream
- Owns the only `PyAudio` instance (`.pa`). PortAudio scans for devices once, when its first instance is created, and further instances share that scan. Creating a second instance therefore finds nothing new; `refresh_devices()` shuts PortAudio down and starts it again, which is only possible while no stream is open
- PortAudio that cannot be started when the processor is made does not raise: `.pa` is None and `portaudio_problem` says why, so the window still opens. When PortAudio cannot be started again, `refresh_devices()` leaves `.pa` as None, sets `portaudio_problem`, and raises `DeviceScanError` with it (a message for the status line); a refresh that works clears it. Until a later refresh works, `list_devices()` lists nothing and `start()` raises `AudioStartError`. `list_devices()` never raises: it lists nothing when the devices cannot be counted, and leaves out a device PortAudio cannot describe, logging either
- Device indexes change on every refresh. Identify a device by `Device.identity` (name and host API) whenever it has to be found again
- `list_devices()` lists only the WASAPI devices unless asked for all, where there is WASAPI (Windows). Elsewhere (Core Audio, ALSA, JACK) it lists every device
- A start refused for devices with no rate in common names where the system sets rates (`sound_settings()`: the Windows sound settings, Audio MIDI Setup, or the sound settings of the system)

**`openvchange/routing.py`** - Between devices
- `Link`: a queue from the audio thread of one device to that of another. Devices do not share a clock, so it makes up for the drift by handing out one sample more or fewer per read while its usual fill is off, and returns exactly what was written the rest of the time. See its docstring before changing the thresholds: they are sized in bursts, not buffers, because devices deliver in periods of about 10 ms whatever buffer size is asked for
- `Link.gaps` counts the times the audio skipped once it was flowing: a read that ran dry, or audio dropped because nobody read it. Audio dropped before anything was played is not a gap
- `limit`: keeps a mix below full scale and leaves everything under the knee untouched. It is only applied where several routes meet, so a single route sounds as it did
- No Qt, no PyAudio

**`openvchange/cables.py`** - Virtual cables
- `virtual_cable(name)` gives the product of a virtual cable from its device name (VB-Audio's cables, Voicemeeter and Matrix, VAC, Voicemod, BlackHole, Soundflower, Loopback, Background Music, ALSA loopback, null sinks), or None. Drivers give no other sign that a device is virtual. Patterns in `KNOWN` are tried in order, a particular product before its family; MME cuts names at 31 characters, so the VB-Audio cable is also matched by the start of its name
- `tooltip()` says what an end of a cable is for, in an input list and in an output list
- `none_found()` and `get_one()` say how to get a cable on this system, and `bring_back()` how to bring back one that is gone (the ALSA loopback card after a restart, a null sink, a driver that was removed). They read the module's own `sys.platform` when called; tests replace `cables.sys`
- `DevicePicker.fill_devices()` marks a cable with an icon (`cable_icon()`), that tooltip, and its product in `DEVICE_CABLE_ROLE`, never in the item text: messages and tests name a device by what its list shows. `describe_selected()` puts the tooltip of the device shown on the list itself. `MainWindow.log_devices()` names the cables too
- No Qt, no PyAudio

**`openvchange/overview.py`** - The routes overview
- `RoutesOverview`: a non-modal window with a tree, an input per top-level row (`setFirstColumnSpanned`) and its routes under it, with output and state. It only draws what the window gives it (`show_routes()`: `Group`, `RouteRow`, `End`), and marks cables with `route_panel.cable_icon()` and `cables.tooltip()`, as the device lists do. Activating a route row emits `route_chosen` with its position; the window shows that tab. The window draws it again on every change (every `RECONNECT_MS` while a route waits), so `show_routes()` chooses the same route row again by its key (`RouteRow.key`, the `id()` of its panel, so removing another route does not move the choice), or the same input row by position, and keeps the list where it was scrolled

**`openvchange/dsp.py`** - Signal processing
- `EffectsChain`: every effect, working on float32 NumPy arrays
- Must not import Qt or PyAudio (a test enforces this), so it can be tested and reused on its own
- `reset()` clears all history when a stream starts. `reset_effect_states()` is what the bypass calls on every buffer, so it stays cheap: it clears filter and envelope state at once and only marks the delay and pitch lines (`lines_stale`), which `process()` empties (`clear_lines()`) before the next buffer, so re-enabling never plays audio from before the bypass
- While the delay is 0 or the pitch is left alone, each buffer is still written into that effect's line (`write_line()`), so turning it on starts from recent audio, never from what the line held when it was last used. A pitch shift used again places its voices half the line behind the newest sample (`place_pitch_voices()`, as `reset()` does)
- An expander, compressor or de-esser that is switched off goes back to the state of a fresh chain (`_rest_expander()` and the like; the de-esser also drops its band filter), so switching it on again starts afresh
- Needs NumPy and nothing else. Do not add SciPy back for a function or two: it doubles the size of the executable

**`openvchange/filters.py`** - Second-order filters
- Designs from the Audio EQ Cookbook: `lowpass`, `highpass` (Butterworth), `bandpass`, `shelf`
- `Biquad` runs a filter over a stream without a loop over the samples: it splits the feedback into two one-pole stages, each of which is a cumulative sum. See its docstring before changing it
- The state of the two stages depends on the poles, so it cannot simply be kept when the coefficients change: that clicks. `Biquad.set_coefficients()` works it out again from the last two inputs and outputs (`test_a_redesigned_filter_carries_on_as_the_loop_does`)
- The terms of those sums grow as one over the pole magnitude, so long buffers are processed in pieces (`Biquad.piece`). `test_filter_does_not_overflow_on_a_long_buffer` guards this
- Checked against theory (the Butterworth response from its definition) and against a plain loop in `tests/reference_dsp.py`

**`openvchange/frames.py`** - Overlapping frames
- `FrameProcessor`: cuts a stream into overlapping frames, passes the spectrum of each through a function, and adds the results together. `FormantShifter` and `NoiseReducer` are built on it. One frame of delay, and output that does not depend on the size of the buffers fed in. No Qt, no PyAudio

**`openvchange/noise.py`** - Noise reduction
- `NoiseReducer` keeps the noise power per frequency as its quietest (averaged) moment in the last `MEMORY_SECONDS`, times `bias()`, and applies a Wiener gain that never goes below the reduction setting. No Qt, no PyAudio
- The user's buffer length is the frame length, and so the delay. It is no stream setting: it can change while audio runs. The setter only stores the number, and `EffectsChain.apply_noise_reduction()` makes a new reducer in the audio thread when the length differs
- `bias()` was fitted to white noise and depends on how many frames are averaged and looked back over. Measure it again when the overlap, the window or the averaging changes. The averaging is capped at `AVERAGED_SECONDS_MAX`: any slower and long frames turned the voice itself down
- Frames that touch digital silence are not learned from, or the silence would be taken for the noise
- It is first in the chain, before the expander, which would otherwise hide the noise it learns from
- Tests measure it on a synthetic voice in noise of known level (`tests/test_noise.py`)

**`openvchange/formant.py`** - Formant shifting
- `FormantShifter` moves the spectral envelope of each frame by a ratio and leaves the harmonics in place, so the pitch does not change. No Qt, no PyAudio
- Works on overlapping frames of about 21 ms and adds one frame of delay. It is skipped, with no delay, while the formants are to stay where they are
- The envelope comes from the cepstrum. How much of the cepstrum counts as envelope is set per frame from the detected pitch, so that the harmonics themselves are never moved
- In the chain it runs after the pitch shifter. With `formant_preserve`, the ratio first undoes the pitch shift (`EffectsChain.formant_ratio()`)
- Tests measure it on synthetic vowels with known formants (`tests/helpers.py`: `buzz`, `vowel`). Measure harmonic levels as band energy, never as a single spectral peak: vibrato can empty the peak

**`openvchange/widgets.py`** - Widgets that Qt does not provide
- `LevelMeter`: a peak meter on a decibel scale with peak hold and a clip light. Its drawing is tested by rendering it and reading pixels
- `PresetList`: a `QComboBox` that emits `about_to_open` before its popup opens, so the window can read the presets folder again
- `ShortcutEdit`: the shortcut field. A `QKeySequenceEdit` limited to one combination that records Shift with a digit key as that digit (`hotkey.shifted_digit()`), then emits `editingFinished` as Qt does once its one combination is in
- `as_tooltip()`: text for a tooltip that names a route, a device or a file, so that it is shown as written and never read as markup. A label that names one is set to `PlainText`
- `StatusLine`: the window's status line. Plain text, never markup, and `setText()` puts the whole message in the tooltip too, so a long message can be read and the tooltip never shows an earlier one. It also logs each message, once while it is repeated as it stands

**`openvchange/presets.py`** - Preset files
- Reads, checks, and writes presets; no Qt
- `RoutePanel.preset_controls()` maps each preset key to its control and is the single list that saving, loading, and checking all use. A new setting only needs an entry there
- A preset is checked in full before anything is applied. Wrong types refuse the preset; out-of-range numbers are clamped and reported
- `load()` reads at most `LARGEST_FILE` (64 KB) and one byte more, and refuses a larger file as too large to be a preset. Every read goes through it: Load Preset, the library listing, and choosing one of the user's presets, whose file may have grown since the list was read
- Preset keys and their units (slider units, not engine units) are a file format. Do not rename keys or change what a value means: users have presets on disk
- The library: the user's own presets, one file each in `Presets` beside `settings.json`, named after the preset. `library()` reads and checks the whole folder and returns the files it left out, with the reason; nothing in the folder can raise. `library_name()` decides what a preset can be called: a file name Windows allows, and not the name of a built-in preset or Custom (the list's placeholder, `presets.CUSTOM`). Save to My Presets leaves the session settings out, as the built-in presets do; a file that holds nothing else is left out of the library
- In the window the user's presets follow the built-in ones in the list, after a separator (`MainWindow.library_entry()` maps a list index to one). The folder is read again whenever the list opens (`PresetList.about_to_open`), and a preset's file is read again when it is chosen

**`openvchange/scenes.py`** - Scene files
- A whole setup: every route (name, devices by identity with channels, muted, volume, preset values) and `show_all_devices`. No Qt
- One file per scene in `Scenes` beside `settings.json`, with `"version": VERSION`. A newer or unknown version is refused. Scene files are a format: do not rename keys; raise `VERSION` and read the old form when the form changes
- `from_data()` checks a file in full, like `settings.routes()`, and runs each route's preset through `presets.check`; each refusal is a `SceneError` that names the value and the route. The buffer size (`LEFT_OUT`) is never written and is ignored when read; shortcuts are not part of a scene
- The folder functions (`listing()`, `scene_name()`, `scene_file()`, `save()`, `rename()`, `remove()`) behave as those of the preset library, and share its `name_key()` (which names are one: case, surrounding spaces and the Unicode form of an accent do not count, since macOS takes both forms for one file) and `is_regular_file()` (a file the system will not describe counts as there, so nothing replaces it unasked). Never compare names with `casefold()` alone

**`openvchange/builtin_presets.py`** - Presets that come with the app
- `BUILT_IN` maps names to complete presets, defined with `preset(...)` as changes to `NEUTRAL`
- A built-in preset sets every effect and none of the session settings (master switch, buffer size, pitch voices)
- The list in the window is never set directly: `show_matching_builtin_preset()` runs whenever a control changes and shows the preset the controls match, built-in or the user's own, or Custom. The preset shown stays shown while it matches, and session settings never count in the match. The only exception is `refresh_library()`, which keeps the user's preset shown when it rebuilds the list
- Tests check that every preset fits the controls and leaves headroom on a voice at a normal level. They cannot check how a preset sounds

**`openvchange/hotkey.py`** - System-wide shortcut (Windows only)
- `GlobalHotkey` registers one shortcut with `RegisterHotKey` for the GUI thread and hears about presses through a native event filter. No window handle is involved. Each instance takes an id of its own (`HOTKEY_ID` and up, given back on `close()`), so every route can have a shortcut
- `set_sequence()` gives the old shortcut back before it registers the new one. If the new one is refused it takes the old one back; if that is refused too, the error says no shortcut is in use, and `sequence` is empty
- No shortcut is set by default: Ctrl+Alt plus a letter types a character on many keyboard layouts, and any default could clash with another application
- Qt records the character a key types, so Shift with a digit key comes out as a symbol (Ctrl+Shift+1 as Ctrl+! on a US layout), which cannot be registered. `shifted_digit()` gives the digit instead, from Windows' code for the key (`QKeyEvent.nativeVirtualKey()`, `VK_0` to `VK_9`), which does not depend on the layout. `widgets.ShortcutEdit` uses it where those codes are Windows' (`windows_keys`) and leaves every other press to Qt
- Tests replace the backend with a fake (`tests/conftest.py`). Presses are tested by posting the real `WM_HOTKEY` message to the thread. Never simulate key presses in a test: they would go to whatever has the focus on the machine running the tests. A press in the shortcut field is tested by sending a `QKeyEvent` to the widget with `QApplication.sendEvent`, which reaches nothing else, and with `ShortcutEdit.windows_keys` set

**`openvchange/devicewatch.py`** - Devices plugged in or removed (Windows only)
- `DeviceWatcher` listens for `WM_DEVICECHANGE` through a native event filter, as `hotkey.py` does. It emits `changed` once Windows has been quiet for `SETTLE_MS`: one device sends several messages, and its audio endpoints appear a little after the first
- PortAudio only finds new devices when it is restarted, which is why the window only rescans while no stream is open
- Tests post the real message to the thread, as the shortcut tests do, and drive the debounce through `notice()`

**`openvchange/logs.py`** - The log file
- `start()` writes INFO and above to `openvchange.log` beside `settings.json`. The handler sits on the **root** logger, because in the executable (and with `python -m`) the entry script runs as `__main__`, outside the package. `stop()` removes it again
- `LogFile`: a `RotatingFileHandler` capped at `MAX_BYTES`, with `BACKUPS` older files. When the file cannot be renamed (another program has it open), it keeps writing and tries again once the file has grown by a tenth of the cap, instead of dropping messages
- A folder that cannot be written raises `LogError`; `main()` then runs without a log, and the Open Log Folder button says why. The log must never be needed for the app to run
- `UnhandledErrors` logs every exception nothing caught: `sys.excepthook` (which is where Qt sends one raised in a slot) and `threading.excepthook`. Main-thread ones go on to `report` (`MainWindow.report_unhandled()`). The previous hooks still run while `sys.stderr` exists
- Only `main()` starts the log. Tests never do, except `tests/test_logs.py`, which stops it after each test and puts the excepthooks back by hand (not with monkeypatch: pytest has a thread hook of its own around each test)
- What reaches the log: every status-line message (`StatusLine.setText()`, once when repeated), the startup line and the device list (`MainWindow.log_devices()`, also at each rescan), audio start and stop with the rate and devices (`AudioProcessor.start()`/`stop()`), device changes, each reconnect attempt, and every warning and exception logged elsewhere

**`openvchange/instance.py`** - One copy at a time
- `InstanceLock` holds a `QLockFile`, `openvchange.lock` beside `settings.json`, for the whole session. A second copy gets `AlreadyRunning`, whose message is for the user and names the holder's process where the file does. A lock that cannot be made raises `LockError`; the app then runs without the guard, as it runs without a log
- The stale time is 0, because the lock is held for hours: the age of the file says nothing. Qt takes over a file whose process is gone or belongs to another program (on Linux and macOS also one written before the last boot; Windows gives Qt no boot id). It never takes over a file that names no process (`holder()` is None, as after a power cut). On Windows it also never takes over one whose process number went, after a restart, to another process of the same program (python.exe from source). So whenever Qt refuses, `acquire()` tries `removeStaleLockFile()`. That fails while a running copy keeps the file open: on Windows Qt opens it without delete sharing, elsewhere it holds a `flock`. So only a file left behind goes
- Tests take the lock twice in the test process for a second copy, and use another Python process (`tests/test_instance.py`) for a copy that runs and for one that crashed (`os._exit`, which leaves the file behind). A reused process number is tested with a lock file Qt wrote for the test process, copied where nobody holds it

**`openvchange/resources.py`** and **`openvchange/assets/`** - Files that ship with the app
- The icon is drawn by `scripts/make_icon.py`; the files in `assets/` are its output and are committed. A test fails if they no longer match the drawing. It compares premultiplied channels within `ICON_TOLERANCE` (3 levels), because Qt on macOS rounds some pixels of the same drawing differently from Qt on Windows
- Look files up through `resources.py`, never relative to `__main__.py`: in the executable the entry script is not inside the package, so its folder is a different one
- Anything added to `assets/` is packed into the executable by the spec

**`openvchange/settings.py`** - What is remembered between launches
- The routes (devices by identity, with their channels), each with its name, its settings, its shortcut, its volume and whether it is muted, the tab that was shown, the device filter, and the folder the preset file dialogs used last, as `settings.json` in the per-user configuration folder (`%APPDATA%\OpenVChange` on Windows)
- The effect settings inside it have the same form as a preset and go through the same checks. `settings.routes()` checks the form of the rest: there are at most `MOST_ROUTES` routes (scenes use the same limit), the channels are counts, and the name and the shortcut of each route (`effects_shortcut` in a file from before routes) are text or absent, and its preset (`preset` in a file from before routes) is a JSON object or absent, never null, and its `muted` is true or false, or absent for not muted, and its `volume` is a whole number from 0 to `FULL_VOLUME`, or absent for full volume (`is_volume()`). A device that is not text is let through and counts as not found. Each refusal is `DamagedSettings`, whose message names the key and the route (`the file is damaged: the "shortcut" of route 2 is not text`); `restore_settings()` checks `show_all_devices` the same way. In a file with routes, a value that the preset checks refuse is named by its route too (`route 2: 'gain' must be a whole number, ...`). A saved shortcut that cannot be used at launch (another application holds it, Qt cannot read it, or it needs Windows) is mentioned in the status line and not set, but kept (`RoutePanel.kept_shortcut`, `keep_shortcut()`): `save_settings()` writes it again (`saved_shortcut()`), so it is tried at the next start, until the route's shortcut is set or **Remove** (enabled for it) forgets it. One that another route of the window already uses or keeps is not kept (`shortcut_kept_by()`): it would clash at every start. For the same reason a kept one that another route has come to use since is not saved again (`shortcut_to_save()`)
- Files from before there were routes have `input_device`, `output_device`, `effects_shortcut`, and `preset` only, and load as one route. Those four are still written, for the first route, so that an older version can read a newer file
- Saved when the window closes, restored after the device lists are filled. A damaged file is reported in the status line and never prevents startup
- Also saved when Windows asks whether it may sign out or shut down (`QGuiApplication.commitDataRequest`, `MainWindow.on_session_ending()`): once the session has ended, Qt only posts the quit that would close the window, and the process may be stopped before the close event comes. The window disconnects in `closeEvent()`
- `settings.save()`, `scenes.write()` and `presets.save()` write a `.part` file through `presets.write_through()`, which returns only once it is on the disk (`os.fsync`), then move it into place. Without the wait the move can reach the disk first, and a power cut leaves an empty file in place of the old one
- Read as a preset file is: UTF-8 with or without a byte-order mark, or UTF-16 with one (`presets.decode`). A file larger than `settings.LARGEST_FILE` (1 MB) is damaged and is not read whole
- A file that was read but cannot be used (`DamagedSettings`, or a `PresetError` from a route's preset) is renamed `settings.json.bad` (`set_aside()`), so the save at close does not write over it. A file that cannot be read at all (locked, no permission) is left where it is. Whenever the file is left in place (it could not be read, or could not be renamed), nothing is saved at close (`MainWindow.save_on_close`), and the status line says so
- Tests redirect `settings.default_path` to a temporary folder (`tests/conftest.py`), so they never read or write real settings

## Audio Processing Pipeline

Signal flow of a route (in order):
1. Input capture → int16 to float32 normalization
2. Noise reduction (Wiener filter on overlapping frames, buffer length 10-80 ms)
3. Expander/Gate (peak detector, gain smoothed in dB)
4. High-Pass Filter (Butterworth, 20-500 Hz)
5. Low-Pass Filter (Butterworth, 1000-20000 Hz)
6. Bass Shelf Filter (250 Hz, slider ±128 dB)
7. Treble Shelf Filter (4000 Hz, slider ±128 dB; left out, like the low-pass, unless 4 kHz is more than 100 Hz below half the sample rate, so at 8000 Hz)
8. De-esser (split-band, 5-8 kHz)
9. Compressor (follower in the dB domain)
10. Pitch Shift (delay line with Hann-crossfaded voices, ±12 semitones)
11. Formant Shift (spectral envelope warping, ±12 semitones)
12. Delay (0-10 s)
13. Gain (slider ±100 dB, smoothed)
14. Soft clipping (tanh) → float32 to int16 output

With more than one stream, step 14 ends at the link of the route instead, and each output stream then sums the routes that end there, limits the sum if there is more than one, and converts to int16.

The slider ranges are wider than is useful for most voices, and users have presets that rely on that. Do not narrow them.

## Technical Specs

- Sample Rate: negotiated at each start. The first of 48000, 44100, 96000, 32000, 22050, 16000 Hz that every device in use supports, then the rate each device is set to (WASAPI in shared mode takes only that one). With none in common, start fails with `AudioStartError` naming each device's rate, or, when a device refuses even its own rate (held by another program, gone), naming that device with PortAudio's reason (`refusal()`). All streams run at that one rate
- Buffer Size: 128 to 4096 samples, 1024 by default, per route. A device that several routes use is opened with the largest of their buffer sizes
- Audio Format: 16-bit PCM. Routes are mono; a stream has more channels only to pick one of them
- Delay added by a link: two bursts at most, where a burst is the buffer size or 10 ms, whichever is longer
- Filter Design: second-order, from the Audio EQ Cookbook. Butterworth for high-pass and low-pass
- Processing time: about 1 ms per 1024-sample buffer at 48 kHz with everything on (`scripts/benchmark.py`)

## Key Implementation Details

- A route's "Enable Effects" checkbox sets its `effects_enabled`; when off, `AudioProcessor.run()` returns the input untouched (after emitting the level meter signal) and calls `reset_effect_states()` so re-enabling starts clean
- The delay line holds `DELAY_MAX_MS` at the chain's sample rate (`dsp.delay_buffer_size()`); `set_sample_rate()` resizes it when the rate changes
- `EffectsChain.filtered()` keeps each filter with the settings it was designed for, and designs it again only when those or the sample rate change. A filter that is switched off is dropped, so that it starts afresh
- The audio callback has one buffer's worth of time per buffer (21 ms at 1024 samples and 48 kHz). Avoid per-sample Python loops over NumPy arrays in `dsp.py`; they are what made the engine miss that budget
- Pitch shift uses a circular buffer with overlapping read pointers (4 by default) and a crossfade between them. Read positions advance by repeated addition; the vectorised code reproduces that with `np.add.accumulate`, cut where a voice wraps, in pieces that end where a voice restarts its fade
- A pitch voice starts each grain where the audio is most like what the voice that started last reads next (`_pitch_restart_position()`), within one cycle of `PITCH_ALIGN_LOWEST_HZ` around half the line back. Without that the voices cancel each other out and the rhythm of the grains (94 Hz at 48 kHz with 4 voices) replaces the pitch, worst on a low voice. Pieces end where a voice restarts, so the search never depends on the buffer size
- Dynamics processors measure level with a follower (`dsp.follow`), never from single samples: a waveform crosses zero twice per cycle, so per-sample level detection turns down signals that are well above the threshold
- De-esser: split-band. It subtracts part of a band-passed copy of the signal (`DEESSER_CENTER_HZ`, `DEESSER_Q`), so everything outside the band passes unchanged. The band filter must stay second order: its phase then never turns by more than a quarter cycle, which is what guarantees the subtraction cannot boost
- Expander: attack is how fast the gate opens, release how fast it closes. Its gain is smoothed in dB and bottoms out at `EXPANDER_FLOOR_DB`
- The engine emits `levels_changed` with a `Levels` object per route about 30 times per second of audio, whatever the buffer size, keeping the highest peak in between. `Levels.route` says which route; the window passes it to that route's panel. It is emitted from the audio thread; Qt queues it to the GUI thread
- `LevelMeter` (`widgets.py`) is told how much audio each update covers and keeps time by that, not by the wall clock, so its behaviour can be tested exactly
- The output clip light means the signal reached the soft clipper at or above full scale (`EffectsChain.peak_before_clipping`). The output itself never reaches full scale, because `tanh` does not
- PyAudio callbacks run in separate threads, one per stream; use Qt signals to communicate with GUI
- Buffer size and pitch voice count are stream settings of each route: the engine reads them while processing, so `RoutePanel.apply_stream_settings()` only passes them on while the streams are stopped. Their controls are locked while audio runs (`set_locked()`), so while running only a preset that holds them or Reset to Defaults changes them; `MainWindow.restart_route()` passes what the controls show to `AudioProcessor.restart_route()`, which is the one way to apply them to a route without a full start
- The callback must never raise and must never return the input on failure: for a voice changer, leaking the unprocessed voice is worse than silence. On an error it returns silence for that route and emits `route_failed`; the route is down from then on and the other routes play on, until Restart Route or the next start. Only an error that concerns a whole device (reading its input, mixing its output) takes down every route on it. The window stops the streams only when no route runs any more
- `AudioProcessor.start()` raises `AudioStartError` with a message fit for the status line. The packaged app has no console, so `print` reaches nobody; use `logging` for detail (it reaches `openvchange.log`, see `logs.py`) and the status line for the user
- Every route's Advanced Settings tab has **Open Log Folder** beside the version label (`RoutePanel.open_log_button`, `open_log_requested`, `show_log()`); the window opens the folder (`MainWindow.on_open_log_folder()`)
