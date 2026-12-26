# ruff: noqa: F811 — pytest fixtures are named as parameters
"""GET /v1/query/around: what was taken around a day of the year in the years before it (the iPhone app's
Around this week), against the real API and its database."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from tests.test_library_access import _key, _person, _set
from tests.test_scans_api import File, _library, _ok, _scan, env  # noqa: F401 — the shared fixture

pytestmark = pytest.mark.slow
TAKEN = {
    "2025-12-26a": "2025-12-26 08:00", "2025-12-26b": "2025-12-26 13:00", "2025-12-26v": "2025-12-26 12:00",
    "2024-first": "2024-12-19 00:00", "2024-last": "2025-01-02 23:59:59",
    "2024-before": "2024-12-18 23:59:59", "2024-after": "2025-01-03 00:00",
    "2020-video": "2020-12-24 10:00",
    "2019-january": "2020-01-01 09:00",  # around 26 December 2019
    "this-year": "2026-12-25 10:00", "summer": "2023-07-01 10:00",
    "leap": "2012-02-27 10:00", "no-leap": "2015-02-27 10:00", "trashed": "2018-12-26 10:00", "undated": None,
}


def _dated(env, library: str, taken: dict[str, str | None]) -> dict[str, str]:
    clips = _scan(env, library, [File(f"{name}.jpg", f"{library}{name}") for name in taken], headers=env.admin).uploaded
    ids = {name: clips[f"{name}.jpg"] for name in taken}
    with env.db.begin() as conn:
        for name, when in taken.items():
            # Its last change, for the one with no date of its own, is around the day too.
            conn.execute(text("UPDATE assets SET taken_at = CAST(:t AS timestamp) AT TIME ZONE 'UTC',"
                              " file_mtime = '2025-12-26 10:00Z', media_type = :k WHERE asset_id = :a"),
                         {"t": when, "a": ids[name], "k": "video" if name.endswith(("v", "video")) else "image"})
    return ids


@pytest.fixture(scope="module")
def years(env):
    """Two libraries, and someone who sees only the first."""
    a, b = _library(env), _library(env)
    clips = _dated(env, a, TAKEN)
    other = _dated(env, b, {"elsewhere": "2015-12-28 10:00", "same-day": "2025-12-27 10:00"})
    assert env.client.delete(f"/v1/assets/{clips['trashed']}", headers=env.admin).status_code in (200, 204)
    user = _person(env, f"around-{uuid.uuid4().hex[:8]}@example.com", "viewer")
    _set(env, b, user, "none")
    return SimpleNamespace(a=a, b=b, clips=clips, other=other, viewer=_key(env, user, "viewer"))


def _around(env, headers, day="2026-12-26", **params) -> list[dict]:
    return _ok(env.client.get("/v1/query/around", params={"day": day, **params}, headers=headers))["years"]


def test_each_earlier_year_with_something_the_latest_first(env, years):
    found = _around(env, years.viewer)
    assert [(y["year"], y["count"], y["videos"]) for y in found] == [
        (2025, 3, 1), (2024, 2, 0), (2020, 1, 1), (2019, 1, 0)]
    assert [(y["date_from"], y["date_to"]) for y in found][:2] == [
        ("2025-12-26", "2025-12-26"), ("2024-12-19", "2025-01-02")]
    assert [(y["date_from"], y["date_to"]) for y in found][-1] == ("2020-01-01", "2020-01-01"), "the days it was taken"
    covers = {y["year"]: y["cover_asset_id"] for y in found}
    assert covers[2025] == years.clips["2025-12-26b"], "a photo, the nearest to the day: not the nearer video"
    assert covers[2020] == years.clips["2020-video"], "a video when there's no photo"


def test_the_days_given_find_the_same_clips(env, years):
    """What a card counts is what its days list, but for files with no date of their own: those come last, so
    the app leaves them out by stopping at the first."""
    for year in _around(env, years.viewer):
        items = _ok(env.client.get("/v1/query", params=[
            ("f", f"library:{years.a}"), ("f", f"date:{year['date_from']},{year['date_to']}")],
            headers=years.viewer))["items"]
        dated = [i for i in items if i["taken_at"]]
        assert len(dated) == year["count"] and items[:len(dated)] == dated, year
        undated = [years.clips["undated"]] if year["year"] == 2025 else []
        assert [i["asset_id"] for i in items[len(dated):]] == undated, year


def test_only_the_libraries_named_and_never_one_they_cant_see(env, years):
    # An admin's every library holds other tests' clips too: named, these two.
    both = _around(env, env.admin, library_id=[years.a, years.b])
    assert [(y["year"], y["count"]) for y in both] == [(2025, 4), (2024, 2), (2020, 1), (2019, 1), (2015, 1)]
    assert [(y["year"], y["count"]) for y in _around(env, env.admin, library_id=years.b)] == [(2025, 1), (2015, 1)]
    r = env.client.get("/v1/query/around", params={"day": "2026-12-26", "library_id": [years.a, years.b]},
                       headers=years.viewer)
    assert r.status_code == 404, r.text


def test_how_many_days_either_side(env, years):
    assert [(y["year"], y["count"]) for y in _around(env, years.viewer, within=0)] == [(2025, 3)]
    assert [(y["year"], y["count"]) for y in _around(env, years.viewer, within=30)] == [
        (2025, 3), (2024, 4), (2020, 1), (2019, 1)]
    for bad in ("-1", "31"):
        r = env.client.get("/v1/query/around", params={"day": "2026-12-26", "within": bad}, headers=years.viewer)
        assert r.status_code == 422, bad


def test_a_leap_day_is_the_28th_in_other_years(env, years):
    for day, within, found in (("2028-02-29", 1, [2015]), ("2028-02-29", 2, [2015, 2012]),
                               ("2027-02-28", 1, [2015, 2012])):
        assert [y["year"] for y in _around(env, years.viewer, day, within=within)] == found, (day, within)


def test_nothing_earlier_is_an_empty_list(env, years):
    empty = _library(env)
    assert _around(env, env.admin, library_id=empty) == []
    assert _around(env, years.viewer, "1990-06-01") == []
    assert _around(env, years.viewer, "0001-01-01") == []
    # A phone with a wrong clock: what there is, from days in the years there are.
    assert [y["year"] for y in _around(env, years.viewer, "9999-12-26")] == [2026, 2025, 2024, 2020, 2019]
    assert [y["year"] for y in _around(env, years.viewer, "9999-01-02")] == [2026, 2025, 2020]


def test_no_public_page_asks_it(env, years):
    r = env.client.get("/v1/query/around", params={"day": "2026-12-26", "library_id": years.a})
    assert r.status_code == 401, r.text
