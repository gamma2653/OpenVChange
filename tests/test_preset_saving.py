"""Saving a preset never destroys the preset that was there."""

import os
from pathlib import Path

import pytest

from openvchange import presets
from openvchange.presets import PresetError


def test_failed_save_keeps_the_previous_preset(tmp_path, monkeypatch):
    path = tmp_path / "p.json"
    presets.save(path, {"gain": 1})

    def refuse(self, target):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(PresetError, match="could not be written \\(permission denied\\)"):
        presets.save(path, {"gain": 2})
    monkeypatch.undo()

    assert presets.load(path) == {"gain": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["p.json"]


def test_the_preset_is_on_the_disk_before_it_replaces_the_file(tmp_path, monkeypatch):
    # Otherwise a power cut could leave the move done and the file empty.
    path = tmp_path / "p.json"
    presets.save(path, {"gain": 1})
    events = []
    real_fsync, real_replace = os.fsync, Path.replace

    def fsync(fd):
        events.append("fsync")
        real_fsync(fd)

    def replace(self, target):
        events.append("replace")
        return real_replace(self, target)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(Path, "replace", replace)
    presets.save(path, {"gain": 2})
    monkeypatch.undo()

    assert events == ["fsync", "replace"]
    assert presets.load(path) == {"gain": 2}


def test_save_leaves_only_the_preset(tmp_path):
    path = tmp_path / "p.json"
    presets.save(path, {"gain": 1})
    presets.save(path, {"gain": 2})

    assert presets.load(path) == {"gain": 2}
    assert [p.name for p in tmp_path.iterdir()] == ["p.json"]


def test_saving_into_a_missing_folder_is_reported(tmp_path):
    with pytest.raises(PresetError, match="could not be written \\(no such file or directory\\)"):
        presets.save(tmp_path / "missing" / "p.json", {"gain": 1})
    assert not (tmp_path / "missing").exists()
