"""What gives someone more than they had asks whoever does it for their
password, again (routers/auth.py person_confirms): a person added or raised,
a library or project made public, a machine that's sent pictures, a server
admin named, an account's folders widened, unused keys kept longer. What only
takes away never asks, and works with an API key as before. In a session
whose person ticked "don't ask again until I sign out" (POST
/v1/me/password/remember) nothing asks but the password's own page."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import jwt
import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import text

from src.server.api import rate_limit
from src.server.api.main import app
from src.server.config import get_settings
from src.server.database import get_control_session
from src.server.repository.control_plane import UserRepository
from tests.made_keys import bearer, new_key, new_person, unasked
from tests.test_ai_machines import GAMING_PC, QWEN, STUDIO, _machines
from tests.test_first_run_setup import (  # noqa: F401 (control: a fixture install needs)
    PASSWORD,
    control,
)
from tests.test_server_admins import INSTALL_KEY, install  # noqa: F401 (install: a fixture)

pytestmark = pytest.mark.slow

ROBERT = "robert@example.com"
WRONG = "not my password at all"
REMEMBER = "/v1/me/password/remember"


def _forget_tries() -> None:
    for limiter in (rate_limit.password_check_limiter, rate_limit.change_password_limiter,
                    rate_limit.change_password_failures, rate_limit.change_password_failures_here,
                    rate_limit.login_limiter):
        limiter._hits.clear()


@pytest.fixture(autouse=True)
def _tries_counted_afresh():
    _forget_tries()
    yield
    _forget_tries()


def _new(what: str) -> str:
    return f"{what}-{uuid.uuid4().hex[:8]}"


class Server:
    """An install, and what's there to give more of. Each method makes a new one, as someone not asked."""

    def __init__(self, client: TestClient, robert: dict[str, str], tenant_id: str) -> None:
        self.client, self.robert, self.tenant_id = client, robert, tenant_id

    def ok(self, method: str, path: str, status: int = 200, **body) -> dict:
        r = self.client.request(method, path, json=body, headers=unasked(self.robert))
        assert r.status_code == status, (method, path, r.text)
        return r.json()

    def person(self, role: str = "viewer", **more) -> str:
        return self.ok("POST", "/v1/users", 201, email=f"{_new('p')}@example.com", role=role, **more)["user_id"]

    def library(self, **more) -> str:
        name = _new("library")
        library_id = self.ok("POST", "/v1/libraries", name=name, root_path=f"/{name}")["library_id"]
        if more:
            self.ok("PATCH", f"/v1/libraries/{library_id}", **more)
        return library_id

    def project(self, **more) -> str:
        return self.ok("POST", "/v1/projects", 201, name="Trip", **more)["project_id"]

    def machine(self) -> str:
        made = self.ok("POST", "/v1/ai/machines", 201, name=(name := _new("machine")), api_url=GAMING_PC,
                       jobs=["vision"])
        return next(m["machine_id"] for m in made["machines"] if m["name"] == name)

    def idle(self, days: int | None) -> None:
        self.ok("PATCH", "/v1/tenant/settings", key_idle_days=days, confirm_end_keys=True)

    def folders(self, folders: list[str] | None) -> str:
        path = f"/v1/admin/tenants/{self.tenant_id}/folders"
        self.ok("PUT", path, folders=folders)
        return path

    def held(self) -> list:
        """What there is to give, in the control plane: what a refusal leaves as it was."""
        with get_control_session() as session:
            return [sorted(map(repr, session.execute(text(q)).all())) for q in (
                "SELECT user_id, role, every_library, server_admin FROM users",
                "SELECT tenant_id, folders FROM tenants",
                "SELECT library_id FROM public_libraries",
                "SELECT project_id FROM public_projects",
                "SELECT machine_id, api_url FROM ai_machines",
                "SELECT key_id FROM api_keys WHERE revoked_at IS NULL",
                "SELECT token_hash FROM password_reset_tokens")]


@pytest.fixture
def server(install):  # noqa: F811
    client, robert, tenant_id = install
    fake, _ = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN,)})
    with fake:
        yield Server(client, robert, tenant_id)


Request = tuple[str, str, dict]  # method, path, body

# What gives more: every one asks. An account admin's, then a server admin's (where a key gets server_admin_required).
MORE: dict[str, Callable[[Server], Request]] = {
    "a person added": lambda s: ("POST", "/v1/users", {"email": f"{_new('ana')}@example.com", "role": "viewer"}),
    "a person added with a password": lambda s: (
        "POST", "/v1/users", {"email": f"{_new('ana')}@example.com", "role": "viewer",
                              "password": "a long enough password"}),
    "a new invite link": lambda s: ("POST", f"/v1/users/{s.person()}/invite", {}),
    "a higher role": lambda s: ("PATCH", f"/v1/users/{s.person()}", {"role": "editor"}),
    "every library": lambda s: ("PATCH", f"/v1/users/{s.person(every_library=False)}", {"every_library": True}),
    "a higher role on a library": lambda s: (
        "PUT", f"/v1/libraries/{s.library()}/people/{s.person()}", {"role": "editor"}),
    "a private library seen": lambda s: (
        "PUT", f"/v1/libraries/{s.library(private=True)}/people/{s.person()}", {"role": "viewer"}),
    "a library made public": lambda s: ("PATCH", f"/v1/libraries/{s.library()}", {"is_public": True}),
    "a public library": lambda s: (
        "POST", "/v1/libraries", {"name": (name := _new("open")), "root_path": f"/{name}", "is_public": True}),
    "a private library opened": lambda s: (
        "PATCH", f"/v1/libraries/{s.library(private=True)}", {"private": False}),
    "a project made public": lambda s: ("PATCH", f"/v1/projects/{s.project()}", {"visibility": "public"}),
    "a public project": lambda s: ("POST", "/v1/projects", {"name": "Open", "visibility": "public"}),
    "a machine added": lambda s: (
        "POST", "/v1/ai/machines", {"name": _new("studio"), "api_url": STUDIO, "jobs": ["vision"]}),
    "a machine moved": lambda s: ("PATCH", f"/v1/ai/machines/{s.machine()}", {"api_url": STUDIO}),
    "unused keys kept longer": lambda s: (s.idle(30), ("PATCH", "/v1/tenant/settings", {"key_idle_days": 60}))[1],
    "unused keys kept for good": lambda s: (
        s.idle(30), ("PATCH", "/v1/tenant/settings", {"key_idle_days": None}))[1],
}
SERVER_MORE: dict[str, Callable[[Server], Request]] = {
    "an account made": lambda s: ("POST", "/v1/admin/tenants", {"name": "Ana's", "email": f"{_new('ana')}@example.com"}),
    "an account's key": lambda s: ("POST", f"/v1/admin/tenants/{s.tenant_id}/keys", {"name": "ops"}),
    "an account's folders widened": lambda s: ("PUT", s.folders(["/mnt/a"]), {"folders": ["/mnt/a", "/mnt/b"]}),
    "an account's folders lifted": lambda s: ("PUT", s.folders(["/mnt/a"]), {"folders": None}),
    "a server admin named": lambda s: (
        "POST", "/v1/admin/server-admins", {"email": _email(s.person("admin"))}),
    "an account's vision address": lambda s: (
        "PATCH", f"/v1/admin/tenants/{s.tenant_id}", {"vision_api_url": STUDIO}),
}


def _email(user_id: str) -> str:
    with get_control_session() as session:
        return UserRepository(session).get_by_id(user_id).email


def _refused(r, status: int, code: str) -> None:
    assert (r.status_code, r.json()["error"]["code"]) == (status, code), r.text


def _said(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"] if r.status_code >= 400 else ""


def test_giving_more_asks_for_the_password_and_changes_nothing_without_it(server):
    key = bearer(new_key(server.robert, "cli"))
    for what, gives in (SERVER_MORE | MORE).items():
        _forget_tries()
        method, path, body = gives(server)
        before = server.held()

        def ask(headers, _method=method, _path=path, _body=body, **password):
            return server.client.request(_method, _path, json=_body | password, headers=headers)

        for none in ({}, {"current_password": None}, {"current_password": ""}):
            assert _said(ask(server.robert, **none)) == (400, "password_needed"), what
        assert _said(ask(server.robert, current_password=WRONG)) == (400, "wrong_password"), what
        refused = ask(key, current_password=PASSWORD)
        if what in SERVER_MORE:
            assert _said(refused) == (403, "server_admin_required"), what
        elif what == "a project made public":  # theirs, not the key's: see whoever_made_a_key below
            assert _said(refused) == (403, "forbidden"), refused.text
        else:
            assert _said(refused) == (403, "signed_in_only"), what
            assert "in the web app" in refused.json()["error"]["message"], "and where it's done"
        assert server.held() == before, f"{what}: a refusal changes nothing"
        done = ask(server.robert, current_password=PASSWORD)
        assert done.status_code in (200, 201), (what, done.text)


def test_ticked_dont_ask_again_and_nothing_asks(server):
    ticked = _tick(server.client, _login(server.client))
    for what, gives in (SERVER_MORE | MORE).items():
        method, path, body = gives(server)
        done = server.client.request(method, path, json=body, headers=ticked)
        assert done.status_code in (200, 201), (what, done.text)


# What takes away, or leaves things as they are: never asked, and a key's to do as before.
LESS: dict[str, Callable[[Server], Request]] = {
    "a lower role": lambda s: ("PATCH", f"/v1/users/{s.person('editor')}", {"role": "viewer"}),
    "the same role": lambda s: ("PATCH", f"/v1/users/{s.person('editor')}", {"role": "editor"}),
    "only the libraries they're given": lambda s: ("PATCH", f"/v1/users/{s.person()}", {"every_library": False}),
    "a person removed": lambda s: ("DELETE", f"/v1/users/{s.person()}", {}),
    "a lower role on a library": lambda s: (
        "PUT", f"/v1/libraries/{s.library()}/people/{s.person('editor')}", {"role": "none"}),
    "a library closed": lambda s: ("PATCH", f"/v1/libraries/{s.library(is_public=True)}", {"is_public": False}),
    "a public library saved again": lambda s: (
        "PATCH", f"/v1/libraries/{s.library(is_public=True)}", {"is_public": True, "name": uuid.uuid4().hex}),
    "a library made private": lambda s: ("PATCH", f"/v1/libraries/{s.library()}", {"private": True}),
    "a library made": lambda s: ("POST", "/v1/libraries", {"name": (name := _new("plain")), "root_path": f"/{name}"}),
    "a project made": lambda s: ("POST", "/v1/projects", {"name": "Plain", "visibility": "shared"}),
    "a public project closed": lambda s: (
        "PATCH", f"/v1/projects/{s.project(visibility='public')}", {"visibility": "private"}),
    "a public project renamed": lambda s: (
        "PATCH", f"/v1/projects/{s.project(visibility='public')}", {"visibility": "public", "name": "Trips"}),
    "a machine renamed": lambda s: ("PATCH", f"/v1/ai/machines/{s.machine()}", {"at_once": 3}),
    "a machine removed": lambda s: ("DELETE", f"/v1/ai/machines/{s.machine()}", {}),
    "unused keys ended sooner": lambda s: (
        s.idle(60), ("PATCH", "/v1/tenant/settings", {"key_idle_days": 30, "confirm_end_keys": True}))[1],
}


def test_giving_no_more_never_asks(server):
    key = bearer(new_key(server.robert, "cli"))
    for what, gives in LESS.items():
        for headers in (server.robert, key):
            if headers is key and what.startswith("a public project"):
                continue  # theirs, not the key's
            method, path, body = gives(server)
            r = server.client.request(method, path, json=body, headers=headers)
            assert r.status_code in (200, 201, 204), (what, r.text)


def test_the_install_s_own_key_is_never_asked(server):
    """scripts/deploy-api.sh's, on the machine: it's nobody's, so it has no password."""
    install_key = {"Authorization": f"Bearer {INSTALL_KEY}"}
    for what, request in SERVER_MORE.items():
        method, path, body = request(server)
        r = server.client.request(method, path, json=body, headers=install_key)
        assert r.status_code in (200, 201), (what, r.text)


def test_every_route_that_takes_the_password_is_one_of_these():
    """A new one joins MORE, SERVER_MORE or tests/test_key_password.py, or says here why it doesn't."""
    takes = {(method, context.path) for context in iter_route_contexts(app.routes)
             if isinstance(context.original_route, APIRoute) and context.original_route.body_field is not None
             and "current_password" in _fields(context.original_route)
             for method in context.methods or ()}
    assert takes == {
        ("POST", "/v1/users"), ("PATCH", "/v1/users/{user_id}"), ("POST", "/v1/users/{user_id}/invite"),
        ("PUT", "/v1/libraries/{library_id}/people/{user_id}"),
        ("POST", "/v1/libraries"), ("PATCH", "/v1/libraries/{library_id}"),
        ("POST", "/v1/projects"), ("PATCH", "/v1/projects/{project_id}"),
        ("POST", "/v1/ai/machines"), ("PATCH", "/v1/ai/machines/{machine_id}"),
        ("PATCH", "/v1/tenant/settings"),
        ("POST", "/v1/admin/tenants"), ("PATCH", "/v1/admin/tenants/{tenant_id}"),
        ("PUT", "/v1/admin/tenants/{tenant_id}/folders"), ("POST", "/v1/admin/server-admins"),
        ("POST", "/v1/keys"), ("POST", "/v1/admin/tenants/{tenant_id}/keys"),
        ("POST", "/v1/devices"), ("POST", "/v1/devices/{device_id}/key"),
        ("POST", "/v1/me/password"), ("POST", REMEMBER),
        ("PUT", "/v1/system/email"),  # tests/test_mail.py: it needs a plug-in that sends email installed
        ("POST", "/v1/phone-backup/phones"),  # tests/test_phone_backup.py: it needs a library phones back up into
    }


def _fields(route: APIRoute) -> set[str]:
    return {name for p in route.dependant.body_params
            for a in (p.field_info.annotation, *getattr(p.field_info.annotation, "__args__", ()))
            for name in getattr(a, "model_fields", ())}


# "Don't ask again until I sign out"


def _login(client: TestClient, password: str = PASSWORD) -> dict[str, str]:
    r = client.post("/v1/auth/login", json={"email": ROBERT, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _tick(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    r = client.post(REMEMBER, json={"current_password": PASSWORD}, headers=headers)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _asks(client: TestClient, headers: dict[str, str]) -> bool:
    r = client.post("/v1/keys", json={"label": "a script"}, headers=headers)
    assert r.status_code in (200, 400), r.text
    return r.status_code == 400


def _claims(headers: dict[str, str]) -> dict:
    return jwt.decode(headers["Authorization"].removeprefix("Bearer "), options={"verify_signature": False})


def test_ticking_takes_the_password_and_wrong_ones_count(install):  # noqa: F811
    client, robert, _ = install
    _refused(client.post(REMEMBER, json={}, headers=robert), 400, "password_needed")
    _refused(client.post(REMEMBER, json={"current_password": WRONG}, headers=robert), 400, "wrong_password")
    _refused(client.post(REMEMBER, json={"current_password": PASSWORD}, headers=bearer(new_key(robert, "cli"))),
             403, "signed_in_only")
    assert _asks(client, robert), "none of those ticked it"
    here = rate_limit.change_password_failures_here.max_requests
    for _ in range(here - 1):
        _refused(client.post(REMEMBER, json={"current_password": WRONG}, headers=robert), 400, "wrong_password")
    assert client.post(REMEMBER, json={"current_password": PASSWORD}, headers=robert).status_code == 429


def test_it_lasts_through_refreshes_in_that_session_alone(install):  # noqa: F811
    client, robert, _ = install
    before, other = _claims(robert), _login(client)
    ticked = _tick(client, robert)
    assert client.get("/v1/me", headers=robert).status_code == 401, "the token it was asked with ends"
    assert not _asks(client, ticked)
    assert _claims(ticked)["refresh_exp"] == before["refresh_exp"], "the session lasts no longer than it would have"
    r = client.post("/v1/auth/refresh", headers=ticked)
    refreshed = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert not _asks(client, refreshed)
    assert _asks(client, other), "another browser's is asked"
    r = client.post("/v1/auth/refresh", headers=other)
    assert _asks(client, {"Authorization": f"Bearer {r.json()['access_token']}"})


def test_signing_out_ends_it_and_every_copy_of_the_session(install):  # noqa: F811
    client, robert, _ = install
    ticked = _tick(client, robert)
    r = client.post("/v1/auth/refresh", headers=ticked)
    refreshed = {"Authorization": f"Bearer {r.json()['access_token']}"}
    other = _login(client)
    assert client.post("/v1/auth/logout", headers=ticked).status_code == 204, "with the older of the two"
    for ended in (ticked, refreshed):
        assert client.get("/v1/me", headers=ended).status_code == 401
        assert client.post("/v1/auth/refresh", headers=ended).status_code == 401
    assert client.get("/v1/me", headers=other).status_code == 200, "another browser stays signed in"
    assert _asks(client, _login(client)), "signed in again, it asks again"


def test_the_password_itself_is_always_asked_for_and_a_new_one_ends_it(install):  # noqa: F811
    client, robert, _ = install
    ticked = _tick(client, robert)
    new = "an entirely new password"
    _refused(client.post(REMEMBER, json={}, headers=ticked), 400, "password_needed")
    r = client.post("/v1/me/password", json={"current_password": WRONG, "new_password": new}, headers=ticked)
    _refused(r, 400, "wrong_password")
    r = client.post("/v1/me/password", json={"current_password": PASSWORD, "new_password": new,
                                             "end_api_keys": True}, headers=ticked)
    assert r.status_code == 200, r.text
    assert client.get("/v1/me", headers=ticked).status_code == 401
    assert _asks(client, {"Authorization": f"Bearer {r.json()['access_token']}"}), "the session goes on, unticked"


def test_a_session_from_before_sessions_had_ids_goes_on(install):  # noqa: F811
    """Someone signed in while the server was updated: their token has no "sid" and no "pw"."""
    client, robert, _ = install
    claims = {k: v for k, v in _claims(robert).items() if k != "sid"} | {"jti": uuid.uuid4().hex}
    old = {"Authorization": f"Bearer {jwt.encode(claims, get_settings().jwt_secret, algorithm='HS256')}"}
    assert client.get("/v1/me", headers=old).status_code == 200 and _asks(client, old)
    ticked = _tick(client, old)
    assert not _asks(client, ticked) and _claims(ticked)["sid"]
    assert client.post("/v1/auth/logout", headers=ticked).status_code == 204
    assert client.get("/v1/me", headers=ticked).status_code == 401
    assert client.get("/v1/me", headers=robert).status_code == 200


def test_only_a_token_the_server_ticked_counts(install):  # noqa: F811
    """"pw" is true or it isn't there: nothing else in its place skips the question."""
    client, robert, _ = install
    for odd in (1, "true", ["x"]):
        claims = _claims(robert) | {"pw": odd, "jti": uuid.uuid4().hex}
        token = jwt.encode(claims, get_settings().jwt_secret, algorithm="HS256")
        assert _asks(client, {"Authorization": f"Bearer {token}"}), odd


# Whose a project made with a key is


def test_whoever_made_a_key_makes_its_projects_public(install):  # noqa: F811
    """`lumiverb project create`: the project is the key's, and a key makes nothing public, so its maker can."""
    client, robert, _ = install
    key = bearer(new_key(robert, "cli"))
    made = client.post("/v1/projects", json={"name": "From the command line"}, headers=key).json()
    path = f"/v1/projects/{made['project_id']}"
    assert made["ownership"] == "own" and made["visibility"] == "private"
    other = new_person(robert, "admin")
    assert client.get(path, headers=other).status_code == 404, "private: nobody else's, an admin's neither"
    mine = client.get("/v1/projects", headers=robert).json()["items"]
    assert [(p["project_id"], p["ownership"]) for p in mine] == [(made["project_id"], "own")]
    published = {"visibility": "public", "current_password": PASSWORD}
    _refused(client.patch(path, json=published, headers=key), 403, "signed_in_only")
    r = client.patch(path, json=published, headers=robert)
    assert r.status_code == 200 and r.json()["visibility"] == "public", r.text
    assert client.patch(path, json={"name": "Theirs"}, headers=other).status_code == 403
    assert client.patch(path, json={"visibility": "private"}, headers=key).status_code == 200, "still the key's too"


def test_a_project_of_a_key_nobody_made_is_an_account_admin_s(install):  # noqa: F811
    client, robert, tenant_id = install
    ops = client.post(f"/v1/admin/tenants/{tenant_id}/keys", json={"name": "ops"},
                      headers={"Authorization": f"Bearer {INSTALL_KEY}"}).json()["api_key"]
    made = client.post("/v1/projects", json={"name": "Ops"}, headers={"Authorization": f"Bearer {ops}"}).json()
    path = f"/v1/projects/{made['project_id']}"
    assert client.get(path, headers=new_person(robert, "editor")).status_code == 404
    r = client.patch(path, json={"visibility": "public", "current_password": PASSWORD}, headers=robert)
    assert r.status_code == 200, r.text
