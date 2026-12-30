# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Setting roles per library, and a library's admin (ADR-018 decision 8,
phase 8; src/server/api/routers/library_people.py, routers/libraries.py,
routers/users.py, `lumiverb library people|role|private`, `lumiverb user
libraries`).

Against the real API and databases (tests/test_scans_api.py's accounts): an
account admin sets who has which role on a library; a library's admin does
the same for theirs, pauses its scans and makes it private, and nothing of
another library; where its files are and who reads them stay an account
admin's; what they set takes effect on the next request. The CLI's commands
run against the same API.

Find faces is each library's too (libraries.find_faces, `lumiverb library
find-faces`): on unless its admin turns it off, which asks first, then
removes the faces found in it; nothing is looked for or saved there after.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlmodel import Session
from typer.testing import CliRunner

from src.client.cli.client import LumiverbClient
from src.client.cli.main import app as cli_app
from src.server.config import get_settings
from src.shared.producers import FOREVER
from tests.clips import make_clip
from tests.faces import face_count, plant_faces
from tests.machine_lineage import made, made_json
from tests.made_keys import new_device, unasked
from tests.test_library_access import PASSWORD, _key, _person
from tests.test_scans_api import (  # noqa: F401 — the shared fixture
    File,
    _error,
    _library,
    _ok,
    _scan,
    env,
)

pytestmark = pytest.mark.slow
runner = CliRunner()


def _people(env, library_id: str, headers: dict) -> dict:
    return {p["email"]: p for p in _ok(env.client.get(f"/v1/libraries/{library_id}/people",
                                                      headers=headers))["people"]}


def _role(env, library_id: str, user_id: str, role, headers: dict):
    """Set by whoever the headers are, signed in (a key gives nobody more: tests/test_key_password.py)."""
    return env.client.put(f"/v1/libraries/{library_id}/people/{user_id}", json={"role": role},
                          headers=unasked(headers))


def _sees(env, headers: dict) -> set[str]:
    return {lib["library_id"] for lib in _ok(env.client.get("/v1/libraries", headers=headers))}


@pytest.fixture
def team(env, monkeypatch):
    """Libraries A and B; an account editor who will be A's admin, signed in
    (a key they make is an editor's, never above its own role: it edits A,
    it doesn't run it); an account viewer with a key."""
    monkeypatch.setattr(get_settings(), "jwt_secret", "a-test-secret-long-enough-for-hs256-signing")
    tag = uuid.uuid4().hex[:8]
    a, b = _library(env), _library(env)
    lead_email, member_email = f"lead-{tag}@example.com", f"member-{tag}@example.com"
    lead_id, member_id = _person(env, lead_email, "editor"), _person(env, member_email, "viewer")
    token = _ok(env.client.post("/v1/auth/login", json={"email": lead_email, "password": PASSWORD}))["access_token"]
    return SimpleNamespace(a=a, b=b, lead_id=lead_id, member_id=member_id, lead_email=lead_email,
                           member_email=member_email, lead={"Authorization": f"Bearer {token}"},
                           lead_key=_key(env, lead_id, "editor"), member=_key(env, member_id, "viewer"))


def test_an_account_admin_sets_who_has_which_role_on_a_library(env, team):
    people = _people(env, team.a, env.admin)
    assert people[team.member_email]["role"] == "viewer" and people[team.member_email]["set_role"] is None
    set_ = _ok(_role(env, team.a, team.member_id, "editor", env.admin))
    assert (set_["role"], set_["set_role"]) == ("editor", "editor")
    assert _people(env, team.a, env.admin)[team.member_email]["role"] == "editor"
    _ok(_role(env, team.a, team.member_id, "none", env.admin))
    assert team.a not in _sees(env, team.member), "they no longer see it, at once"
    _ok(_role(env, team.a, team.member_id, None, env.admin))
    assert team.a in _sees(env, team.member), "the rule's again: their account role"

    admin_email = f"admin-{uuid.uuid4().hex[:8]}@example.com"
    admin_id = _person(env, admin_email, "admin")
    _error(_role(env, team.a, admin_id, "none", env.admin), 409, "account_admin")
    assert env.client.put(f"/v1/libraries/{team.a}/people/usr_nope", json={"role": "viewer"},
                          headers=env.admin).status_code == 404
    assert _role(env, team.a, team.member_id, "owner", env.admin).status_code == 422
    other_account = env.client.get(f"/v1/libraries/{team.a}/people", headers=env.other)
    assert other_account.status_code == 404


def test_a_librarys_admin_runs_their_library_and_nothing_else(env, team):
    _ok(_role(env, team.a, team.lead_id, "admin", env.admin))
    libraries = {lib["library_id"]: lib for lib in _ok(env.client.get("/v1/libraries", headers=team.lead))}
    assert libraries[team.a]["role"] == "admin" and libraries[team.b]["role"] == "editor"

    _ok(_role(env, team.a, team.member_id, "editor", team.lead))  # its people
    _ok(env.client.patch(f"/v1/libraries/{team.a}", json={"private": True}, headers=team.lead))
    assert _ok(env.client.get(f"/v1/libraries/{team.a}", headers=team.lead))["private"] is True
    _ok(env.client.patch(f"/v1/libraries/{team.a}", json={"infer_location": True}, headers=team.lead))
    assert _ok(env.client.get(f"/v1/libraries/{team.a}", headers=team.lead))["infer_location"] is True
    _ok(env.client.post("/v1/libraries/scans/pause", json={"library_ids": [team.a], "minutes": FOREVER}, headers=team.lead), 204)
    _ok(env.client.post("/v1/libraries/scans/resume", json={"library_ids": [team.a]}, headers=team.lead), 204)

    for r in (env.client.get(f"/v1/libraries/{team.b}/people", headers=team.lead),
              _role(env, team.b, team.member_id, "none", team.lead),
              env.client.patch(f"/v1/libraries/{team.b}", json={"private": True}, headers=team.lead),
              env.client.patch(f"/v1/libraries/{team.b}", json={"infer_location": True}, headers=team.lead),
              env.client.post("/v1/libraries/scans/pause", json={"library_ids": [team.a, team.b], "minutes": FOREVER}, headers=team.lead),
              env.client.post("/v1/libraries/scans/pause", json={"all": True, "minutes": FOREVER}, headers=team.lead)):
        _error(r, 403, "library_admin_required")
    # Not its editors' either.
    assert env.client.patch(f"/v1/libraries/{team.a}", json={"infer_location": False},
                            headers=team.member).status_code == 403
    # What's the account's stays an account admin's: making it public, its previews' place, new libraries.
    assert env.client.patch(f"/v1/libraries/{team.a}", json={"is_public": True},
                            headers=unasked(team.lead)).status_code == 403
    assert env.client.get(f"/v1/libraries/{team.a}/previews", headers=team.lead).status_code == 403
    _error(env.client.get(f"/v1/libraries/{team.a}/people", headers=team.member), 403, "library_admin_required")
    _error(env.client.get(f"/v1/libraries/{team.a}/people", headers=team.lead_key), 403, "library_admin_required")


def test_where_its_files_are_and_who_reads_them_are_an_account_admins(env, team):
    """A library's own admin who isn't an account admin sees its folder and its
    reader and changes neither, as they make no library: a folder or a device
    is the account's to give. An account admin chooses both, signed in or
    with their key."""
    _ok(_role(env, team.a, team.lead_id, "admin", env.admin))
    before = _ok(env.client.get(f"/v1/libraries/{team.a}", headers=team.lead))
    assert (before["role"], before["reader"]) == ("admin", "server")
    device = new_device(env.admin, f"lead's {team.a}")

    elsewhere = "/Volumes/elsewhere"
    for r in (env.client.patch(f"/v1/libraries/{team.a}", json={"root_path": elsewhere}, headers=team.lead),
              env.client.patch(f"/v1/libraries/{team.a}", json={"root_path": elsewhere, "private": True},
                               headers=team.lead),
              env.client.put(f"/v1/libraries/{team.a}/reader", json={"reader": device["device_id"]}, headers=team.lead),
              env.client.put(f"/v1/libraries/{team.a}/reader", json={"reader": "server", "root_path": elsewhere},
                             headers=team.lead),
              # Nor on a library they edit.
              env.client.patch(f"/v1/libraries/{team.b}", json={"root_path": elsewhere}, headers=team.lead),
              env.client.put(f"/v1/libraries/{team.b}/reader", json={"reader": "server"}, headers=team.lead)):
        _error(r, 403, "forbidden")
    after = _ok(env.client.get(f"/v1/libraries/{team.a}", headers=env.admin))
    assert (after["root_path"], after["reader"], after["private"]) == (before["root_path"], "server", False)
    # What else is theirs stays theirs.
    _ok(env.client.patch(f"/v1/libraries/{team.a}", json={"private": True}, headers=team.lead))

    boss_email = f"boss-{uuid.uuid4().hex[:8]}@example.com"
    _person(env, boss_email, "admin")
    token = _ok(env.client.post("/v1/auth/login", json={"email": boss_email, "password": PASSWORD}))["access_token"]
    boss = {"Authorization": f"Bearer {token}"}
    assert _ok(env.client.patch(f"/v1/libraries/{team.a}", json={"root_path": "/Volumes/moved"},
                                headers=boss))["root_path"] == "/Volumes/moved"
    chosen = _ok(env.client.put(f"/v1/libraries/{team.a}/reader",
                                json={"reader": device["device_id"], "root_path": "/Users/lead/a"}, headers=env.admin))
    assert (chosen["reader"], chosen["root_path"]) == (device["device_id"], "/Users/lead/a")
    seen = _ok(env.client.get(f"/v1/libraries/{team.a}", headers=team.lead))
    assert (seen["reader"], seen["reader_name"], seen["root_path"]) == (
        device["device_id"], f"lead's {team.a}", "/Users/lead/a"), "its admin sees who reads it and where"
    assert _ok(env.client.put(f"/v1/libraries/{team.a}/reader", json={"reader": "server", "root_path": "/Volumes/a"},
                              headers=boss))["reader"] == "server"


def test_a_private_library_and_someone_who_sees_only_what_theyre_given(env, team):
    _ok(env.client.patch(f"/v1/libraries/{team.b}", json={"private": True}, headers=env.admin))
    assert team.b not in _sees(env, team.member) and team.b in _sees(env, env.admin)
    assert _people(env, team.b, env.admin)[team.member_email]["role"] == "none"
    _ok(_role(env, team.b, team.member_id, "viewer", env.admin))
    assert team.b in _sees(env, team.member)

    member = _ok(env.client.patch(f"/v1/users/{team.member_id}", json={"every_library": False},
                                  headers=env.admin))
    assert member["every_library"] is False and member["role"] == "viewer"
    assert _sees(env, team.member) == {team.b}, "only the library they're given"
    assert _ok(env.client.patch(f"/v1/users/{team.member_id}", json={"every_library": True},
                                headers=unasked(env.admin)))["every_library"] is True
    assert team.a in _sees(env, team.member)

    email = f"guest-{uuid.uuid4().hex[:8]}@example.com"
    guest = _ok(env.client.post("/v1/users", headers=unasked(env.admin), json={
        "email": email, "password": PASSWORD, "role": "editor", "every_library": False}), 201)
    assert guest["every_library"] is False
    assert _sees(env, _key(env, guest["user_id"], "editor")) == set()


def test_a_role_set_takes_effect_on_what_they_can_edit(env, team):
    clip = _scan(env, team.a, [File("a.jpg", f"a {team.a}")], headers=env.admin).uploaded["a.jpg"]
    note = {"text": "a note"}
    assert env.client.put(f"/v1/assets/{clip}/note", json=note, headers=team.lead).status_code == 200
    _ok(_role(env, team.a, team.lead_id, "viewer", env.admin))
    assert env.client.put(f"/v1/assets/{clip}/note", json=note, headers=team.lead).status_code == 403
    _ok(_role(env, team.a, team.lead_id, "none", env.admin))
    assert env.client.get(f"/v1/assets/{clip}", headers=team.lead).status_code == 404


def test_a_server_admin_s_role_on_a_library_is_a_server_admin_s_to_set(env, team):
    """Whoever holds a server admin's password has the install: a library's admin, or an account admin's key,
    sets anyone's role there but theirs (403 server_admin_user, nothing set); a server admin does."""
    from src.server.database import get_control_session
    from src.server.repository.control_plane import UserRepository

    tag = uuid.uuid4().hex[:8]
    keeper_email, boss_email = f"keeper-{tag}@example.com", f"boss-{tag}@example.com"
    keeper_id, boss_id = _person(env, keeper_email, "editor"), _person(env, boss_email, "admin")
    with get_control_session() as session:
        for user_id in (keeper_id, boss_id):
            UserRepository(session).name_server_admin(user_id)
    _ok(_role(env, team.a, team.lead_id, "admin", env.admin))

    for caller in (team.lead, env.admin):
        refused = _role(env, team.a, keeper_id, "viewer", caller)
        _error(refused, 403, "server_admin_user")
        assert f"{keeper_email} is a server admin" in refused.json()["error"]["message"]
    assert _people(env, team.a, env.admin)[keeper_email]["set_role"] is None, "nothing set"
    _ok(_role(env, team.a, team.member_id, "editor", team.lead))  # anyone else's, as before

    token = _ok(env.client.post("/v1/auth/login", json={"email": boss_email, "password": PASSWORD}))["access_token"]
    boss = {"Authorization": f"Bearer {token}"}
    assert _ok(_role(env, team.a, keeper_id, "viewer", boss))["set_role"] == "viewer"
    assert _ok(_role(env, team.a, keeper_id, None, boss))["set_role"] is None


# ---------------------------------------------------------------------------
# The CLI, against the same API
# ---------------------------------------------------------------------------


class _Through:
    """The CLI's client's connection, sent through the test's API with a key."""

    def __init__(self, env, headers: dict) -> None:
        self._env, self._headers = env, headers

    def request(self, method: str, url: str, **kw):
        return self._env.client.request(method, url, headers={**self._headers, **(kw.pop("headers", None) or {})},
                                        **kw)

    def close(self) -> None:
        pass


def _cli(env, headers: dict, *args: str):
    client = LumiverbClient(base_url="http://testserver", token="unused")
    client._client = _Through(env, headers)  # type: ignore[assignment]
    with patch("src.client.cli.main.LumiverbClient", return_value=client), \
            patch("src.client.cli.commands.users.LumiverbClient", return_value=client):
        return runner.invoke(cli_app, list(args))


def _name_of(env, library_id: str) -> str:
    return _ok(env.client.get(f"/v1/libraries/{library_id}", headers=env.admin))["name"]


def test_the_cli_sets_roles_privacy_and_who_sees_every_library(env, team):
    name = _name_of(env, team.a)
    r = _cli(env, env.admin, "library", "role", "--name", name, "--email", team.member_email, "--role", "none")
    assert r.exit_code == 0, r.output
    assert team.a not in _sees(env, team.member)
    r = _cli(env, env.admin, "library", "people", "--name", name)
    assert r.exit_code == 0 and team.member_email in r.output and "set for this library" in r.output, r.output
    # More than they had is given signed in, with a password (tests/test_admin_password.py): the CLI's key says where.
    more = _cli(env, env.admin, "library", "role", "--name", name, "--email", team.member_email, "--role", "default")
    assert more.exit_code == 1 and "done signed in" in more.output and team.a not in _sees(env, team.member)
    _ok(_role(env, team.a, team.member_id, None, env.admin))
    assert team.a in _sees(env, team.member)

    r = _cli(env, env.admin, "library", "private", "--name", name, "--on")
    assert r.exit_code == 0 and team.a not in _sees(env, team.member), r.output
    opened = _cli(env, env.admin, "library", "private", "--name", name, "--off")
    assert opened.exit_code == 1 and team.a not in _sees(env, team.member), opened.output
    assert "is open to the account" not in opened.output
    _ok(env.client.patch(f"/v1/libraries/{team.a}", json={"private": False}, headers=unasked(env.admin)))

    r = _cli(env, env.admin, "user", "libraries", "--email", team.member_email, "--only-given")
    assert r.exit_code == 0 and _sees(env, team.member) == set(), r.output
    r = _cli(env, env.admin, "user", "list")
    assert r.exit_code == 0 and "only given" in r.output, r.output
    every = _cli(env, env.admin, "user", "libraries", "--email", team.member_email, "--every")
    assert every.exit_code == 1 and _sees(env, team.member) == set(), every.output
    assert "sees every library" not in every.output

    r = _cli(env, team.member, "library", "role", "--name", name, "--email", team.lead_email, "--role", "none")
    assert r.exit_code == 1, "not theirs to set"


def test_the_cli_moves_a_library_for_an_account_admin_and_says_why_not_to_its_own_admin(env, team):
    _ok(_role(env, team.a, team.lead_id, "admin", env.admin))
    name = _name_of(env, team.a)
    r = _cli(env, team.lead, "library", "update", "--name", name, "--root-path", "/Volumes/leads")
    assert r.exit_code == 1 and "Error [forbidden]: Admin API key required" in r.stderr, r.output
    assert "Library updated" not in r.output
    r = _cli(env, env.admin, "library", "update", "--name", name, "--root-path", "/Volumes/moved-by-cli")
    assert r.exit_code == 0 and "root_path: /Volumes/moved-by-cli" in r.output, r.output
    # Renaming stays its editors'.
    r = _cli(env, team.lead, "library", "update", "--name", name, "--new-name", f"{name}-renamed")
    assert r.exit_code == 0 and f"name: {name}-renamed" in r.output, r.output


def test_the_cli_turns_infer_location_on_and_asks_before_removing_guesses(env, team):
    from tests.machine_lineage import made

    name = _name_of(env, team.b)
    r = _cli(env, env.admin, "library", "infer-location", "--name", name, "--on")
    assert r.exit_code == 0 and "guessing locations" in r.output, r.output
    assert _ok(env.client.get(f"/v1/libraries/{team.b}", headers=env.admin))["infer_location"] is True
    clip = _scan(env, team.b, [File("g.jpg", f"g {team.b}")], headers=env.admin).uploaded["g.jpg"]
    guess = {"guess": {"lat": 5.0, "lon": 5.0, "radius_m": 100, "basis": {}}, "minutes": 360,
             "lineage": made("lumiverb.location.guess")}
    assert _ok(env.client.put(f"/v1/assets/locations/guess/{clip}", json=guess, headers=env.admin)) == {
        "result": "stored"}

    r = _cli(env, team.member, "library", "infer-location", "--name", name, "--off")
    assert r.exit_code == 1, "not theirs to set"
    with patch("typer.confirm", return_value=False):
        r = _cli(env, env.admin, "library", "infer-location", "--name", name, "--off")
    assert r.exit_code == 0 and "1 clip in" in r.output, r.output
    assert _ok(env.client.get(f"/v1/assets/{clip}", headers=env.admin))["location"]["source"] == "time"
    r = _cli(env, env.admin, "library", "infer-location", "--name", name, "--off", "--yes")
    assert r.exit_code == 0 and "no location guesses" in r.output, r.output
    assert _ok(env.client.get(f"/v1/assets/{clip}", headers=env.admin))["location"] is None
    assert _ok(env.client.get(f"/v1/libraries/{team.b}", headers=env.admin))["infer_location"] is False


# ---------------------------------------------------------------------------
# Find faces is each library's
# ---------------------------------------------------------------------------

PHOTO_FACES, VIDEO_FACES = "lumiverb.image.faces", "lumiverb.video.faces"


def _face(at: int) -> dict:
    """A face unlike the others: its vector along an axis of its own."""
    return {"bounding_box": {"x": 0.1 + at / 100, "y": 0.1, "w": 0.2, "h": 0.2}, "detection_confidence": 0.9,
            "embedding": [0.0] * at + [1.0] + [0.0] * (511 - at)}


def _work(env, library_id: str, artifact: str = PHOTO_FACES) -> dict:
    """The producer's counts over one library."""
    producers = _ok(env.client.get("/v1/producers", params={"library_id": library_id}, headers=env.admin))["producers"]
    return {p["artifact"]: p["counts"] for p in producers}[artifact]


def _groups(env) -> list[set[str]]:
    """The unnamed groups as People shows them: each one's faces, by id."""
    shown = _ok(env.client.get("/v1/faces/clusters", params={"faces_per_cluster": 20}, headers=env.admin))["clusters"]
    return [{f["face_id"] for f in c["faces"]} for c in shown]


def _find_faces(env, library_id: str, on: bool, headers: dict, **more):
    return env.client.patch(f"/v1/libraries/{library_id}", json={"find_faces": on, **more}, headers=headers)


def _photos(env, library_id: str, *names: str) -> list[str]:
    """The library's photos, from one scan (a file a later scan doesn't list is archived)."""
    found = _scan(env, library_id, [File(n, f"{n} {library_id}") for n in names], headers=env.admin).uploaded
    return [found[n] for n in names]


def test_find_faces_is_on_unless_a_librarys_admin_turns_it_off(env, team):
    for headers in (env.admin, team.member):
        assert _ok(env.client.get(f"/v1/libraries/{team.a}", headers=headers))["find_faces"] is True
    assert all(lib["find_faces"] for lib in _ok(env.client.get("/v1/libraries", headers=env.admin)))

    _ok(_role(env, team.a, team.lead_id, "admin", env.admin))
    for theirs_not, library in ((team.member, team.a), (env.editor, team.a), (team.lead, team.b)):
        assert _find_faces(env, library, False, theirs_not).status_code == 403, "its admin's, or an account admin's"
    assert _ok(_find_faces(env, team.a, False, team.lead))["find_faces"] is False, "no face found yet: nothing to ask"
    assert _ok(env.client.get(f"/v1/libraries/{team.a}", headers=team.member))["find_faces"] is False
    assert _ok(env.client.get(f"/v1/libraries/{team.b}", headers=team.member))["find_faces"] is True
    assert _ok(_find_faces(env, team.a, True, env.admin))["find_faces"] is True

    name = f"no-faces-{uuid.uuid4().hex[:8]}"
    made_off = _ok(env.client.post("/v1/libraries", json={"name": name, "root_path": f"/Volumes/{name}",
                                                          "find_faces": False}, headers=env.admin))
    assert made_off["find_faces"] is False


def test_turning_find_faces_off_asks_then_removes_the_librarys_faces(env, team):
    from src.server.storage.store import get_store

    (here, later), [there] = _photos(env, team.a, "a1.jpg", "a2.jpg"), _photos(env, team.b, "b1.jpg")
    ours = plant_faces(env.client, here, [_face(1), _face(2)], headers=env.admin)
    [theirs] = plant_faces(env.client, there, [_face(3)], headers=env.admin)
    person = _ok(env.client.post("/v1/people", json={"display_name": "ada", "face_ids": [ours[0], theirs]},
                                 headers=env.admin), 201)["person_id"]
    # Two unnamed faces alike, in one group, as upkeep last worked the groups out.
    alike = plant_faces(env.client, later, [_face(7), {**_face(7), "bounding_box": {"x": 0.6, "y": 0.6, "w": 0.2,
                                                                                  "h": 0.2}}], headers=env.admin)
    _ok(env.client.post("/v1/upkeep/recluster", headers=env.admin))
    assert any(set(alike) <= group for group in _groups(env))
    with Session(env.db) as s:  # a crop where its row says it is
        crop = s.execute(text("SELECT crop_key FROM faces WHERE face_id = :f"), {"f": ours[1]}).scalar()
        if crop is None:
            crop = f"face-crops-of-a-test/{ours[1]}.webp"
            get_store().write(crop, b"a crop")
            s.execute(text("UPDATE faces SET crop_key = :k WHERE face_id = :f"), {"k": crop, "f": ours[1]})
            s.commit()
    assert get_store().exists(crop)
    work = _work(env, team.a)
    assert (work["applicable"], work["current"], work["missing"]) == (2, 2, 0)

    asked = _error(_find_faces(env, team.a, False, env.admin), 409, "faces_exist")
    assert asked["details"] == {"found": 4, "named": 1}
    assert "4 faces" in asked["message"] and "1 of them named" in asked["message"], asked["message"]
    assert face_count(env.client, here, headers=env.admin) == 2, "asked first: nothing removed"
    assert _ok(env.client.get(f"/v1/libraries/{team.a}", headers=env.admin))["find_faces"] is True

    assert _ok(_find_faces(env, team.a, False, env.admin, remove_faces=True))["find_faces"] is False
    assert face_count(env.client, here, headers=env.admin) is None
    assert _ok(env.client.get(f"/v1/assets/{here}/faces", headers=env.admin))["faces"] == []
    assert not get_store().exists(crop)
    with Session(env.db) as s:
        left = dict(s.execute(text(
            "SELECT a.library_id, count(*) FROM faces f JOIN assets a ON a.asset_id = f.asset_id"
            " WHERE a.library_id = ANY(:libs) GROUP BY a.library_id"), {"libs": [team.a, team.b]}).all())
        assert left == {team.b: 1}, "the other library's faces stay"
        assert s.execute(text("SELECT person_id FROM faces WHERE face_id = :f"), {"f": theirs}).scalar() == person
        assert s.execute(text("SELECT count(*) FROM face_person_matches WHERE face_id = ANY(:f)"),
                         {"f": ours}).scalar() == 0
        assert s.execute(text(
            "SELECT count(*) FROM artifact_lineage l JOIN assets a ON a.asset_id = l.asset_id"
            " WHERE a.library_id = :lib AND l.artifact = ANY(:k)"),
            {"lib": team.a, "k": [PHOTO_FACES, VIDEO_FACES]}).scalar() == 0
    assert _ok(env.client.get(f"/v1/people/{person}", headers=env.admin))["display_name"] == "ada", "the name stays"
    assert not any(group & {*ours, *alike} for group in _groups(env)), \
        "a group of faces that are gone isn't shown, before upkeep works the groups out again"

    # Off: nothing to find there, and work handed out before isn't saved.
    assert (_work(env, team.a)["applicable"], _work(env, team.b)["applicable"]) == (0, 1)
    r = env.client.post("/v1/assets/batch-faces", headers=env.admin, json={
        "items": [{"asset_id": later, "faces": [_face(4)]}], "lineage": made(PHOTO_FACES)})
    assert _ok(r) == {"processed": 0, "skipped": 1}
    assert face_count(env.client, later, headers=env.admin) is None
    assert _ok(_find_faces(env, team.a, False, env.admin))["find_faces"] is False, "off already: nothing asked"

    # On again: every photo is looked at afresh.
    assert _ok(_find_faces(env, team.a, True, env.admin))["find_faces"] is True
    work = _work(env, team.a)
    assert (work["applicable"], work["current"], work["missing"]) == (2, 0, 2)
    plant_faces(env.client, later, [_face(4)], headers=env.admin)
    assert face_count(env.client, later, headers=env.admin) == 1


def test_a_videos_faces_are_looked_for_only_where_find_faces_is_on(env, team):
    with Session(env.db) as s:
        video = make_clip(s, team.b, "v.mov", media_type="video", file_size=1)
        s.execute(text("UPDATE assets SET video_indexed = true, analysis_proxy_key = 'a.mp4' WHERE asset_id = :a"),
                  {"a": video})
        s.commit()

    def saved() -> int:
        with Session(env.db) as s:
            return s.execute(text("SELECT count(*) FROM artifact_lineage WHERE asset_id = :a AND artifact = :k"),
                             {"a": video, "k": VIDEO_FACES}).scalar()

    def save():
        return env.client.post(f"/v1/video/{video}/faces", headers=env.admin,
                               data={"faces": "[]", "lineage": made_json(VIDEO_FACES)})

    assert _work(env, team.b, VIDEO_FACES)["missing"] == 1
    _ok(_find_faces(env, team.b, False, env.admin))
    assert _work(env, team.b, VIDEO_FACES)["applicable"] == 0
    assert _ok(save())["face_count"] == 0 and saved() == 0, "handed out before it was turned off: not saved"
    _ok(_find_faces(env, team.b, True, env.admin))
    assert _work(env, team.b, VIDEO_FACES)["missing"] == 1
    assert _ok(save())["face_count"] == 0 and saved() == 1, "looked at, and no face in it"


def test_the_cli_turns_find_faces_off_and_asks_before_removing_faces(env, team):
    name = _name_of(env, team.b)
    [clip] = _photos(env, team.b, "f.jpg")
    plant_faces(env.client, clip, [_face(5)], headers=env.admin)

    r = _cli(env, team.member, "library", "find-faces", "--name", name, "--off")
    assert r.exit_code == 1, "not theirs to set"
    with patch("typer.confirm", return_value=False):
        r = _cli(env, env.admin, "library", "find-faces", "--name", name, "--off")
    assert r.exit_code == 0 and "1 face found in" in r.output, r.output
    assert face_count(env.client, clip, headers=env.admin) == 1
    r = _cli(env, env.admin, "library", "find-faces", "--name", name, "--off", "--yes")
    assert r.exit_code == 0 and "not looking for faces" in r.output, r.output
    assert face_count(env.client, clip, headers=env.admin) is None
    assert _ok(env.client.get(f"/v1/libraries/{team.b}", headers=env.admin))["find_faces"] is False
    r = _cli(env, env.admin, "library", "find-faces", "--name", name, "--on")
    assert r.exit_code == 0 and "looking for faces" in r.output, r.output
    assert _ok(env.client.get(f"/v1/libraries/{team.b}", headers=env.admin))["find_faces"] is True
