"""Named links (/media/<name> in the web app): a name someone picks for a photo, a video, a project or a library,
and can point at another one later. The link stays the same until it's ended.

An address, never a way in (Robert, Dec 25): it says where something is, and whoever follows it sees there what they
could see anyway. A name that isn't anyone's and one that opens nothing they can see get the same answer. It never
holds an address, only which clip, project or library: a link leads nowhere else.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, model_validator
from sqlmodel import Session

from src.server.api.dependencies import get_current_user_id, get_tenant_session
from src.server.api.errors import ApiError, ConflictError, DecisionRequiredError
from src.server.api.library_access import names, role_here, seen
from src.server.api.routers.projects import _can_view, my_ids
from src.server.database import get_control_session, get_engine_for_url
from src.server.models.control_plane import NamedLink
from src.server.repository.assets import AssetRepository
from src.server.repository.control_plane import (
    PublicLibraryRepository,
    PublicProjectRepository,
    UserRepository,
)
from src.server.repository.libraries import LibraryRepository
from src.server.repository.named_links import MAX_NAME, NamedLinkRepository, link_name
from src.server.repository.projects import ProjectRepository

router = APIRouter(prefix="/v1/links", tags=["links"])

Kind = Literal["asset", "project", "library"]


class LinkOpens(BaseModel):
    """Where a link goes: a clip in its library, a project or a library."""

    name: str
    kind: Kind
    asset_id: str | None = None
    library_id: str | None = None
    project_id: str | None = None
    # A project's public page, for whoever can't open it in the app.
    public_page: bool = False


class LinkItem(LinkOpens):
    title: str | None  # what it opens, by name; null, and no ids either, when that's gone or they can't see it
    mine: bool
    made_by: str | None  # someone else's email, for an account admin; null for a key's or one who left
    created_at: str


class LinkList(BaseModel):
    items: list[LinkItem]


class SaveLink(BaseModel):
    name: str
    # What it opens: one of these.
    asset_id: str | None = None
    library_id: str | None = None
    project_id: str | None = None
    # Yes, though the name opens something else now.
    replace: bool = False

    @model_validator(mode="after")
    def _one(self) -> SaveLink:
        if sum(v is not None for v in (self.asset_id, self.library_id, self.project_id)) != 1:
            raise ValueError("Send one of asset_id, library_id and project_id")
        return self


def _me(request: Request) -> str:
    """Whose links are the caller's: the person's, signed in or by a key of theirs; else the key's own."""
    person = getattr(request.state, "person", None)
    return person.user_id if person is not None else f"key:{request.state.key_id}"


def _account_admin(request: Request) -> bool:
    return getattr(request.state, "role", None) == "admin"


def _library(request: Request, session: Session, library_id: str | None):
    """A library the caller can see, not in the trash; or None."""
    within = seen(request, session)
    if library_id is None or (within is not None and library_id not in within):
        return None
    library = LibraryRepository(session).get_by_id(library_id)
    return None if library is None or library.status == "trashed" else library


def _project(request: Request, session: Session, project_id: str):
    """A project the caller can open in the app, as GET /v1/projects/{id}; or None."""
    if role_here(request) not in ("admin", "editor"):
        return None
    repo = ProjectRepository(session, within=seen(request, session))
    project = repo.get_by_id(project_id)
    mine = my_ids(request, get_current_user_id(request))
    return project if project is not None and _can_view(project, mine, repo) else None


def _public(link: NamedLink) -> bool:
    """Whether anyone at all can open it: a public project, or a public library and the clips in it."""
    with get_control_session() as control:
        if link.kind == "project":
            return PublicProjectRepository(control).get(link.target_id) is not None
        return link.library_id is not None and PublicLibraryRepository(control).get(link.library_id) is not None


def _opens(link: NamedLink, *, public_page: bool = False) -> LinkOpens:
    return LinkOpens(name=link.name, kind=link.kind, library_id=link.library_id,  # type: ignore[arg-type]
                     asset_id=link.target_id if link.kind == "asset" else None,
                     project_id=link.target_id if link.kind == "project" else None, public_page=public_page)


def _title(request: Request, session: Session, link: NamedLink) -> str | None:
    """What it opens, as the caller sees it there; None when that's gone, or not theirs to see."""
    if link.kind == "project":
        project = _project(request, session, link.target_id)
        return project.name if project else None
    library = _library(request, session, link.library_id)
    if library is None or link.kind == "library":
        return library.name if library else None
    clips = AssetRepository(session)
    clip = clips.get_by_id(link.target_id) or clips.at_the_path_of(link.target_id)
    return clip.rel_path.rsplit("/", 1)[-1] if clip else None


def _item(request: Request, session: Session, control: Session, link: NamedLink) -> LinkItem:
    title = _title(request, session, link)
    opens = _opens(link) if title is not None else LinkOpens(name=link.name, kind=link.kind)  # type: ignore[arg-type]
    mine = link.made_by == _me(request)
    maker = None if mine else UserRepository(control).get_by_id(link.made_by)
    return LinkItem(**opens.model_dump(), title=title, mine=mine, made_by=maker.email if maker else None,
                    created_at=link.created_at.isoformat())


def _theirs(request: Request, link: NamedLink | None) -> bool:
    """Whether the caller changes and ends it: its maker, or an admin of its account."""
    return (link is not None and link.tenant_id == request.state.tenant_id
            and (link.made_by == _me(request) or _account_admin(request)))


@router.get("", response_model=LinkList)
def list_links(request: Request, session: Annotated[Session, Depends(get_tenant_session)]) -> LinkList:
    """The caller's links, by name; for an account admin, everyone's in the account."""
    with get_control_session() as control:
        links = NamedLinkRepository(control).listed(
            request.state.tenant_id, made_by=None if _account_admin(request) else _me(request))
        return LinkList(items=[_item(request, session, control, link) for link in links])


@router.post("", response_model=LinkItem, status_code=201)
@names(sees=("body.asset_id", "body.library_id"))
def save_link(body: SaveLink, request: Request, response: Response,
              session: Annotated[Session, Depends(get_tenant_session)]) -> LinkItem:
    """A name for something the caller can open; 200 for a name of theirs that opens this now instead. 409
    link_in_use (details: name, title) until replace, when it opens something else; 409 link_name_taken when it's
    someone else's. The name is kept as link_name writes it: the answer has it."""
    name = link_name(body.name)
    if not name or len(name) > MAX_NAME:
        raise ApiError(422, "link_name", f"Use letters and numbers, up to {MAX_NAME}.")
    kind, target_id, library_id = _target(request, session, body)
    with get_control_session() as control:
        links = NamedLinkRepository(control)
        link = links.get(name)
        if link is None:
            link = NamedLink(name=name, tenant_id=request.state.tenant_id, kind=kind, target_id=target_id,
                             library_id=library_id, made_by=_me(request))
            links.save(link)
            return _item(request, session, control, link)
        if not _theirs(request, link):
            raise ConflictError("link_name_taken", "That name is taken.", {"name": name})
        response.status_code = 200
        if (link.kind, link.target_id) != (kind, target_id):
            if not body.replace:
                title = _title(request, session, link)
                raise DecisionRequiredError("link_in_use", f"{name} opens {title or 'something else'} now.",
                                            {"name": name, "title": title})
            link.kind, link.target_id, link.library_id = kind, target_id, library_id
            links.save(link)
        return _item(request, session, control, link)


def _target(request: Request, session: Session, body: SaveLink) -> tuple[Kind, str, str | None]:
    """What a link is to open, as it's kept: 404 for what the caller can't open."""
    if body.project_id is not None:
        if _project(request, session, body.project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return "project", body.project_id, None
    if body.library_id is not None:
        if _library(request, session, body.library_id) is None:
            raise HTTPException(status_code=404, detail="Library not found")
        return "library", body.library_id, body.library_id
    assert body.asset_id is not None
    clip = AssetRepository(session).get_by_id(body.asset_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    return "asset", clip.asset_id, clip.library_id


@router.get("/{name}", response_model=LinkOpens)
def open_link(name: str, request: Request) -> LinkOpens:
    """Where a name goes, for whoever asks: signed out too, when it's public (else 401, a name nobody has included,
    so the page asks them to sign in). 404 when it opens nothing they can see, or nobody has it: the same answer.
    What it opens then says the rest itself (a clip in the trash, a file replaced since), as at its own address."""
    with get_control_session() as control:
        link = NamedLinkRepository(control).get(link_name(name))
    if getattr(request.state, "is_public_request", False):
        if link is None or not _public(link):
            raise ApiError(401, "unauthorized", "Sign in to open this link.")
        return _opens(link, public_page=link.kind == "project")
    if link is not None and link.tenant_id == request.state.tenant_id:
        with Session(get_engine_for_url(request.state.connection_string)) as session:
            if link.kind == "project" and _project(request, session, link.target_id):
                return _opens(link)
            if link.kind != "project" and _library(request, session, link.library_id):
                return _opens(link)
    # Signed in, only a project has a public page to go to: a public library's own address asks as the person too.
    if link is not None and link.kind == "project" and _public(link):
        return _opens(link, public_page=True)
    raise HTTPException(status_code=404, detail="This link doesn't open anything you can see.")


@router.delete("/{name}", status_code=204)
def end_link(name: str, request: Request) -> None:
    """The name opens nothing from now on, for anyone, and is free to use again. What it opened stays as it is."""
    with get_control_session() as control:
        links = NamedLinkRepository(control)
        link = links.get(link_name(name))
        if link is None or not _theirs(request, link):
            raise HTTPException(status_code=404, detail="Link not found")
        links.end(link)
