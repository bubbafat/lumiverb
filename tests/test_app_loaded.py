"""A screen in the apps never says "nothing here" before the server has.

When a page opens, or the photo viewer moves to another photo, the app asks
the server and has no answer for a moment. A page that reads that moment as
an answer draws "No photos", an empty heart or a missing button, and draws
again when the answer comes: a blink, and now and then one that stays.

LumiverbKit's `Loaded` (State/Loaded.swift) keeps "not known yet" apart from
"nothing" and from "didn't load", and `WhenLoaded` draws a list from one.
This reads the apps' Swift for the shape those replaced, a list that is
"empty and not loading", so one that comes back fails here and not on a
person's screen.

No GitHub check builds the apps, and a blink builds fine."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

APP = Path(__file__).resolve().parents[1] / "clients" / "lumiverb-app" / "Sources"
KIT = APP / "LumiverbKit" / "Sources" / "LumiverbKit"

# What each of these holds as a `Loaded`. Taking one back to a list and a
# loading flag brings the blink back with it.
LOADED = {
    "State/BrowseState.swift": "clipDetail clipRating",
    "State/PeopleState.swift": "peopleList faces",
    "State/CollectionsState.swift": "projects assets",
    "State/ClusterReviewState.swift": "groups",
    "State/FavoritesState.swift": "list",
    "Views/FaceOverlayView.swift": "onPhoto",
    "../../../iOS/iOSFaceOverlayView.swift": "onPhoto",
}

# A list that is empty while nothing is loading. True too for the moment
# between a page coming up and its first question, and for good when an
# answer is dropped: neither is the server saying "nothing".
EMPTY_AND_NOT_LOADING = re.compile(
    r"(?<!!)\b[\w.]*\.isEmpty\b.*&&\s*!\s*[\w.]*(?:[Ll]oading|[Rr]efreshing|[Ff]etching)\w*"
    r"|!\s*[\w.]*(?:[Ll]oading|[Rr]efreshing|[Ff]etching)\w*\s*&&.*(?<!!)\b[\w.]*\.isEmpty\b"
)

# Where that shape stays, and why it is right there.
EMPTY_AND_NOT_LOADING_KEPT = {
    "LumiverbKit/Sources/LumiverbKit/Views/DateGroupedGrid.swift":
        "everything listed was trashed from this page: it has photos, and none are left to draw",
    "macOS/BrowseWindow.swift":
        "the Mac's main grid: its loading flag is set in the same step as the library, so there is no moment between",
}

# A message that says nothing is here.
SAYS_NOTHING = re.compile(r'ContentUnavailableView|\bemptyState\(|Text\("(?:No|Nothing|None|Nobody)\b')

# Pages that say it without a `Loaded`, and what tells them it is true.
SAYS_NOTHING_ITS_OWN_WAY = {
    "LumiverbKit/Sources/LumiverbKit/Views/DateGroupedGrid.swift":
        "everything listed was trashed from this page",
    "iOS/PhotosPage.swift":
        "the main grid: `hasMoreAssets` is true until the server has answered, and a search sets `isSearching`"
        " in the same step as its words",
    "iOS/AroundThisWeek.swift":
        "a year's days, in the main grid's state: `hasMoreAssets` is true until the server has answered",
    "iOS/SearchTab.swift":
        "search: `isSearching` and `isFindingSimilar` are set in the same step as what is searched for",
    "iOS/PhotosTab.swift":
        "libraries arrive with the sign-in itself, so an empty list is the server's word",
    "macOS/BrowseWindow.swift":
        "the Mac's main grid and search: the same flags as the iPhone's",
}


def _swift() -> list[Path]:
    return sorted(p for p in APP.rglob("*.swift") if "Tests" not in p.parts)


def _name(path: Path) -> str:
    return path.relative_to(APP).as_posix()


def _code(path: Path) -> list[tuple[int, str]]:
    """The file's lines that aren't comments."""
    return [(n, line) for n, line in enumerate(path.read_text().splitlines(), 1) if not line.lstrip().startswith("//")]


def test_not_known_yet_has_one_home():
    loaded = (KIT / "State" / "Loaded.swift").read_text()
    assert "public struct Loaded<Subject: Hashable, Value>" in loaded
    # What draws, what acts, and what waits are three different questions.
    for member in ("var value: Value?", "var shown: Value?", "var isWaiting: Bool", "var problem: String?"):
        assert member in loaded, f"Loaded lost `{member}`"
    assert "var isNone: Bool { value?.isEmpty == true }" in loaded, (
        "`isNone` is true only once the server has answered with nothing")
    assert "struct WhenLoaded" in (KIT / "Views" / "WhenLoaded.swift").read_text()


@pytest.mark.parametrize("path, names", LOADED.items())
def test_what_a_page_waits_for_is_a_loaded(path: str, names: str):
    text = (KIT / path).read_text()
    for name in names.split():
        assert re.search(rf"\bvar {name} = Loaded<", text), (
            f"{path}: `{name}` is no longer a Loaded. A list and a loading flag can't say 'not known yet':"
            " the page reads the gap between them as 'nothing here'")


def test_nothing_is_empty_and_not_loading():
    found = {(_name(path), n, line.strip()) for path in _swift() for n, line in _code(path)
             if EMPTY_AND_NOT_LOADING.search(line)}
    left = sorted(f"{name}:{n}: {line}" for name, n, line in found if name not in EMPTY_AND_NOT_LOADING_KEPT)
    assert left == [], (
        "'empty and not loading' is also true before the first question is asked. Hold the list in a Loaded"
        " and draw it with WhenLoaded (or ask `isNone`), or add the file to EMPTY_AND_NOT_LOADING_KEPT with why"
        " it is right there:\n" + "\n".join(left))
    stale = sorted(set(EMPTY_AND_NOT_LOADING_KEPT) - {name for name, _, _ in found})
    assert stale == [], f"kept, and not there any more: take it out of EMPTY_AND_NOT_LOADING_KEPT: {stale}"


def test_a_page_that_says_nothing_is_here_knows_it():
    says = {_name(path) for path in _swift() if any(SAYS_NOTHING.search(line) for _, line in _code(path))}
    knows = {_name(path) for path in _swift()
             if re.search(r"\bWhenLoaded\(|\.isNone\b", path.read_text())}
    left = sorted(says - knows - set(SAYS_NOTHING_ITS_OWN_WAY))
    assert left == [], (
        "these say nothing is here without a Loaded behind it. Draw the list with WhenLoaded, whose `nothing:`"
        " shows only once the server has answered with none, or add the file to SAYS_NOTHING_ITS_OWN_WAY with"
        f" what tells it so: {left}")
    stale = sorted(set(SAYS_NOTHING_ITS_OWN_WAY) - (says - knows))
    assert stale == [], f"listed, and no longer so: take it out of SAYS_NOTHING_ITS_OWN_WAY: {stale}"


def test_a_star_that_could_not_be_saved_is_said():
    """A save tried with `try?` alone fails without a word, and the star goes on looking saved. One clip's go through
    BrowseState.saveRating, which says so; a selection's say so where they're sent."""
    found = [f"{_name(path)}:{n}: {line.strip()}" for path in _swift() if path.name != "APIClient.swift"
             for n, line in _code(path) if re.search(r"\.updateRating\(|try\?.*batchUpdateRatings\(", line)]
    one_way = [at for at in found if at.startswith("LumiverbKit/Sources/LumiverbKit/State/BrowseState.swift:")]
    assert found == one_way and len(one_way) == 2, (
        "save one clip's stars, heart or color with BrowseState.saveRating, and a selection's in a do/catch that"
        " sets a notice:\n" + "\n".join(found))


@pytest.mark.parametrize("line, is_it", [
    ("if people.isEmpty && !isLoadingPeople {", True),
    ("} else if browseState.assets.isEmpty && !browseState.isLoadingAssets {", True),
    ("var isNone: Bool { !isLoading && items.isEmpty }", True),
    ("if items.isEmpty && error == nil && !state.isRefreshing { nothing }", True),
    ("if isLoadingPeople && peopleList.value != nil { ProgressView() }", False),
    ("if collectionsState.isLoadingList && collectionsState.collections.isEmpty { ProgressView() }", False),
    ("if loadedAssetId == assetId, !faces.isEmpty { return }", False),
    ("return vm.isLoadingNearestForFace || !vm.nearestPeopleForFace.isEmpty", False),
])
def test_the_shape_looked_for(line: str, is_it: bool):
    assert bool(EMPTY_AND_NOT_LOADING.search(line)) is is_it
