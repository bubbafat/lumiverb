"""API keys, devices and people for tests that need one, made straight in the
database: the routes that make them ask a person signed in for their
password (tests/test_key_password.py), and most tests act with a key."""

from __future__ import annotations

import uuid

import bcrypt
import jwt
from sqlmodel import Session

from src.server.api.routers.auth import _issue_jwt
from src.server.config import get_settings
from src.server.database import get_control_session, get_engine_for_url
from src.server.repository.control_plane import ApiKeyRepository, TenantDbRoutingRepository, UserRepository
from src.server.repository.devices import DeviceRepository
from src.shared.utils import utcnow

PASSWORD = "correct horse battery"  # new_person's


def _who(session: Session, headers: dict[str, str]) -> tuple[str, str, str | None]:
    """Whose the headers are: their account, their role, and the person (a key's maker; None for one nobody made)."""
    token = headers["Authorization"].removeprefix("Bearer ")
    if token.startswith("lv_"):
        key = ApiKeyRepository(session).get_by_plaintext(token)
        assert key is not None, "no such key, or it's revoked"
        return key.tenant_id, key.role, key.created_by_user_id
    user = UserRepository(session).get_by_id(jwt.decode(token, options={"verify_signature": False})["sub"])
    assert user is not None
    return user.tenant_id, user.role, user.user_id


def new_key(headers: dict[str, str], label: str | None = None, role: str | None = None) -> dict[str, str]:
    """A key made by whoever the headers are, their role unless given: its `key_id`, `role` and `plaintext`."""
    with get_control_session() as session:
        tenant_id, own, maker = _who(session, headers)
        key, plaintext = ApiKeyRepository(session).create(tenant_id, label, role or own, maker)
        return {"key_id": key.key_id, "role": key.role, "plaintext": plaintext}


def bearer(key: dict[str, str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {key['plaintext']}"}


def new_device(headers: dict[str, str], name: str) -> dict[str, str]:
    """A device registered by whoever the headers are: its `device_id` and `key`."""
    with get_control_session() as session:
        tenant_id, _, maker = _who(session, headers)
        routing = TenantDbRoutingRepository(session).get_by_tenant_id(tenant_id)
        assert routing is not None
        with Session(get_engine_for_url(routing.connection_string)) as tenant:
            device_id = DeviceRepository(tenant).add(name, maker, utcnow())
            tenant.commit()
        _, plaintext = ApiKeyRepository(session).new_device_key(tenant_id, device_id, maker)
    return {"device_id": device_id, "key": plaintext}


def new_person(headers: dict[str, str], role: str) -> dict[str, str]:
    """Another person in the account the headers are for, with PASSWORD, signed in: their headers."""
    with get_control_session() as session:
        tenant_id, _, _ = _who(session, headers)
        user = UserRepository(session).create(tenant_id, f"{role}-{uuid.uuid4().hex[:8]}@example.com",
                                              bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(4)).decode(), role=role)
        return {"Authorization": f"Bearer {_issue_jwt(user, get_settings().jwt_secret)}"}


def unasked(headers: dict[str, str]) -> dict[str, str]:
    """Whoever the headers are, signed in and having ticked "don't ask again until I sign out" (me.py
    remember_password): for tests that make a person, a public library or a machine on the way to something else.
    For a key nobody made, someone in its account with its role, made once."""
    with get_control_session() as session:
        tenant_id, role, user_id = _who(session, headers)
        users = UserRepository(session)
        email = f"{role}-asker-{tenant_id}@example.com".lower()
        user = users.get_by_id(user_id) if user_id else users.get_by_email(email)
        if user is None:
            user = users.create(tenant_id, email, bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(4)).decode(),
                                role=role)
        elif user_id is None and user.role != role:  # another test changed theirs
            user = users.update_role(user.user_id, role)
        return {"Authorization": f"Bearer {_issue_jwt(user, get_settings().jwt_secret, remembered=True)}"}
