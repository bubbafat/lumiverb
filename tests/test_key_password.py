"""What makes an API key asks a person signed in for their password, again
(routers/auth.py check_password), and turns a key away (dependencies.py
signed_in_only): a key in Settings › API Keys, one a server admin makes for
an account, a device's first and its new one. A key outlives the session
it's made in, so someone at a browser left open, or holding a copy of a key,
can't leave themselves one. The install's own key, on the machine, still
makes an account's."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import text
from typer.testing import CliRunner

from src.client.cli.client import LumiverbClient
from src.client.cli.main import app as cli_app
from src.server.api import rate_limit
from src.server.api.main import app
from src.server.database import get_control_session
from src.server.scheduler.service import scheduler_key
from tests.made_keys import bearer, new_device, new_key, new_person
from tests.test_first_run_setup import (  # noqa: F401 (control: a fixture install needs)
    PASSWORD,
    control,
)
from tests.test_library_admins import _Through
from tests.test_server_admins import INSTALL_KEY, install  # noqa: F401 (install: a fixture)

pytestmark = pytest.mark.slow

ROBERT = "robert@example.com"
NEW = "an entirely new password"
KEY, ACCOUNT_KEY, DEVICE, DEVICE_KEY = ASKING = (
    "/v1/keys", "/v1/admin/tenants/{tenant_id}/keys", "/v1/devices", "/v1/devices/{device_id}/key")


@pytest.fixture(autouse=True)
def _tries_counted_afresh(monkeypatch):
    for limiter in (rate_limit.password_check_limiter, rate_limit.change_password_limiter,
                    rate_limit.change_password_failures, rate_limit.change_password_failures_here,
                    rate_limit.login_limiter):
        monkeypatch.setattr(limiter, "_hits", {})


class Asked:
    """The four routes, in one install: `post(route, headers, current_password=...)`."""

    def __init__(self, client: TestClient, robert: dict[str, str], tenant_id: str) -> None:
        self.client, self.robert, self.tenant_id = client, robert, tenant_id
        self.device = new_device(robert, "Studio Mac")

    def post(self, route: str, headers: dict[str, str] | None = None, **body):
        body = {KEY: {"label": "a script"}, ACCOUNT_KEY: {"name": "ops"}, DEVICE: {"name": "Laptop"},
                DEVICE_KEY: {}}[route] | body
        path = route.format(tenant_id=self.tenant_id, device_id=self.device["device_id"])
        return self.client.post(path, json=body, headers=headers or self.robert)

    def there(self) -> tuple[set[str], set[str]]:
        """Every key that works, and every device: what a refusal leaves as it was."""
        with get_control_session() as session:
            keys = {row[0] for row in session.execute(text("SELECT key_id FROM api_keys WHERE revoked_at IS NULL"))}
        devices = self.client.get("/v1/devices", headers=self.robert).json()["devices"]
        return keys, {d["device_id"] for d in devices}


@pytest.fixture
def asked(install) -> Asked:  # noqa: F811
    client, robert, tenant_id = install
    return Asked(client, robert, tenant_id)


def _refused(r, status: int, code: str) -> None:
    assert (r.status_code, r.json()["error"]["code"]) == (status, code), r.text


def _made(r) -> dict[str, str]:
    """The headers of the key it made."""
    assert r.status_code == 200, r.text
    body = r.json()
    return {"Authorization": f"Bearer {body.get('plaintext') or body.get('api_key') or body.get('key')}"}


@pytest.mark.parametrize("route", ASKING)
def test_made_with_the_password_and_never_without_it(asked, route, caplog):
    caplog.set_level(logging.DEBUG)
    before = asked.there()
    for none in ({}, {"current_password": None}, {"current_password": ""}):
        _refused(asked.post(route, **none), 400, "password_needed")
    assert not rate_limit.password_check_limiter._hits and not rate_limit.change_password_failures._hits, (
        "nothing was tried: the web app asks for it then")
    for wrong in ("not my password at all", PASSWORD + " ", "x" * 73, PASSWORD + "\u00e9" * 40):
        _refused(asked.post(route, current_password=wrong), 400, "wrong_password")
    assert asked.there() == before, "a refusal makes nothing, and a device's key still works"
    assert asked.client.get("/v1/me", headers=asked.robert).status_code == 200, "nor signs the browser out"

    made = _made(asked.post(route, current_password=PASSWORD))
    known = asked.client.get("/v1/keys", headers=made)
    assert known.status_code == (403 if route in (DEVICE, DEVICE_KEY) else 200), "a key of the kind asked for"
    assert not [r for r in caplog.records if PASSWORD in r.getMessage() or "not my password" in r.getMessage()]


def test_a_new_device_key_needs_a_password_even_with_no_body_at_all(asked):
    path = DEVICE_KEY.format(device_id=asked.device["device_id"])
    _refused(asked.client.post(path, headers=asked.robert), 400, "password_needed")


def test_no_key_makes_a_key_whoever_made_it(asked):
    """Turned away before anything else is said: whether its body is right, its device or account there."""
    before = asked.there()
    ops = _made(asked.client.post(ACCOUNT_KEY.format(tenant_id=asked.tenant_id), json={"name": "ops"},
                                  headers={"Authorization": f"Bearer {INSTALL_KEY}"}))
    admins = {"a server admin's": bearer(new_key(asked.robert, "cli")), "nobody's": ops,
              "the scheduler's": {"Authorization": f"Bearer {scheduler_key(asked.tenant_id)}"}}
    others = {role: bearer(new_key(asked.robert, role, role)) for role in ("editor", "viewer")}
    known = asked.there()
    for whose, key in {**admins, **others}.items():
        for body in ({}, {"current_password": PASSWORD}, {"label": ["wrong"]}, {"role": "superuser"}):
            r = asked.post(KEY, key, **body)
            _refused(r, 403, "signed_in_only")
            assert "Settings › API Keys" in r.json()["error"]["message"], whose
        _refused(asked.post(ACCOUNT_KEY, key, current_password=PASSWORD), 403, "server_admin_required")
    for key in admins.values():
        for r in (asked.post(DEVICE, key, current_password=PASSWORD), asked.post(DEVICE, key, name=5),
                  asked.post(DEVICE_KEY, key, current_password=PASSWORD),
                  asked.client.post("/v1/devices/dev_nope/key", headers=key)):
            _refused(r, 403, "signed_in_only")
            assert "Settings › Devices" in r.json()["error"]["message"]
    for key in others.values():
        assert asked.post(DEVICE, key, current_password=PASSWORD).status_code == 403
        assert asked.post(DEVICE_KEY, key, current_password=PASSWORD).status_code == 403
    device = {"Authorization": f"Bearer {asked.device['key']}"}
    for route in (KEY, DEVICE, DEVICE_KEY):
        _refused(asked.post(route, device, current_password=PASSWORD), 403, "not_for_devices")
    assert asked.there() == known and known[1] == before[1]


def test_the_command_line_says_where_one_is_made(asked):
    """`lumiverb keys create`: it has a key, and no session."""
    client = LumiverbClient(base_url="http://testserver", token="unused")
    client._client = _Through(asked, bearer(new_key(asked.robert, "cli")))  # type: ignore[assignment]
    before = asked.there()
    with patch("src.client.cli.commands.keys.LumiverbClient", return_value=client):
        r = CliRunner().invoke(cli_app, ["keys", "create", "--label", "another"])
    assert r.exit_code == 1 and "in the web app, Settings › API Keys" in r.stderr, r.output
    assert "Created key" not in r.output and asked.there() == before


def test_the_install_s_own_key_makes_an_account_s_with_no_password(asked):
    """scripts/deploy-api.sh and `lumiverb admin keys create`, on the machine: it's no person's, and has none."""
    ops = _made(asked.post(ACCOUNT_KEY, {"Authorization": f"Bearer {INSTALL_KEY}"}))
    assert asked.client.get("/v1/keys", headers=ops).status_code == 200


def test_a_key_isnt_a_way_to_sign_in(asked):
    """It's for the command line and the API: nothing turns one into a session (the web app's, the Mac's)."""
    key = new_key(asked.robert, "cli")
    assert asked.client.post("/v1/auth/refresh", headers=bearer(key)).status_code == 401
    for email in (ROBERT, key["key_id"]):
        r = asked.client.post("/v1/auth/login", json={"email": email, "password": key["plaintext"]})
        assert r.status_code == 401
    for path, body in (("/v1/auth/join", {"token": key["plaintext"], "password": NEW}),
                       ("/v1/auth/reset-password", {"token": key["plaintext"], "password": NEW})):
        r = asked.client.post(path, json=body, headers=bearer(key))
        assert r.status_code == 400 and "access_token" not in r.text, (path, r.text)
    for body in ({"current_password": PASSWORD, "new_password": NEW}, {"new_password": "short"}, {}):
        _refused(asked.client.post("/v1/me/password", json=body, headers=bearer(key)), 403, "signed_in_only")


def test_what_would_be_refused_anyway_spends_no_try(asked):
    wrong = {"current_password": "not my password at all"}
    editor = new_person(asked.robert, "editor")
    _refused(asked.post(KEY, editor, role="admin", **wrong), 403, "role_escalation")
    _refused(asked.post(KEY, role="superuser", **wrong), 400, "invalid_role")
    _refused(asked.post(KEY, label="scheduler", **wrong), 400, "scheduler_label")
    _refused(asked.post(ACCOUNT_KEY, name="scheduler", **wrong), 400, "scheduler_label")
    _refused(asked.client.post("/v1/admin/tenants/ten_nope/keys", json={"name": "ops", **wrong},
                               headers=asked.robert), 404, "not_found")
    _refused(asked.client.post("/v1/devices/dev_nope/key", json=wrong, headers=asked.robert), 404, "not_found")
    _refused(asked.post(DEVICE, name="", **wrong), 422, "invalid_request")
    assert not rate_limit.password_check_limiter._hits and not rate_limit.change_password_failures._hits


def test_guessing_is_held_back_and_a_right_one_forgets_the_wrong_ones(asked):
    here = rate_limit.change_password_failures_here.max_requests
    for _ in range(here - 1):
        _refused(asked.post(KEY, current_password="a guess at it"), 400, "wrong_password")
    _made(asked.post(KEY, current_password=PASSWORD))
    for route in (ASKING + ASKING)[:here]:  # whichever they're guessed at in, it's one password
        _refused(asked.post(route, current_password="a guess at it"), 400, "wrong_password")
    for route in ASKING:
        assert asked.post(route, current_password=PASSWORD).status_code == 429, "even the right one, for a while"
    changing = asked.client.post("/v1/me/password", json={"current_password": PASSWORD, "new_password": NEW},
                                 headers=asked.robert)
    assert changing.status_code == 429, "nor by changing it instead"
    signed_in = asked.client.post("/v1/auth/login", json={"email": ROBERT, "password": PASSWORD})
    assert signed_in.status_code == 200, "they still sign in"
    other = new_person(asked.robert, "admin")
    assert asked.post(KEY, other, current_password=PASSWORD).status_code == 200, "and nobody else is held back"


def test_too_many_tries_from_one_address_are_held_back_right_or_wrong(asked, monkeypatch):
    monkeypatch.setattr(rate_limit.password_check_limiter, "max_requests", 3)
    for _ in range(3):
        _made(asked.post(KEY, current_password=PASSWORD))
    assert asked.post(KEY, current_password=PASSWORD).status_code == 429


def test_a_new_password_ends_the_keys_you_made_and_not_an_account_s(asked):
    """A server admin's key for an account is the account's, nobody's."""
    device = _made(asked.post(DEVICE, current_password=PASSWORD))
    mine, account_s = (_made(asked.post(route, current_password=PASSWORD)) for route in (KEY, ACCOUNT_KEY))
    r = asked.client.post("/v1/me/password", headers=asked.robert, json={
        "current_password": PASSWORD, "new_password": NEW, "end_api_keys": True})
    assert r.status_code == 200, r.text
    works = {name: asked.client.get("/v1/keys", headers=key).status_code
             for name, key in (("mine", mine), ("a device's", device), ("the account's", account_s))}
    assert works == {"mine": 401, "a device's": 401, "the account's": 200}


# Routes whose answer holds a new API key. Every one asks for the password, but for a new account's first
# (POST /v1/admin/tenants): a server admin's, for an account with nothing in it yet. A phone's asks in
# tests/test_phone_backup.py.
GIVES_A_KEY = {("POST", route) for route in ASKING} | {("POST", "/v1/admin/tenants"), ("POST", "/v1/phone-backup/phones")}
# "key" here is where a preview is kept (src/server/storage).
STORAGE_KEYS = {("POST", "/v1/assets/{asset_id}/artifacts/{artifact_type}"), ("POST", "/v1/uploads/{upload_id}/finish")}


def test_no_other_route_gives_a_key():
    """A new one joins ASKING (and asks), or says here why it doesn't."""
    gives = {(method, context.path) for context in iter_route_contexts(app.routes)
             if isinstance(context.original_route, APIRoute)
             and {"plaintext", "api_key", "key"} & set(getattr(context.original_route.response_model, "model_fields", ()))
             for method in context.methods or ()}
    assert gives - STORAGE_KEYS == GIVES_A_KEY
