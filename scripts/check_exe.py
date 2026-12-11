"""Check a built OpenVChange executable: that it is there, carries its version, and starts.

    poetry run pyinstaller --noconfirm openvchange.spec
    poetry run python scripts/check_exe.py
    poetry run python scripts/check_exe.py path/to/OpenVChange-0.2.0.exe --timeout 120

With no path it checks dist/OpenVChange-<version>.exe, the file the spec builds for
the version in pyproject.toml. It checks that:

- the file is there;
- Windows reads the name and version it was built for (Properties > Details);
- started, it shows its main window within the timeout, and is still running a few
  seconds later.

The app's --smoke option starts and quits on its own, but on Qt's offscreen platform,
which shows no window. This check starts it as a user would instead, waits for a window
with the main window's title, then ends it. A one-file build unpacks itself first,
which takes a few seconds.

The app is started with its settings folder (APPDATA) in a new temporary folder, so it
starts with its defaults and never reads or writes the settings or presets of whoever
runs the check. It opens no audio stream until Start is pressed. Its temp folder (TEMP
and TMP) is in there too: a one-file build unpacks itself there and removes that copy
only when it exits on its own, which an app ended by the check never does. The check
removes the whole folder afterwards.

Windows only, and it needs a desktop to show the window on: a signed-in session, as on
the GitHub Windows runners. It exits with 1, saying why, when a check fails.
"""

from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: see the note in openvchange.spec
    import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent

APP_NAME = "OpenVChange"

# The title of MainWindow. tests/test_check_exe_script.py fails if the two part.
WINDOW_TITLE = "OpenVChange - Virtual Audio Router"

# The version details read from the executable.
VERSION_FIELDS = ("ProductName", "ProductVersion", "FileVersion", "OriginalFilename", "FileDescription")

# How long the window must stay up once it is shown, in seconds.
SETTLE_SECONDS = 3.0

# How often the desktop is looked at while waiting, in seconds.
POLL_SECONDS = 0.5

# How many times the check's folder is removed before it gives up, POLL_SECONDS apart.
REMOVE_TRIES = 10


def project_version(root: Path = ROOT) -> str:
    """The version in pyproject.toml, which the spec builds the executable for."""
    with open(root / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["tool"]["poetry"]["version"]


def default_exe(root: Path = ROOT) -> Path:
    """The file `pyinstaller openvchange.spec` writes."""
    return root / "dist" / f"{APP_NAME}-{project_version(root)}.exe"


# --- version details -----------------------------------------------------------------


def version_strings(path: Path) -> dict[str, str]:
    """The details Windows shows for a file under Properties > Details, by name.

    Empty when the file has none. Windows only.
    """
    import ctypes
    from ctypes import wintypes

    version = ctypes.WinDLL("version", use_last_error=True)  # type: ignore[attr-defined]
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    version.GetFileVersionInfoW.restype = wintypes.BOOL
    version.VerQueryValueW.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    ]
    version.VerQueryValueW.restype = wintypes.BOOL

    size = version.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return {}
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(path), 0, size, data):
        return {}

    pointer = ctypes.c_void_p()
    length = wintypes.UINT()

    def query(name: str) -> bool:
        return bool(version.VerQueryValueW(data, name, ctypes.byref(pointer), ctypes.byref(length)))

    # The strings are kept in a table per language and code page; the first one listed
    # is the one Windows shows.
    if not query("\\VarFileInfo\\Translation") or length.value < 4:
        return {}
    language, codepage = ctypes.cast(pointer, ctypes.POINTER(wintypes.WORD * 2)).contents
    table = f"\\StringFileInfo\\{language:04X}{codepage:04X}\\"

    strings = {}
    for name in VERSION_FIELDS:
        # For a string, the length is in characters and counts the closing null.
        if query(table + name) and length.value:
            strings[name] = ctypes.wstring_at(pointer.value, length.value).rstrip("\0")
    return strings


def version_problems(strings: dict[str, str], version: str) -> list[str]:
    """What is wrong with the version details of an executable built for `version`."""
    if not strings:
        return ["It carries no version information, so Windows shows no details for it."]
    expected = {
        "ProductName": APP_NAME,
        "ProductVersion": version,
        "FileVersion": version,
        "OriginalFilename": f"{APP_NAME}-{version}.exe",
    }
    problems = []
    for name, value in expected.items():
        found = strings.get(name)
        if found is None:
            problems.append(f"It has no {name}.")
        elif found != value:
            problems.append(f"Its {name} is {found!r}, not {value!r}.")
    return problems


# --- starting it -----------------------------------------------------------------------


def window_titles() -> set[str]:
    """The titles of the windows shown on the desktop. Windows only."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int

    titles: set[str] = set()

    def collect(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buffer = ctypes.create_unicode_buffer(length + 1)
                if user32.GetWindowTextW(hwnd, buffer, length + 1):
                    titles.add(buffer.value)
        return True

    user32.EnumWindows(enum_proc(collect), 0)
    return titles


def end(process: subprocess.Popen) -> None:
    """End a program the check started, and everything it started."""
    if process.poll() is None:
        # /T ends the app too: a one-file build runs it in a child process of its own.
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def remove(folder: Path) -> None:
    """Remove the check's folder, and say so if it cannot.

    The files of a program ended by force can stay locked for a moment after it has
    gone, so it tries again for a few seconds. A folder left behind says nothing about
    the executable, so it is not a failed check.
    """
    for _ in range(REMOVE_TRIES):
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(POLL_SECONDS)
    print(f"Could not remove {folder}; delete it by hand.", file=sys.stderr)


def wait_for_window(process: subprocess.Popen, title: str, timeout: float, before: set[str]) -> str | None:
    """Why the program did not show a window titled `title` and keep it up, or None if it did."""
    deadline = time.monotonic() + timeout
    while title not in window_titles():
        code = process.poll()
        if code is not None:
            return f"It exited with code {code} without showing its window."
        if time.monotonic() >= deadline:
            # An error dialog (PyInstaller's, or Qt's when a plugin is missing) shows up here.
            opened = sorted(window_titles() - before)
            seen = f" Windows that opened meanwhile: {', '.join(repr(t) for t in opened)}." if opened else ""
            return f'It showed no window titled "{title}" within {timeout:g} seconds.{seen}'
        time.sleep(POLL_SECONDS)

    time.sleep(SETTLE_SECONDS)
    code = process.poll()
    if code is not None:
        return f"It showed its window, then exited with code {code}."
    if title not in window_titles():
        return "It showed its window, which then closed."
    return None


def start_and_wait(
    command: list[str], title: str = WINDOW_TITLE, timeout: float = 60.0
) -> tuple[str | None, subprocess.Popen | None]:
    """Start a program, wait for its window, and end it.

    Returns why it failed (None if it did not) and the process, which has ended by then.
    The process is None when the check refused to start it.
    """
    before = window_titles()
    if title in before:
        return (
            (
                f'A window titled "{title}" is already open, so the check could not tell it from'
                " the one it starts. Close it first."
            ),
            None,
        )

    folder = Path(tempfile.mkdtemp(prefix="openvchange-check-"))
    try:
        appdata = folder / "AppData"
        temp = folder / "Temp"
        appdata.mkdir()
        temp.mkdir()
        # Qt's offscreen platform, which the tests select, shows no window to look for.
        env = {name: value for name, value in os.environ.items() if name.upper() != "QT_QPA_PLATFORM"}
        # A settings folder of its own: defaults, and nothing of the user's read or written.
        env["APPDATA"] = str(appdata)
        # A one-file build unpacks itself into a folder under the temp folder and removes
        # it only when it exits on its own. Ended by force, it would leave a copy of the
        # app in the user's temp folder on every run; here it goes with the rest.
        env["TEMP"] = env["TMP"] = str(temp)
        process = subprocess.Popen(command, env=env)
        try:
            return wait_for_window(process, title, timeout, before), process
        finally:
            end(process)
    finally:
        remove(folder)


# --- command line ------------------------------------------------------------------------


def check(exe: Path, version: str, timeout: float) -> list[str]:
    """Everything wrong with the executable at `exe`, built for `version`."""
    if not exe.is_file():
        return [f"{exe} is not there. Build it first: poetry run pyinstaller --noconfirm openvchange.spec"]
    if sys.platform != "win32":
        return ["The executable can only be checked on Windows."]
    problems = version_problems(version_strings(exe), version)
    problem, _ = start_and_wait([str(exe)], WINDOW_TITLE, timeout)
    if problem:
        problems.append(problem)
    return problems


def seconds(text: str) -> float:
    """An option that is a number of seconds above zero."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a number") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"{text} is not a number of seconds above zero")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "exe", nargs="?", type=Path, help="the executable (default: dist/OpenVChange-<version>.exe)"
    )
    parser.add_argument(
        "--timeout", type=seconds, default=60.0, help="seconds to wait for the window (default 60)"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    version = project_version()
    exe = args.exe or default_exe()

    print(f"Checking {exe}")
    if exe.is_file():
        print(f"Size: {exe.stat().st_size / 1024 / 1024:.1f} MB")

    problems = check(exe, version, args.timeout)
    # On GitHub, an error line is shown on the run's summary.
    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else "FAILED: "
    for problem in problems:
        print(f"{prefix}{problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"{exe.name} carries version {version}, and started and showed its window.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
