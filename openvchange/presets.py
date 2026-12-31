"""Reading, checking, and writing preset files.

A preset is a JSON object that maps setting names to values in the units of the
controls: whole numbers for sliders, true or false for checkboxes. Nothing here depends
on Qt. The window describes its controls as fields and gets back values that are safe to
apply.

The user's own presets are kept in the library: a folder beside the settings with one
preset file each, named after the preset.
"""

from __future__ import annotations

import codecs
import json
import os
import stat
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from openvchange.builtin_presets import BUILT_IN, SESSION_DEFAULTS


class PresetError(Exception):
    """A preset could not be read, written, or used. The message is meant for the user."""


@dataclass(frozen=True)
class Toggle:
    """A setting that is on or off."""


@dataclass(frozen=True)
class Number:
    """A whole number within a range."""

    minimum: int
    maximum: int


@dataclass(frozen=True)
class Choice:
    """One of a fixed set of whole numbers."""

    options: tuple[int, ...]


Field = Toggle | Number | Choice
Value = bool | int


def check(preset: object, fields: Mapping[str, Field]) -> tuple[dict[str, Value], list[str]]:
    """Check a loaded preset against the controls it is meant for.

    Returns the values to apply and a note for each value that had to be changed or
    left out. Raises PresetError if a value has the wrong type; in that case nothing
    should be applied, since the file is not what it claims to be.

    Settings the preset does not mention are left alone, and settings this version does
    not know are ignored, so presets from older and newer versions both load.
    """
    if not isinstance(preset, dict):
        raise PresetError("the file does not contain a preset")

    values: dict[str, Value] = {}
    notes: list[str] = []
    for name, field in fields.items():
        if name not in preset:
            continue
        raw = preset[name]

        if isinstance(field, Toggle):
            if not isinstance(raw, bool):
                raise PresetError(f"'{name}' must be true or false, not {describe(raw)}")
            values[name] = raw
            continue

        number = whole_number(raw)
        if number is None:
            raise PresetError(f"'{name}' must be a whole number, not {describe(raw)}")

        if isinstance(field, Choice):
            if number in field.options:
                values[name] = number
            else:
                allowed = ", ".join(str(option) for option in field.options)
                notes.append(f"'{name}' was left unchanged: {number} is not one of {allowed}")
            continue

        clamped = min(max(number, field.minimum), field.maximum)
        if clamped != number:
            notes.append(f"'{name}' was changed from {number} to {clamped} to fit its range")
        values[name] = clamped

    return values, notes


def whole_number(raw: object) -> int | None:
    """The value as an int, if it is one. True and false are not numbers here."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    return None


def describe(raw: object) -> str:
    """A short description of a value that was not what was expected."""
    if raw is None:
        return "empty"
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, str):
        shown = raw if len(raw) <= 20 else raw[:17] + "..."
        return f'the text "{shown}"'
    if isinstance(raw, (int, float)):
        return str(raw)
    return "a list" if isinstance(raw, list) else "a nested object"


# A preset file is about a kilobyte. A file far larger than that is not one, and is not
# read: not when it is chosen with Load Preset, nor when the library is listed or one of
# its presets is chosen.
LARGEST_FILE = 64 * 1024


def load(path: str | Path) -> object:
    """Read a preset file. Raises PresetError if it cannot be read, is too large, or is not JSON.

    At most LARGEST_FILE bytes and one more are read, so a large file picked by mistake (a
    recording, a video) is refused at once, without holding it in memory or parsing it.
    """
    try:
        with open(path, "rb") as file:
            data = file.read(LARGEST_FILE + 1)
    except OSError as e:
        raise PresetError(f"the file could not be read ({reason(e)})") from e
    if len(data) > LARGEST_FILE:
        raise PresetError("the file is too large to be a preset")
    try:
        text = decode(data)
    except UnicodeDecodeError as e:
        raise PresetError("the file is not a text file") from e

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise PresetError(f"the file is not valid JSON (line {e.lineno})") from e
    except (ValueError, RecursionError) as e:
        # Valid JSON that Python will not hold: a number of thousands of digits, or lists
        # nested thousands deep. Neither is a preset.
        raise PresetError("the file does not contain a preset") from e


def decode(data: bytes) -> str:
    """The text of a preset file.

    UTF-8, with or without the byte-order mark some Windows editors add, or UTF-16 if the
    file begins with a UTF-16 byte-order mark. Windows PowerShell 5 writes UTF-16 with
    `>` and `Out-File`, and so does Notepad when "Unicode" is chosen. UTF-16 without a
    mark is not guessed at. Raises UnicodeDecodeError.
    """
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def write_through(path: str | Path, text: str) -> None:
    """Write a text file as UTF-8, and return only once it is on the disk. Raises OSError.

    The files of the app are written under another name and then moved into place. Without
    the wait, the move can reach the disk before what was written: after a power cut or a
    crash of the system, the file in place would then be empty or hold zeros, and the one
    it replaced would be gone.
    """
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())


def save(path: str | Path, preset: Mapping[str, Value]) -> None:
    """Write a preset file. Raises PresetError if it cannot be written.

    The file is written under another name, waited for until it is on the disk, and then
    moved into place, so a failure half way through (a full disk, a file another program
    holds open, a power cut) leaves a preset that was already there intact.
    """
    path = Path(path)
    partial = path.with_name(path.name + ".part")
    try:
        write_through(partial, json.dumps(dict(preset), indent=2) + "\n")
        partial.replace(path)
    except OSError as e:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise PresetError(f"the file could not be written ({reason(e)})") from e


def reason(error: OSError) -> str:
    """The operating system's explanation, without the path or error number."""
    return (error.strerror or type(error).__name__).rstrip(".").lower()


# --- the library -----------------------------------------------------------------------
#
# The user's own presets: one preset file each, in a folder beside the settings. The name
# of a preset is the name of its file without ".json", so a preset file copied into the
# folder is a preset like any other.

LIBRARY_FOLDER = "Presets"
SUFFIX = ".json"
LONGEST_NAME = 60
# What Windows does not allow in a file name, and the names it keeps for devices, which it
# keeps whatever extension follows them. Superscript digits (one, two, three) count as port
# numbers too, so they are in the list of digits below.
FORBIDDEN = '<>:"/\\|?*'
RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"{port}{n}" for port in ("COM", "LPT") for n in "0123456789¹²³"),
}
# What the list shows while no preset is in use. A preset of that name could not be told
# apart from it.
CUSTOM = "Custom"


@dataclass(frozen=True)
class Entry:
    """A preset of the library: its name, its file, and its values as they were last read."""

    name: str
    path: Path
    values: dict[str, Value]


def library_name(text: str) -> str:
    """The name a preset of the library gets for `text`, without leading or trailing spaces.

    Raises PresetError if it cannot be the name of a file on Windows, or is the name of a
    built-in preset or Custom, which the list could then not tell apart from it. The rules
    are the same on every system, so that a preset file made on one can be copied to another.
    """
    name = text.strip()
    if not name:
        raise PresetError("a preset needs a name")
    if len(name) > LONGEST_NAME:
        raise PresetError(f"a preset name can be at most {LONGEST_NAME} characters long")
    if any(ord(c) < 32 for c in name):
        raise PresetError("a preset name cannot contain control characters")
    if any(c in FORBIDDEN for c in name):
        raise PresetError("a preset name cannot contain any of " + " ".join(FORBIDDEN))
    if name.endswith("."):
        raise PresetError("a preset name cannot end with a full stop")
    if name.split(".")[0].strip().upper() in RESERVED:
        raise PresetError(f'Windows does not allow "{name}" as a file name')
    if name.casefold() in {builtin.casefold() for builtin in BUILT_IN}:
        raise PresetError(f'"{name}" is the name of a built-in preset')
    if name.casefold() == CUSTOM.casefold():
        raise PresetError(f'"{name}" is what the list shows when no preset is in use')
    return name


def name_key(name: str) -> str:
    """What two names have in common when they are one name, for presets and for scenes.

    The case of the letters and surrounding spaces do not count, nor does how an accented
    letter is stored: as one character, or as the letter and its accent. macOS takes both
    for the same file, so a name typed one way would replace a file named the other way.
    """
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name.strip()).casefold())


def is_regular_file(path: Path) -> bool:
    """Whether there is a file at a path, and not a folder. Never raises OSError.

    One the system refuses to say anything about (no permission) counts as a file: it is
    there, so it must not be replaced without asking, and reading it gives the reason.
    """
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


def library(folder: str | Path, fields: Mapping[str, Field]) -> tuple[list[Entry], list[str]]:
    """The presets in the library folder, in order of name, and a note for each file left out.

    A folder that does not exist is an empty library. A file is left out, with a note that
    names it and says why, if it cannot be read, is too large to be a preset (load()
    reads no further), is not a preset, holds a value of the
    wrong type or nothing this version knows, holds only session settings (master switch,
    buffer size, pitch voices), which never show it as in use, has a name a preset cannot
    have, or has the name of a file listed before it (names that differ only in the case
    of their letters or in surrounding spaces are one name). Nothing in the folder raises.
    Values out of range are brought into range here without a note; the note is given
    when the preset is chosen and its file is read again.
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
    # Files of one name in the order library_files() gives them, so that the one listed
    # is the one a save under that name replaces.
    for path in sorted(paths, key=lambda path: (name_key(path.stem), path.stem)):
        try:
            if not path.is_file():
                continue
            name = library_name(path.stem)
            if name_key(name) in named:
                raise PresetError(f'another file has the preset name "{name}"')
            named.add(name_key(name))
            values, _ = check(load(path), fields)
            if not values:
                raise PresetError("the file holds no setting this version knows")
            if set(values) <= set(SESSION_DEFAULTS):
                raise PresetError("the file holds no effect setting, only Enable Effects, buffer size or pitch voices")
        except PresetError as e:
            skipped.append(f"{path.name}: {e}")
            continue
        except OSError as e:
            skipped.append(f"{path.name}: the file could not be read ({reason(e)})")
            continue
        entries.append(Entry(name, path, values))
    return entries, skipped


def library_files(folder: str | Path, name: str) -> list[Path]:
    """The files of the library that hold a preset of this name, whatever the case of its letters.

    A folder that does not exist holds none. Raises PresetError if the folder cannot be
    read: such a file may then be there, and it must not be replaced without asking.
    """
    folder = Path(folder)
    wanted = name_key(name)
    try:
        # In the order library() lists them: the first is the one in the list.
        return sorted(
            (
                path
                for path in folder.iterdir()
                if path.suffix.lower() == SUFFIX and name_key(path.stem) == wanted
            ),
            key=lambda path: path.stem,
        )
    except OSError as e:
        # As in library(): look, since which error a missing folder gives differs.
        if not os.path.exists(folder):
            return []
        raise PresetError(f"the presets folder could not be read ({reason(e)})") from e


def library_file(folder: str | Path, name: str) -> Path | None:
    """The file of the library preset with this name, whatever the case of its letters, or None.

    Raises PresetError if the folder cannot be read, or if only a folder has the name: no
    file can be written in its place.
    """
    found = library_files(folder, name)
    for path in found:
        # library() lists the first file of a name and passes over folders.
        if is_regular_file(path):
            return path
    if found:
        raise PresetError(f'the presets folder holds a folder named "{found[0].name}"')
    return None


def save_to_library(folder: str | Path, name: str, preset: Mapping[str, Value]) -> Path:
    """Save a preset into the library, under a name that library_name() gave.

    A preset of the same name is replaced, in its own file. The folder is made if it is
    not there. Returns the file. Raises PresetError.
    """
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise PresetError(f"the presets folder could not be made ({reason(e)})") from e
    path = library_file(folder, name) or folder / f"{name}{SUFFIX}"
    save(path, preset)
    return path


def rename(path: str | Path, name: str) -> Path:
    """Give a preset of the library a name that library_name() gave. Returns its new file.

    Never replaces another preset. Raises PresetError.
    """
    path = Path(path)
    others = [other for other in library_files(path.parent, name) if other.name != path.name]
    taken = [other for other in others if is_regular_file(other)]
    if taken:
        raise PresetError(f'there is already a preset named "{taken[0].stem.strip()}"')
    if others:
        raise PresetError(f'the presets folder holds a folder named "{others[0].name}"')
    target = path.with_name(f"{name}{SUFFIX}")
    # By name, not by path: on Windows paths that differ only in case are equal.
    if target.name == path.name:
        return path
    try:
        path.rename(target)
    except OSError as e:
        raise PresetError(f"the file could not be renamed ({reason(e)})") from e
    return target


def remove(path: str | Path) -> None:
    """Delete a preset of the library. One that is already gone is not an error. Raises PresetError."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError as e:
        raise PresetError(f"the file could not be removed ({reason(e)})") from e
