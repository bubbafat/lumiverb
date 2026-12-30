"""Where a search can be changed, everything that narrows it is in sight.

The iPhone app offers a search's common choices as buttons (`FilterPicks`:
people, photos or videos, favorites, dates). A list can be narrowed by much
more: a camera, a lens, an exposure setting or a tag tapped in a photo's
details, a folder. `FilterChicletBar` says each of those and lets go of it.

A library's search panel once drew the choices without the rest, so opening
the search hid what the photos were narrowed by, with no way to change it
there. This reads the app's Swift for a screen that draws the choices alone,
so it fails here and not as filters nobody can see.

No GitHub check builds the apps, and this builds fine."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

APP = Path(__file__).resolve().parents[1] / "clients" / "lumiverb-app" / "Sources"


def test_the_choices_never_come_without_the_rest() -> None:
    alone = [
        str(path.relative_to(APP))
        for path in sorted((APP / "iOS").rglob("*.swift"))
        if path.name != "FilterPicks.swift"
        and "FilterPicks(" in (text := path.read_text())
        and "FilterChicletBar(" not in text
    ]
    assert not alone, (
        "These draw a search's choices (`FilterPicks`) without what else narrows it. Draw "
        "`FilterChicletBar(browseState:besides: BrowseFilter.picks)` with them:\n" + "\n".join(alone)
    )
