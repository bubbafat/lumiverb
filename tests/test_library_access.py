# ruff: noqa: F811 — pytest fixtures are named as parameters
"""A person's role on the library a request is about (ADR-018 decision 8,
phase 8; src/server/api/library_access.py).

Against the real API and databases (tests/test_scans_api.py's accounts): a
person who edits library A, only views B and can't see C. Whatever a route
names by its path, in C, is a 404 on every route, as one that isn't there;
in B, a route that edits is a 403; in A it isn't. What a route names in its
body, form or query is marked and walked the same way, and a route that
names one and isn't marked fails the walk. An account admin is every
library's admin; a key a person made is never above its own role.
"""

from __future__ import annotations

import re
import typing
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy import text
from sqlmodel import Session

from src.server.api import library_access
from src.server.api.dependencies import (
    require_editor,
    require_editor_of_a_library,
    require_reader,
    require_tenant_admin,
)
from src.server.api.main import app
from src.server.api.middleware import _skip_tenant_middleware
from src.server.config import get_settings
from src.server.database import get_control_session
from src.server.repository.control_plane import ApiKeyRepository, UserRepository
from src.server.repository.library_roles import LibraryRoleRepository
from tests.made_keys import unasked
from tests.test_scans_api import File, _library, _ok, _scan, env  # noqa: F401 — the shared fixture
from tests.videos import playable

NOW = datetime(2026, 10, 17, tzinfo=UTC)
PASSWORD = "a long enough password"

# Path parameters that name something of the account's, not of one library.
ACCOUNT = {"artifact", "artifact_type", "default_id", "device_id", "filter_id", "job", "key_id", "machine_id",
           "name", "plugin_id", "target", "tenant_id", "token", "user_id", "view_id",
           "place", "place_id",  # a report's page, for account admins alone (they see every library)
           "phone_id", "file_id"}  # a phone, and what it sends: for server admins, and for that phone's own key
# What spans libraries: a project's clips, a person's faces, a cluster's. Each route shows of it only
# what the person can see, and one they can't see at all is a 404 (a cluster's, 409 cluster_changed, as
# for one that isn't there): tests/test_library_sight.py.
SPANNING = {"project_id", "person_id", "cluster_id", "change_id"}
# Body, form and query fields naming what spans libraries, checked so by their routes.
SPANNING_FIELDS = {
    ("POST", "/v1/people/{person_id}/merge"), ("POST", "/v1/faces/clusters/{cluster_id}/name"),
    ("POST", "/v1/faces/{face_id}/assign"), ("POST", "/v1/projects/empty-trash"), ("GET", "/v1/producers"),
    ("POST", "/v1/links"),
    ("PUT", "/v1/phone-backup/settings"),  # an account admin's, who sees every library
}
NAMING = {"library_id", "library_ids", "asset_id", "asset_ids", "same_as", "face_ids", "items", "person_id",
          "source_person_id", "project_id", "project_ids"}


def _bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _tenant_of(env) -> str:
    with get_control_session() as session:
        return ApiKeyRepository(session).get_by_plaintext(env.admin["Authorization"][7:]).tenant_id


def _person(env, email: str, role: str, *, every_library: bool = True) -> str:
    r = env.client.post("/v1/users", headers=unasked(env.admin), json={"email": email, "password": PASSWORD, "role": role})
    assert r.status_code == 201, r.text
    user_id = r.json()["user_id"]
    if not every_library:
        with get_control_session() as session:
            user = UserRepository(session).get_by_id(user_id)
            user.every_library = False
            session.add(user)
            session.commit()
    return user_id


def _key(env, user_id: str, role: str, *, with_id: bool = False):
    """A key the person made, of this role (and its id)."""
    with get_control_session() as session:
        api_key, plaintext = ApiKeyRepository(session).create(_tenant_of(env), "theirs", role=role,
                                                              created_by_user_id=user_id)
    return (_bearer(plaintext), api_key.key_id) if with_id else _bearer(plaintext)


def _set(env, library_id: str, user_id: str, role: str | None) -> None:
    with Session(env.db) as session:
        LibraryRoleRepository(session).set(library_id, user_id, role, by=None, now=NOW)
        session.commit()


def _things(env, library_id: str) -> dict[str, str]:
    """One of each thing a route names by its path, in this library."""
    clip = _scan(env, library_id, [File("v.mov", f"clip of {library_id}")], headers=env.admin).uploaded["v.mov"]
    scan_id = _ok(env.client.post(f"/v1/libraries/{library_id}/scans", json={}, headers=env.admin))["scan_id"]
    data = playable()
    import hashlib

    from tests.machine_lineage import made

    upload = _ok(env.client.post(f"/v1/assets/{clip}/uploads", headers=env.admin, json={
        "artifact": "lumiverb.video.preview", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "lineage": made("lumiverb.video.preview")}))
    ids = {"library_id": library_id, "asset_id": clip, "scan_id": scan_id, "upload_id": upload["upload_id"],
           "chunk_id": f"chk_{library_id}", "scene_id": f"scn_{library_id}", "face_id": f"fac_{library_id}"}
    with env.db.begin() as conn:
        conn.execute(text("INSERT INTO video_index_chunks (chunk_id, asset_id, chunk_index, start_ms, end_ms,"
                          " created_at) VALUES (:c, :a, 0, 0, 30000, now())"), {"c": ids["chunk_id"], "a": clip})
        conn.execute(text("INSERT INTO video_scenes (scene_id, asset_id, scene_index, start_ms, end_ms, rep_frame_ms,"
                          " created_at) VALUES (:s, :a, 0, 0, 30000, 0, now())"), {"s": ids["scene_id"], "a": clip})
        conn.execute(text("INSERT INTO faces (face_id, asset_id, created_at) VALUES (:f, :a, now())"),
                     {"f": ids["face_id"], "a": clip})
    return ids


@pytest.fixture(scope="module")
def people(env):
    """An account editor who edits A (their account role), only views B and
    can't see C, with a key they made; A's, B's and C's things."""
    a, b, c = _library(env), _library(env), _library(env)
    user_id = _person(env, "three-libraries@example.com", "editor")
    _set(env, b, user_id, "viewer")
    _set(env, c, user_id, "none")
    return SimpleNamespace(user_id=user_id, key=_key(env, user_id, "editor"),
                           a=_things(env, a), b=_things(env, b), c=_things(env, c))


def _routes():
    """Every route the middleware takes an account's key on: (method, path, route)."""
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if not isinstance(route, APIRoute) or _skip_tenant_middleware(context.path):
            continue
        for method in sorted(set(context.methods or ()) - {"HEAD", "OPTIONS"}):
            yield method, context.path, route


def _needs(route: APIRoute) -> set:
    found = set()

    def walk(dependant):
        for dep in dependant.dependencies:
            if dep.call in (require_editor, require_editor_of_a_library, require_tenant_admin, require_reader):
                found.add(dep.call)
            walk(dep)
    walk(route.dependant)
    return found


def _url(path: str, things: dict[str, str]) -> str:
    return re.sub(r"\{(\w+)(:\w+)?\}", lambda m: things.get(m.group(1), "lumiverb.preview" if m.group(1) == "artifact_type"
                                                            else "nope"), path)


@pytest.mark.slow
def test_every_path_parameter_names_one_library_or_none():
    """A new kind of path parameter is placed here first: in one library
    (the gate looks it up), the account's, or spanning libraries."""
    params = {p for _, path, _ in _routes() for p in re.findall(r"\{(\w+)", path)}
    assert params <= set(library_access.PATH) | ACCOUNT | SPANNING, params - set(library_access.PATH) - ACCOUNT
    assert set(library_access.PATH.values()) <= set(library_access._NOT_FOUND)


@pytest.mark.slow
def test_a_library_they_cant_see_doesnt_exist_on_any_route(env, people):
    walked = 0
    for method, path, _ in _routes():
        if not set(re.findall(r"\{(\w+)", path)) & set(library_access.PATH):
            continue
        r = env.client.request(method, _url(path, people.c), headers=people.key)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
        walked += 1
    assert walked > 60


@pytest.mark.slow
def test_editing_needs_editor_on_the_library_it_is_in(env, people):
    edited = 0
    for method, path, route in _routes():
        if not set(re.findall(r"\{(\w+)", path)) & set(library_access.PATH):
            continue
        needs = _needs(route)
        if require_editor not in needs or needs & {require_tenant_admin, require_reader}:
            continue
        viewer = env.client.request(method, _url(path, people.b), headers=people.key)
        assert viewer.status_code == 403, (method, path, viewer.status_code, viewer.text)
        editor = env.client.request(method, _url(path, people.a), headers=people.key)
        assert editor.status_code != 403, (method, path, editor.text)
        edited += 1
    assert edited > 30


def _body(fields, things: dict[str, str]) -> dict:
    """A request naming these things where a route's marks say."""
    json_body, form, query = {}, {}, {}
    for (where, name, sub, kind), _ in fields:
        id_ = things[{"library": "library_id", "asset": "asset_id", "face": "face_id"}[kind]]
        value = [{sub: id_}] if sub else ([id_] if name.endswith("s") else id_)
        {"body": json_body, "form": form, "query": query}[where][name] = value
    out = {"params": query}
    if form:
        out.update(data=form, files={"lumiverb.preview": ("p.jpg", b"jpeg", "image/jpeg")})
    elif json_body:
        out["json"] = json_body
    return out


def _model_fields(annotation) -> set[str]:
    """A body's fields, its model's (an optional one's or a union's too)."""
    fields = getattr(annotation, "model_fields", None)
    if fields is not None:
        return set(fields)
    return {n for arg in typing.get_args(annotation) for n in _model_fields(arg)}


def _fields_named(route: APIRoute) -> set[str]:
    """What a route's body, form and query name, by their fields' names."""
    found = set()

    def walk(dependant):
        for q in dependant.query_params:
            if q.name in NAMING:
                found.add(q.name)
        for b in dependant.body_params:
            fields = _model_fields(b.field_info.annotation)
            if fields:
                found.update(n for n in fields if n in NAMING)
            elif b.name in NAMING:
                found.add(b.name)
        for dep in dependant.dependencies:
            walk(dep)
    walk(route.dependant)
    return found


@pytest.mark.slow
def test_what_a_route_names_in_its_body_or_query_is_marked_and_checked(env, people):
    """Every route naming a library, clip or face in its body, form or
    query says so (names), or spans libraries (SPANNING_FIELDS); each
    marked one, sent C's, is a 404."""
    unmarked = []
    for method, path, route in _routes():
        fields = library_access.marked(route.endpoint)
        named = _fields_named(route) - set(re.findall(r"\{(\w+)", path))
        if fields is None:
            if named and (method, path) not in SPANNING_FIELDS:
                unmarked.append((method, path, sorted(named)))
            continue
        assert {name for (_, name, _, _), _ in fields} <= named | {"asset_ids"}, (method, path)
        url = _url(path, people.a)  # the path's own things where they can be seen
        r = env.client.request(method, url, headers=people.key, **_body(fields, people.c))
        assert r.status_code == 404, (method, path, r.status_code, r.text)
    assert not unmarked, unmarked


@pytest.mark.slow
def test_an_account_viewer_edits_the_library_theyre_its_editor_of(env, monkeypatch):
    """Signed in: a role set above their account role is theirs there."""
    monkeypatch.setattr(get_settings(), "jwt_secret", "a-test-secret-long-enough-for-hs256-signing")
    a, b = _library(env), _library(env)
    clip_a = _scan(env, a, [File("a.jpg", "a")], headers=env.admin).uploaded["a.jpg"]
    clip_b = _scan(env, b, [File("b.jpg", "b")], headers=env.admin).uploaded["b.jpg"]
    user_id = _person(env, "viewer-editor@example.com", "viewer")
    _set(env, a, user_id, "editor")
    token = _ok(env.client.post("/v1/auth/login", json={"email": "viewer-editor@example.com",
                                                         "password": PASSWORD}))["access_token"]
    signed_in = _bearer(token)
    assert env.client.put(f"/v1/assets/{clip_a}/note", json={"text": "mine to edit"},
                          headers=signed_in).status_code == 200
    assert env.client.put(f"/v1/assets/{clip_b}/note", json={"text": "no"}, headers=signed_in).status_code == 403
    assert env.client.get(f"/v1/assets/{clip_b}", headers=signed_in).status_code == 200, "they view the rest"
    # A key they make is a viewer's (no higher than their account role): it edits nothing.
    viewer_key = _key(env, user_id, "viewer")
    assert env.client.put(f"/v1/assets/{clip_a}/note", json={"text": "x"}, headers=viewer_key).status_code == 403


@pytest.mark.slow
def test_private_libraries_and_people_who_see_only_whats_given(env):
    open_, private = _library(env), _library(env)
    with env.db.begin() as conn:
        conn.execute(text("UPDATE libraries SET private = true WHERE library_id = :l"), {"l": private})
    clip_open = _scan(env, open_, [File("o.jpg", "o")], headers=env.admin).uploaded["o.jpg"]
    clip_private = _scan(env, private, [File("p.jpg", "p")], headers=env.admin).uploaded["p.jpg"]
    member = _key(env, _person(env, "member@example.com", "editor"), "editor")
    assert env.client.get(f"/v1/assets/{clip_open}", headers=member).status_code == 200
    assert env.client.get(f"/v1/assets/{clip_private}", headers=member).status_code == 404
    assert env.client.get(f"/v1/assets/{clip_private}", headers=env.admin).status_code == 200, "an account admin's"

    guest_id = _person(env, "guest@example.com", "editor", every_library=False)
    guest = _key(env, guest_id, "editor")
    assert env.client.get(f"/v1/assets/{clip_open}", headers=guest).status_code == 404
    _set(env, private, guest_id, "viewer")
    assert env.client.get(f"/v1/assets/{clip_private}", headers=guest).status_code == 200
    assert env.client.put(f"/v1/assets/{clip_private}/note", json={"text": "x"}, headers=guest).status_code == 403


@pytest.mark.slow
def test_an_account_admin_is_every_librarys_admin(env):
    library_id = _library(env)
    clip = _scan(env, library_id, [File("x.jpg", "x")], headers=env.admin).uploaded["x.jpg"]
    admin_id = _person(env, "second-admin@example.com", "admin")
    _set(env, library_id, admin_id, "none")  # set or not, an account admin sees it
    admin = _key(env, admin_id, "admin")
    assert env.client.put(f"/v1/assets/{clip}/note", json={"text": "an admin's"}, headers=admin).status_code == 200
    assert env.client.put(f"/v1/assets/{clip}/note", json={"text": "the scheduler's"},
                          headers=env.admin).status_code == 200, "a key no person made: its own role everywhere"


@pytest.mark.slow
def test_a_key_whose_maker_is_gone_does_nothing(env):
    user_id = _person(env, "gone@example.com", "editor")
    key = _key(env, user_id, "editor")
    with get_control_session() as session:
        session.execute(text("DELETE FROM users WHERE user_id = :u"), {"u": user_id})  # keys left behind
        session.commit()
    assert env.client.get("/v1/libraries", headers=key).status_code == 401


def _new_face(env, clip: str) -> str:
    import uuid

    face_id = f"fac_{uuid.uuid4().hex[:12]}"
    with env.db.begin() as conn:
        conn.execute(text("INSERT INTO faces (face_id, asset_id, created_at) VALUES (:f, :a, now())"),
                     {"f": face_id, "a": clip})
    return face_id


def _named(env, face_ids: list[str]) -> set:
    with env.db.begin() as conn:
        return {tuple(r) for r in conn.execute(text(
            "SELECT m.face_id, m.person_id FROM face_person_matches m WHERE m.face_id = ANY(:f)"), {"f": face_ids})}


@pytest.mark.slow
def test_a_person_with_faces_in_a_library_they_dont_edit_is_an_account_admins_to_rename_delete_merge_or_name(
        env, people):
    """Renaming, deleting, merging and undismissing act on every face a person has (a name is how they're
    labelled in every library): someone who edits A and only views B is refused for a person with a face in B,
    saying how many, and nothing changes; for a person whose every face is in A they do it; an account admin does
    it all (routers/people.py _edits_every_face)."""
    from src.server.repository.people import PersonRepository

    clip_a, clip_b = people.a["asset_id"], people.b["asset_id"]
    a1, a2, a3, b1, b2 = (_new_face(env, clip) for clip in (clip_a, clip_a, clip_a, clip_b, clip_b))
    with Session(env.db) as session:
        repo = PersonRepository(session)
        both = repo.create("Seen in A and B", face_ids=[a1, b1]).person_id
        only_a = repo.create("Seen in A", face_ids=[a2]).person_id
        also_a = repo.create("Also seen in A", face_ids=[a3]).person_id
        dismissed = repo.create_dismissed(face_ids=[b2]).person_id
        session.commit()
    before = _named(env, [a1, a2, a3, b1, b2])

    def can_edit(headers) -> dict:
        """What the API says of each, one at a time and in the lists: the same."""
        listed = {p["person_id"]: p["can_edit"] for path in ("/v1/people", "/v1/people/dismissed")
                  for p in _ok(env.client.get(path, headers=headers))["items"]}
        for person_id in (both, only_a, also_a, dismissed):
            assert _ok(env.client.get(f"/v1/people/{person_id}", headers=headers))["can_edit"] is listed[person_id]
        return {k: listed[k] for k in (both, only_a, also_a, dismissed)}

    assert can_edit(people.key) == {both: False, only_a: True, also_a: True, dismissed: False}
    assert set(can_edit(env.admin).values()) == {True}

    def name_of(person_id: str) -> str:
        return _ok(env.client.get(f"/v1/people/{person_id}", headers=env.admin))["display_name"]

    for r, doing in (
            (env.client.patch(f"/v1/people/{both}", json={"display_name": "Someone else"}, headers=people.key),
             "rename them"),
            (env.client.delete(f"/v1/people/{both}", headers=people.key), "delete them"),
            (env.client.post(f"/v1/people/{only_a}/merge", json={"source_person_id": both}, headers=people.key),
             "merge them"),
            (env.client.post(f"/v1/people/{both}/merge", json={"source_person_id": only_a}, headers=people.key),
             "merge them"),
            (env.client.post(f"/v1/people/{dismissed}/undismiss", json={"display_name": "Them"}, headers=people.key),
             "name them")):
        assert r.status_code == 403, (r.request.method, r.request.url, r.text)
        error = r.json()["error"]
        assert error["code"] == "faces_in_other_libraries" and error["details"] == {"faces_elsewhere": 1}, error
        assert error["message"].startswith("1 of th") and "in libraries you don't edit" in error["message"]
        assert error["message"].endswith(f"Ask an account admin to {doing}."), error["message"]
    assert _named(env, [a1, a2, a3, b1, b2]) == before, "nothing changed"
    assert name_of(both) == "Seen in A and B", "nor how they're labelled in B"

    # Every face in a library they edit: theirs to do.
    _ok(env.client.patch(f"/v1/people/{only_a}", json={"display_name": "Ada"}, headers=people.key))
    assert name_of(only_a) == "Ada"
    _ok(env.client.post(f"/v1/people/{only_a}/merge", json={"source_person_id": also_a}, headers=people.key))
    assert env.client.delete(f"/v1/people/{only_a}", headers=people.key).status_code == 200

    # An account admin does it all.
    _ok(env.client.patch(f"/v1/people/{both}", json={"display_name": "Someone else"}, headers=env.admin))
    assert name_of(both) == "Someone else"
    _ok(env.client.post(f"/v1/people/{dismissed}/undismiss", json={"display_name": "Them"}, headers=env.admin))
    assert env.client.delete(f"/v1/people/{both}", headers=env.admin).status_code == 200
    assert _named(env, [a1, a2, a3, b1]) == set()


def _group(env, *face_ids: str) -> str:
    """These unnamed faces as the only group there is; its id."""
    import json

    from src.server.api.routers.people import cluster_id_of
    from src.server.repository.system_metadata import SystemMetadataRepository

    with Session(env.db) as session:
        SystemMetadataRepository(session).set_value("face_clusters_cache", json.dumps({"clusters": [
            {"size": len(face_ids), "face_ids": list(face_ids),
             "faces": [{"face_id": f, "asset_id": "ast_1"} for f in face_ids]}]}))
        session.commit()
    return cluster_id_of(list(face_ids))


@pytest.mark.slow
def test_people_are_changed_by_who_edits_a_library_whatever_their_role_in_the_account(env):
    """People span libraries, so a request about them names none: it takes someone who edits a library, not an
    account's editor (require_editor_of_a_library); what they may then change goes by where the faces are."""
    from src.server.repository.people import PersonRepository

    a, b = _library(env), _library(env)
    clip_a, clip_b = (_scan(env, lib, [File("p.jpg", f"photo of {lib}")], headers=env.admin).uploaded["p.jpg"]
                      for lib in (a, b))
    gran = _person(env, "one-library@example.com", "viewer")
    _set(env, a, gran, "editor")
    theirs = _key(env, gran, "editor")
    looks = _person(env, "looks-everywhere@example.com", "editor")
    with Session(env.db) as session:
        for library_id in session.execute(text("SELECT library_id FROM libraries")).scalars().all():
            LibraryRoleRepository(session).set(library_id, looks, "viewer", by=None, now=NOW)
        session.commit()
    only_looks = [("an account editor who edits no library", _key(env, looks, "editor")),
                  ("a key of theirs that only reads", _key(env, gran, "viewer"))]
    with get_control_session() as session:
        admin = next(u for u in UserRepository(session).list_by_tenant(_tenant_of(env)) if u.role == "admin")
    only_looks.append(("an admin's key that only reads", _key(env, admin.user_id, "viewer")))

    a1, a2, b1 = _new_face(env, clip_a), _new_face(env, clip_a), _new_face(env, clip_b)
    with Session(env.db) as session:
        ada = PersonRepository(session).create("Ada", face_ids=[_new_face(env, clip_a)]).person_id
        session.commit()
    group = _group(env, a1, a2, b1)

    def shown(headers) -> tuple:
        [cluster] = _ok(env.client.get("/v1/faces/clusters", headers=headers))["clusters"]
        return cluster["size"], cluster["editable"], _ok(env.client.get(f"/v1/people/{ada}", headers=headers))["can_edit"]

    spanning = [(method, path) for method, path, route in _routes() if require_editor_of_a_library in _needs(route)]
    assert len(spanning) == 8
    for who, headers in only_looks:
        assert shown(headers) == (3, 0, False), who
        for method, path in spanning:
            r = env.client.request(method, _url(path, {"person_id": ada, "cluster_id": group}), headers=headers)
            assert r.status_code == 403, (who, method, path, r.text)
    assert shown(env.admin) == (3, 3, True)

    # Their own library's faces, by someone who only views the rest.
    assert shown(theirs) == (3, 2, True)
    named = _ok(env.client.post(f"/v1/faces/clusters/{group}/name", json={"person_id": ada}, headers=theirs), 201)
    assert {f for f, _ in _named(env, [a1, a2, b1])} == {a1, a2}, "B's face is left as it was"
    _ok(env.client.patch(f"/v1/people/{ada}", json={"display_name": "Gran"}, headers=theirs))
    assert named["change_id"] in {c["change_id"] for c in _ok(env.client.get("/v1/people/changes", headers=theirs))["items"]}
    assert _ok(env.client.post(f"/v1/people/changes/{named['change_id']}/undo", headers=theirs))["returned"] == 2
    assert _named(env, [a1, a2, b1]) == set()


@pytest.mark.slow
def test_what_was_done_to_people_is_undone_by_who_edits_every_library_it_touched(env, people):
    """The list of changes says names: only those whose every face is in libraries they edit, the person who stayed's
    too for a merge. One whose faces have all gone says nothing of where they were: an account admin's."""
    from src.server.repository.people import PersonRepository

    clip_a, clip_b = people.a["asset_id"], people.b["asset_id"]
    faces = {name: [_new_face(env, clip) for _ in range(2)]
             for name, clip in (("In A", clip_a), ("In B", clip_b), ("Kept in A", clip_a), ("Kept in B", clip_b),
                                ("All gone", clip_a))}
    with Session(env.db) as session:
        repo = PersonRepository(session)
        who = {name: repo.create(name, face_ids=ids).person_id for name, ids in faces.items()}
        session.execute(text("DELETE FROM people_changes"))  # the naming: not what this is about
        session.commit()

    def shown(headers) -> set:
        return {c["name"] for c in _ok(env.client.get("/v1/people/changes", headers=headers))["items"]}

    def undo(change_id: str, headers):
        return env.client.post(f"/v1/people/changes/{change_id}/undo", headers=headers)

    in_a = _ok(env.client.post(f"/v1/people/{who['Kept in A']}/merge", json={"source_person_id": who["In A"]},
                               headers=people.key))["change_id"]
    in_b = _ok(env.client.post(f"/v1/people/{who['Kept in B']}/merge", json={"source_person_id": who["In B"]},
                               headers=env.admin))["change_id"]
    gone = _ok(env.client.delete(f"/v1/people/{who['All gone']}", headers=people.key))["change_id"]
    assert shown(people.key) == {"In A", "All gone"} and shown(env.admin) == {"In A", "In B", "All gone"}
    assert undo(in_b, people.key).status_code == 404
    with env.db.begin() as conn:
        conn.execute(text("DELETE FROM faces WHERE face_id = ANY(:f)"), {"f": faces["All gone"]})
    assert shown(people.key) == {"In A"} and undo(gone, people.key).status_code == 404

    # The person who stayed is then seen in B too: an account admin's to undo, as their merge would be.
    later = _ok(env.client.post(f"/v1/people/{who['Kept in B']}/merge", json={"source_person_id": who["Kept in A"]},
                                headers=env.admin))["change_id"]
    refused = undo(in_a, people.key)
    assert refused.status_code == 409 and "Kept in B" not in refused.text, "a name in a library they don't edit"
    assert refused.json()["error"]["message"].startswith("Kept in A has since been merged or deleted")
    assert undo(in_a, env.admin).json()["error"]["details"] == {"change_id": later}
    _ok(undo(later, env.admin))
    assert _ok(undo(in_a, people.key))["returned"] == 2
    assert _named(env, faces["In A"]) == {(f, who["In A"]) for f in faces["In A"]}

    # Naming a group in A can be undone though the machine has since guessed a face in B is them: that one is left.
    mine, guess = _new_face(env, clip_a), _new_face(env, clip_b)
    with Session(env.db) as session:
        new = PersonRepository(session).create("New in A", face_ids=[mine]).person_id
        with_two = [mine, _new_face(env, clip_a)]
        PersonRepository(session).assign_to(new, with_two[1:])
        PersonRepository(session).assign_face(guess, new, confidence=0.7)
        change = session.execute(text("SELECT change_id FROM people_changes WHERE into_id = :p"), {"p": new}).scalar_one()
    _ok(undo(change, people.key))
    assert _named(env, [*with_two, guess]) == {(mine, new), (guess, new)}
