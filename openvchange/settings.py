"""What the app remembers between launches: the routes, their devices, and their settings.

Stored as one JSON file in the user's configuration folder. The effect settings inside
it have the same form as a preset file. Nothing here depends on Qt.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from openvchange.presets import decode, reason, write_through

APP_NAME = "OpenVChange"
FILE_NAME = "settings.json"
# What a settings file that could not be used is renamed to, beside it.
DAMAGED_SUFFIX = ".bad"
# With every route in use the file is well under 200 KB. One far larger is not settings, and
# is not read whole.
LARGEST_FILE = 1024 * 1024
# More routes than anyone wires by hand. A file with more is damaged: it must not open
# thousands of tabs. Scenes hold no more either, and Add Route stops here, so whatever the
# window saves loads again.
MOST_ROUTES = 64
# A route's volume, in percent: from silent to as its effects leave it. Scenes use it too.
FULL_VOLUME = 100


class SettingsError(Exception):
    """The settings could not be read or written. The message is meant for the user."""


class DamagedSettings(SettingsError):
    """The file was read, but it does not hold settings this version can use."""


def default_path() -> Path:
    """Where the settings live for the current user."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or ""
        if not os.path.isabs(base):
            # Unset, or relative, which the XDG specification says to ignore: the settings
            # would depend on the folder the app was started from.
            base = Path.home() / ".config"
    return Path(base) / APP_NAME / FILE_NAME


def load(path: str | Path) -> dict:
    """Read the settings. A missing file is not an error: it gives no settings.

    Raises SettingsError if the file exists but cannot be read, and DamagedSettings if
    what it holds cannot be used, or it is larger than LARGEST_FILE.
    """
    try:
        with open(path, "rb") as file:
            raw = file.read(LARGEST_FILE + 1)
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise SettingsError(f"the file could not be read ({reason(e)})") from e
    if len(raw) > LARGEST_FILE:
        raise DamagedSettings("the file is too large to be a settings file")

    try:
        # As a preset file: UTF-8 with or without a byte-order mark, or UTF-16 with one.
        text = decode(raw)
    except UnicodeDecodeError as e:
        raise DamagedSettings("the file is not a text file") from e
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        # Not JSON, or JSON that Python will not hold: a number of thousands of digits, or
        # lists nested thousands deep.
        raise DamagedSettings("the file is damaged") from e
    if not isinstance(data, dict):
        raise DamagedSettings("the file is damaged")
    return data


def save(path: str | Path, data: dict) -> None:
    """Write the settings, creating the folder if needed.

    The file is written under another name, waited for until it is on the disk, and then
    moved into place, so a failure half way through, or a power cut, leaves the previous
    settings intact. Raises SettingsError.
    """
    path = Path(path)
    partial = path.with_name(path.name + ".part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_through(partial, json.dumps(data, indent=2) + "\n")
        os.replace(partial, path)
    except OSError as e:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise SettingsError(f"the file could not be written ({reason(e)})") from e


def set_aside(path: str | Path) -> Path:
    """Move a settings file that could not be used out of the way, so it is not written over.

    Closing the window saves the settings in use, which would otherwise replace the file
    and lose what it held. It becomes settings.json.bad beside it, replacing an earlier
    one, where it can be mended by hand. Returns its new path. Raises SettingsError.
    """
    path = Path(path)
    aside = path.with_name(path.name + DAMAGED_SUFFIX)
    try:
        os.replace(path, aside)
    except OSError as e:
        raise SettingsError(f"the file could not be renamed ({reason(e)})") from e
    return aside


def routes(data: dict) -> list[dict]:
    """The routes in saved settings, checked for their form.

    A route is {"name", "input_device", "input_channel", "output_device", "output_channel",
    "shortcut", "muted", "preset"}, where the preset is a JSON object, or absent, whose
    settings are not checked here.
    "muted" is true or false; a route without it, as in files from before routes could be
    muted, is not muted.
    "volume" is a whole number from 0 to FULL_VOLUME; a route without it plays at full volume.
    The name is text, empty for a route known by its number; files without one give "".
    The shortcut is text (Qt's portable form), or absent or null for none. A device that
    is not text is left to the window, which counts it as not found.
    Settings from before there were routes name one input device, one output device,
    one shortcut (`effects_shortcut`), and one preset (`preset`, checked as a route's
    is); they give one route. Otherwise there are 1 to MOST_ROUTES routes.

    Raises DamagedSettings if the file says something else than this. Its message says
    which value of which route is wrong, for the status line.
    """
    if "routes" not in data:
        if not is_text(data.get("effects_shortcut")):
            raise DamagedSettings('the file is damaged: "effects_shortcut" is not text')
        if not isinstance(data.get("preset", {}), dict):
            raise DamagedSettings('the file is damaged: "preset" is not a JSON object')
        return [
            {
                "name": "",
                "input_device": data.get("input_device"),
                "input_channel": None,
                "output_device": data.get("output_device"),
                "output_channel": None,
                "shortcut": data.get("effects_shortcut"),
                "muted": False,
                "volume": FULL_VOLUME,
                "preset": data.get("preset", {}),
            }
        ]

    saved = data["routes"]
    if not isinstance(saved, list):
        raise DamagedSettings('the file is damaged: "routes" is not a list')
    if not saved:
        raise DamagedSettings('the file is damaged: "routes" is empty')
    if len(saved) > MOST_ROUTES:
        raise DamagedSettings(
            f'the file is damaged: "routes" holds {len(saved)} routes, more than the {MOST_ROUTES} this version opens'
        )
    for number, route in enumerate(saved, start=1):
        if not isinstance(route, dict):
            raise DamagedSettings(f"the file is damaged: route {number} is not a JSON object")
        for side in ("input", "output"):
            channel = route.get(f"{side}_channel")
            if channel is not None and not is_count(channel):
                raise DamagedSettings(
                    f'the file is damaged: the "{side}_channel" of route {number} is not a channel number'
                )
        for key in ("name", "shortcut"):
            if not is_text(route.get(key)):
                raise DamagedSettings(f'the file is damaged: the "{key}" of route {number} is not text')
        if not isinstance(route.get("muted", False), bool):
            raise DamagedSettings(f'the file is damaged: the "muted" of route {number} is not true or false')
        if not is_volume(route.get("volume", FULL_VOLUME)):
            raise DamagedSettings(
                f'the file is damaged: the "volume" of route {number} is not a whole number from 0 to {FULL_VOLUME}'
            )
        if not isinstance(route.get("preset", {}), dict):
            raise DamagedSettings(f'the file is damaged: the "preset" of route {number} is not a JSON object')
    return [
        {
            "name": route.get("name") or "",
            "input_device": route.get("input_device"),
            "input_channel": route.get("input_channel"),
            "output_device": route.get("output_device"),
            "output_channel": route.get("output_channel"),
            "shortcut": route.get("shortcut"),
            "muted": route.get("muted", False),
            "volume": route.get("volume", FULL_VOLUME),
            "preset": route.get("preset", {}),
        }
        for route in saved
    ]


def is_text(value: object) -> bool:
    """Whether a value is text, or None for a value that was left out."""
    return value is None or isinstance(value, str)


def is_count(value: object) -> bool:
    """Whether a value is a whole number from zero up. True and false are not numbers here."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_volume(value: object) -> bool:
    """Whether a value is a route's volume: a whole number from 0 to FULL_VOLUME."""
    return is_count(value) and value <= FULL_VOLUME
