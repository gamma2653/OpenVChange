"""scripts/check_exe.py: the checks it runs on a built executable."""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

import openvchange
from openvchange.__main__ import MainWindow

ROOT = Path(__file__).resolve().parent.parent

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="reads Windows version details and windows")

# A title no window has, for programs that are not meant to show one.
NO_SUCH_WINDOW = "OpenVChange check_exe test: a window nobody opens"


@pytest.fixture(scope="module")
def check_exe():
    # A script, not a module of the package, so it is loaded from its file.
    spec = importlib.util.spec_from_file_location("check_exe", ROOT / "scripts" / "check_exe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def details(version="1.2.3"):
    """Version details as the spec writes them for `version`."""
    return {
        "ProductName": "OpenVChange",
        "ProductVersion": version,
        "FileVersion": version,
        "OriginalFilename": f"OpenVChange-{version}.exe",
        "FileDescription": "OpenVChange - virtual audio router and voice changer",
    }


# --- what it checks --------------------------------------------------------------------


def test_it_checks_the_file_the_spec_builds(check_exe):
    assert check_exe.default_exe() == ROOT / "dist" / f"OpenVChange-{openvchange.__version__}.exe"
    spec_text = (ROOT / "openvchange.spec").read_text(encoding="utf-8")
    assert f'APP_NAME = "{check_exe.APP_NAME}"' in spec_text
    assert 'name=f"{APP_NAME}-{VERSION}"' in spec_text
    assert 'StringStruct("OriginalFilename", f"{APP_NAME}-{VERSION}.exe")' in spec_text


def test_it_looks_for_the_title_the_main_window_has(qapp, check_exe):
    # The check finds the app by this title. Renaming the window means changing both.
    window = MainWindow()
    assert window.windowTitle() == check_exe.WINDOW_TITLE
    window.close()


def test_version_details_that_match_pass(check_exe):
    assert check_exe.version_problems(details(), "1.2.3") == []


def test_an_executable_without_version_details_is_reported(check_exe):
    problems = check_exe.version_problems({}, "1.2.3")
    assert len(problems) == 1
    assert "no version information" in problems[0]


def test_each_version_detail_that_differs_is_named(check_exe):
    found = details("1.2.2")
    del found["ProductName"]
    assert check_exe.version_problems(found, "1.2.3") == [
        "It has no ProductName.",
        "Its ProductVersion is '1.2.2', not '1.2.3'.",
        "Its FileVersion is '1.2.2', not '1.2.3'.",
        "Its OriginalFilename is 'OpenVChange-1.2.2.exe', not 'OpenVChange-1.2.3.exe'.",
    ]


# --- command line ------------------------------------------------------------------------


def test_the_defaults(check_exe):
    args = check_exe.parse_args([])
    assert (args.exe, args.timeout) == (None, 60.0)


@pytest.mark.parametrize("value", ["0", "-1", "abc", "nan", "inf"])
def test_a_timeout_that_is_not_a_number_of_seconds_is_refused(check_exe, capsys, value):
    with pytest.raises(SystemExit) as refused:
        check_exe.parse_args(["--timeout", value])
    assert refused.value.code == 2
    assert "argument --timeout" in capsys.readouterr().err


def test_a_missing_executable_is_reported(check_exe, tmp_path, capsys):
    assert check_exe.main([str(tmp_path / "OpenVChange-0.0.0.exe")]) == 1
    assert "is not there" in capsys.readouterr().err


# --- on Windows ------------------------------------------------------------------------


@windows_only
def test_it_reads_the_version_details_windows_shows(check_exe):
    kernel32 = Path(os.environ["SystemRoot"]) / "System32" / "kernel32.dll"
    assert check_exe.version_strings(kernel32).get("ProductVersion")


@windows_only
def test_a_file_without_version_details_has_none(check_exe, tmp_path):
    path = tmp_path / "plain.txt"
    path.write_text("no resources here", encoding="utf-8")
    assert check_exe.version_strings(path) == {}


@windows_only
def test_a_program_that_exits_without_its_window_is_reported(check_exe):
    problem, process = check_exe.start_and_wait([sys.executable, "-c", "raise SystemExit(3)"], NO_SUCH_WINDOW, 30)
    assert problem == "It exited with code 3 without showing its window."
    assert process.returncode == 3


@windows_only
def test_the_program_gets_an_empty_settings_folder_a_temp_folder_and_a_real_display(check_exe):
    # conftest.py selects Qt's offscreen platform for the tests, so this also shows that
    # the check takes it away. The program exits with 0 only if all of it holds.
    script = (
        "import os, sys; appdata = os.environ['APPDATA']; temp = os.environ['TEMP']; "
        "folder = os.path.dirname(appdata); "
        "ok = 'QT_QPA_PLATFORM' not in os.environ "
        "and os.path.basename(folder).startswith('openvchange-check-') "
        "and os.path.isdir(appdata) and not os.listdir(appdata) "
        "and os.environ['TMP'] == temp and os.path.dirname(temp) == folder and os.path.isdir(temp); "
        "sys.exit(0 if ok else 5)"
    )
    problem, _ = check_exe.start_and_wait([sys.executable, "-c", script], NO_SUCH_WINDOW, 30)
    assert problem == "It exited with code 0 without showing its window."


@windows_only
def test_what_a_program_ended_by_the_check_unpacked_is_removed(check_exe, tmp_path):
    # A one-file build unpacks itself into its temp folder and is ended before it can
    # remove that copy. The program says where its folder is, then waits to be ended.
    told = tmp_path / "folder.txt"
    script = (
        "import os, pathlib, sys, time; temp = pathlib.Path(os.environ['TEMP']); "
        "(temp / '_MEI1').mkdir(); (temp / '_MEI1' / 'app.dll').write_text('held'); "
        "pathlib.Path(sys.argv[1]).write_text(str(temp.parent)); time.sleep(120)"
    )
    problem, process = check_exe.start_and_wait([sys.executable, "-c", script, str(told)], NO_SUCH_WINDOW, 10)
    assert problem.startswith("It showed no window")
    assert process.returncode is not None
    folder = Path(told.read_text())
    assert folder.name.startswith("openvchange-check-")
    assert not folder.exists()


@windows_only
def test_a_program_that_shows_no_window_in_time_is_reported_and_ended(check_exe):
    command = [sys.executable, "-c", "import time; time.sleep(120)"]
    problem, process = check_exe.start_and_wait(command, NO_SUCH_WINDOW, 1)
    assert problem.startswith(f'It showed no window titled "{NO_SUCH_WINDOW}" within 1 seconds.')
    assert process.returncode is not None


class Running:
    """Stands in for a program that keeps running."""

    def poll(self):
        return None


def test_a_window_that_was_open_before_does_not_count(check_exe, monkeypatch):
    monkeypatch.setattr(check_exe, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(check_exe, "SETTLE_SECONDS", 0)
    title = check_exe.WINDOW_TITLE
    before = {1: title}
    monkeypatch.setattr(check_exe, "windows", lambda: {1: title, 3: "Error"})
    problem = check_exe.wait_for_window(Running(), title, 0.05, before)
    assert problem.startswith("It showed no window")
    assert problem.endswith("Windows that opened meanwhile: 'Error'.")
    monkeypatch.setattr(check_exe, "windows", lambda: {1: title, 2: title})
    assert check_exe.wait_for_window(Running(), title, 5, before) is None
