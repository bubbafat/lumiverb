"""The apps' look comes from one file, LumiverbKit's Theme/Theme.swift, and the
rest of the app asks it for a role (`Theme.error`), never for a color by name.

This reads the colors out of that file and checks each against the system's own
backgrounds by the WCAG contrast formula: 4.5 to 1 for a color that text or a
thin icon is drawn in, 3 to 1 for a mark that is a shape. Then it reads the
apps' Swift for the shortcuts the theme replaced, so one that comes back fails
here and not on a person's screen.

No GitHub check builds the apps, and a wrong color builds fine."""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

APP = Path(__file__).resolve().parents[1] / "clients" / "lumiverb-app" / "Sources"
KIT = APP / "LumiverbKit" / "Sources" / "LumiverbKit"
IOS = APP / "iOS"
THEME = KIT / "Theme" / "Theme.swift"

# iOS's own backgrounds: a page, a grouped page and a raised panel, light and dark.
LIGHT = {"white": 0xFFFFFF, "grouped": 0xF2F2F7}
DARK = {"black": 0x000000, "raised": 0x1C1C1E, "raised again": 0x2C2C2E}

TEXT, MARK = 4.5, 3.0
# What each color that follows light and dark is drawn as.
FOLLOWS = {"accent": TEXT, "error": TEXT, "success": TEXT, "favorite": MARK, "paused": MARK}
# Fills that white is written on, the same in light and dark.
FILLS = ("fill", "fillPressed", "successFill")


def _luminance(rgb: int) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = ((rgb >> shift) & 0xFF for shift in (16, 8, 0))
    return 0.2126 * channel(r / 255) + 0.7152 * channel(g / 255) + 0.0722 * channel(b / 255)


def contrast(a: int, b: int) -> float:
    lighter, darker = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _colors() -> tuple[dict[str, tuple[int, int]], dict[str, int]]:
    """The theme's colors: those with a light and a dark value, and those with one."""
    text = THEME.read_text()
    pairs = {
        name: (int(light, 16), int(dark, 16))
        for name, light, dark in re.findall(
            r"static let (\w+) = Color\(light: 0x([0-9A-Fa-f]{6}), dark: 0x([0-9A-Fa-f]{6})\)", text
        )
    }
    singles = {name: int(value, 16) for name, value in re.findall(r"static let (\w+) = Color\(hex: 0x([0-9A-Fa-f]{6})\)", text)}
    return pairs, singles


def _swift(*, but: tuple[str, ...] = ()) -> list[tuple[str, int, str]]:
    """Every line of the iPhone app's and the shared code's Swift, but the theme's own."""
    lines = []
    for base in (IOS, KIT):
        for file in sorted(base.rglob("*.swift")):
            if file.parent.name == "Theme" or file.name in but:
                continue
            for n, line in enumerate(file.read_text().splitlines(), 1):
                if not line.strip().startswith("//"):
                    lines.append((str(file.relative_to(APP)), n, line))
    return lines


def test_the_theme_has_every_color_the_rules_below_are_about():
    pairs, singles = _colors()
    assert set(FOLLOWS) <= set(pairs), f"not in Theme.swift as Color(light:dark:): {set(FOLLOWS) - set(pairs)}"
    assert set(FILLS) | {"onFill"} <= set(singles), f"not in Theme.swift as Color(hex:): {(set(FILLS) | {'onFill'}) - set(singles)}"
    assert set(pairs) == set(FOLLOWS), f"a new color that follows light and dark needs a rule in FOLLOWS: {set(pairs) - set(FOLLOWS)}"


@pytest.mark.parametrize("role", sorted(FOLLOWS))
def test_a_color_reads_on_the_systems_backgrounds(role: str):
    light, dark = _colors()[0][role]
    low = [
        f"{role}'s {side} value #{value:06x} on {name} #{background:06x}: {contrast(value, background):.2f}"
        for side, value, backgrounds in (("light", light, LIGHT), ("dark", dark, DARK))
        for name, background in backgrounds.items()
        if contrast(value, background) < FOLLOWS[role]
    ]
    assert not low, f"under {FOLLOWS[role]} to 1: {low}"


@pytest.mark.parametrize("fill", FILLS)
def test_what_is_written_on_a_fill_reads(fill: str):
    singles = _colors()[1]
    got = contrast(singles["onFill"], singles[fill])
    assert got >= TEXT, f"onFill on {fill}: {got:.2f}, under {TEXT} to 1"


def test_white_does_not_read_on_the_dark_accent_which_is_why_fills_are_their_own_color():
    """The reason `Theme.fill` exists. If this stops being true, the two can be one color again."""
    _light, dark = _colors()[0]["accent"]
    assert contrast(0xFFFFFF, dark) < TEXT


def test_the_asset_catalogs_accent_is_the_themes():
    """The system's own controls (switches, pickers, links) take the catalog's AccentColor."""
    light, dark = _colors()[0]["accent"]
    entries = json.loads((IOS / "Assets.xcassets" / "AccentColor.colorset" / "Contents.json").read_text())["colors"]
    got = {}
    for entry in entries:
        parts = entry["color"]["components"]
        value = sum(int(parts[c], 16) << shift for c, shift in (("red", 16), ("green", 8), ("blue", 0)))
        got["dark" if entry.get("appearances") else "light"] = value
    assert got == {"light": light, "dark": dark}


def test_no_view_names_a_color_the_theme_has_a_role_for():
    """The six colors a photo's label can have are data, not theme: their two maps stay."""
    labels = re.compile(r"^\s*\(\.(\w+), \.\1\),$|^\s*case \.(\w+): return \.\2$")
    named = re.compile(r"(?<![\w.])\.(red|orange|yellow|green|blue|purple)\b|Color\.(red|orange|yellow|green|blue|purple)\b|accentColor")
    found = [f"{file}:{n}: {line.strip()}" for file, n, line in _swift() if named.search(line) and not labels.match(line)]
    assert not found, "use a role of Theme (accent, fill, error, success, favorite): " + "; ".join(found)


def test_the_main_button_is_the_themes_not_the_systems():
    """The system's prominent button fills with the accent: white on light blue in the dark."""
    found = [f"{file}:{n}" for file, n, line in _swift() if "borderedProminent" in line]
    assert not found, f"use .buttonStyle(.main): {found}"


def test_only_the_photo_viewer_forces_dark():
    """The app follows the device, or the person's choice in Settings (`Appearance`)."""
    forced = sorted({file for file, _n, line in _swift() if re.search(r"preferredColorScheme\(\.(dark|light)\)", line)})
    assert forced == ["iOS/iOSLightboxView.swift"], forced


def test_what_slides_in_asks_about_reduce_motion():
    """`Theme.Motion.slide` fades with Reduce Motion on. A bare `.move(edge:)` always moves."""
    found = [f"{file}:{n}" for file, n, line in _swift() if ".move(edge:" in line]
    assert not found, f"use Theme.Motion.slide(from:reduceMotion:): {found}"


def test_the_crab_mark_has_a_picture_for_each_screen_density():
    """Loose files in the app, named as iOS pairs them, and not in the asset catalog: the launch screen draws this
    picture, and on the simulator it finds nothing in a catalog (a color named there came out black)."""
    folder = IOS / "Launch"
    sizes = {}
    for name in ("Mark.png", "Mark@2x.png", "Mark@3x.png"):
        data = (folder / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{name} is not a PNG"
        width, height = struct.unpack(">II", data[16:24])
        assert width == height, f"{name} is {width} x {height}, not square"
        # Color type 6 is RGB with transparency: the corners are drawn in, as the launch screen can't round them.
        assert data[25] == 6, f"{name} has no transparency, so no rounded corners"
        sizes[name] = width
    assert sizes == {"Mark.png": 96, "Mark@2x.png": 192, "Mark@3x.png": 288}, sizes
    assert not (IOS / "Assets.xcassets" / "Mark.imageset").exists(), "two pictures named Mark: which one is drawn?"


def test_the_app_opens_on_the_picture_the_launch_screen_showed():
    """The system draws the launch screen before the app runs: the mark, centered, at its own size. The app's first
    frame while a saved session opens (`OpeningView`) is the same picture at that size, so nothing jumps."""
    launch = re.search(r"<key>UILaunchScreen</key>\s*<dict>(.*?)</dict>", (IOS / "Info.plist").read_text(), re.S)
    assert launch, "Info.plist has no UILaunchScreen"
    keys = dict(re.findall(r"<key>(\w+)</key>\s*<string>(\w+)</string>", launch.group(1)))
    # No UIColorName: without one the background is the system's, white or black, which is what's wanted. One that
    # isn't found is drawn black, in light too.
    assert keys == {"UIImageName": "Mark"}, keys

    opening = (IOS / "OpeningView.swift").read_text()
    assert "static let markSize: CGFloat = 96" in opening, "the Mark picture is 96 points: the launch screen's size"
    assert "BrandMark(size: Self.markSize)" in opening
    assert "Color(.systemBackground)" in opening, "the launch screen's background, when it names none"
    assert 'UIImage(named: "Mark")' in (IOS / "BrandMark.swift").read_text(), (
        "SwiftUI's Image(\"Mark\") looks only in asset catalogs: the mark's files are loose, for the launch screen")
    assert "clipShape" not in (IOS / "BrandMark.swift").read_text(), (
        "the corners are in the picture: clipped again here, the app's mark and the launch screen's differ")

    # The form isn't drawn until the app knows nobody is signed in.
    root = (IOS / "LumiverbiOSApp.swift").read_text()
    assert "} else if !appState.isOpeningLastSession {" in root
    assert "OpeningView(appState: appState)" in root
