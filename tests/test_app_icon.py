"""The iPhone app's icon set names its picture, the picture is in the repo, and it
is one the system and the App Store take: a 1024-pixel square PNG with no
transparency. An icon set that names no picture builds an app with the blank
placeholder grid for an icon, and nothing fails."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

ICON_SET = (
    Path(__file__).resolve().parents[1]
    / "clients"
    / "lumiverb-app"
    / "Sources"
    / "iOS"
    / "Assets.xcassets"
    / "AppIcon.appiconset"
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RGB = 2  # PNG colour type 2: red, green and blue, with no alpha channel


def test_the_icon_set_names_a_square_picture_without_transparency():
    images = json.loads((ICON_SET / "Contents.json").read_text())["images"]
    assert images, "the icon set lists no picture"
    for image in images:
        name = image.get("filename")
        assert name, f"an entry of the icon set names no file: {image}"
        data = (ICON_SET / name).read_bytes()
        assert data[:8] == PNG_SIGNATURE, f"{name} is not a PNG"
        width, height, _depth, colour = struct.unpack(">IIBB", data[16:26])
        assert (width, height) == (1024, 1024), f"{name} is {width} x {height}, not 1024 x 1024"
        assert colour == RGB, f"{name} has an alpha channel or a palette: save it as plain RGB"
