"""The iPhone app stays usable with larger text and with VoiceOver.

Text and symbols grow with the text size a person chooses. A box of a fixed
size around a symbol doesn't, so the symbol is cut off: `SignBox`
(LumiverbKit's Theme/ThemeViews.swift) grows with it. A photo that opens on a
bare tap isn't a button to VoiceOver: the app's grid (`DateGroupedGrid`) and
`photoButton` make it one that says what it is.

This reads the app's Swift for the shapes those replaced. No GitHub check
builds the apps, and both look right at the usual text size."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

APP = Path(__file__).resolve().parents[1] / "clients" / "lumiverb-app" / "Sources"
VIEWS = APP / "LumiverbKit" / "Sources" / "LumiverbKit"

# A symbol and the modifiers on the lines right after it.
SYMBOL = re.compile(r"Image\(systemName:[^\n]*\)[ \t]*\n(?:[ \t]*\.[^\n]*\n)*")
FIXED_BOX = re.compile(r"\.frame\(width: \d+, height: \d+")
# A symbol that is a picture, or one whose own size is fixed too, keeps to its box.
FITS = re.compile(r"\.resizable\(|\.font\(\.system\(size:")

# Where a tap isn't on a photo, and what it is on.
OTHER_TAPS = {
    "iOSFaceOverlayView.swift": "a face on the open photo, which says who it is and is a button",
}


def _swift(folder: Path) -> list[Path]:
    found = sorted(p for p in folder.rglob("*.swift") if ".build" not in p.parts)
    assert found, f"no Swift in {folder}"
    return found


def _boxed(text: str) -> list[str]:
    return [m.group(0).splitlines()[0].strip() for m in SYMBOL.finditer(text)
            if FIXED_BOX.search(m.group(0)) and not FITS.search(m.group(0))]


def test_no_symbol_sits_in_a_box_of_a_fixed_size():
    found = {p.name: b for folder in (APP / "iOS", VIEWS) for p in _swift(folder) if (b := _boxed(p.read_text()))}
    assert not found, f"use SignBox, which grows with the text: {found}"


def test_a_tapped_photo_is_a_button_to_voiceover():
    found = [p.name for p in _swift(APP / "iOS") if ".onTapGesture" in p.read_text() and p.name not in OTHER_TAPS]
    assert not found, f"use photoButton, which says what the photo is: {found}"


def test_the_kept_taps_are_still_there():
    for name in OTHER_TAPS:
        assert ".onTapGesture" in (APP / "iOS" / name).read_text(), f"{name} has no tap now: take it off the list"


def test_it_sees_a_symbol_in_a_fixed_box():
    boxed = '    Image(systemName: "heart")\n        .foregroundColor(.red)\n        .frame(width: 30, height: 30)\n'
    assert _boxed(boxed) == ['Image(systemName: "heart")']
    assert not _boxed(boxed.replace(".foregroundColor(.red)", ".font(.system(size: 7))"))
    assert not _boxed('    Image(systemName: "heart")\n        .foregroundColor(.red)\n')
