"""Tests for tenant-level key management API and CLI."""

import os
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from testcontainers.postgres import PostgresContainer
from typer.testing import CliRunner

from src.server.api.main import app
from src.client.cli.main import app as cli_app
from src.server.config import get_settings
from src.server.database import _engines

from tests.conftest import PG_IMAGE, _ensure_psycopg2, _provision_tenant_db, _run_control_migrations
from tests.made_keys import PASSWORD, new_key, new_person


runner = CliRunner()


@pytest.fixture(scope="module")
def keys_client() -> tuple[TestClient, str]:
    """
    Control-plane + tenant DB; create one tenant and default key.
    Returns (client, api_key) for tenant-auth tests.
    """
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with PostgresContainer(PG_IMAGE) as control_postgres:
        control_url = _ensure_psycopg2(control_postgres.get_connection_url())
        engine = create_engine(control_url)
        with engine.connect() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.commit()
        engine.dispose()
        _run_control_migrations(control_url)

        u = make_url(control_url)
        tenant_tpl = str(u.set(database="{tenant_id}"))
        os.environ["CONTROL_PLANE_DATABASE_URL"] = control_url
        os.environ["TENANT_DATABASE_URL_TEMPLATE"] = tenant_tpl
        os.environ["ADMIN_KEY"] = "test-admin-secret"
        get_settings.cache_clear()
        _engines.clear()

        # Create tenant + default key via admin API (mock provision_tenant_database).
        with patch("src.server.accounts.provision_tenant_database"):
            with TestClient(app) as client:
                r = client.post(
                    "/v1/admin/tenants",
                    json={"name": "KeysTenant", "plan": "free"},
                    headers={"Authorization": "Bearer test-admin-secret"},
                )
                assert r.status_code == 200
                tenant_id = r.json()["tenant_id"]
                api_key = r.json()["api_key"]

        # Provision tenant DB and wire routing.
        with PostgresContainer(PG_IMAGE) as tenant_postgres:
            tenant_url = _ensure_psycopg2(tenant_postgres.get_connection_url())
            _provision_tenant_db(tenant_url, project_root)

            from src.server.database import get_control_session
            from src.server.repository.control_plane import TenantDbRoutingRepository

            with get_control_session() as session:
                routing_repo = TenantDbRoutingRepository(session)
                row = routing_repo.get_by_tenant_id(tenant_id)
                assert row is not None
                row.connection_string = tenant_url
                session.add(row)
                session.commit()

            with TestClient(app) as client:
                yield client, api_key

        _engines.clear()


@pytest.mark.slow
def test_viewer_cannot_create_list_or_revoke_keys(keys_client: tuple[TestClient, str]) -> None:
    """Viewer-role key calling GET/POST/DELETE /v1/keys returns 403."""
    client, api_key = keys_client
    auth = {"Authorization": f"Bearer {api_key}"}

    # Create a key (inherits admin role from caller), then downgrade it to viewer in the DB.
    made = new_key(auth, "viewer-key")
    viewer_key_id, viewer_plaintext = made["key_id"], made["plaintext"]

    import hashlib
    from src.server.database import get_control_session
    from sqlmodel import text as sql_text

    key_hash = hashlib.sha256(viewer_plaintext.encode()).hexdigest()
    with get_control_session() as session:
        session.exec(
            sql_text("UPDATE api_keys SET role = 'viewer' WHERE key_hash = :h"),
            params={"h": key_hash},
        )
        session.commit()

    auth_viewer = {"Authorization": f"Bearer {viewer_plaintext}"}

    # Viewer cannot list keys.
    r_list = client.get("/v1/keys", headers=auth_viewer)
    assert r_list.status_code == 403

    # Viewer cannot create keys.
    r_create = client.post(
        "/v1/keys",
        json={"label": "should-fail"},
        headers=auth_viewer,
    )
    assert r_create.status_code == 403
    r_person = client.post("/v1/keys", json={"label": "should-fail", "current_password": PASSWORD},
                           headers=new_person(auth, "viewer"))
    assert r_person.status_code == 403, "nor a viewer signed in"

    # Viewer cannot revoke keys.
    r_delete = client.delete(f"/v1/keys/{viewer_key_id}", headers=auth_viewer)
    assert r_delete.status_code == 403


@pytest.mark.slow
def test_self_revoke_returns_409(keys_client: tuple[TestClient, str]) -> None:
    """DELETE /v1/keys/{own_key_id} returns 409."""
    client, api_key = keys_client
    auth = {"Authorization": f"Bearer {api_key}"}

    r_list = client.get("/v1/keys", headers=auth)
    assert r_list.status_code == 200
    keys = r_list.json()["keys"]
    assert keys, "expected at least one key"
    own_id = keys[0]["key_id"]

    r = client.delete(f"/v1/keys/{own_id}", headers=auth)
    assert r.status_code == 409


@pytest.mark.slow
def test_last_admin_key_cannot_be_revoked(keys_client: tuple[TestClient, str]) -> None:
    """Attempting to revoke the only admin key (as an editor key) returns 409 with code last_admin_key."""
    import hashlib
    from src.server.database import get_control_session
    from sqlmodel import text as sql_text

    client, admin_plaintext = keys_client
    auth_admin = {"Authorization": f"Bearer {admin_plaintext}"}

    # Create a key (inherits admin), then downgrade to editor so it can still call revoke.
    made = new_key(auth_admin, "editor-for-revoke-test")
    editor_plaintext, editor_key_id = made["plaintext"], made["key_id"]

    key_hash = hashlib.sha256(editor_plaintext.encode()).hexdigest()
    with get_control_session() as session:
        session.exec(
            sql_text("UPDATE api_keys SET role = 'editor' WHERE key_hash = :h"),
            params={"h": key_hash},
        )
        session.commit()

    auth_editor = {"Authorization": f"Bearer {editor_plaintext}"}

    # Find the sole remaining admin key (exclude the editor key we just downgraded
    # and the viewer key from the previous test).
    r_list = client.get("/v1/keys", headers=auth_admin)  # an editor lists only its own
    assert r_list.status_code == 200
    keys = r_list.json()["keys"]
    admin_keys = [k for k in keys if k.get("role") == "admin"]
    # There should be exactly one admin key (the original default key).
    # Other keys created in earlier tests were downgraded to viewer/editor.
    assert len(admin_keys) == 1, f"Expected 1 admin key, got {len(admin_keys)}: {admin_keys}"
    admin_id = admin_keys[0]["key_id"]

    # An editor can't revoke an admin key at all (above its own role).
    r = client.delete(f"/v1/keys/{admin_id}", headers=auth_editor)
    assert r.status_code == 403
    assert r.json().get("error", {}).get("code") == "role_escalation"

    # An admin signed in (no key of its own) meets the last-admin-key rule.
    from src.server.api.routers.auth import _issue_jwt
    from src.server.repository.control_plane import UserRepository

    tenant_id = client.get("/v1/tenant/context", headers=auth_admin).json()["tenant_id"]
    with get_control_session() as session:
        user = UserRepository(session).create(tenant_id, "keys-admin@test.com", "x", role="admin")
    token = _issue_jwt(user, get_settings().jwt_secret)
    r = client.delete(f"/v1/keys/{admin_id}", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 409
    body = r.json()
    assert body.get("error", {}).get("code") == "last_admin_key"


@pytest.mark.slow
def test_editor_cannot_revoke_an_admin_key_even_with_admins_to_spare(keys_client: tuple[TestClient, str]) -> None:
    """Revoking is held to the caller's role, as creating is: never a key above it."""
    from src.server.database import get_control_session
    from sqlmodel import text as sql_text

    client, admin_plaintext = keys_client
    auth_admin = {"Authorization": f"Bearer {admin_plaintext}"}
    spare = new_key(auth_admin, "spare-admin", "admin")
    editor = new_key(auth_admin, "an-editor", "editor")
    viewer = new_key(auth_admin, "a-viewer", "viewer")
    auth_editor = {"Authorization": f"Bearer {editor['plaintext']}"}

    r = client.delete(f"/v1/keys/{spare['key_id']}", headers=auth_editor)
    assert r.status_code == 403 and r.json()["error"]["code"] == "role_escalation"
    with get_control_session() as session:
        still = session.exec(sql_text("SELECT revoked_at FROM api_keys WHERE key_id = :k"),
                             params={"k": spare["key_id"]}).first()
    assert still is not None and still[0] is None

    # Below its own role, but not its own key (an admin minted it): not the editor's to revoke.
    assert client.delete(f"/v1/keys/{viewer['key_id']}", headers=auth_editor).status_code == 404
    assert client.delete(f"/v1/keys/{viewer['key_id']}", headers=auth_admin).status_code == 204
    assert client.delete(f"/v1/keys/{spare['key_id']}", headers=auth_admin).status_code == 204


@pytest.mark.slow
def test_non_admin_key_can_be_revoked_when_single_admin_exists(keys_client: tuple[TestClient, str]) -> None:
    """Revoking an editor key succeeds even when there is only one admin key."""
    import hashlib
    from src.server.database import get_control_session
    from sqlmodel import text as sql_text

    client, api_key = keys_client
    auth = {"Authorization": f"Bearer {api_key}"}

    # Create a key (inherits admin), then downgrade to editor.
    made = new_key(auth, "temp-editor")
    editor_key_id, editor_plaintext = made["key_id"], made["plaintext"]

    key_hash = hashlib.sha256(editor_plaintext.encode()).hexdigest()
    with get_control_session() as session:
        session.exec(
            sql_text("UPDATE api_keys SET role = 'editor' WHERE key_hash = :h"),
            params={"h": key_hash},
        )
        session.commit()

    # Revoking the editor key should succeed.
    r_delete = client.delete(f"/v1/keys/{editor_key_id}", headers=auth)
    assert r_delete.status_code == 204


# ---------------------------------------------------------------------------
# POST /v1/keys role creation matrix
# ---------------------------------------------------------------------------


def _create(keys_client: tuple[TestClient, str], as_role: str, **body):
    """POST /v1/keys as someone with this role, signed in, with their password (tests/test_key_password.py has what
    happens without it, and with a key)."""
    client, api_key = keys_client
    person = new_person({"Authorization": f"Bearer {api_key}"}, as_role)
    return client.post("/v1/keys", json={"label": "a key", "current_password": PASSWORD, **body}, headers=person)


@pytest.mark.slow
@pytest.mark.parametrize("as_role,role", [("admin", "viewer"), ("admin", "editor"), ("admin", "admin"),
                                          ("editor", "viewer"), ("editor", "editor")])
def test_a_key_at_or_below_your_role(keys_client: tuple[TestClient, str], as_role: str, role: str) -> None:
    r = _create(keys_client, as_role, role=role)
    assert r.status_code == 200, r.text
    assert r.json()["role"] == role


@pytest.mark.slow
def test_editor_cannot_create_admin_key(keys_client: tuple[TestClient, str]) -> None:
    """Editor trying to create an admin key should be rejected with 403."""
    r = _create(keys_client, "editor", role="admin")
    assert r.status_code == 403
    assert r.json().get("error", {}).get("code") == "role_escalation"


@pytest.mark.slow
def test_create_key_invalid_role_returns_400(keys_client: tuple[TestClient, str]) -> None:
    """Creating a key with an unknown role returns 400."""
    r = _create(keys_client, "admin", role="superuser")
    assert r.status_code == 400
    assert r.json().get("error", {}).get("code") == "invalid_role"


@pytest.mark.slow
@pytest.mark.parametrize("as_role", ["admin", "editor"])
def test_create_key_no_role_inherits_caller(keys_client: tuple[TestClient, str], as_role: str) -> None:
    """Omitting role should inherit the caller's role."""
    r = _create(keys_client, as_role)
    assert r.status_code == 200, r.text
    assert r.json()["role"] == as_role


@pytest.mark.fast
def test_cli_keys_list_uses_api() -> None:
    """lumi keys list calls GET /v1/keys and renders table."""
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "keys": [
            {
                "key_id": "key_01A",
                "label": "default",
                "role": "admin",
                "last_used_at": "2026-01-01T00:00:00Z",
                "created_at": "2026-01-01T00:00:00Z",
            }
        ]
    }
    mock_client = MagicMock()
    mock_client.get.return_value = mock_response

    with patch("src.client.cli.commands.keys.LumiverbClient", return_value=mock_client):
        result = runner.invoke(cli_app, ["keys", "list"])

    assert result.exit_code == 0
    assert "key_01A" in result.output
    assert "default" in result.output
    mock_client.get.assert_called_once_with("/v1/keys")


@pytest.mark.fast
def test_cli_keys_create_prints_plaintext() -> None:
    """lumi keys create prints plaintext and table row."""
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "key_id": "key_01A",
        "label": "ci-read-only",
        "role": "editor",
        "plaintext": "lv_01ABC",
        "created_at": "2026-01-01T00:00:00Z",
    }
    mock_client = MagicMock()
    mock_client.post.return_value = mock_response

    with patch("src.client.cli.commands.keys.LumiverbClient", return_value=mock_client):
        result = runner.invoke(cli_app, ["keys", "create", "--label", "ci-read-only"])

    assert result.exit_code == 0
    assert "lv_01ABC" in result.output
    assert "ci-read-only" in result.output
    mock_client.post.assert_called_once()


@pytest.mark.fast
def test_cli_keys_revoke_confirms_and_handles_204() -> None:
    """lumi keys revoke prompts for confirmation and prints success on 204."""
    from httpx import Response, Request

    mock_client = MagicMock()

    req = Request("DELETE", "http://example.com")
    resp = Response(204, request=req)
    mock_client.raw.return_value = resp

    with patch("src.client.cli.commands.keys.LumiverbClient", return_value=mock_client):
        result = runner.invoke(
            cli_app,
            ["keys", "revoke", "--key-id", "key_01A"],
            input="y\n",
        )

    assert result.exit_code == 0
    assert "Revoked key_01A" in result.output

