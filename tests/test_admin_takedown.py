# ruff: noqa: F811 — pytest fixtures are named as parameters
"""What an account admin can take down, whoever made it (Robert, Dec 25): a photo out of anyone's shared or public
project, or the project back to private; never what's in a private one, or the rest of a project that's someone
else's. What a person made is settled when they're removed, and a library says which public projects show its photos.
Against the real API and databases (tests/test_scans_api.py's accounts)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import text

from src.server.database import get_control_session
from src.server.repository.control_plane import PublicProjectRepository, UserRepository
from src.server.repository.ratings import RatingRepository
from tests.test_library_access import _key, _person, _set
from tests.test_scans_api import (  # noqa: F401 — the shared fixture
    File,
    _library,
    _ok,
    _scan,
    env,
)

pytestmark = pytest.mark.slow


@pytest.fixture
def place(env):
    """Two libraries with two photos and one; Ann, who made projects as an admin, and the admin who looks after them."""
    word = uuid.uuid4().hex[:8]
    trips, family = _library(env), _library(env)
    clips = _scan(env, trips, [File("one.jpg", f"one{word}"), File("two.jpg", f"two{word}")], headers=env.admin).uploaded
    home = _scan(env, family, [File("home.jpg", f"home{word}")], headers=env.admin).uploaded["home.jpg"]
    ann, boss = _person(env, f"ann-{word}@example.com", "admin"), _person(env, f"boss-{word}@example.com", "admin")
    ann_key, key_id = _key(env, ann, "admin", with_id=True)
    return SimpleNamespace(env=env, trips=trips, family=family, one=clips["one.jpg"], two=clips["two.jpg"], home=home,
                           ann=ann, ann_key=ann_key, ann_key_id=key_id, boss=boss, boss_key=_key(env, boss, "admin"),
                           word=word)


def _project(place, visibility: str, *clips: str, by=None, name: str | None = None) -> str:
    env = place.env
    with patch("src.server.api.routers.projects.person_confirms"):
        return _ok(env.client.post("/v1/projects", headers=by or place.ann_key, json={
            "name": name or f"Ann's {visibility}", "visibility": visibility,
            "asset_ids": list(clips or (place.one, place.two))}), 201)["project_id"]


def _change(place, project: str, body: dict, by=None):
    return place.env.client.patch(f"/v1/projects/{project}", json=body, headers=by or place.boss_key)


def _take_out(place, project: str, *clips: str, by=None):
    return place.env.client.request("DELETE", f"/v1/projects/{project}/assets", json={"asset_ids": list(clips)},
                                    headers=by or place.boss_key)


def _page(place, project: str) -> list[str] | None:
    """What a visitor sees of it: its clips, or None when there's no such page."""
    r = place.env.client.get(f"/v1/public/projects/{project}/assets")
    return None if r.status_code == 404 else [i["asset_id"] for i in _ok(r)["items"]]


def _clips(place, project: str, by) -> list[str]:
    return [i["asset_id"] for i in _ok(place.env.client.get(f"/v1/projects/{project}/assets", headers=by))["items"]]


def _row(place, project: str):
    with place.env.db.connect() as conn:
        return conn.execute(text("SELECT owner_user_id, visibility, cover_asset_id FROM projects WHERE project_id = :p"),
                            {"p": project}).first()


@pytest.mark.parametrize("visibility", ["shared", "public"])
def test_an_admin_takes_a_photo_out_of_someone_elses_project(place, visibility):
    project = _project(place, visibility)
    _ok(_change(place, project, {"cover_asset_id": place.one}, by=place.ann_key))
    assert _ok(_take_out(place, project, place.one)) == {"removed": 1}
    assert _clips(place, project, place.ann_key) == [place.two]
    assert _row(place, project).cover_asset_id is None, "the photo taken out isn't its cover"
    assert _page(place, project) == ([place.two] if visibility == "public" else None)
    assert place.env.client.get(f"/v1/assets/{place.one}", headers=place.boss_key).status_code == 200, "no photo goes"


@pytest.mark.parametrize("visibility, archived", [("shared", False), ("public", False), ("public", True)])
def test_an_admin_makes_someone_elses_project_private(place, visibility, archived):
    """Its page closes at once, and only its owner sees it from then: the admin can't open or change it again."""
    project = _project(place, visibility)
    if archived:
        _ok(_change(place, project, {"status": "archived"}, by=place.ann_key))
        assert _page(place, project) is not None, "an archived project's page stays open"
    assert _ok(_change(place, project, {"visibility": "private"}))["visibility"] == "private"
    assert _page(place, project) is None
    with get_control_session() as session:
        assert PublicProjectRepository(session).get(project) is None
    assert place.env.client.get(f"/v1/projects/{project}", headers=place.boss_key).status_code == 404
    assert _clips(place, project, place.ann_key) == [place.one, place.two]
    for refused in (_change(place, project, {"visibility": "shared"}), _change(place, project, {"visibility": "private"}),
                    _take_out(place, project, place.one)):
        assert refused.status_code == 403


@pytest.mark.parametrize("visibility", ["shared", "public"])
def test_the_rest_of_the_project_is_its_owners(place, visibility):
    project = _project(place, visibility, place.one)
    client, boss = place.env.client, place.boss_key
    before = _ok(client.get(f"/v1/projects/{project}", headers=boss))
    for body in ({"name": "Mine"}, {"description": "x"}, {"sort_order": "taken_at"}, {"status": "archived"},
                 {"cover_asset_id": place.one}, {"visibility": "private", "name": "Mine"},
                 {"visibility": "shared" if visibility == "public" else "public"}):
        assert _change(place, project, body).status_code == 403, body
    assert client.post(f"/v1/projects/{project}/assets", json={"asset_ids": [place.two]}, headers=boss).status_code == 403
    assert client.delete(f"/v1/projects/{project}", headers=boss).status_code == 403
    assert _ok(client.get(f"/v1/projects/{project}", headers=boss)) == before


def test_a_private_project_is_only_its_owners(place):
    project = _project(place, "private")
    assert place.env.client.get(f"/v1/projects/{project}", headers=place.boss_key).status_code == 404
    assert _change(place, project, {"visibility": "private"}).status_code == 403
    assert _take_out(place, project, place.one).status_code == 403
    assert _clips(place, project, place.ann_key) == [place.one, place.two]


def test_only_an_account_admin_takes_down_what_others_made(place):
    """Not an editor, nor someone who runs the library its photos are in; nor an admin's key of a lower role."""
    env, project = place.env, _project(place, "public")
    editor = _person(env, f"ed-{place.word}@example.com", "editor")
    _set(env, place.trips, editor, "admin")
    for by in (_key(env, editor, "editor"), _key(env, place.boss, "editor")):
        assert _change(place, project, {"visibility": "private"}, by=by).status_code == 403
        assert _take_out(place, project, place.one, by=by).status_code == 403
    assert _page(place, project) == [place.one, place.two]


def _remove(place, by=None):
    r = place.env.client.delete(f"/v1/users/{place.ann}", headers=by or place.boss_key)
    assert r.status_code == 204, r.text


def test_removing_someone_settles_their_projects(place):
    """Shared and public ones are the admin's who removed them, as they were, with those made by a key; private ones
    are deleted, in the trash or not. No photo is."""
    env, mine = place.env, place.ann_key
    shared, public = _project(place, "shared"), _project(place, "public", place.one)
    private, trashed = _project(place, "private"), _project(place, "private")
    binned = _project(place, "shared")
    for project in (trashed, binned):
        assert env.client.delete(f"/v1/projects/{project}", headers=mine).status_code == 204
    with env.db.begin() as conn:  # the person's own, signed in, beside those their key made
        conn.execute(text("UPDATE projects SET owner_user_id = :a WHERE project_id = ANY(:p)"),
                     {"a": place.ann, "p": [shared, private]})
    others = _project(place, "private", by=_key(env, _person(env, f"else-{place.word}@example.com", "editor"), "editor"))

    asked = f"/v1/users/{place.ann}/projects"
    assert _ok(env.client.get(asked, headers=place.boss_key)) == {"shared": 2, "private": 1}, "those out of the trash"
    _remove(place, by=place.boss_key)

    assert [_row(place, p) for p in (private, trashed)] == [None, None]
    heir = _row(place, shared).owner_user_id
    assert heir.startswith("key:") and {_row(place, p).owner_user_id for p in (public, binned)} == {heir}
    assert _row(place, others) is not None, "nobody else's"
    assert _page(place, public) == [place.one]
    assert _clips(place, shared, place.boss_key) == [place.one, place.two]
    _ok(_change(place, public, {"name": "Looked after"}))  # theirs to change now
    assert env.client.delete(f"/v1/projects/{shared}", headers=place.boss_key).status_code == 204
    assert _ok(env.client.get(f"/v1/assets/{place.two}", headers=place.boss_key))
    assert env.client.get(asked, headers=place.boss_key).status_code == 404


def test_removing_someone_can_be_asked_again_when_it_fails_part_way(place):
    """They go last: a failure before that never leaves projects whose owner is gone."""
    env = place.env
    shared, private = _project(place, "shared", place.one), _project(place, "private", place.one)
    with patch.object(RatingRepository, "delete_for_user", side_effect=RuntimeError("no database")), \
            pytest.raises(RuntimeError):
        env.client.delete(f"/v1/users/{place.ann}", headers=place.boss_key)
    with get_control_session() as session:
        assert UserRepository(session).get_by_id(place.ann) is not None
    _remove(place)
    assert _row(place, private) is None and _row(place, shared).owner_user_id != place.ann


def test_an_admins_key_that_removes_its_own_maker_leaves_nobody_to_have_them(place):
    """Then it's nobody's, which any account admin can change."""
    project = _project(place, "public")
    _remove(place, by=place.ann_key)
    assert _row(place, project).owner_user_id is None
    _ok(_change(place, project, {"visibility": "private"}))
    assert _page(place, project) is None


def test_removing_someone_puts_nothing_more_on_their_public_page(place):
    """A page shows what its owner sees. Ann, no longer an admin, can't see the family library since it's private, so
    visitors don't see its photo; nor do they once an admin, who sees every library, has the project."""
    env = place.env
    project = _project(place, "public", place.one, place.home)
    with get_control_session() as session:
        ann = UserRepository(session).get_by_id(place.ann)
        ann.role = "editor"
        session.add(ann)
        session.commit()
    assert _page(place, project) == [place.one, place.home]
    with env.db.begin() as conn:
        conn.execute(text("UPDATE libraries SET private = true WHERE library_id = :l"), {"l": place.family})
    assert _page(place, project) == [place.one]
    _remove(place)
    assert _page(place, project) == [place.one]


def test_only_an_admin_asks_how_many_projects_someone_has(place):
    env = place.env
    editor = _key(env, _person(env, f"ask-{place.word}@example.com", "editor"), "editor")
    assert env.client.get(f"/v1/users/{place.ann}/projects", headers=editor).status_code == 403
    assert env.client.get("/v1/users/usr_nobody/projects", headers=place.boss_key).status_code == 404


def test_a_library_says_which_public_projects_show_its_photos(place):
    """Private or not: a page shows what its owner sees. One whose owner can't see the library isn't among them."""
    env = place.env
    picks = _project(place, "public", place.home, name="picks")
    _project(place, "public", place.one, name="Trips only")
    _project(place, "shared", place.home, name="Shared")
    album = _project(place, "public", place.one, place.home, name="Album")
    gone = _project(place, "public", place.home, name="In the trash")
    assert env.client.delete(f"/v1/projects/{gone}", headers=place.ann_key).status_code == 204

    def shown() -> list[dict]:
        return _ok(env.client.get(f"/v1/libraries/{place.family}/people", headers=place.boss_key))["public_projects"]

    both = [{"project_id": album, "name": "Album"}, {"project_id": picks, "name": "picks"}]
    assert shown() == both
    _ok(env.client.patch(f"/v1/libraries/{place.family}", json={"private": True}, headers=place.boss_key))
    assert shown() == both and _page(place, picks) == [place.home], "still on them"

    with get_control_session() as session:
        ann = UserRepository(session).get_by_id(place.ann)
        ann.role = "editor"
        session.add(ann)
        session.commit()
    assert shown() == [] and _page(place, picks) == [], "Ann can't see it any more, so nor do visitors"
