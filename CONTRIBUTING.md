# Contributing to OpenVChange

Thank you for helping. This file says how to set up the project, which checks a change has to pass, and the few rules that keep the app and its users' files safe. How each module works is described in [CLAUDE.md](CLAUDE.md); read the section for the module you change before you change it.

## Setting up

OpenVChange is meant for Windows, macOS and Linux. Today it is built and tried on Windows only:

- Releases are a Windows executable, and CI runs the Python checks on Windows and Linux.
- The keyboard shortcuts and finding devices that are plugged in or removed without pressing **Refresh** work only on Windows.
- macOS and Linux are untested. The app is meant to run from source there, and its device lists show every audio system, since there is no WASAPI. The tests that need Windows are skipped there. PyAudio has ready-made wheels only for Windows, so on macOS and Linux `poetry install` compiles it, which needs a C compiler and PortAudio's headers (`brew install portaudio` on macOS, `portaudio19-dev` on Debian and Ubuntu).

Keep code that only works on Windows behind a `sys.platform` check, as `hotkey.py`, `devicewatch.py` and `settings.py` do, so the rest of the app still runs elsewhere.

You need:

- **Python 3.10 to 3.14.** Use 3.12 if you can: releases are built with it. The locked NumPy (1.26) has no ready-made wheels for 3.13 and later, so there it is compiled from source, which needs a C compiler and takes several minutes.
- **Poetry 2** (`python -m pip install "poetry>=2,<3"`, as CI does).
- **Node 22.11 or later 22.x, 24, or 26 and newer** (the `engines` of `package.json`), only for the release tooling. The app has no JavaScript.

```bash
git clone https://github.com/gamma2653/OpenVChange.git
cd OpenVChange
poetry install --with dev
poetry run openvchange
```

`npm install` is only needed to write a changeset with `npm run changeset` (see [Changesets and versions](#changesets-and-versions)). `npm test` needs nothing installed.

## The checks

CI runs on your own computer, not on GitHub. Commit, then run `./scripts/ci.ps1`. When every job passes, it signs the commit: it adds the line `CI-Passed: <hash>` to the message, where the hash is the id of the commit's tree. A commit that was already pushed gets an empty signed commit on top instead. `./scripts/ci.ps1 -Verify` checks the line. It needs PowerShell 7 and Docker, and uv for the Windows jobs.

It runs these (the jobs are in `ci.json`): the first three on Python 3.10 and 3.12, `npm test` on Node 24, all on Linux in Docker and directly on Windows. One at a time:

```bash
poetry run ruff check .          # lint
poetry run pytest                # the tests
poetry run openvchange --smoke   # start the app without a display, check it, and close it
npm test                         # the tests of the release scripts
```

- **Python 3.10** is the oldest version `pyproject.toml` allows. Code that needs a newer one (`tomllib` without the `tomli` fallback, `except*`, `typing.Self`) fails there first.
- **Lint** is `ruff check` with the settings in `pyproject.toml`, which keep Ruff's default rules: errors such as unused imports, undefined names and invalid syntax. Line length and formatting are not checked. Keep lines to 120 characters (the `line-length` there), follow the style of the file you change, and do not reformat code your change does not touch.
- **The smoke check** works in a temporary folder of its own and opens no audio stream, so it can run while the app is open.
- **The `package` job** builds the executable and checks that it starts. To check a build yourself: `poetry run pyinstaller openvchange.spec`, then `poetry run python scripts/check_exe.py`.

## Writing tests

Tests live in `tests/` and run without a display. A change in behaviour comes with a test that fails without it.

- **No real audio device, ever.** `tests/conftest.py` replaces `pyaudio.PyAudio` with `tests/fakes.py` for every test. Never open a real stream from a test: it would route the microphone to the speakers. A fake stream is driven by hand: `feed()` pushes a buffer into a stream that captures, `pull()` asks an output stream for its next buffer.
- **No key presses.** A simulated key press goes to whatever has the focus on the machine. Shortcuts are tested through a fake backend and by posting the real `WM_HOTKEY` message to the thread; a key press in a widget is sent to that widget alone with `QApplication.sendEvent`.
- **No real settings.** Every test reads and writes settings in a temporary folder (`settings_path` in `tests/conftest.py`). The log is only started by `tests/test_logs.py`.
- **Windows-only tests** are skipped elsewhere (`windows_only` in `tests/test_hotkey.py`, `tests/test_device_watch.py` and `tests/test_check_exe_script.py`, and the test of the Windows settings location in `tests/test_settings.py`). `test_windows_accepts_and_releases_a_real_shortcut` registers a real shortcut (Ctrl+Alt+Shift+F24) for a moment, and is skipped where the `CI` environment variable is set.
- **Effects** are tested by feeding synthetic signals through the engine and measuring the result (`tests/helpers.py`). The fast code in `dsp.py` and `filters.py` must match the plain sample-by-sample code in `tests/reference_dsp.py`. When you change how an effect sounds on purpose, change its reference too.
- **Timing tests** (`tests/test_performance.py`) are loose on purpose: they catch a loop over every sample, not a slow machine. Do not tighten them.
- **Scripts** in `scripts/` have tests too. The Python ones are loaded from their file by pytest; the Node ones are tested with Node's own runner in `tests/node/`. Each test copies the script into a new temporary folder with files of the test's own and runs it there (`tests/node/sandbox.mjs`), never against the real `package.json` or `CHANGELOG.md`.

## What must not break

Users have files on disk and habits that depend on these. A change that needs to break one is a decision for the maintainer: ask in an issue first.

- **File formats.** Preset keys and their units, the keys of scene files, and the keys of `settings.json` are read back by every later version. Do not rename a key or change what a value means. A scene file has a `version`: raise it and still read the old form when the form changes. `settings.json` still writes the keys of the version before routes, so an older version can read it.
- **Slider ranges.** They are wider than most voices need, and presets rely on that. Do not narrow them.
- **The signal processing stays apart.** `dsp.py`, `filters.py`, `formant.py` and `routing.py` must not import Qt or PyAudio (`tests/test_dsp_module.py` checks `dsp.py`, which loads `filters.py` and `formant.py`, and `tests/test_routing.py` checks `routing.py`). They need NumPy and nothing else; do not add SciPy for a function or two, it doubles the size of the executable (`tests/test_filters.py` fails if it is loaded).
- **The audio callback never raises,** and never returns the unprocessed input on failure: for a voice changer, leaking the real voice is worse than silence. Avoid loops over single samples there; a buffer has about 21 ms.
- **Tell the user through the status line, and log the detail.** The packaged app has no console, so `print` reaches nobody. Use `logging` (it reaches `openvchange.log`).
- **Files that ship with the app** are looked up through `openvchange/resources.py`, never relative to `__main__.py`. The icon is drawn by `scripts/make_icon.py`; run it again after changing the drawing, and commit what it writes.
- **A new effect setting** needs an entry in `RoutePanel.preset_controls()`: saving, loading and checking presets all use that one list.

## Changesets and versions

Releases are made with [Changesets](https://changesets.dev). A change a user would notice comes with a changeset: a Markdown file in `.changeset/`, made with `npm run changeset` or written by hand:

```markdown
---
"openvchange": patch
---

Moving the pitch slider while audio runs no longer crackles when it crosses zero.
```

- Use `patch` for a fix, `minor` for something new, `major` for a change that breaks something users rely on.
- Write the summary for users, as the entries in `CHANGELOG.md` are: what they will notice, not which function changed.
- A change users cannot notice (tests, CI, notes like this file) needs no changeset.
- Never edit the version in `package.json`, `pyproject.toml` or `openvchange/__init__.py` by hand. Merging the **Version OpenVChange** pull request that the Release workflow opens sets it everywhere, and a test fails if they differ.

## Packaging

The executable is built from `openvchange.spec`. Anything added to `openvchange/assets/` is packed into it.

## Pull requests

- One subject per pull request. Keep refactors and reformatting out of a fix.
- Say what changed and why, and how you checked it. For a change to sound or devices, say which system and what hardware you tried it on: the tests cannot hear.
- When you change behaviour that `CLAUDE.md` or `README.md` describes, change the description in the same pull request.
- CI has to pass before a pull request is merged: `./scripts/ci.ps1 -Verify` says whether its last commit is signed. If you cannot run it (it needs Windows), say so and the maintainer will.

## Reporting a bug

Use the **Bug report** form on the [Issues](https://github.com/gamma2653/OpenVChange/issues/new/choose) page. Say which system you use: macOS and Linux are untested, so a report from them is especially useful. The most useful thing to attach is the log, `openvchange.log` in the `OpenVChange` settings folder. **Open Log Folder**, at the foot of **Advanced Settings**, opens that folder. It is:

- `%APPDATA%\OpenVChange` on Windows;
- `~/Library/Application Support/OpenVChange` on macOS;
- `$XDG_CONFIG_HOME/OpenVChange` on Linux, which is usually `~/.config/OpenVChange`.

Read the log before you share it: it names your devices, your routes and your preset files.
