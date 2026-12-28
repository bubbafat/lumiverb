"""A sheet in the apps that can stand at less than full height says so with
`presentationDetents`, and the system then draws it as glass: what is behind it
shows through. Over a photo, the photo decides whether its text can be read. Each
such sheet takes a solid background, `solidSheet()` (LumiverbKit's
Views/SolidSheet.swift), on the line after."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

APP = Path(__file__).resolve().parents[1] / "clients" / "lumiverb-app" / "Sources"


def test_a_sheet_that_sets_its_height_is_solid():
    sheets, glass = 0, []
    for file in sorted(APP.rglob("*.swift")):
        lines = [line.strip() for line in file.read_text().splitlines()]
        for n, line in enumerate(lines):
            if line.startswith(".presentationDetents("):
                sheets += 1
                if lines[n + 1 : n + 2] != [".solidSheet()"]:
                    glass.append(f"{file.relative_to(APP)}:{n + 1}")
    assert sheets, "no sheet sets its height: has presentationDetents moved?"
    assert not glass, f"add .solidSheet() on the line after presentationDetents: {glass}"
