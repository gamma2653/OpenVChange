"""The --smoke command: start without a display, check, close, and say whether it went well."""

import sys
import tempfile
from types import SimpleNamespace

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


def test_help_says_that_other_options_go_to_qt(capsys):
    with pytest.raises(SystemExit) as ended:
        parse_args(["openvchange", "--help"])

    assert ended.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "--smoke" in out
    assert "Options it does not know are Qt's and are passed on to it" in out


@pytest.mark.parametrize(
    ("args", "style"),
    [
        (["openvchange"], None),
        (["openvchange", "-style", "windows"], "windows"),
        (["openvchange", "-style=windows"], "windows"),
        (["openvchange", "--style", "windows"], "windows"),
        (["openvchange", "--style=windows"], "windows"),
        (["openvchange", "-style", "windows", "-style=fusion"], "fusion"),
        (["openvchange", "-platform", "offscreen", "-style", "windows"], "windows"),
        (["openvchange", "-style"], None),
        (["openvchange", "-style="], None),
        (["openvchange", "-stylesheet", "look.qss"], None),
        (["openvchange", "windows"], None),
    ],
)
def test_the_style_asked_for_is_read_as_qt_reads_it(args, style):
    assert app_main.asked_style(args, environ={}) == style


def test_the_style_variable_counts_unless_the_command_line_names_one():
    environ = {"QT_STYLE_OVERRIDE": "windows"}

    assert app_main.asked_style(["openvchange"], environ=environ) == "windows"
    assert app_main.asked_style(["openvchange", "-style", "fusion"], environ=environ) == "fusion"
    assert app_main.asked_style(["openvchange"], environ={"QT_STYLE_OVERRIDE": ""}) is None


class FakeApplication:
    """Stands in for QApplication. `applied` is the style Qt took: the one asked for, or its default."""

    applied = "windowsvista"

    def __init__(self, args):
        self.args = list(args)
        self.styles_set = []

    def setApplicationName(self, name):
        pass

    def setApplicationVersion(self, version):
        pass

    def setWindowIcon(self, icon):
        pass

    def setStyle(self, style):
        self.styles_set.append(style)

    def style(self):
        applied = self.applied
        return SimpleNamespace(name=lambda: applied)


@pytest.fixture
def fake_application(qapp, monkeypatch):
    """make_application() builds a FakeApplication: the tests' QApplication is the only one there can be."""
    monkeypatch.setattr(app_main, "QApplication", FakeApplication)
    monkeypatch.setattr(app_main, "identify_to_windows", lambda: None)
    monkeypatch.delenv("QT_STYLE_OVERRIDE", raising=False)
    return FakeApplication


def test_the_app_looks_like_fusion_when_no_style_is_asked_for(fake_application):
    app = app_main.make_application(["openvchange"])

    assert app.styles_set == ["Fusion"]


def test_a_style_asked_for_on_the_command_line_is_kept(fake_application, monkeypatch):
    monkeypatch.setattr(fake_application, "applied", "Windows")

    app = app_main.make_application(["openvchange", "-style", "windows"])

    assert app.styles_set == []
    assert app.args == ["openvchange", "-style", "windows"]  # Qt still gets the option


def test_a_style_asked_for_in_the_environment_is_kept(fake_application, monkeypatch):
    monkeypatch.setenv("QT_STYLE_OVERRIDE", "windows")
    monkeypatch.setattr(fake_application, "applied", "windows")

    app = app_main.make_application(["openvchange"])

    assert app.styles_set == []


def test_a_style_qt_does_not_have_gives_fusion(fake_application):
    # Qt warns and takes its default in its place.
    app = app_main.make_application(["openvchange", "-style=nosuch"])

    assert app.styles_set == ["Fusion"]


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
