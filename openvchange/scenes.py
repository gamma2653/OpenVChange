"""Scene files: a whole setup of routes, kept under a name and loaded only when asked for.

A scene holds every route of the window: its name, the devices it uses with their
channels, whether it is muted, its volume, and its effect and voice settings in the form
of a preset.
Devices are kept by identity (host API and name, `Device.identity`), which survives a
refresh, never by index. The device filter (Show all devices) is kept with them, since the
devices were chosen under it. The buffer size is left out: it suits the computer, not the
setup. Shortcuts are left out too: they belong to the keyboard.

One JSON file per scene, in the Scenes folder beside the settings, named after the scene.
A file says which version of the format it is. Nothing here depends on Qt.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from openvchange.presets import (
    FORBIDDEN,
    RESERVED,
    Field,
    PresetError,
    check,
    decode,
    describe,
    is_regular_file,
    name_key,
    reason,
    write_through,
)
from openvchange.settings import FULL_VOLUME, MOST_ROUTES, is_count, is_text, is_volume

SCENES_FOLDER = "Scenes"
SUFFIX = ".json"
# The version of the format this code writes and reads.
VERSION = 1
LONGEST_NAME = 60
# A scene is a few kilobytes per route. A file far larger than this is not one.
LARGEST_FILE = 1024 * 1024
# Preset settings a scene does not carry, and ignores in a file that has them.
LEFT_OUT = frozenset({"buffer_size"})


class SceneError(Exception):
    """A scene could not be read, written, or used. The message is meant for the user."""


@dataclass(frozen=True)
class SceneRoute:
    """One route of a scene. Devices are identities, or None for none chosen; channels count from 0."""

    name: str = ""
    input_device: str | None = None
    input_channel: int | None = None
    output_device: str | None = None
    output_channel: int | None = None
    muted: bool = False
    preset: dict = field(default_factory=dict)
    volume: int = FULL_VOLUME  # percent; last, so that routes made by position keep their meaning


@dataclass(frozen=True)
class Scene:
    """Every route of a setup, in the order of the tabs, and the device filter they were chosen under."""

    routes: tuple[SceneRoute, ...]
    show_all_devices: bool = False


@dataclass(frozen=True)
class Entry:
    """A scene in the folder: its name and its file."""

    name: str
    path: Path


def to_data(scene: Scene) -> dict:
    """What a scene file holds for a scene."""
    return {
        "version": VERSION,
        "show_all_devices": scene.show_all_devices,
        "routes": [
            {
                "name": route.name,
                "input_device": route.input_device,
                "input_channel": route.input_channel,
                "output_device": route.output_device,
                "output_channel": route.output_channel,
                "muted": route.muted,
                "volume": route.volume,
                "preset": {key: value for key, value in route.preset.items() if key not in LEFT_OUT},
            }
            for route in scene.routes
        ],
    }


def from_data(data: object, fields: Mapping[str, Field]) -> tuple[Scene, list[str]]:
    """Check what a scene file holds against the controls of a route, and make a scene of it.

    Returns the scene and a note for each value that had to be brought into its range (or
    left unchanged), naming its route when there are several. Raises SceneError, naming the
    value and the route, if anything has the wrong form; nothing of the scene is then usable.
    Values a route leaves out are absent, and settings this version does not know are
    ignored, as in a preset.
    """
    if not isinstance(data, dict):
        raise SceneError("the file does not contain a scene")
    if "version" not in data:
        raise SceneError('the file does not contain a scene: it has no "version"')
    version = data["version"]
    if not is_count(version):
        raise SceneError(f'"version" must be a whole number, not {describe(version)}')
    if version > VERSION:
        raise SceneError(
            f"the scene was saved by a newer version of OpenVChange (scene version {version}, "
            f"this version reads {VERSION})"
        )
    if version != VERSION:
        raise SceneError(f"scene version {version} is not one this version reads")
    show_all = data.get("show_all_devices", False)
    if not isinstance(show_all, bool):
        raise SceneError('"show_all_devices" is not true or false')

    saved = data.get("routes")
    if saved is None or saved == []:
        raise SceneError("the scene has no routes")
    if not isinstance(saved, list):
        raise SceneError('"routes" is not a list')
    if len(saved) > MOST_ROUTES:
        raise SceneError(f"the scene has {len(saved)} routes, more than the {MOST_ROUTES} this version opens")

    routes = []
    notes = []
    several = len(saved) > 1
    for number, route in enumerate(saved, start=1):
        if not isinstance(route, dict):
            raise SceneError(f"route {number} is not a JSON object")
        for key in ("name", "input_device", "output_device"):
            if not is_text(route.get(key)):
                raise SceneError(f'the "{key}" of route {number} is not text')
        for side in ("input", "output"):
            channel = route.get(f"{side}_channel")
            if channel is not None and not is_count(channel):
                raise SceneError(f'the "{side}_channel" of route {number} is not a channel number')
        if not isinstance(route.get("muted", False), bool):
            raise SceneError(f'the "muted" of route {number} is not true or false')
        if not is_volume(route.get("volume", FULL_VOLUME)):
            raise SceneError(f'the "volume" of route {number} is not a whole number from 0 to {FULL_VOLUME}')
        preset = route.get("preset", {})
        if not isinstance(preset, dict):
            raise SceneError(f'the "preset" of route {number} is not a JSON object')
        try:
            values, route_notes = check({k: v for k, v in preset.items() if k not in LEFT_OUT}, fields)
        except PresetError as e:
            raise SceneError(f"route {number}: {e}") from e
        notes += [f"route {number}: {note}" if several else note for note in route_notes]
        routes.append(
            SceneRoute(
                name=route.get("name") or "",
                input_device=route.get("input_device"),
                input_channel=route.get("input_channel"),
                output_device=route.get("output_device"),
                output_channel=route.get("output_channel"),
                muted=route.get("muted", False),
                preset=values,
                volume=route.get("volume", FULL_VOLUME),
            )
        )
    return Scene(tuple(routes), show_all), notes


def read(path: str | Path, fields: Mapping[str, Field]) -> tuple[Scene, list[str]]:
    """Read and check a scene file, as from_data() does. Raises SceneError."""
    path = Path(path)
    try:
        if path.stat().st_size > LARGEST_FILE:
            raise SceneError("the file is too large to be a scene")
        raw = path.read_bytes()
    except FileNotFoundError as e:
        raise SceneError("the file is not there any more") from e
    except OSError as e:
        raise SceneError(f"the file could not be read ({reason(e)})") from e
    try:
        # As a preset file: UTF-8 with or without a byte-order mark, or UTF-16 with one.
        text = decode(raw)
    except UnicodeDecodeError as e:
        raise SceneError("the file is not a text file") from e
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SceneError(f"the file is not valid JSON (line {e.lineno})") from e
    except (ValueError, RecursionError) as e:
        # Valid JSON that Python will not hold: a number of thousands of digits, or lists
        # nested thousands deep. Neither is a scene.
        raise SceneError("the file does not contain a scene") from e
    return from_data(data, fields)


def write(path: str | Path, scene: Scene) -> None:
    """Write a scene file. Raises SceneError.

    The file is written under another name, waited for until it is on the disk, and then
    moved into place, so a failure half way through, or a power cut, leaves a scene that
    was already there intact.
    """
    path = Path(path)
    partial = path.with_name(path.name + ".part")
    try:
        write_through(partial, json.dumps(to_data(scene), indent=2) + "\n")
        partial.replace(path)
    except OSError as e:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise SceneError(f"the file could not be written ({reason(e)})") from e


# --- the folder ------------------------------------------------------------------------


def scene_name(text: str) -> str:
    """The name a scene gets for `text`, without leading or trailing spaces.

    Raises SceneError if it cannot be the name of a file on Windows.
    """
    name = text.strip()
    if not name:
        raise SceneError("a scene needs a name")
    if len(name) > LONGEST_NAME:
        raise SceneError(f"a scene name can be at most {LONGEST_NAME} characters long")
    if any(ord(c) < 32 for c in name):
        raise SceneError("a scene name cannot contain control characters")
    if any(c in FORBIDDEN for c in name):
        raise SceneError("a scene name cannot contain any of " + " ".join(FORBIDDEN))
    if name.endswith("."):
        raise SceneError("a scene name cannot end with a full stop")
    if name.split(".")[0].strip().upper() in RESERVED:
        raise SceneError(f'Windows does not allow "{name}" as a file name')
    return name


def listing(folder: str | Path) -> tuple[list[Entry], list[str]]:
    """The scenes in the folder, in order of name, and a note for each file left out.

    A folder that does not exist holds no scenes. A file is left out, with a note, if its
    name cannot be a scene's or another file listed before it has the same name (names that
    differ only in the case of their letters or in surrounding spaces are one name). The
    files are not read here: a scene is checked when it is loaded. Nothing raises.
    """
    folder = Path(folder)
    try:
        paths = [path for path in folder.iterdir() if path.suffix.lower() == SUFFIX]
    except OSError as e:
        # Which error a missing folder gives differs between systems, so look instead.
        if not os.path.exists(folder):
            return [], []
        return [], [f"the folder could not be read ({reason(e)})"]

    entries: list[Entry] = []
    skipped: list[str] = []
    named: set[str] = set()
    # In the order matching() gives them, so the one listed is the one a save replaces.
    for path in sorted(paths, key=lambda path: (name_key(path.stem), path.stem)):
        if not is_regular_file(path):
            continue
        try:
            name = scene_name(path.stem)
        except SceneError as e:
            skipped.append(f"{path.name}: {e}")
            continue
        if name_key(name) in named:
            skipped.append(f'{path.name}: another file has the scene name "{name}"')
            continue
        named.add(name_key(name))
        entries.append(Entry(name, path))
    return entries, skipped


def matching(folder: str | Path, name: str) -> list[Path]:
    """The files and folders of the folder named after this scene, whatever the case of its letters.

    A folder that does not exist holds none. Raises SceneError if it cannot be read.
    """
    folder = Path(folder)
    wanted = name_key(name)
    try:
        return sorted(
            (
                path
                for path in folder.iterdir()
                if path.suffix.lower() == SUFFIX and name_key(path.stem) == wanted
            ),
            key=lambda path: path.stem,
        )
    except OSError as e:
        if not os.path.exists(folder):
            return []
        raise SceneError(f"the scenes folder could not be read ({reason(e)})") from e


def scene_file(folder: str | Path, name: str) -> Path | None:
    """The file of the scene with this name, whatever the case of its letters, or None.

    Raises SceneError if the folder cannot be read, or if only a folder has the name.
    """
    found = matching(folder, name)
    for path in found:
        if is_regular_file(path):
            return path
    if found:
        raise SceneError(f'the scenes folder holds a folder named "{found[0].name}"')
    return None


def save(folder: str | Path, name: str, scene: Scene) -> Path:
    """Save a scene under a name that scene_name() gave. Returns its file. Raises SceneError.

    A scene of the same name is replaced, in its own file. The folder is made if needed.
    """
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise SceneError(f"the scenes folder could not be made ({reason(e)})") from e
    path = scene_file(folder, name) or folder / f"{name}{SUFFIX}"
    write(path, scene)
    return path


def rename(path: str | Path, name: str) -> Path:
    """Give a scene a name that scene_name() gave. Returns its new file.

    Never replaces another scene. Raises SceneError.
    """
    path = Path(path)
    others = [other for other in matching(path.parent, name) if other.name != path.name]
    taken = [other for other in others if is_regular_file(other)]
    if taken:
        raise SceneError(f'there is already a scene named "{taken[0].stem.strip()}"')
    if others:
        raise SceneError(f'the scenes folder holds a folder named "{others[0].name}"')
    target = path.with_name(f"{name}{SUFFIX}")
    # By name, not by path: on Windows paths that differ only in case are equal.
    if target.name == path.name:
        return path
    try:
        path.rename(target)
    except OSError as e:
        raise SceneError(f"the file could not be renamed ({reason(e)})") from e
    return target


def remove(path: str | Path) -> None:
    """Delete a scene file. One that is already gone is not an error. Raises SceneError."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError as e:
        raise SceneError(f"the file could not be deleted ({reason(e)})") from e
