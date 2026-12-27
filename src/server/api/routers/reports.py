"""Reports: a public page's visitor tells the account's admins about a photo or a video on it.

Off for the whole server unless LUMIVERB_REPORTS is on (Robert, Dec 25). Only admins ever see one, and a report does
nothing to what it's about: an admin trashes the photo, or takes it off the page. Who sent it isn't kept. It closes
when an admin dismisses it, or by itself once the photo isn't on that page any more.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlmodel import Session

from src.server import visits
from src.server.api import library_access
from src.server.api.dependencies import get_tenant_session, require_tenant_admin
from src.server.api.rate_limit import report_limiter
from src.server.api.routers.playback import _check_public
from src.server.config import get_settings
from src.server.models.request_model import RequestModel
from src.server.models.tenant import Asset
from src.server.repository import clip_reports
from src.server.repository.assets import AssetRepository
from src.server.repository.clip_reports import ClipReportRepository
from src.server.repository.libraries import LibraryRepository
from src.server.repository.projects import ProjectRepository
from src.shared.utils import utcnow

router = APIRouter(tags=["reports"])

Reason = Literal["me", "mine", "harmful", "other"]
Place = Literal["library", "project"]


def reports_on() -> bool:
    """Whether a visitor can report: never on a server that answers visitors only what a demo needs."""
    settings = get_settings()
    return settings.lumiverb_reports and not settings.lumiverb_exposure


class NewReport(RequestModel):
    asset_id: str
    reason: Reason
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class ReportItem(BaseModel):
    place: Place
    place_id: str
    place_name: str
    asset_id: str
    library_id: str
    file_name: str
    media_type: str
    reasons: dict[str, int]  # how many times each was given
    notes: list[str]  # the first few
    last_at: str


class ReportList(BaseModel):
    on: bool = Field(description="Whether visitors can send one now; what they sent stays until it's dealt with.")
    full: bool = Field(description="As many wait as are kept: a report of any other clip isn't added.")
    items: list[ReportItem]


def _clip_on(session: Session, place: str, place_id: str, asset_id: str) -> Asset:
    """The clip, when a visitor to the page sees it there; else an HTTPException."""
    clip = AssetRepository(session).get_by_id(asset_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Not found")
    _check_public(session, clip, *((place_id, None) if place == visits.LIBRARY else (None, place_id)))
    return clip


@router.post("/v1/public/reports", status_code=204)
@library_access.names(sees=("body.asset_id",))
def send_report(body: NewReport, request: Request, session: Annotated[Session, Depends(get_tenant_session)]) -> None:
    """From a public page, not signed in: `public_library_id` or `public_project_id` in the query says which, and the
    clip is on it. The same answer for a new one, a repeat and one too many."""
    page = visits.public_place(request)
    if not reports_on() or page is None:
        raise HTTPException(status_code=404, detail="Not found")
    _clip_on(session, *page, body.asset_id)
    try:
        report_limiter.check(request)
    except HTTPException:
        return  # said as if it were sent
    ClipReportRepository(session).add(*page, body.asset_id, body.reason, body.note, utcnow())


@router.get("/v1/reports", response_model=ReportList, dependencies=[Depends(require_tenant_admin)])
def list_reports(session: Annotated[Session, Depends(get_tenant_session)]) -> ReportList:
    """Admins: what's waiting, the latest reported first. One whose clip isn't on its page any more is closed."""
    reports = ClipReportRepository(session)
    items = []
    for row in reports.listed():
        try:
            clip = _clip_on(session, row["place"], row["place_id"], row["asset_id"])
        except HTTPException:
            reports.close(row["place"], row["place_id"], row["asset_id"])
            continue
        pages = LibraryRepository if row["place"] == visits.LIBRARY else ProjectRepository
        page = pages(session).get_by_id(row["place_id"])
        items.append(ReportItem(**{**row, "last_at": row["last_at"].isoformat()}, place_name=page.name,
                                library_id=clip.library_id, file_name=clip.rel_path.rsplit("/", 1)[-1],
                                media_type=clip.media_type))
    return ReportList(on=reports_on(), full=len(items) >= clip_reports.MOST_OPEN, items=items)


@router.delete("/v1/reports/{place}/{place_id}/{asset_id}", status_code=204,
               dependencies=[Depends(require_tenant_admin)])
def dismiss_report(place: Place, place_id: str, asset_id: str,
                   session: Annotated[Session, Depends(get_tenant_session)]) -> None:
    """Admins: done with it. Nothing happens to the clip, and it can be reported again."""
    ClipReportRepository(session).close(place, place_id, asset_id)
