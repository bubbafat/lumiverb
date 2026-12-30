"""A photo's details read the same, and narrow a search the same, in every app.

Each viewer once listed a photo's camera, lens and exposure settings for
itself. The Mac's rows could be clicked to narrow the search, the iPhone's
were plain text, and the two wrote the same value in two ways.

LumiverbKit's `ClipFact` (Models/ClipFact.swift) is the one list: what each
detail is called, how its value is written (as the file's EXIF has it, with
nothing worked out), and the filter a tap on it makes. This reads the apps'
Swift for a screen that writes a detail for itself again, so it fails here
and not as a row that can't be tapped.

It also reads the models for a name the decoder can't reach. The apps turn
the server's snake case into camel case, which capitalizes the letter after
a digit too: `focal_length_35mm` is `focalLength35Mm`. Spelled
`focalLength35mm`, it was never read, and nothing said so.

No GitHub check builds the apps, and both of these build fine."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

APP = Path(__file__).resolve().parents[1] / "clients" / "lumiverb-app" / "Sources"
KIT = APP / "LumiverbKit" / "Sources" / "LumiverbKit"

# The viewers: each draws a photo's details from the shared list.
VIEWERS = [APP / "iOS" / "iOSLightboxView.swift", KIT / "Views" / "LightboxView.swift"]

# A camera detail written out by hand: an aperture, a focal length, an ISO,
# or the model's own text for the camera or the shutter speed.
BY_HAND = re.compile(r'f/%\.1f|%\.0fmm|"ISO \\\(|\bexposureDescription\b|\bcameraDescription\b')

# A property whose name has a letter straight after a digit.
UNREACHABLE = re.compile(r"\b(?:let|var)\s+(\w*[a-z]\d+[a-z]\w*)\s*:")


def screens() -> list[Path]:
    """Every file that draws: the two apps' own, and the shared views."""
    return sorted(
        path
        for folder in (APP / "iOS", APP / "macOS", KIT / "Views")
        if folder.is_dir()
        for path in folder.rglob("*.swift")
    )


@pytest.mark.parametrize("viewer", VIEWERS, ids=lambda path: path.name)
def test_a_viewer_draws_details_from_the_shared_list(viewer: Path) -> None:
    assert "cameraFacts" in viewer.read_text(), (
        f"{viewer.name} doesn't draw a photo's camera details from `cameraFacts` "
        "(Models/ClipFact.swift). Listed by hand, they stop matching the other apps."
    )


def test_no_screen_writes_a_camera_detail_for_itself() -> None:
    by_hand = [
        f"{path.relative_to(APP)}:{number}: {line.strip()}"
        for path in screens()
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if BY_HAND.search(line)
    ]
    assert not by_hand, (
        "These write a camera detail themselves. Draw it from `ClipFact` "
        "(Models/ClipFact.swift), which also says what a tap on it narrows to:\n"
        + "\n".join(by_hand)
    )


def test_every_name_the_server_sends_can_be_read() -> None:
    unreachable = []
    for path in sorted((KIT / "Models").rglob("*.swift")):
        text = path.read_text()
        if "CodingKeys" in text:
            continue  # it names its own keys
        unreachable += [
            f"{path.relative_to(APP)}:{number}: {found.group(1)}"
            for number, line in enumerate(text.splitlines(), 1)
            if (found := UNREACHABLE.search(line))
        ]
    assert not unreachable, (
        "The decoder capitalizes the letter after a digit (`focal_length_35mm` is "
        "`focalLength35Mm`), so these are never read:\n" + "\n".join(unreachable)
    )
