# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Named links (src/server/api/routers/links.py): a name for a photo, a video, a project or a library, which its
maker can point at another. It gives nobody access: it opens only what whoever follows it can see anyway, and a
name that opens nothing they can see gets the answer of one nobody has. Against the real API and databases
(tests/test_scans_api.py's accounts)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import text

from src.server.database import get_control_session
from src.server.models.control_plane import NamedLink
from src.server.repository.control_plane import PublicLibraryRepository, PublicProjectRepository
from src.server.repository.named_links import MAX_NAME, NamedLinkRepository, link_name
from tests.test_library_access import _key, _person, _set, _tenant_of
from tests.test_scans_api import (  # noqa: F401 — the shared fixture
    File,
    _error,
    _library,
    _ok,
    _scan,
    env,
)


@pytest.mark.fast
@pytest.mark.parametrize("typed, kept", [
    ("Picture of me", "picture-of-me"), ("picture-of-me", "picture-of-me"), ("  Me!  ", "me"),
    ("Café à Paris", "cafe-a-paris"), ("IMG_1234.jpg", "img-1234-jpg"), ("a/../b", "a-b"), ("2026", "2026"),
    ("--", ""), ("", ""), ("写真", ""),
])
def test_a_name_is_kept_as_lowercase_letters_numbers_and_hyphens(typed, kept):
    assert link_name(typed) == kept
    assert link_name(kept) == kept


@pytest.fixture(scope="module")
def place(env):
    """A library everyone sees with two photos and a shared project of one, the admin's own private project, a library
    Vera can't see, and the people: Ed (an editor), Vera (a viewer) and the account's admin."""
    seen, hidden = _library(env), _library(env)
    clips = _scan(env, seen, [File("trip/one.jpg", "one"), File("trip/two.jpg", "two")], headers=env.admin).uploaded
    secret = _scan(env, hidden, [File("secret.jpg", "secret")], headers=env.admin).uploaded["secret.jpg"]
    project = _ok(env.client.post("/v1/projects", headers=env.admin, json={
        "name": "The trip", "visibility": "shared", "asset_ids": [clips["trip/one.jpg"]]}), 201)["project_id"]
    private = _ok(env.client.post("/v1/projects", headers=env.admin, json={
        "name": "Not yet", "asset_ids": [clips["trip/one.jpg"]]}), 201)["project_id"]
    word = uuid.uuid4().hex[:8]
    ed, vera = _person(env, f"ed-{word}@example.com", "editor"), _person(env, f"vera-{word}@example.com", "viewer")
    for user_id in (ed, vera):
        _set(env, hidden, user_id, "none")
    return SimpleNamespace(seen=seen, hidden=hidden, one=clips["trip/one.jpg"], two=clips["trip/two.jpg"],
                           secret=secret, project=project, private=private, ed_email=f"ed-{word}@example.com",
                           ed=_key(env, ed, "editor"), vera=_key(env, vera, "viewer"))


@pytest.fixture
def name():
    return f"me-{uuid.uuid4().hex[:8]}"


def _save(env, headers, name: str, **what):
    return env.client.post("/v1/links", json={"name": name, **what}, headers=headers)


def _open(env, name: str, headers=None):
    return env.client.get(f"/v1/links/{name}", headers=headers or {})


@pytest.mark.slow
def test_a_link_stays_the_same_while_what_it_opens_changes(env, place, name):
    made = _ok(_save(env, place.ed, name.upper().replace("-", " "), asset_id=place.one), 201)
    assert (made["name"], made["title"], made["mine"]) == (name, "one.jpg", True)
    opens = {"name": name, "kind": "asset", "asset_id": place.one, "library_id": place.seen, "project_id": None,
             "public_page": False}
    assert _ok(_open(env, name, place.vera)) == opens
    assert _ok(_open(env, name.upper(), place.vera)) == opens, "typed in capitals"

    # Another photo: asked first, with what it opens now.
    asked = _error(_save(env, place.ed, name, asset_id=place.two), 409, "link_in_use")
    assert asked["details"] == {"name": name, "title": "one.jpg"} and "one.jpg" in asked["message"]
    assert _ok(_open(env, name, place.vera)) == opens, "nothing changed yet"
    assert _ok(_save(env, place.ed, name, asset_id=place.two, replace=True))["title"] == "two.jpg"
    assert _ok(_open(env, name, place.vera)) == {**opens, "asset_id": place.two}
    assert _ok(_save(env, place.ed, name, asset_id=place.two))["title"] == "two.jpg", "the same again asks nothing"

    # Another kind of thing.
    assert _ok(_save(env, place.ed, name, project_id=place.project, replace=True))["title"] == "The trip"
    for headers in (place.ed, place.vera):
        assert _ok(_open(env, name, headers)) == {
            "name": name, "kind": "project", "asset_id": None, "library_id": None, "project_id": place.project,
            "public_page": False}
    _ok(_save(env, place.ed, name, library_id=place.seen, replace=True))
    assert _ok(_open(env, name, place.vera)) == {**opens, "kind": "library", "asset_id": None}

    # Ended: it opens nothing, for its maker too, and the name can be used again.
    assert env.client.delete(f"/v1/links/{name}", headers=place.ed).status_code == 204
    assert _open(env, name, place.ed).status_code == 404
    _ok(_save(env, place.vera, name, asset_id=place.one), 201)


@pytest.mark.slow
def test_a_link_gives_nobody_access(env, place):
    """Someone who can't see what it opens, someone in another account and someone signed out are each told just what
    they're told of a name nobody has."""
    links = {f"{kind}-{uuid.uuid4().hex[:8]}": what for kind, what in (
        ("photo", {"asset_id": place.secret}), ("library", {"library_id": place.hidden}))}
    links[f"project-{uuid.uuid4().hex[:8]}"] = {"project_id": place.private}
    for link, what in links.items():
        _ok(_save(env, env.admin, link, **what), 201)
        _ok(_open(env, link, env.admin))
        # Vera sees neither the library nor someone's private project.
        for headers in (place.vera, env.other, None):
            r, unknown = _open(env, link, headers), _open(env, "nobody-has-this", headers)
            assert (r.status_code, r.json()) == (unknown.status_code, unknown.json()), (link, headers)
            assert r.status_code == (404 if headers else 401), (link, headers)
    assert "404" not in _open(env, "nobody-has-this", place.vera).text


@pytest.mark.slow
def test_whats_public_opens_for_anyone(env, place, name):
    """Signed out, a public library, a photo in it and a public project open; someone from another account gets the
    project's public page, and those who can open it in the app, a viewer too, get it there."""
    library = _library(env)
    clip = _scan(env, library, [File("p.jpg", f"public {name}")], headers=env.admin).uploaded["p.jpg"]
    project = _ok(env.client.post("/v1/projects", headers=env.admin, json={
        "name": "Shown", "visibility": "shared", "asset_ids": [clip]}), 201)["project_id"]
    for suffix, what in (("lib", {"library_id": library}), ("photo", {"asset_id": clip}),
                         ("proj", {"project_id": project})):
        _ok(_save(env, env.admin, f"{name}-{suffix}", **what), 201)
        assert _open(env, f"{name}-{suffix}").status_code == 401
    with get_control_session() as session:
        PublicLibraryRepository(session).upsert(library, _tenant_of(env))
        PublicProjectRepository(session).upsert(project, _tenant_of(env))

    assert _ok(_open(env, f"{name}-lib"))["library_id"] == library
    assert _ok(_open(env, f"{name}-photo"))["asset_id"] == clip
    for headers in (None, env.other):
        opened = _ok(_open(env, f"{name}-proj", headers))
        assert (opened["project_id"], opened["public_page"]) == (project, True)
    for headers in (place.ed, place.vera):
        assert _ok(_open(env, f"{name}-proj", headers))["public_page"] is False
    # Only a name's look-up is let through signed out.
    assert env.client.get("/v1/links").status_code == 401
    assert env.client.delete(f"/v1/links/{name}-lib").status_code == 401
    assert env.client.post("/v1/links", json={"name": name, "library_id": library}).status_code == 401


@pytest.mark.slow
def test_a_link_is_made_only_to_what_its_maker_can_open(env, place, name):
    for headers, what in ((place.vera, {"asset_id": place.secret}), (place.vera, {"library_id": place.hidden}),
                          (place.vera, {"project_id": place.private}), (place.ed, {"asset_id": place.secret}),
                          (place.ed, {"asset_id": "ast_none"}), (env.admin, {"library_id": "lib_none"}),
                          (env.admin, {"project_id": "prj_none"}), (env.other, {"asset_id": place.one})):
        assert _save(env, headers, name, **what).status_code == 404, what
    for bad in ({}, {"asset_id": place.one, "library_id": place.seen}):
        assert _save(env, env.admin, name, **bad).status_code == 422, bad
    _error(_save(env, env.admin, name, url="https://example.com"), 400, "not_understood")
    for bad in ("", "!!!", "x" * (MAX_NAME + 1)):
        _error(_save(env, env.admin, bad, asset_id=place.one), 422, "link_name")
    assert _open(env, name, env.admin).status_code == 404, "none was made"


@pytest.mark.slow
def test_its_maker_and_the_accounts_admin_change_and_end_it(env, place, name):
    _ok(_save(env, place.ed, name, asset_id=place.one), 201)
    for headers in (place.vera, env.other):
        taken = _error(_save(env, headers, name, library_id=place.seen if headers is place.vera else _others(env),
                             replace=True), 409, "link_name_taken")
        assert taken["details"] == {"name": name}, "says nothing of what it opens"
        assert env.client.delete(f"/v1/links/{name}", headers=headers).status_code == 404

    def listed(headers) -> dict:
        return {i["name"]: i for i in _ok(env.client.get("/v1/links", headers=headers))["items"]}

    assert name not in listed(place.vera) and name not in listed(env.other)
    assert (listed(place.ed)[name]["mine"], listed(place.ed)[name]["made_by"]) == (True, None)
    theirs = listed(env.admin)[name]
    assert (theirs["mine"], theirs["made_by"], theirs["title"]) == (False, place.ed_email, "one.jpg")
    # Changed by the admin, it's still Ed's.
    _ok(_save(env, env.admin, name, asset_id=place.two, replace=True))
    assert listed(place.ed)[name]["title"] == "two.jpg"
    # Pointed at what Ed can't see, it's Ed's to end, and says nothing of what it opens.
    _ok(_save(env, env.admin, name, asset_id=place.secret, replace=True))
    unseen = listed(place.ed)[name]
    assert {k: unseen[k] for k in ("title", "asset_id", "library_id", "project_id")} == dict.fromkeys(
        ("title", "asset_id", "library_id", "project_id"))
    assert _error(_save(env, place.ed, name, asset_id=place.one), 409, "link_in_use")["details"]["title"] is None
    assert env.client.delete(f"/v1/links/{name}", headers=env.admin).status_code == 204
    assert name not in listed(place.ed)


def _others(env) -> str:
    r = env.client.post("/v1/libraries", headers=env.other,
                        json={"name": f"theirs-{uuid.uuid4().hex[:6]}", "root_path": f"/Volumes/{uuid.uuid4().hex}"})
    return _ok(r)["library_id"]


@pytest.mark.slow
def test_a_link_outlasts_an_edit_and_the_trash(env, place, name):
    """An edited file is a new clip at the same path: the link still goes there (the photo's own page follows on). In
    the trash, its library opens, where the page says the photo isn't available."""
    library = _library(env)
    first = _scan(env, library, [File("p.jpg", f"first {name}")], headers=env.admin).uploaded["p.jpg"]
    _ok(_save(env, env.admin, name, asset_id=first), 201)
    second = _scan(env, library, [File("p.jpg", f"edited {name}")], headers=env.admin).uploaded["p.jpg"]
    assert second != first

    def title():
        items = _ok(env.client.get("/v1/links", headers=env.admin))["items"]
        return next(i["title"] for i in items if i["name"] == name)

    opened = _ok(_open(env, name, env.admin))
    now = _error(env.client.get(f"/v1/assets/{opened['asset_id']}", headers=env.admin), 404, "replaced")
    assert now["details"] == {"asset_id": second} and title() == "p.jpg"
    assert env.client.delete(f"/v1/assets/{second}", headers=env.admin).status_code in (200, 204)
    assert _ok(_open(env, name, env.admin))["library_id"] == library and title() is None

    with env.db.begin() as conn:
        conn.execute(text("UPDATE libraries SET status = 'trashed' WHERE library_id = :l"), {"l": library})
    assert _open(env, name, env.admin).status_code == 404, "with its library in the trash, nothing opens"


@pytest.mark.slow
def test_a_deleted_accounts_names_are_free(env, name):
    operator = {"Authorization": "Bearer test-admin-scans"}
    with patch("src.server.accounts.provision_tenant_database"):
        account = _ok(env.client.post("/v1/admin/tenants", json={"name": name, "plan": "free"}, headers=operator))
    with get_control_session() as session:
        for link, tenant_id in ((name, account["tenant_id"]), (f"{name}-kept", _tenant_of(env))):
            NamedLinkRepository(session).save(NamedLink(
                name=link, tenant_id=tenant_id, kind="library", target_id="lib_x", library_id="lib_x", made_by="usr_x"))
    r = env.client.delete(f"/v1/admin/tenants/{account['tenant_id']}", params={"confirm": name}, headers=operator)
    assert r.status_code == 204, r.text
    with get_control_session() as session:
        links = NamedLinkRepository(session)
        assert links.get(name) is None and links.get(f"{name}-kept") is not None
