"""Try it as a viewer (src/server/demo.py, /v1/auth/demo): a demo server lets
anyone in, with no password, as the viewer its env file names, for a session
that reads only, whatever that viewer's roles on each library. Off unless it
names a viewer who isn't a server admin; turned off, every demo session ends
at its next request."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from src.server.api.main import app
from src.server.config import get_settings
from tests.made_keys import unasked
from tests.ai_machine_server import local_machine
from tests.real_account import someone
from tests.test_ai_machines import QWEN, _add, _model
from tests.test_first_run_setup import HERE, PASSWORD, control  # noqa: F401 (a fixture)
from tests.test_server_admins import install  # noqa: F401 (a fixture)

pytestmark = pytest.mark.slow
ANON = {"Authorization": ""}


def _demo(monkeypatch, email: str) -> None:
    monkeypatch.setenv("LUMIVERB_DEMO_VIEWER", email)
    get_settings.cache_clear()


def _try(client) -> dict[str, str]:
    r = client.post("/v1/auth/demo", headers=ANON)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _user_id(client, headers) -> str:
    return client.get("/v1/me", headers=headers).json()["user_id"]


def test_off_unless_it_names_a_viewer(install, monkeypatch):  # noqa: F811
    client, robert, tenant_id = install
    for role in ("viewer", "editor"):
        someone(client, tenant_id, role)
    for email in ("", "nobody@example.com", "editor@example.com", "robert@example.com"):
        _demo(monkeypatch, email)
        for method in ("GET", "POST"):
            r = client.request(method, "/v1/auth/demo", headers=ANON)
            assert (r.status_code, r.json()["error"]["code"]) == (404, "not_found"), (email, method, r.text)
    _demo(monkeypatch, " Viewer@Example.com ")
    assert client.get("/v1/auth/demo", headers=ANON).json() == {"on": True}

    # A viewer made a server admin is no demo's.
    r = client.post("/v1/admin/server-admins", json={"email": "viewer@example.com"}, headers=unasked(robert))
    assert r.status_code == 200, r.text
    assert client.post("/v1/auth/demo", headers=ANON).status_code == 404


def test_a_demo_session_reads_and_changes_nothing_whatever_its_roles(install, monkeypatch):  # noqa: F811
    client, robert, tenant_id = install
    typed = someone(client, tenant_id, "viewer")
    _demo(monkeypatch, "viewer@example.com")
    demo = _try(client)
    me = client.get("/v1/me", headers=demo).json()
    assert (me["email"], me["role"], me["server_admin"], me["demo"]) == ("viewer@example.com", "viewer", False, True)
    assert client.get("/v1/me", headers=typed).json()["demo"] is False

    library = client.post("/v1/libraries", json={"name": "Footage", "root_path": "/Volumes/footage"}, headers=robert)
    assert library.status_code == 200, library.text
    library_id = library.json()["library_id"]
    made_admin = client.put(f"/v1/libraries/{library_id}/people/{_user_id(client, typed)}", json={"role": "admin"},
                            headers=unasked(robert))
    assert made_admin.status_code == 200, made_admin.text
    assert client.get("/v1/libraries", headers=demo).status_code == 200
    assert client.patch(f"/v1/libraries/{library_id}", json={"name": "Typed"}, headers=typed).status_code == 200, \
        "the viewer signed in with their password: the library's admin"

    for method, path, body in (
        ("PATCH", f"/v1/libraries/{library_id}", {"name": "Demo"}),
        ("POST", "/v1/keys", {"label": "mine", "role": "viewer"}),
        ("POST", "/v1/views", {"name": "mine", "query": {}}),
        ("POST", "/v1/views", {"name": "a\x00b", "query": {}}),  # its body never read (src/server/api/no_nul.py)
        ("DELETE", f"/v1/libraries/{library_id}", None),
    ):
        r = client.request(method, path, json=body, headers=demo)
        assert (r.status_code, r.json()["error"]["code"]) == (403, "demo_reads_only"), (method, path, r.text)
    names = {lib["library_id"]: lib["name"] for lib in client.get("/v1/libraries", headers=robert).json()}
    assert names[library_id] == "Typed"


def test_each_demo_started_is_counted_in_its_account(install, monkeypatch):  # noqa: F811
    """ADR-025: the demo's visits, the account's admins' to see."""
    client, robert, tenant_id = install
    someone(client, tenant_id, "viewer")
    _demo(monkeypatch, "viewer@example.com")
    _try(client)
    _try(client)
    r = client.get("/v1/visits", headers=robert)
    assert r.status_code == 200, r.text
    demos = [p for p in r.json()["places"] if p["place"] == "account"]
    assert [(p["place_id"], p["demo"]["times"]) for p in demos] == [(tenant_id, 2)]


def test_a_demo_session_refreshes_as_one_and_ends_with_the_demo(install, monkeypatch):  # noqa: F811
    client, _, tenant_id = install
    someone(client, tenant_id, "viewer")
    _demo(monkeypatch, "viewer@example.com")
    demo = _try(client)
    r = client.post("/v1/auth/refresh", headers=demo)
    assert r.status_code == 200, r.text
    again = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/v1/me", headers=again).json()["demo"] is True
    assert client.post("/v1/keys", json={"label": "x", "role": "viewer"}, headers=again).status_code == 403

    later = _try(client)
    _demo(monkeypatch, "")
    r = client.get("/v1/me", headers=again)
    assert (r.status_code, r.json()["error"]["code"]) == (401, "token_revoked"), r.text
    assert client.post("/v1/auth/refresh", headers=later).status_code == 401
    assert client.post("/v1/auth/demo", headers=ANON).status_code == 404


def test_a_room_of_visitors_signs_in_to_the_demo_and_a_script_is_held_back(install, monkeypatch):  # noqa: F811
    """By address: people at one address (a talk) all get in, a hundred a minute."""
    from src.server.api import rate_limit

    client, _, tenant_id = install
    someone(client, tenant_id, "viewer")
    _demo(monkeypatch, "viewer@example.com")
    assert rate_limit.demo_limiter.max_requests == 100
    codes = [client.post("/v1/auth/demo", headers=ANON).status_code for _ in range(60)]
    assert codes == [200] * 60, codes
    monkeypatch.setattr(rate_limit.demo_limiter, "max_requests", 61)
    assert [client.post("/v1/auth/demo", headers=ANON).status_code for _ in range(2)] == [200, 429]


def test_a_demos_searches_are_limited_by_address_whatever_the_session(install, monkeypatch):  # noqa: F811
    """A demo session's searches (query, facets, more like this) count against rate_limit.demo_search_limiter:
    another session from there is held too, another address isn't, nor is the viewer signed in as themselves or
    what a page loads besides."""
    from src.server.api import rate_limit

    client, robert, tenant_id = install
    typed = someone(client, tenant_id, "viewer")
    _demo(monkeypatch, "viewer@example.com")
    library = client.post("/v1/libraries", json={"name": "Footage", "root_path": "/Volumes/footage"}, headers=robert)
    assert library.status_code == 200, library.text
    library_id = library.json()["library_id"]
    assert rate_limit.demo_search_limiter.max_requests == 600
    monkeypatch.setattr(rate_limit.demo_search_limiter, "max_requests", 3)
    monkeypatch.setattr(rate_limit.demo_search_limiter, "_hits", {})
    monkeypatch.setattr(rate_limit.public_search_limiter, "_hits", {})
    searches = (("/v1/query", {"f": f"library:{library_id}"}, 200),
                ("/v1/assets/facets", {"f": f"library:{library_id}"}, 200),
                ("/v1/similar", {"asset_id": "ast_nonexistent", "library_id": library_id}, 404))
    demo = _try(client)
    for path, params, answer in searches:
        r = client.get(path, params=params, headers=demo)
        assert r.status_code == answer, (path, r.text)
    for session in (demo, _try(client)):
        for path, params, _ in searches:
            assert client.get(path, params=params, headers=session).status_code == 429, path
    assert client.get(f"/v1/libraries/{library_id}", headers=demo).status_code == 200, "not a search"
    path, params, _ = searches[0]
    for _ in range(5):
        assert client.get(path, params=params, headers=typed).status_code == 200
    assert not rate_limit.public_search_limiter._hits, "a public page's visitors have a limit of their own"
    elsewhere = TestClient(app, client=HERE, headers={"X-Forwarded-For": "203.0.113.9"})
    assert elsewhere.get(path, params=params, headers=demo).status_code == 200


def test_a_demos_searches_never_ask_the_ai_machine(install, monkeypatch):  # noqa: F811
    """An AI-assisted search (assist:yes, which the account lets searches ask) may cost: a demo session's, which
    anyone may start, is searched as it is. The same viewer signed in as themselves asks."""
    client, robert, tenant_id = install
    typed = someone(client, tenant_id, "viewer")
    _demo(monkeypatch, "viewer@example.com")
    library = client.post("/v1/libraries", json={"name": "Footage", "root_path": "/Volumes/footage"}, headers=robert)
    assert library.status_code == 200, library.text
    params = [("f", "query:snacks"), ("f", f"library:{library.json()['library_id']}"), ("f", "assist:yes")]
    listing = {"choices": [{"message": {"content": '{"kinds": {"snacks": ["popcorn"]}}'}, "finish_reason": "stop"}]}
    with local_machine((200, listing, {})) as machine:
        assert _add(install, name="Ollama", api_url=machine.url, jobs=["vision"]).status_code == 201
        assert _model(install, "vision", QWEN, redo=False).status_code == 200
        assert client.patch("/v1/tenant/settings", json={"assisted_search": True}, headers=robert).status_code == 200

        def asked() -> int:
            return sum(path.endswith("/chat/completions") for _, path in machine.asked)

        demo = _try(client)
        for path in ("/v1/query", "/v1/assets/facets"):
            r = client.get(path, params=params, headers=demo)
            assert r.status_code == 200 and not r.json().get("understood"), (path, r.text)
        assert asked() == 0
        r = client.get("/v1/query", params=params, headers=typed)
        assert r.status_code == 200 and r.json()["understood"], r.text
        assert asked() == 1


def test_a_demo_that_holds_back_no_route_says_so_on_the_admin_page_and_in_the_log(
        install, monkeypatch, caplog):  # noqa: F811
    client, robert, tenant_id = install
    someone(client, tenant_id, "viewer")

    def row() -> dict | None:
        r = client.get("/v1/system/health", headers=robert)
        assert r.status_code == 200, r.text
        return {row["key"]: row for row in r.json()["rows"]}.get("demo")

    def started() -> list[str]:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="src.server.demo"), TestClient(app):
            pass
        return [r.getMessage() for r in caplog.records if r.name == "src.server.demo"]

    assert row() is None and started() == [], "no demo"
    _demo(monkeypatch, "viewer@example.com")
    said = row()
    assert said["state"] == "yellow" and "LUMIVERB_EXPOSURE=demo" in said["reason"], said
    assert started() == [said["reason"]]
    assert client.get("/v1/auth/demo", headers=ANON).json() == {"on": True}, "said, and stops nothing"
    monkeypatch.setenv("LUMIVERB_EXPOSURE", "demo")
    get_settings.cache_clear()
    assert row()["state"] == "green" and started() == []


def test_on_a_demo_server_a_visitor_tries_it_and_reaches_nothing_else(install, monkeypatch):  # noqa: F811
    """With the exposure on (src/server/api/exposure.py), as the demo server runs: a visitor, through nginx."""
    client, robert, tenant_id = install
    someone(client, tenant_id, "viewer")
    _demo(monkeypatch, "viewer@example.com")
    monkeypatch.setenv("LUMIVERB_EXPOSURE", "demo")
    get_settings.cache_clear()
    visitor = TestClient(app, client=HERE, base_url="https://try.lumiverb.io",
                         headers={"X-Forwarded-For": "203.0.113.9"})
    typed = visitor.post("/v1/auth/login", json={"email": "viewer@example.com", "password": PASSWORD}, headers=ANON)
    assert (typed.status_code, typed.json()["error"]["code"]) == (404, "not_found"), typed.text
    demo = _try(visitor)
    assert visitor.get("/v1/me", headers=demo).json()["demo"] is True
    assert visitor.get("/v1/libraries", headers=demo).status_code == 200
    for method, path in (("POST", "/v1/keys"), ("GET", "/v1/ai"), ("GET", "/v1/system/network")):
        r = visitor.request(method, path, json={}, headers=demo)
        assert (r.status_code, r.json()["error"]["code"]) == (404, "not_found"), (method, path, r.text)
    assert visitor.get("/v1/ai", headers=robert).status_code == 404, "an admin's sign-in too, from elsewhere"

    # On the machine itself (a tunnel to it too): everything, a password's sign-in as well.
    assert client.post("/v1/auth/login", json={"email": "viewer@example.com", "password": PASSWORD},
                       headers=ANON).status_code == 200
    assert client.get("/v1/ai", headers=robert).status_code == 200
