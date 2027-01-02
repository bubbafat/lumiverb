"""Tenant resolution middleware: API key → tenant DB routing, with public library fallback."""

import logging
import re

import jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from src.server.api.dependencies import is_install_key
from src.server.config import get_settings
from src.server.demo import READS as DEMO_READS, is_demo_viewer
from src.server.database import get_control_session
from src.server.repository.control_plane import ApiKeyRepository, PublicProjectRepository, PublicLibraryRepository, RevokedTokenRepository, TenantDbRoutingRepository, TenantRepository, UserRepository
from src.server.repository.library_roles import MakerGoneError, person_of_key, person_of_user

logger = logging.getLogger(__name__)

_JWT_ALGORITHM = "HS256"
_API_KEY_PREFIX = "lv_"  # ApiKeyRepository._generate_plaintext


def _asked_by_ios(request: Request) -> bool:
    """iOS's question before it sends a file by itself, which comes without the phone's key
    (routers/phone_backup.py cannot_go_on)."""
    return request.method == "OPTIONS" and request.url.path.startswith("/v1/phone-backup/files/")


def _skip_tenant_middleware(path: str) -> bool:
    """Return True if path should not run tenant resolution."""
    if path == "/health":
        return True
    if path == "/v1/server":
        return True  # what an app asks before anyone signs in (versions.py)
    if path.startswith("/v1/auth/"):
        return True
    if path == "/v1/setup":
        return True  # before anyone can log in (routers/setup.py)
    if path.startswith("/v1/upkeep"):
        return True
    if path.startswith("/v1/filters/"):
        return True
    if path.startswith("/v1/stream/"):
        return True  # signed playback links resolve their own tenant
    return False


def _error_response(status_code: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details or {}}}
    return JSONResponse(status_code=status_code, content=body)


# Routes where an unauthenticated GET may resolve the tenant from a library_id.
_PUBLIC_ELIGIBLE_PATH = re.compile(
    r"^/v1/(libraries/[^/]+|assets/[^/]+|similar|query)"
)
# The one thing a visitor sends: a report (routers/reports.py), its page in the query as for a clip's.
_PUBLIC_REPORT = ("POST", "/v1/public/reports")


def _extract_library_id_from_path(path: str) -> str | None:
    """For /v1/libraries/{library_id}/... return the library_id segment, else None."""
    parts = path.split("/")
    # parts: ['', 'v1', 'libraries', '{library_id}', ...]
    if len(parts) >= 4 and parts[2] == "libraries":
        return parts[3] or None
    return None


def _extract_library_from_f_params(query_params) -> str | None:
    """Extract library_id from filter algebra ?f=library:xxx params."""
    for raw in query_params.getlist("f"):
        if raw.startswith("library:"):
            return raw[8:] or None
    return None


def _routed(session, pub) -> str | None:
    """A public link's account database: its routing row, as for every other
    request (src/server/database.py tenant_database_url). None when there's
    no such link, or its account is gone."""
    if pub is None or TenantRepository(session).gone(pub.tenant_id):
        return None
    routing = TenantDbRoutingRepository(session).get_by_tenant_id(pub.tenant_id)
    return routing.connection_string if routing else None


class TenantResolutionMiddleware(BaseHTTPMiddleware):
    """
    Run before every request except those _skip_tenant_middleware names.
    On /v1/admin/* the install's own key (ADMIN_KEY) is let through as such
    (request.state.install_key), with no account.

    Authenticated path: resolves Authorization: Bearer <token> to tenant_id and
    connection_string, stores them in request.state.

    Unauthenticated GET path (and a report's POST): if the request URL or query params supply a library_id
    that exists in the public_libraries control plane table, resolves the tenant from
    that table (its database from the tenant's routing, as above) and sets
    request.state.is_public_request = True. A public project's address is
    resolved the same way, from public_projects; 404 when there's none. A named
    link's look-up goes on with no account, for its route to answer (what's
    public) or refuse. All other unauthenticated requests return 401.
    """

    async def dispatch(self, request: Request, call_next):
        if _skip_tenant_middleware(request.url.path) or _asked_by_ios(request):
            return await call_next(request)

        auth = request.headers.get("Authorization")

        # --- Authenticated path ---
        if auth and auth.startswith("Bearer "):
            token = auth[7:].strip()
            if not token:
                return _error_response(401, "unauthorized", "Missing or invalid Authorization header")

            # The install's own key, for its accounts (dependencies.require_server_admin): no account's.
            if request.url.path.startswith("/v1/admin/") and is_install_key(token):
                request.state.install_key = True
                return await call_next(request)

            # Try JWT first; fall through to API key lookup on failure.
            # API keys (lv_ prefix) go straight to the key lookup.
            jwt_secret = get_settings().jwt_secret
            if jwt_secret and not token.startswith(_API_KEY_PREFIX):
                try:
                    claims = jwt.decode(token, jwt_secret, algorithms=[_JWT_ALGORITHM], options={"verify_exp": True})
                    tenant_id = claims["tenant_id"]
                    user_id = claims["sub"]
                    role = claims["role"]
                except (jwt.PyJWTError, KeyError) as exc:
                    logger.debug("JWT decode failed for %s %s — %s: %s — falling through to API key", request.method, request.url.path, type(exc).__name__, exc)
                else:
                    # JWT decoded successfully — resolve tenant and dispatch
                    from src.server.api.routers.auth import token_ids, token_user_is_current

                    with get_control_session() as session:
                        # Check token revocation
                        if not claims.get("jti") or RevokedTokenRepository(session).any_revoked(token_ids(claims)):
                            return _error_response(401, "token_revoked", "Token has been revoked")
                        # The user as they are now: deleted, another role or a
                        # reset password since (token_version moved on) revokes it.
                        user = UserRepository(session).get_by_id(str(user_id))
                        if not token_user_is_current(user, claims):
                            return _error_response(401, "token_revoked", "Token has been revoked")
                        role = user.role
                        if TenantRepository(session).gone(tenant_id):
                            return _error_response(401, "account_deleted", "This account was deleted")
                        # Try it as a viewer (src/server/demo.py): over once the demo is.
                        demo = claims.get("demo") is True
                        if demo and not is_demo_viewer(session, user):
                            return _error_response(401, "token_revoked", "The demo is over")
                        routing_repo = TenantDbRoutingRepository(session)
                        routing = routing_repo.get_by_tenant_id(tenant_id)
                    if demo and request.method not in DEMO_READS:
                        return _error_response(403, "demo_reads_only", "This is a demo: it doesn't change anything.")
                    if routing is None:
                        return _error_response(500, "tenant_routing_missing", "Tenant database routing not found")
                    request.state.tenant_id = tenant_id
                    request.state.connection_string = routing.connection_string
                    request.state.user_id = user_id
                    request.state.email = claims.get("email", "")
                    request.state.key_id = None
                    request.state.role = role
                    # As they are now, like the role: taking it away takes effect at once.
                    request.state.server_admin = bool(user.server_admin)
                    # Whose roles on each library this request has (src/server/api/library_access.py).
                    request.state.person = person_of_user(user)
                    request.state.token_version = user.token_version  # a playback link made now is theirs as now
                    request.state.is_public_request = False
                    request.state.demo = demo
                    request.state.claims = claims
                    # "Don't ask again until I sign out" (routers/auth.py check_password).
                    request.state.password_remembered = claims.get("pw") is True
                    return await call_next(request)

            with get_control_session() as session:
                key_repo = ApiKeyRepository(session)
                api_key = key_repo.get_by_plaintext(token)
                if api_key is None:
                    return _error_response(401, "unauthorized", "Invalid or revoked API key")
                # A key a person made acts as them, never above its own role, on each library.
                try:
                    person = person_of_key(api_key, UserRepository(session))
                except MakerGoneError:
                    return _error_response(401, "unauthorized", "Invalid or revoked API key")
                if TenantRepository(session).gone(api_key.tenant_id):
                    return _error_response(401, "account_deleted", "This account was deleted")
                key_repo.touch_last_used(api_key.key_id)
                routing_repo = TenantDbRoutingRepository(session)
                routing = routing_repo.get_by_tenant_id(api_key.tenant_id)
                if routing is None:
                    return _error_response(500, "tenant_routing_missing", "Tenant database routing not found")
                request.state.tenant_id = api_key.tenant_id
                request.state.connection_string = routing.connection_string
                request.state.user_id = None
                request.state.key_id = api_key.key_id
                request.state.role = getattr(api_key, "role", "admin")
                # A device's key: it scans the libraries it reads and nothing else (src/server/api/devices.py).
                request.state.device_id = api_key.device_id
                request.state.server_admin = False  # a person signed in, never a key, whoever made it
                # The scheduler's own key, by the mark only it gets (never its label): the only caller handed an AI
                # machine's key.
                request.state.scheduler = api_key.scheduler is True
                request.state.person = person
                request.state.is_public_request = False
            return await call_next(request)

        # --- Unauthenticated path: attempt public library resolution ---
        # Only GETs on eligible routes, and a report, may reach public libraries/projects. An id taken from the URL
        # holds no NUL, which the database won't take to look for: a URL holding one never reaches here (no_nul.py).
        if (request.method == "GET" and _PUBLIC_ELIGIBLE_PATH.match(request.url.path)) \
                or (request.method, request.url.path) == _PUBLIC_REPORT:
            library_id = (
                _extract_library_id_from_path(request.url.path)
                or request.query_params.get("library_id")        # /similar, /assets/by-path (/assets/page: 410)
                or request.query_params.get("public_library_id") # /assets/{id}/...
                or _extract_library_from_f_params(request.query_params)  # /query?f=library:xxx
            )
            if library_id:
                with get_control_session() as session:
                    pub = PublicLibraryRepository(session).get(library_id)
                    connection_string = _routed(session, pub)
                if connection_string is not None:
                    request.state.tenant_id = pub.tenant_id
                    request.state.connection_string = connection_string
                    request.state.key_id = None
                    request.state.role = "public"
                    request.state.is_public_request = True
                    return await call_next(request)

            # Also try public_project_id for asset proxy/thumbnail
            project_id = request.query_params.get("public_project_id")
            if project_id:
                with get_control_session() as session:
                    pub = PublicProjectRepository(session).get(project_id)
                    connection_string = _routed(session, pub)
                if connection_string is not None:
                    request.state.tenant_id = pub.tenant_id
                    request.state.connection_string = connection_string
                    request.state.key_id = None
                    request.state.role = "public"
                    request.state.is_public_request = True
                    request.state.public_project_id = project_id
                    return await call_next(request)

        # --- Unauthenticated path: attempt public project resolution ---
        if request.method == "GET" and request.url.path.startswith("/v1/public/projects/"):
            parts = request.url.path.split("/")
            # /v1/public/projects/{project_id}[/assets]
            project_id = parts[4] if len(parts) > 4 else None
            if project_id:
                with get_control_session() as session:
                    pub = PublicProjectRepository(session).get(project_id)
                    connection_string = _routed(session, pub)
                if connection_string is not None:
                    request.state.tenant_id = pub.tenant_id
                    request.state.connection_string = connection_string
                    request.state.key_id = None
                    request.state.role = "public"
                    request.state.is_public_request = True
                    request.state.public_project_id = project_id
                    return await call_next(request)
                # Signing in wouldn't help: only public projects have these addresses. The same 404 as the route gives
                # one in the trash, so a private project and one that never existed look alike.
                return _error_response(404, "not_found", "Project not found")

        # --- Unauthenticated path: a named link ---
        # Its route (routers/links.py) says where it goes when that's public, else gives the same 401 as below.
        if request.method == "GET" and request.url.path.startswith("/v1/links/"):
            request.state.role = "public"
            request.state.is_public_request = True
            return await call_next(request)

        return _error_response(401, "unauthorized", "Missing or invalid Authorization header")
