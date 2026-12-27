from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from src.server.api.dependencies import require_editor, signed_in_only
from src.server.api.middleware import _error_response
from src.server.api.routers.auth import check_password
from src.server.database import get_control_session
from src.server.models.request_model import RequestModel
from src.server.repository.control_plane import (
    SCHEDULER_LABEL_TAKEN,
    ApiKeyRepository,
    TenantRepository,
    scheduler_label,
)

router = APIRouter(prefix="/v1/keys", tags=["keys"])


class KeyItem(BaseModel):
    key_id: str
    label: str | None
    role: str
    last_used_at: str | None
    created_at: str
    # When upkeep ends it unless it's used before then (the account's key-idle
    # days after it was last used, or made): None when they're off, or for a
    # key they don't end (one nobody made: the install's own). The account's
    # last admin key is kept even past it.
    ends_at: str | None = None


class KeyListResponse(BaseModel):
    keys: list[KeyItem]


_ROLE_RANK = {"admin": 2, "editor": 1, "viewer": 0}


def caller_user_id(request: Request, session) -> str | None:
    """The user behind the request: the signed-in one, or the one who minted the calling key."""
    user_id = getattr(request.state, "user_id", None)
    key_id = getattr(request.state, "key_id", None)
    if user_id or not key_id:
        return user_id
    key = ApiKeyRepository(session).get(key_id)
    return key.created_by_user_id if key is not None else None


def _is_own(request: Request, session, key) -> bool:
    """Admins manage every key; anyone else only the keys they minted."""
    if getattr(request.state, "role", None) == "admin":
        return True
    owner = caller_user_id(request, session)
    return owner is not None and key.created_by_user_id == owner


class CreateKeyRequest(RequestModel):
    label: str | None = None
    role: str | None = None
    current_password: str | None = None  # the caller's own: 400 password_needed without it


class CreateKeyResponse(BaseModel):
    key_id: str
    label: str | None
    role: str
    plaintext: str
    created_at: str


@router.get("", response_model=KeyListResponse)
def list_keys(
    request: Request,
    _: Annotated[None, Depends(require_editor)],
) -> KeyListResponse:
    """Return the tenant's non-revoked keys (an editor's own only). Never includes plaintext."""
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(status_code=500, detail="Tenant context missing")

    with get_control_session() as session:
        repo = ApiKeyRepository(session)
        keys = [k for k in repo.list_by_tenant(tenant_id) if _is_own(request, session, k)]
        idle_days = TenantRepository(session).key_idle_days(tenant_id)

    def _iso(dt: datetime | None) -> str | None:
        return dt.isoformat() if dt is not None else None

    def _ends(k) -> str | None:
        if idle_days is None or not ApiKeyRepository.ends_unused(k):
            return None
        return _iso((k.last_used_at or k.created_at) + timedelta(days=idle_days))

    return KeyListResponse(
        keys=[
            KeyItem(
                key_id=k.key_id,
                label=getattr(k, "label", None),
                role=getattr(k, "role", "viewer"),
                last_used_at=_iso(k.last_used_at),
                created_at=_iso(k.created_at) or "",
                ends_at=_ends(k),
            )
            for k in keys
        ]
    )


@router.post("", response_model=CreateKeyResponse, dependencies=[
    Depends(signed_in_only("An API key is made signed in, not with another key: in the web app, Settings › API Keys."))])
def create_key(
    request: Request,
    body: CreateKeyRequest,
    _: Annotated[None, Depends(require_editor)],
) -> CreateKeyResponse:
    """Create a new key for the current tenant. Returns plaintext exactly once.
    A person signed in's, with their password again (check_password): a key
    outlives the session it's made in. 400 scheduler_label for the label of Lumiverb's own key, whatever its case:
    no other key looks like the scheduler's."""
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(status_code=500, detail="Tenant context missing")

    caller_role = getattr(request.state, "role", "viewer")
    requested_role = body.role or caller_role

    if scheduler_label(body.label):
        return _error_response(400, "scheduler_label", SCHEDULER_LABEL_TAKEN)
    if requested_role not in _ROLE_RANK:
        return _error_response(400, "invalid_role", f"Invalid role: {requested_role}")
    if _ROLE_RANK[requested_role] > _ROLE_RANK[caller_role]:
        return _error_response(403, "role_escalation", "Cannot create a key with higher privileges than your own")

    with get_control_session() as session:
        maker = check_password(request, session, body.current_password, allow_remembered=True)
        api_key, plaintext = ApiKeyRepository(session).create(
            tenant_id=tenant_id,
            label=body.label,
            role=requested_role,
            created_by_user_id=maker.user_id,
        )

    created_at = api_key.created_at.isoformat()
    return CreateKeyResponse(
        key_id=api_key.key_id,
        label=getattr(api_key, "label", None),
        role=getattr(api_key, "role", "viewer"),
        plaintext=plaintext,
        created_at=created_at,
    )


@router.delete("/{key_id}", status_code=204, dependencies=[Depends(require_editor)])
def revoke_key(
    key_id: str,
    request: Request,
) -> None:
    """
    Revoke a key for the current tenant.

    Rules:
    1. Editors and admins only (403). An editor only their own keys (404).
    2. Only keys at or below the caller's own role, as with creating one
       (403 role_escalation): an editor can't revoke an admin key.
    3. The last admin key cannot be revoked (409, code=last_admin_key).
    4. A key cannot revoke itself (409).
    """
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(status_code=500, detail="Tenant context missing")

    # key_id is only set for API key auth; None for JWT users.
    current_key_id: str | None = getattr(request.state, "key_id", None)
    caller_role = getattr(request.state, "role", None)

    with get_control_session() as session:
        repo = ApiKeyRepository(session)
        target = repo.get_for_tenant(key_id, tenant_id)
        if target is None or target.revoked_at is not None:
            raise HTTPException(status_code=404, detail="Key not found")

        target_role = getattr(target, "role", "viewer")
        if _ROLE_RANK.get(target_role, _ROLE_RANK["admin"]) > _ROLE_RANK.get(caller_role or "", -1):
            return _error_response(403, "role_escalation", "Cannot revoke a key with higher privileges than your own")
        if not _is_own(request, session, target):
            raise HTTPException(status_code=404, detail="Key not found")

        if target_role == "admin":
            admin_count = repo.count_admin_keys(tenant_id)
            if admin_count <= 1:
                return _error_response(
                    409,
                    "last_admin_key",
                    "Cannot revoke the last remaining admin key for this tenant",
                )

        if current_key_id and key_id == current_key_id:
            raise HTTPException(status_code=409, detail="A key cannot revoke itself")

        ok = repo.revoke(key_id=key_id, tenant_id=tenant_id)
        if not ok:
            # Should not happen given the checks above; treat as 404.
            raise HTTPException(status_code=404, detail="Key not found")

    return None
