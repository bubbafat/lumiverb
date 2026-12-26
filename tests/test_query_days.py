# ruff: noqa: F811 — pytest fixtures are named as parameters
"""GET /v1/query/days, how many clips each day of a list has (the iPhone app's handle for jumping through the years),
against the real API and its database."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from tests.test_around import _dated
from tests.test_library_access import _key, _person, _set
from tests.test_scans_api import _library, _ok, env  # noqa: F401 — the shared fixture

pytestmark = pytest.mark.slow
TAKEN = {
    "2025-late": "2025-12-26 23:59:59", "2025-noon": "2025-12-26 12:00", "2025-video": "2025-12-26 00:00",
    "2025-day-before": "2025-12-25 10:00", "2019-video": "2019-03-02 10:00", "trashed": "2018-12-26 10:00",
    "undated-1": None, "undated-2": None,
}


@pytest.fixture(scope="module")
def listed(env):
    """Two libraries, and someone who sees only the first."""
    a, b = _library(env), _library(env)
    clips = _dated(env, a, TAKEN)
    _dated(env, b, {"elsewhere": "2015-12-28 10:00", "same-day": "2025-12-26 10:00"})
    assert env.client.delete(f"/v1/assets/{clips['trashed']}", headers=env.admin).status_code in (200, 204)
    user = _person(env, f"days-{uuid.uuid4().hex[:8]}@example.com", "viewer")
    _set(env, b, user, "none")
    return SimpleNamespace(a=a, b=b, clips=clips, viewer=_key(env, user, "viewer"))


def _get(env, headers, path, *f):
    return env.client.get(path, params=[("f", each) for each in f], headers=headers)


def _days(env, headers, *f) -> tuple[list, int]:
    found = _ok(_get(env, headers, "/v1/query/days", *f))
    return [(d["day"], d["count"]) for d in found["days"]], found["undated"]


def test_each_day_with_something_the_latest_first(env, listed):
    assert _days(env, listed.viewer) == ([("2025-12-26", 3), ("2025-12-25", 1), ("2019-03-02", 1)], 2)


def test_the_same_filters_as_the_list(env, listed):
    assert _days(env, listed.viewer, "media:video") == ([("2025-12-26", 1), ("2019-03-02", 1)], 0)
    assert _days(env, listed.viewer, "date:2025-12-25,2025-12-25") == ([("2025-12-25", 1)], 0)
    # Favorites are the asker's own.
    _ok(env.client.put(f"/v1/assets/{listed.clips['2019-video']}/rating", json={"favorite": True}, headers=env.admin))
    scope = f"library:{listed.a}"
    assert _days(env, env.admin, scope, "favorite:yes") == ([("2019-03-02", 1)], 0)
    assert _days(env, listed.viewer, scope, "favorite:yes") == ([], 0)


def test_only_what_the_caller_can_see(env, listed):
    both = f"library:{listed.a},{listed.b}"
    assert _days(env, env.admin, both) == (
        [("2025-12-26", 4), ("2025-12-25", 1), ("2019-03-02", 1), ("2015-12-28", 1)], 2)
    assert _days(env, listed.viewer, both) == _days(env, listed.viewer)
    assert _days(env, listed.viewer, f"library:{listed.b}") == ([], 0)
    assert _get(env, None, "/v1/query/days", f"library:{listed.a}").status_code == 401


def test_as_the_list_has_them(env, listed):
    items = _ok(_get(env, listed.viewer, "/v1/query"))["items"]
    days, undated = _days(env, listed.viewer)
    assert [i["taken_at"] and i["taken_at"][:10] for i in items] == [
        day for day, count in days for _ in range(count)] + [None] * undated


def test_a_text_search_has_no_days(env, listed):
    r = _get(env, listed.viewer, "/v1/query/days", "query:beach")
    assert r.status_code == 400, r.text
