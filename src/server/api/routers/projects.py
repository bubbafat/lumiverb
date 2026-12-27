"""Projects API: CRUD, batch asset management, reorder. All routes require tenant auth."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, WithJsonSchema
from sqlmodel import Session

from src.server.api.answers import Done
from src.server.api.dependencies import (
    get_current_user_id,
    get_tenant_session,
    require_editor,
    require_signed_in,
    require_tenant_admin,
)
from src.server.api.downloads import content_disposition, file_name, sends
from src.server.api.errors import ApiError, DecisionRequiredError
from src.server.api.library_access import edited, names, seen
from src.server.api.limits import MAX_IDS, MAX_PAGE, require_scope
from src.server.api.routers.auth import person_confirms
from src.server.database import get_control_session
from src.server.models.filter_registry import SEARCH_SCHEMA
from src.server.models.request_model import RequestModel
from src.server.repository.assets import AssetRepository
from src.server.repository.control_plane import ApiKeyRepository, PublicProjectRepository
from src.server.repository.libraries import LibraryRepository
from src.server.repository.projects import ProjectRepository

# Mounted at /v1/projects. See main.py.
router = APIRouter()


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


# The most clips a project is made with at once (asset_ids, or a search's matches).
_MAX_NEW_CLIPS = MAX_IDS

# Anything else is a 422, like status.
SortOrder = Literal["manual", "added_at", "taken_at"]
Visibility = Literal["private", "shared", "public"]


class CreateProjectRequest(RequestModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    sort_order: SortOrder = "manual"
    visibility: Visibility = "private"
    asset_ids: list[str] | None = Field(default=None, max_length=_MAX_NEW_CLIPS)
    # A search saved as a project (Robert, Oct 9): the clips that match it now,
    # an explicit list from then on. The query as GET /v1/query takes it, saved
    # as JSON (filter_registry.from_json).
    from_search: Annotated[dict, WithJsonSchema(SEARCH_SCHEMA)] | None = None
    current_password: str | None = None  # the asker's own, asked for when it's public (_require_admin_to_publish)


class UpdateProjectRequest(RequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Visibility | None = None
    sort_order: SortOrder | None = None
    cover_asset_id: str | None = None
    # Lifecycle: archived projects leave the default list (sidebar, pickers)
    # but keep their clips and stay readable and exportable.
    status: Literal["active", "archived"] | None = None
    current_password: str | None = None  # the asker's own, asked for when this makes it public


class ProjectItem(BaseModel):
    project_id: str
    name: str
    description: str | None
    cover_asset_id: str | None
    owner_user_id: str | None
    visibility: str
    ownership: str  # "own" | "shared"
    sort_order: str
    asset_count: int
    # Clips still in the project but in the trash: hidden and not exported
    # until restored.
    trashed_asset_count: int = 0
    # Clips a scan trashed because their file went missing; they come back
    # when the file does.
    missing_asset_count: int = 0
    # Clips whose library is in the trash: they come back if the library is
    # restored.
    library_trashed_asset_count: int = 0
    # Clips a person archived: kept, and back with unarchive.
    archived_asset_count: int = 0
    created_at: str
    updated_at: str
    status: str = "active"  # active | archived
    archived_at: str | None = None
    deleted_at: str | None = None  # in the trash when set


class ProjectListResponse(BaseModel):
    items: list[ProjectItem]


class EmptyTrashRequest(RequestModel):
    # Which trashed projects to delete for good, or all: true for the
    # caller's whole trash. Neither is a 400.
    project_ids: list[str] | None = Field(default=None, max_length=MAX_IDS)
    all: bool = False


class EmptyTrashResponse(BaseModel):
    deleted: int


class RestoreProjectRequest(RequestModel):
    # Required when the project has clips someone trashed: restore them too
    # (they come back everywhere), or leave them in the trash.
    with_clips: bool | None = None


class RestoreProjectResponse(BaseModel):
    restored_clips: int  # back in sight
    trashed_clips: int  # still in the trash: the request said to leave them
    missing_clips: int  # files missing from disk; back when the files are
    archived_clips: int = 0  # out of the trash, back in the archive where they were


class RestoreClipsResponse(BaseModel):
    restored: int  # clips you trashed, now back in sight everywhere
    missing: int  # clips whose files went missing; back when the files are
    archived: int = 0  # out of the trash, back in the archive where they were (still hidden here)


class AssetIdsRequest(RequestModel):
    asset_ids: list[str] = Field(max_length=MAX_IDS)


class BatchAddResponse(BaseModel):
    added: int


class BatchRemoveResponse(BaseModel):
    removed: int


class ProjectAssetItem(BaseModel):
    asset_id: str
    rel_path: str
    file_size: int
    media_type: str
    width: int | None = None
    height: int | None = None
    taken_at: str | None = None
    status: str = "pending"
    duration_sec: float | None = None
    camera_make: str | None = None
    camera_model: str | None = None


class ProjectAssetsResponse(BaseModel):
    items: list[ProjectAssetItem]
    next_cursor: str | None = None
    sort_order: str  # the sort these clips come in, which the page groups them by


class ReorderRequest(RequestModel):
    asset_ids: list[str] = Field(max_length=MAX_IDS)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------



def my_ids(request: Request, user_id: Annotated[str, Depends(get_current_user_id)]) -> frozenset[str]:
    """Whose projects are the caller's: a key's, its own (`key:<id>`); a person's, theirs and the ones made with a
    key of theirs (`lumiverb project create`), and an account admin's, those of keys nobody made (the installer's).
    A key makes nothing public (_confirm_public), so whoever made it can."""
    if getattr(request.state, "user_id", None) is None:
        return frozenset({user_id})
    with get_control_session() as ctrl:
        keys = ApiKeyRepository(ctrl).ids_made_by(request.state.tenant_id, user_id, nobodys=_account_admin(request))
    return frozenset({user_id, *(f"key:{key_id}" for key_id in keys)})


Mine = Annotated[frozenset[str], Depends(my_ids)]


def _ownership_label(col, mine: frozenset[str]) -> str:
    if col.owner_user_id in mine:
        return "own"
    return "shared"


def _project_to_item(
    col, repo: ProjectRepository, mine: frozenset[str], *, session: Session | None = None
) -> ProjectItem:
    count = repo.asset_count(col.project_id)
    hidden = repo.hidden_clip_counts(col.project_id)

    return ProjectItem(
        project_id=col.project_id,
        name=col.name,
        description=col.description,
        cover_asset_id=repo.resolve_cover(col),
        owner_user_id=col.owner_user_id,
        visibility=col.visibility,
        ownership=_ownership_label(col, mine),
        sort_order=col.sort_order,
        asset_count=count,
        trashed_asset_count=hidden["trashed"],
        missing_asset_count=hidden["missing"],
        library_trashed_asset_count=hidden["library_trashed"],
        archived_asset_count=hidden["archived"],
        created_at=col.created_at.isoformat(),
        updated_at=col.updated_at.isoformat(),
        status=col.status,
        archived_at=col.archived_at.isoformat() if col.archived_at else None,
        deleted_at=col.deleted_at.isoformat() if col.deleted_at else None,
    )


def _sync_public_index(request: Request, project_id: str, *, public: bool) -> None:
    """Keep the control plane's public_projects index, which routes
    unauthenticated public links to this tenant, in step with visibility."""
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        return
    with get_control_session() as ctrl_session:
        pub_repo = PublicProjectRepository(ctrl_session)
        if public:
            pub_repo.upsert(project_id, tenant_id)
        else:
            pub_repo.delete(project_id)


def _require_admin_to_publish(request: Request, visibility: str | None) -> None:
    """Making a project public is a tenant admin's, as making a library public
    is (libraries.require_admin_for): 403 for anyone else whose body asks for
    "public". Private and shared stay the owner's, so an editor can still take
    a public project down."""
    if visibility == "public":
        require_tenant_admin(request)


def _confirm_public(request: Request, password: str | None) -> None:
    """Making a project public asks for the asker's own password (person_confirms); adding clips to one that's
    public already never does (Robert, Dec 23)."""
    person_confirms(request, password,
                    "Making a project public is done signed in, not with an API key: in the web app, on the project.")


def _get_project_or_404(repo: ProjectRepository, project_id: str):
    col = repo.get_by_id(project_id)
    if col is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return col


def _account_admin(request: Request) -> bool:
    return getattr(request.state, "role", None) == "admin"


NOBODYS = "Nobody owns this project (it's from before projects had owners), so only an account admin can change it."


def _require_owner(request: Request, col, mine: frozenset[str]) -> None:
    """403 unless the caller owns the project. One nobody owns (made before
    projects had owners) is an account admin's to change: 403
    project_without_owner for anyone else (reading it is as for any other)."""
    if col.owner_user_id is None:
        if not _account_admin(request):
            raise ApiError(403, "project_without_owner", NOBODYS)
        return
    if col.owner_user_id not in mine:
        raise HTTPException(status_code=403, detail="Only the project owner can perform this action")


def _may_take_down(request: Request, col) -> bool:
    """An account admin takes down what others here or visitors see, whoever made it: a clip out of a shared or public
    project, or the project back to private. The rest of it is its owner's, and so is a private one (an admin sees
    every clip in it anyway, in its library)."""
    return _account_admin(request) and col.visibility in ("shared", "public")


def _can_view(col, mine: frozenset[str], repo: ProjectRepository) -> bool:
    """Check if user can view this project: theirs, shared, or nobody's, and
    one they see for its clips (made by them, or a clip of it in a library
    they can see: repo.shows)."""
    if col.owner_user_id is None:
        allowed = True  # legacy tenant-wide project
    elif col.owner_user_id in mine:
        allowed = True
    else:
        allowed = col.visibility in ("shared", "public")
    return allowed and repo.shows(col, mine)


def guard_project_filters(request: Request, session: Session, spec) -> None:
    """A search's project filters (in / not in a project) ask who put what in
    a project, so they're for whoever may open it: someone signed in (403 on a
    public page) who can see the project, as GET /v1/projects/{id} (404 for
    one they can't, one in the trash, or no id). Every route that runs a
    search calls this first."""
    from src.server.models.query_filter import PROJECT_FILTERS

    leaves = [leaf for leaf in spec.leaves if isinstance(leaf, PROJECT_FILTERS)]
    if not leaves:
        return
    if getattr(request.state, "is_public_request", False):
        raise HTTPException(status_code=403, detail="Project filters aren't available on public pages")
    mine = my_ids(request, get_current_user_id(request))
    repo = ProjectRepository(session, within=seen(request, session))
    for leaf in leaves:
        project = repo.get_by_id(leaf.project_id) if leaf.project_id else None
        if project is None or not _can_view(project, mine, repo):
            raise HTTPException(status_code=404, detail="Project not found")


# ---------------------------------------------------------------------------
# Project CRUD
# ---------------------------------------------------------------------------


@router.post("", response_model=ProjectItem, status_code=201)
@names(sees=("body.asset_ids",))
def create_project(
    body: CreateProjectRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    mine: Mine,
) -> ProjectItem:
    """Create a project owned by the current user: with asset_ids, or with
    the clips that match a search now (from_search; 422 search_too_big past
    10,000). A project is an explicit list either way (Robert, Oct 9). Only
    an admin creates one public, and is asked for their password."""
    _require_admin_to_publish(request, body.visibility)
    if body.asset_ids and body.from_search is not None:
        raise HTTPException(status_code=400, detail="Give asset_ids or from_search, not both")
    asset_ids = body.asset_ids
    if body.from_search is not None:
        asset_ids = _search_matches(body.from_search, request, session, user_id)
    if asset_ids:  # before the project exists, so a refusal leaves none behind
        from src.server.repository.assets import AssetRepository

        found = AssetRepository(session).in_sight(list(asset_ids))
        gone = next((a for a in asset_ids if a not in found), None)
        if gone is not None:
            raise HTTPException(status_code=404, detail=f"Asset {gone} not found or trashed")

    if body.visibility == "public":
        _confirm_public(request, body.current_password)
    repo = ProjectRepository(session, within=seen(request, session))
    col = repo.create(
        name=body.name,
        owner_user_id=user_id,
        description=body.description,
        sort_order=body.sort_order,
        visibility=body.visibility,
    )
    if col.visibility == "public":
        _sync_public_index(request, col.project_id, public=True)

    if asset_ids:
        repo.add_assets(col.project_id, asset_ids)

    return _project_to_item(col, repo, mine, session=session)


@router.get("", response_model=ProjectListResponse)
def list_projects(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_signed_in)],
    mine: Mine,
    status: Literal["active", "archived", "all", "trashed"] = "active",
) -> ProjectListResponse:
    """List projects owned by user + shared projects, the ones the caller
    sees for their clips. A viewer's too: they open what's shared, and change
    nothing (every route that does is an editor's). Active only unless status
    says otherwise; "all" is active and archived. "trashed" is the caller's
    own trash (an account admin's has the projects nobody owns too), and
    trashed projects appear nowhere else."""
    repo = ProjectRepository(session, within=seen(request, session))
    if status == "trashed":
        projects = repo.list_trashed(mine, nobodys=_account_admin(request))
    else:
        statuses = ("active", "archived") if status == "all" else (status,)
        projects = repo.list_for_user(mine, statuses=statuses)
    return ProjectListResponse(
        items=[_project_to_item(c, repo, mine, session=session) for c in projects]
    )


@router.post("/empty-trash", response_model=EmptyTrashResponse)
def empty_project_trash(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
    body: EmptyTrashRequest,
) -> EmptyTrashResponse:
    """Delete trashed projects for good: the named ones, or the caller's whole
    trash (all: true; neither or both is a 400 scope_required). Only the
    caller's own trash (an account admin's: the projects nobody owns too);
    active projects are never touched. The clips stay in their libraries."""
    require_scope(body.project_ids is not None, body.all, "project_ids")
    repo = ProjectRepository(session)
    doomed = repo.list_trashed(mine, nobodys=_account_admin(request))
    if body.project_ids is not None:
        wanted = set(body.project_ids)
        doomed = [c for c in doomed if c.project_id in wanted]
    return EmptyTrashResponse(deleted=delete_projects_for_good(session, doomed))


def delete_projects_for_good(session: Session, projects: list, *, before: datetime | None = None) -> int:
    """Delete trashed projects and their public pages. The clips stay in their
    libraries. Returns how many. Each is re-checked under a row lock (still in
    the trash, since before `before`): one restored since it was listed stays."""
    repo = ProjectRepository(session)
    deleted = 0
    # Read before anything commits or rolls back (both expire the objects).
    for project_id, was_public in [(col.project_id, col.visibility == "public") for col in projects]:
        if not repo.lock_trashed(project_id, before):
            session.rollback()
            continue
        repo.delete(project_id)  # commits, releasing the lock
        deleted += 1
        if was_public:
            with get_control_session() as ctrl_session:
                PublicProjectRepository(ctrl_session).delete(project_id)
    return deleted


@router.get("/{project_id}", response_model=ProjectItem)
def get_project(
    project_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_signed_in)],
    mine: Mine,
) -> ProjectItem:
    """Get project detail. Must be owner or project must be shared."""
    repo = ProjectRepository(session, within=seen(request, session))
    col = _get_project_or_404(repo, project_id)
    if not _can_view(col, mine, repo):
        raise HTTPException(status_code=404, detail="Project not found")
    return _project_to_item(col, repo, mine, session=session)


@router.patch("/{project_id}", response_model=ProjectItem)
def update_project(
    project_id: str,
    body: UpdateProjectRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
) -> ProjectItem:
    """Update project metadata. Only the owner can update, and only an admin
    makes a project public, asked for their password. An account admin makes
    anyone's shared or public project private: {"visibility": "private"},
    and nothing else with it."""
    repo = ProjectRepository(session, within=seen(request, session))
    col = _get_project_or_404(repo, project_id)
    if not (body.visibility == "private" and body.model_fields_set == {"visibility"} and _may_take_down(request, col)):
        _require_owner(request, col, mine)
    _require_admin_to_publish(request, body.visibility)

    old_visibility = col.visibility
    if body.visibility == "public" and old_visibility != "public":
        _confirm_public(request, body.current_password)

    from src.server.repository.projects import _SENTINEL

    kwargs: dict = {}
    if body.name is not None:
        kwargs["name"] = body.name
    raw = body.model_dump(exclude_unset=True)
    if "description" in raw:
        kwargs["description"] = body.description
    else:
        kwargs["description"] = _SENTINEL
    if body.visibility is not None:
        kwargs["visibility"] = body.visibility
    if body.sort_order is not None:
        kwargs["sort_order"] = body.sort_order
    if "cover_asset_id" in raw:
        kwargs["cover_asset_id"] = body.cover_asset_id
    else:
        kwargs["cover_asset_id"] = _SENTINEL
    if body.status is not None:
        kwargs["status"] = body.status

    col = repo.update(project_id, **kwargs)

    if body.visibility is not None and body.visibility != old_visibility:
        _sync_public_index(request, project_id, public=col.visibility == "public")

    return _project_to_item(col, repo, mine, session=session)


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
) -> None:
    """Move a project to the trash. Only the owner can. It disappears
    everywhere, its public link included, until restored; emptying the trash
    deletes it for good."""
    repo = ProjectRepository(session, within=seen(request, session))
    col = _get_project_or_404(repo, project_id)
    _require_owner(request, col, mine)
    # The public_projects row stays, so a restored public project's link
    # works again; the public routes treat a trashed project as missing.
    repo.trash(project_id)


@router.post("/{project_id}/restore", response_model=RestoreProjectResponse)
def restore_project(
    project_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
    body: RestoreProjectRequest | None = None,
) -> RestoreProjectResponse:
    """Take a project out of the trash, back to active or archived as it
    was. 404 unless it's in the caller's trash (one nobody owns: an account
    admin's).

    If clips in it are in the trash, the request must say what to do with
    them (with_clips), or it's refused with 409 clips_in_trash and the
    counts: restoring them brings them back everywhere, so the user decides.
    """
    repo = ProjectRepository(session, within=seen(request, session))
    col = repo.get_by_id(project_id, include_trashed=True)
    if col is None or col.deleted_at is None:
        raise HTTPException(status_code=404, detail="Project not in the trash")
    if col.owner_user_id not in mine and not (col.owner_user_id is None and _account_admin(request)):
        raise HTTPException(status_code=404, detail="Project not in the trash")
    with_clips = body.with_clips if body else None
    hidden = repo.hidden_clip_counts(project_id)
    trashed, missing = hidden["trashed"], hidden["missing"]
    if trashed and with_clips is None:
        raise DecisionRequiredError(
            "clips_in_trash",
            f"{trashed} {'clip' if trashed == 1 else 'clips'} in this project "
            f"{'is' if trashed == 1 else 'are'} in the trash. Send with_clips: true to restore "
            f"{'it' if trashed == 1 else 'them'} too (everywhere), or false to leave "
            f"{'it' if trashed == 1 else 'them'}.",
            {"trashed_clips": trashed, "missing_clips": missing},
        )
    if not repo.restore(project_id):
        # Deleted for good while this waited for the purge holding it.
        raise HTTPException(status_code=404, detail="Project not in the trash")
    if col.visibility == "public":
        _sync_public_index(request, project_id, public=True)
    restored, archived = _restore_trashed_clips(request, session, repo, project_id) if with_clips and trashed else (0, 0)
    return RestoreProjectResponse(
        restored_clips=restored, trashed_clips=max(0, trashed - restored - archived), missing_clips=missing,
        archived_clips=archived,
    )


def _restore_trashed_clips(
    request: Request, session: Session, repo: ProjectRepository, project_id: str,
) -> tuple[int, int]:
    """Restore the project's clips that a person trashed, everywhere, back to
    where they were (search finds each again: its words were kept): those
    in the libraries the caller edits. Returns (back in sight, back in the
    archive)."""
    asset_repo = AssetRepository(session)
    restored, _, to_archive = asset_repo.restore_many(
        repo.trashed_asset_ids(project_id, edited=edited(request, session)))
    for library_id in asset_repo.library_ids_of(restored):
        LibraryRepository(session).bump_revision(library_id)
    return len(restored) - len(to_archive), len(to_archive)


@router.post("/{project_id}/restore-clips", response_model=RestoreClipsResponse)
def restore_project_clips(
    project_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
) -> RestoreClipsResponse:
    """Restore the project's clips that a person trashed. They come back
    everywhere: the library, search, and every other project holding them.
    Clips a scan trashed because their file went missing are only counted;
    they come back when the file does."""
    repo = ProjectRepository(session, within=seen(request, session))
    col = _get_project_or_404(repo, project_id)
    if not _can_view(col, mine, repo):
        raise HTTPException(status_code=404, detail="Project not found")
    restored, archived = _restore_trashed_clips(request, session, repo, project_id)
    return RestoreClipsResponse(restored=restored, missing=repo.hidden_clip_counts(project_id)["missing"],
                                archived=archived)


# ---------------------------------------------------------------------------
# Project assets
# ---------------------------------------------------------------------------


@router.post("/{project_id}/assets", response_model=BatchAddResponse, status_code=200)
@names(sees=("body.asset_ids",))
def add_assets_to_project(
    project_id: str,
    body: AssetIdsRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
) -> BatchAddResponse:
    """Add assets to a project. Only the owner can add. Idempotent."""
    repo = ProjectRepository(session)
    col = _get_project_or_404(repo, project_id)
    _require_owner(request, col, mine)

    asset_repo = AssetRepository(session)
    for aid in body.asset_ids:
        asset = asset_repo.get_by_id(aid)
        if asset is None:
            raise HTTPException(status_code=404, detail=f"Asset {aid} not found or trashed")

    added = repo.add_assets(project_id, body.asset_ids)
    return BatchAddResponse(added=added)


@router.delete("/{project_id}/assets", response_model=BatchRemoveResponse)
@names(sees=("body.asset_ids",))
def remove_assets_from_project(
    project_id: str,
    body: AssetIdsRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
) -> BatchRemoveResponse:
    """Remove assets from a project: its owner, or an account admin when it's
    shared or public."""
    repo = ProjectRepository(session)
    col = _get_project_or_404(repo, project_id)
    if not _may_take_down(request, col):
        _require_owner(request, col, mine)
    removed = repo.remove_assets(project_id, body.asset_ids)
    return BatchRemoveResponse(removed=removed)


def _search_matches(saved: dict, request: Request, session: Session, user_id: str) -> list[str]:
    """The clips a search matches now, in its order and as the caller sees
    them (their ratings): what saving it as a project puts in. 422
    bad_search for a search it can't read; 422 search_too_big past
    _MAX_NEW_CLIPS, or for a text search any of whose index searches came
    back full (some matches would be left out without anyone knowing)."""
    from src.server.api.errors import InvalidChoiceError
    from src.server.api.routers.query import (
        MAX_CANDIDATE_IDS,
        SORT_COLUMNS,
        _encode_cursor,
        _run_text_search,
        assisting,
        in_sight_spec,
    )
    from src.server.models.filter_registry import from_json
    from src.server.repository.browse import UnifiedBrowseRepository

    try:
        spec = from_json(saved)
    except ValueError as exc:
        raise InvalidChoiceError("bad_search", str(exc)) from None
    if spec.sort not in SORT_COLUMNS:
        raise InvalidChoiceError("bad_search", f"Unknown sort {spec.sort!r}")
    guard_project_filters(request, session, spec)
    spec, library_ids = in_sight_spec(request, session, spec)
    repo = UnifiedBrowseRepository(session)
    rating_user_id = user_id if spec.needs_rating_join else None

    def too_big(limit: int, text_search: bool = False) -> InvalidChoiceError:
        what = "a text search's matches" if text_search else "clips match"
        return InvalidChoiceError(
            "search_too_big",
            f"More than {limit:,} {what}: narrow the search to save it as a project.",
            {"max": limit},
        )

    if spec.search_terms:
        # A text search's matches are a capped set ordered by relevance, all
        # at once: as GET /v1/query shows them, without a cursor.
        capped: set[str] = set()  # each search (clips, scenes, transcripts) is capped on its own
        scores, _contexts, _source = _run_text_search(
            session, spec.search_terms, library_ids, limit=MAX_CANDIDATE_IDS, capped=capped,
            assist_for=assisting(request, session, spec),
        )
        if capped:  # some matches were left out: refused, never cut
            raise too_big(MAX_CANDIDATE_IDS, text_search=True)
        if not scores:
            return []
        assets = repo.query_page(spec=spec, candidate_ids=list(scores), candidate_scores=scores,
                                 rating_user_id=rating_user_id, after=None, limit=len(scores))
        return list(dict.fromkeys(a.asset_id for a in assets))

    ids: dict[str, None] = {}
    cursor: str | None = None
    page_size = 1000
    while True:
        assets = repo.query_page(spec=spec, rating_user_id=rating_user_id, after=cursor, limit=page_size)
        ids.update((a.asset_id, None) for a in assets)
        if len(ids) > _MAX_NEW_CLIPS:
            raise too_big(_MAX_NEW_CLIPS)
        if len(assets) < page_size:
            return list(ids)
        last = assets[-1]
        # As GET /v1/query writes its cursor: changed_at isn't on the clip's row (repository/browse.py changed_at_of).
        sort_value = (repo.changed_at_of([last.asset_id]).get(last.asset_id) if spec.sort == "changed_at"
                      else getattr(last, spec.sort, None))
        if sort_value is not None and hasattr(sort_value, "isoformat"):
            sort_value = sort_value.isoformat()
        cursor = _encode_cursor(spec.sort, sort_value, last.asset_id)


@router.get("/{project_id}/assets", response_model=ProjectAssetsResponse)
def list_project_assets(
    project_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_signed_in)],
    mine: Mine,
    after: str | None = Query(None, description="Pagination cursor"),
    limit: int = Query(200, ge=1, le=MAX_PAGE),
) -> ProjectAssetsResponse:
    """List assets in a project. Must be owner or project must be shared."""
    repo = ProjectRepository(session, within=seen(request, session))
    col = _get_project_or_404(repo, project_id)
    if not _can_view(col, mine, repo):
        raise HTTPException(status_code=404, detail="Project not found")

    assets, next_cursor = repo.list_assets(
        project_id, sort_order=col.sort_order, after_cursor=after, limit=limit
    )

    items = [
        ProjectAssetItem(
            asset_id=a.asset_id,
            rel_path=a.rel_path,
            file_size=a.file_size,
            media_type=a.media_type,
            width=a.width,
            height=a.height,
            taken_at=a.taken_at.isoformat() if a.taken_at else None,
            status=a.status,
            duration_sec=a.duration_sec,
            camera_make=a.camera_make,
            camera_model=a.camera_model,
        )
        for a in assets
    ]

    return ProjectAssetsResponse(items=items, next_cursor=next_cursor, sort_order=col.sort_order)


# ---------------------------------------------------------------------------
# Reorder
# ---------------------------------------------------------------------------


@router.patch("/{project_id}/reorder", status_code=200)
@names(sees=("body.asset_ids",))
def reorder_project(
    project_id: str,
    body: ReorderRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    mine: Mine,
) -> Done:
    """Reorder assets in project. Only the owner can reorder: the clips they
    see; those they can't keep their places."""
    repo = ProjectRepository(session, within=seen(request, session))
    col = _get_project_or_404(repo, project_id)
    _require_owner(request, col, mine)

    try:
        repo.reorder(project_id, body.asset_ids)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    return Done()


# ---------------------------------------------------------------------------
# Send to editor (ADR-016 phase 1)
# ---------------------------------------------------------------------------

_EXPORT_PAGE = 500


def _all_project_assets(col, request: Request, session: Session, user_id: str) -> list:
    """Every live clip in a project, paging through to the end (no 1,000 cap)."""
    repo = ProjectRepository(session, within=seen(request, session))
    assets, cursor = repo.list_assets(col.project_id, sort_order=col.sort_order, limit=_EXPORT_PAGE)
    while cursor:
        page, cursor = repo.list_assets(
            col.project_id, sort_order=col.sort_order, after_cursor=cursor, limit=_EXPORT_PAGE
        )
        assets += page
    return assets


def _export_filename(name: str, extension: str) -> str:
    return (file_name(name) or "project") + extension


@router.get("/{project_id}/export", **sends("application/xml"))
def export_project(
    project_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    mine: Mine,
    format: str = Query(..., description="Export provider id: fcp7 or fcpxml"),  # noqa: A002
) -> Response:
    """Export a project as a bin of master clips for an editor.

    Clips point at the originals as the libraries know them (each library's
    root plus rel_path; Robert, Oct 9: the server's paths, relinked in the
    editor when they differ). Videos and photos: a photo is a still of
    STILL_SEC (Robert, Oct 9). Headers count what needs the user's
    attention: X-Lumiverb-Stills (photos, as stills),
    X-Lumiverb-Skipped-No-Duration (videos with no known length, left out),
    X-Lumiverb-Unprobed (videos exported at a fallback frame rate),
    X-Lumiverb-Skipped-Trashed (clips someone trashed, left out until
    restored), X-Lumiverb-Skipped-Missing (clips whose files went missing),
    X-Lumiverb-Skipped-Library-Trashed (clips whose library is in the
    trash) and X-Lumiverb-Skipped-Archived. Archived projects export too.
    """
    import posixpath

    from src.server.export import EXPORT_PROVIDERS, ExportBin, ExportClip, still

    provider = EXPORT_PROVIDERS.get(format)
    if provider is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown format. Must be one of: {', '.join(EXPORT_PROVIDERS)}",
        )
    repo = ProjectRepository(session, within=seen(request, session))
    col = _get_project_or_404(repo, project_id)
    if not _can_view(col, mine, repo):
        raise HTTPException(status_code=404, detail="Project not found")

    assets = _all_project_assets(col, request, session, user_id)
    videos = [a for a in assets if a.media_type == "video"]
    # Hidden clips are still in the project but never exported.
    hidden = repo.hidden_clip_counts(col.project_id)

    from src.server.repository.assets import AssetRepository
    from src.server.repository.libraries import LibraryRepository

    roots = LibraryRepository(session).roots_of({a.library_id for a in assets})
    facets = AssetRepository(session).video_facets([a.asset_id for a in videos])

    def where(a) -> str:
        # A relative root (a library created that way) is taken as relative to "/".
        root = posixpath.normpath(posixpath.join("/", roots.get(a.library_id) or "/"))
        return posixpath.join(root, a.rel_path.lstrip("/"))

    clips = []
    stills = 0
    skipped_no_duration = 0
    unprobed = 0
    for a in assets:
        if a.media_type != "video":
            clips.append(still(a.asset_id, posixpath.basename(a.rel_path), where(a), a.width, a.height))
            stills += 1
            continue
        f = facets.get(a.asset_id)
        duration = f.duration_sec if f and f.duration_sec is not None else a.duration_sec
        if not duration:
            # A zero-length clip makes Final Cut reject the file.
            skipped_no_duration += 1
            continue
        if f is None:
            unprobed += 1
        clips.append(ExportClip(
            asset_id=a.asset_id,
            name=posixpath.basename(a.rel_path),
            path=where(a),
            duration_sec=duration,
            frame_rate_num=f.frame_rate_num if f else None,
            frame_rate_den=f.frame_rate_den if f else None,
            width=f.width if f else a.width,
            height=f.height if f else a.height,
            start_timecode=f.start_timecode if f else None,
            drop_frame=f.drop_frame if f else None,
            audio_channels=f.audio_channels if f else None,
            audio_sample_rate=f.audio_sample_rate if f else None,
        ))

    body = provider.render(ExportBin(name=col.name, clips=clips))
    filename = _export_filename(col.name, provider.file_extension)
    from src.server import visits

    visits.count(session, request, visits.PROJECT, project_id, visits.EXPORT, person=user_id)  # ADR-025
    return Response(
        content=body,
        media_type=provider.content_type,
        headers={
            "Content-Disposition": content_disposition(filename, otherwise="project-export"),
            "X-Lumiverb-Stills": str(stills),
            "X-Lumiverb-Skipped-No-Duration": str(skipped_no_duration),
            "X-Lumiverb-Unprobed": str(unprobed),
            "X-Lumiverb-Skipped-Trashed": str(hidden["trashed"]),
            "X-Lumiverb-Skipped-Missing": str(hidden["missing"]),
            "X-Lumiverb-Skipped-Library-Trashed": str(hidden["library_trashed"]),
            "X-Lumiverb-Skipped-Archived": str(hidden["archived"]),
            "Access-Control-Expose-Headers": (
                "Content-Disposition, X-Lumiverb-Stills, "
                "X-Lumiverb-Skipped-No-Duration, X-Lumiverb-Unprobed, "
                "X-Lumiverb-Skipped-Trashed, X-Lumiverb-Skipped-Missing, "
                "X-Lumiverb-Skipped-Library-Trashed, X-Lumiverb-Skipped-Archived"
            ),
        },
    )
