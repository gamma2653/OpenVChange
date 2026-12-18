"""What ships with the app: its icon, its version, and the recipe for the executable."""

import json
import re
import struct
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtGui import QIcon, QImage

import openvchange
from openvchange import resources
from openvchange.__main__ import MainWindow, application_icon

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: see the note in openvchange.spec
    import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent


# --- icon ------------------------------------------------------------------------


def ico_entries(path: Path) -> list[tuple[int, bytes]]:
    """Each image in an ICO file, as (size, data)."""
    data = path.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, kind) == (0, 1), "not an icon file"
    entries = []
    for i in range(count):
        width, height, _, _, _, bits, length, offset = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
        assert width == height
        assert bits == 32
        entries.append((width or 256, data[offset : offset + length]))
    return entries


def test_icon_holds_every_size_windows_asks_for():
    sizes = [size for size, _ in ico_entries(resources.ICON_ICO)]
    assert sizes == [16, 24, 32, 48, 64, 128, 256]


def test_every_image_in_the_icon_is_a_picture_of_its_stated_size(qapp):
    for size, data in ico_entries(resources.ICON_ICO):
        image = QImage.fromData(data, "PNG")
        assert (image.width(), image.height()) == (size, size)
        # Transparent corners, solid middle.
        assert image.pixelColor(0, 0).alpha() == 0
        assert image.pixelColor(size // 2, size // 2).alpha() == 255


def test_icon_loads_in_qt(qapp):
    icon = QIcon(str(resources.ICON_ICO))
    assert not icon.isNull()
    assert sorted(s.width() for s in icon.availableSizes()) == [16, 24, 32, 48, 64, 128, 256]


def test_application_icon_is_found(qapp):
    icon = application_icon()
    assert not icon.isNull()
    assert not icon.pixmap(32, 32).isNull()


# How far, in 8-bit levels, a channel of the committed icon may be from Qt's drawing on the
# machine running the tests. Qt fills gradients and antialiased edges with code chosen for
# the processor (SSE on x86, NEON on Apple silicon), and the two may round a pixel
# differently. A changed drawing (a bar moved, added or resized, a colour changed by more
# than this) is still caught.
ICON_TOLERANCE = 3


def premultiplied_channels(image: QImage) -> np.ndarray:
    """The channels of every pixel, premultiplied by alpha, as an array of rows.

    Premultiplied, because a pixel that is nearly transparent keeps its colour at full
    strength in ARGB32, where rounding its coverage by one level can move the colour by
    many. What is drawn is the colour times its alpha.
    """
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    data = np.frombuffer(bytes(image.constBits()), dtype=np.uint8)
    rows = data.reshape(image.height(), image.bytesPerLine())
    return rows[:, : image.width() * 4].astype(np.int16)


def test_icon_matches_what_the_script_draws(qapp):
    # The icon files are made by scripts/make_icon.py. If the drawing changes, the
    # files have to be made again.
    import importlib.util

    spec = importlib.util.spec_from_file_location("make_icon", ROOT / "scripts" / "make_icon.py")
    make_icon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_icon)

    for size, data in ico_entries(resources.ICON_ICO):
        stored = QImage.fromData(data, "PNG")
        drawn = make_icon.draw(size)
        assert (stored.width(), stored.height()) == (drawn.width(), drawn.height()) == (size, size)
        difference = np.abs(premultiplied_channels(stored) - premultiplied_channels(drawn))
        assert difference.max() <= ICON_TOLERANCE, (
            f"the {size} px icon is not what scripts/make_icon.py draws: a channel differs by up to "
            f"{difference.max()} levels, and {np.count_nonzero(difference > ICON_TOLERANCE)} channels "
            f"by more than {ICON_TOLERANCE}"
        )


# --- version ---------------------------------------------------------------------


def declared_versions() -> dict[str, str]:
    lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
    return {
        "package.json": json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"],
        "package-lock.json": lock["version"],
        "pyproject.toml": tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["poetry"][
            "version"
        ],
        "openvchange/__init__.py": openvchange.__version__,
    }


def test_the_version_is_the_same_everywhere():
    versions = declared_versions()
    assert len(set(versions.values())) == 1, versions


def test_the_window_shows_the_version(qapp):
    window = MainWindow()
    assert window.route.version_label.text() == f"OpenVChange {openvchange.__version__}"
    window.close()


# --- recipe for the executable ---------------------------------------------------


@pytest.fixture(scope="module")
def spec_text() -> str:
    return (ROOT / "openvchange.spec").read_text(encoding="utf-8")


def test_the_executable_gets_the_icon_and_the_assets(spec_text):
    assert 'ICON = "openvchange/assets/icon.ico"' in spec_text
    assert "icon=ICON" in spec_text
    assert '("openvchange/assets/*", "openvchange/assets")' in spec_text
    assert (ROOT / "openvchange" / "assets" / "icon.ico").exists()


def test_the_executable_gets_its_version_from_the_project(spec_text):
    assert "version=VERSION_INFO" in spec_text
    assert re.search(r'tomllib\.load\(f\)\["tool"\]\["poetry"\]\["version"\]', spec_text)


def test_the_spec_and_the_tests_read_toml_on_python_3_10(spec_text):
    # tomllib is new in Python 3.11, and the project supports 3.10. There the spec and these
    # tests use tomli, which the dev tools install on 3.10 only (pytest needs it).
    assert "import tomli as tomllib" in spec_text
    lock = tomllib.loads((ROOT / "poetry.lock").read_text(encoding="utf-8"))
    tomli = [package for package in lock["package"] if package["name"] == "tomli"]
    assert tomli, "poetry.lock no longer installs tomli, so Python 3.10 cannot read pyproject.toml"
    assert "dev" in tomli[0]["groups"]
    assert "3.10" in tomli[0].get("markers", "3.10")


@pytest.mark.parametrize(
    ("version", "numbers"),
    [("0.1.0", [0, 1, 0, 0]), ("1.12.3", [1, 12, 3, 0]), ("2.0.0-beta.4", [2, 0, 0, 0]), ("3.1", [3, 1, 0, 0])],
)
def test_versions_become_four_numbers_for_windows(spec_text, version, numbers):
    # The same two lines as in the spec, which cannot be imported.
    lines = [line for line in spec_text.splitlines() if line.startswith("_numbers")]
    assert len(lines) == 2
    scope = {"re": re, "VERSION": version}
    exec("\n".join(lines), scope)  # noqa: S102 - two lines of our own build recipe
    assert scope["_numbers"] == numbers
