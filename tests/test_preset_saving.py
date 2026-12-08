"""Saving a preset never destroys the preset that was there."""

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
