"""The --smoke command: start without a display, check, close, and say whether it went well."""

import sys
import tempfile

import pytest
from PySide6.QtCore import QTimer

from openvchange import __main__ as app_main
from openvchange import instance, settings
from openvchange.__main__ import MainWindow, parse_args, smoke


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """The window runs for a moment only."""
    monkeypatch.setattr(app_main, "SMOKE_MS", 10)


# --- the command line -------------------------------------------------------------


def test_the_smoke_option_is_read_and_qt_options_are_passed_on():
    options, qt_args = parse_args(["openvchange", "--smoke", "-style", "fusion"])

    assert options.smoke
    assert qt_args == ["openvchange", "-style", "fusion"]


def test_without_options_the_app_starts_as_usual():
    options, qt_args = parse_args(["openvchange"])

    assert not options.smoke
    assert qt_args == ["openvchange"]


def test_main_runs_the_smoke_check_and_exits_with_its_code(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    with pytest.raises(SystemExit) as ended:
        app_main.main(["openvchange", "--smoke"])

    assert ended.value.code == 0


# --- passing ------------------------------------------------------------------------


def test_the_smoke_check_passes(qapp, tmp_path, settings_path, capsys):
    folder = tmp_path / "smoke"

    assert smoke(folder=folder) == 0

    out, err = capsys.readouterr()
    assert "Smoke check passed" in out
    assert "Smoke check failed" not in err
    # It works in its own folder: settings saved there, a log there, the lock given back.
    assert "routes" in settings.load(folder / settings.FILE_NAME)
    assert "smoke check" in (folder / "openvchange.log").read_text(encoding="utf-8")
    assert not (folder / instance.FILE_NAME).exists()
    # The settings of whoever runs it are left alone.
    assert not settings_path.exists()


def test_without_a_folder_it_leaves_nothing_behind(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    assert smoke() == 0

    assert list(tmp_path.iterdir()) == []


# --- failing ------------------------------------------------------------------------


def test_a_window_that_cannot_be_shown_fails_the_smoke_check(qapp, tmp_path, monkeypatch, capsys):
    def broken(self):
        raise RuntimeError("no screen for you")

    monkeypatch.setattr(MainWindow, "show", broken)

    assert smoke(folder=tmp_path / "smoke") == 1

    assert "Smoke check failed: RuntimeError: no screen for you" in capsys.readouterr().err
    assert "Traceback" in (tmp_path / "smoke" / "openvchange.log").read_text(encoding="utf-8")


def test_an_error_while_the_window_runs_fails_the_smoke_check(qapp, tmp_path, monkeypatch, capsys):
    shown = MainWindow.show

    def boom():
        # What Qt does with an exception raised in a slot: hand it to sys.excepthook.
        try:
            raise ValueError("the knob fell off")
        except ValueError:
            sys.excepthook(*sys.exc_info())

    def show(self):
        QTimer.singleShot(0, boom)
        shown(self)

    monkeypatch.setattr(MainWindow, "show", show)

    assert smoke(folder=tmp_path / "smoke") == 1

    assert "an error nothing handled: ValueError: the knob fell off" in capsys.readouterr().err


def test_a_lock_that_lets_a_second_copy_in_fails_the_smoke_check(qapp, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(instance.InstanceLock, "acquire", lambda self: None)

    assert smoke(folder=tmp_path / "smoke") == 1

    assert "a second copy could take the lock" in capsys.readouterr().err


def test_settings_not_saved_at_close_fail_the_smoke_check(qapp, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(MainWindow, "save_settings", lambda self: None)

    assert smoke(folder=tmp_path / "smoke") == 1

    assert "no settings were saved when the window closed" in capsys.readouterr().err


@pytest.mark.parametrize("set_aside_fails", [False, True], ids=["set aside", "left in place"])
def test_settings_that_cannot_be_restored_fail_the_smoke_check(qapp, tmp_path, monkeypatch, capsys, set_aside_fails):
    def save_damaged(self):
        settings.save(self.settings_path, {"routes": "not a list"})

    monkeypatch.setattr(MainWindow, "save_settings", save_damaged)
    if set_aside_fails:
        # Then the file stays where it is, no .bad file is made, and nothing is saved over it.
        def refuse(path):
            raise settings.SettingsError("the file could not be renamed (in use)")

        monkeypatch.setattr(settings, "set_aside", refuse)

    assert smoke(folder=tmp_path / "smoke") == 1

    assert "the settings saved at close could not be restored" in capsys.readouterr().err
