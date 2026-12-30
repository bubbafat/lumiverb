"""Assets API: clips, what's made for them, trash and restore. All routes require tenant auth (middleware)."""

import logging
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlmodel import Session

from src.producers.names import (
    CAPTURE_TIME,
    CUT_OFF,
    DESCRIPTION,
    FACES,
    LIKENESS,
    LIVE_PHOTO,
    TEXT,
    TRANSCRIPT,
    VIDEO_DESCRIPTION,
    VIDEO_FORMAT,
)
from src.server.after_commit import AfterCommit
from src.server.api.answers import Credit, FaceBox, normal_box
from src.server.api.content_hashes import ContentHash
from src.server.api.dependencies import (
    get_current_user_id,
    get_tenant_session,
    require_editor,
    require_reader,
    require_signed_in,
)
from src.server.api.devices import may_call
from src.server.api.errors import ApiError, ConflictError, DecisionRequiredError, GoneError, retired
from src.server.api.library_access import names
from src.server.api.limits import MAX_IDS
from src.server.api.routers.producers import LineageIn, lineage_dict, require_lineage, with_source
from src.server.models.request_model import RequestModel
from src.server.models.tenant import Asset
from src.server.repository import lineage
from src.server.repository.assets import (
    AssetMetadataRepository,
    AssetOcrRepository,
    AssetRepository,
)
from src.server.repository.libraries import LibraryRepository
from src.shared import asset_status
from src.shared.io_utils import normalize_rel_path
from src.shared.producers import CLIP_MODEL_ID
from src.shared.producers import PERSON as P_PERSON

logger = logging.getLogger(__name__)



router = APIRouter(prefix="/v1/assets", tags=["assets"])


class VideoFacetModel(BaseModel):
    """One ffprobe pass over a video (see src/processing/video/probe.py).

    Validated on the way in: a malformed value would break every export of
    every project that holds the clip.
    """

    duration_sec: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    container: str | None = None
    video_codec: str | None = None
    width: int | None = Field(default=None, gt=0)  # display width: rotation applied
    height: int | None = Field(default=None, gt=0)
    rotation: Literal[0, 90, 180, 270] = 0  # degrees clockwise to display upright
    frame_rate_num: int | None = Field(default=None, gt=0)
    frame_rate_den: int | None = Field(default=None, gt=0)
    # "HH:MM:SS:FF", or "HH:MM:SS;FF" for drop-frame
    start_timecode: str | None = Field(default=None, pattern=r"^\d{2}:[0-5]\d:[0-5]\d[:;]\d{2}$")
    drop_frame: bool | None = None
    audio_codec: str | None = None
    audio_channels: int | None = Field(default=None, ge=0)
    audio_sample_rate: int | None = Field(default=None, gt=0)


class AssetLocation(BaseModel):
    """repository/locations.py for_asset."""

    lat: float
    lon: float
    radius_m: float
    source: str  # person, time, suggestion
    status: str  # applied, suggested
    basis_summary: str | None
    credit: Credit | None
    basis_gone: bool
    outside_window: bool
    set_by: str | None
    set_at: str | None


class PluginFact(BaseModel):
    key: str
    label: str
    text: str
    url: str | None
    empty: bool  # it had nothing to say: text is what its manifest says for that


class PluginFacts(BaseModel):
    """repository/plugin_outputs.py facts_of."""

    plugin_id: str
    title: str
    credit: Credit | None
    removed: bool  # uninstalled, what it made kept
    facts: list[PluginFact]


class AssetResponse(BaseModel):
    asset_id: str
    library_id: str
    rel_path: str
    media_type: str
    status: str
    proxy_key: str | None
    thumbnail_key: str | None
    width: int | None
    height: int | None
    # Source-file size in bytes. Included on the detail response (as well
    # as in a query's items) so the lightbox can render it regardless of
    # how the user got there — e.g. opening from the cluster review face
    # drill-down, which only has a face_id + asset_id and synthesizes a
    # placeholder list-item with file_size=0 (the web's AssetPageItem).
    file_size: int | None = None
    # Its content hash (src/shared/content_hash.py): "sha256:…", or "fp1:…" over 64 MiB.
    content_hash: str | None = None
    exif_extracted_at: str | None = None  # ISO8601
    camera_make: str | None = None
    camera_model: str | None = None
    taken_at: str | None = None  # ISO8601
    gps_lat: float | None = None
    gps_lon: float | None = None
    iso: int | None = None
    exposure_time_us: int | None = None
    aperture: float | None = None
    focal_length: float | None = None
    focal_length_35mm: float | None = None
    lens_model: str | None = None
    flash_fired: bool | None = None
    orientation: int | None = None
    video_preview_key: str | None = None
    video_preview_generated_at: str | None = None  # ISO8601
    duration_sec: float | None = None
    ai_description: str | None = None
    ai_tags: list[str] = []
    ocr_text: str | None = None
    # Which of description, tags and OCR a person wrote (the one copy: no
    # machine copy is kept under it, Robert Oct 9).
    corrected: list[str] = []
    transcript_srt: str | None = None
    transcript_language: str | None = None
    transcribed_at: str | None = None
    # "manual" when a person's transcript is shown, else the machine that made it.
    transcript_source: str | None = None
    note: str | None = None
    note_author: str | None = None
    note_updated_at: str | None = None
    video_facet: VideoFacetModel | None = None
    # ADR-017: what the file doesn't say (a person's location, a guess or a
    # suggestion), beside the file's GPS above. Signed-in only.
    location: AssetLocation | None = None
    # What installed plug-ins' work says of it (ADR-023), each plug-in on here that made it a fact.
    # Signed-in only.
    facts: list[PluginFacts] | None = None
    gps_accuracy_m: float | None = None
    # Faces found in it (null: not looked for yet); a video's, the people seen.
    face_count: int | None = None
    # A Live Photo: its playback (GET /v1/assets/{id}/playback) plays the few seconds around it, its
    # motion, which is part of it and never shown on its own (src/server/repository/live_photos.py).
    live_photo: bool = False
    # Its file is missing its end, as a copy that stopped leaves it (src/processing/cut_off.py). Signed-in only.
    cut_off: bool = False
    # On a public page: whether its visitor can report it (routers/reports.py).
    can_report: bool = False


class BatchTrashRequest(RequestModel):
    asset_ids: list[str] = Field(max_length=MAX_IDS)
    # "user": a person trashed them; deleted for good after the trash days,
    # and scans leave them trashed. "missing": the scanner no longer finds the
    # files (archived; restored when they reappear). Required: a scanner and
    # a person mean different things.
    reason: Literal["user", "missing"]
    # A person's trash: required when any of the clips are in projects. In the
    # trash they're hidden there, and deleted for good they leave them.
    remove_from_projects: bool = False
    # "missing" for more than MASS_MISSING_MIN_FILES clips and more than half
    # of a library's clips in sight: the count of clips the 409 mass_missing
    # named, to say the files really are gone (not a half-mounted volume).
    confirm_missing: int | None = None


# Marking files missing in bulk looks exactly like a half-mounted volume:
# more than 50 clips and more than half of a library's clips in sight asks
# first (409 mass_missing). Half, not 5% (Robert, Oct 9): missing clips are
# archived, not deleted, and come back by themselves when the files do.
MASS_MISSING_MIN_FILES = 50
MASS_MISSING_MIN_FRACTION = 0.5


def _ask_about_mass_missing(session: Session, asset_ids: list[str], confirmed: int | None,
                            *, answer: str | None = None) -> None:
    """409 mass_missing when marking these missing would take more than
    MASS_MISSING_MIN_FILES clips and more than half of any library's clips in
    sight, unless confirmed is the number of clips it would take. Clients
    send a scan's missing clips in one request, so the rule sees them all.
    answer: what to send to go ahead, when it isn't confirm_missing (a
    scan's finish, routers/scans.py)."""
    rows = AssetRepository(session).missing_share(asset_ids)
    going = sum(r.going for r in rows)
    tripped = [r for r in rows
               if r.going > MASS_MISSING_MIN_FILES and r.going > MASS_MISSING_MIN_FRACTION * r.in_sight]
    if not tripped or confirmed == going:
        return
    worst = max(tripped, key=lambda r: r.going / r.in_sight)
    raise DecisionRequiredError(
        "mass_missing",
        f"{going} clips would be archived as missing, {round(100 * worst.going / worst.in_sight)}% of a "
        "library's clips: that usually means its storage isn't fully mounted. If the files really are gone, "
        f"send {answer or f'confirm_missing: {going}'}.",
        {"count": going, "libraries": [{"library_id": r.library_id, "missing": r.going, "in_sight": r.in_sight}
                                       for r in tripped]},
    )


class PickClipsRequest(RequestModel):
    """Clips by id, or every clip under a folder of a library (path "" is the
    whole library). The folder only picks the clips; it has no state of its own."""

    asset_ids: list[str] | None = Field(default=None, max_length=MAX_IDS)
    library_id: str | None = None
    path: str | None = None

    @model_validator(mode="after")
    def _one_way(self) -> "PickClipsRequest":
        by_folder = self.library_id is not None or self.path is not None
        if (self.asset_ids is not None) == by_folder:
            raise ValueError("Send asset_ids, or library_id and path")
        if by_folder and (self.library_id is None or self.path is None):
            raise ValueError("A folder needs library_id and path")
        return self


class ArchiveResponse(BaseModel):
    archived: list[str]
    # Asked for but not in sight (already archived, in the trash, or unknown): left as they were.
    skipped: list[str] = []


class UnarchiveResponse(BaseModel):
    unarchived: list[str]
    # Not archived by a person (a missing file's clip comes back with its file), or unknown.
    skipped: list[str] = []


class RestoreRequest(RequestModel):
    asset_ids: list[str] = Field(max_length=MAX_IDS)


class RestoreResponse(BaseModel):
    restored: list[str]
    # Not in a person's trash (archived, missing, in sight, unknown), or their library is in the trash.
    skipped: list[str] = []
    # Of the restored, those archived before they were trashed: back in the archive, not in sight.
    to_archive: list[str] = []



class BatchTrashResponse(BaseModel):
    trashed: list[str]
    not_found: list[str]
    # Of the trashed, those that moved to an empty copy of their file instead
    # (copy, then delete the original): active again, at the copy's path.
    handed_over: list[str] = []


@router.get("/page", status_code=410)
@retired
def page_assets() -> None:
    """Retired (410 gone): GET /v1/query lists a library's clips, and the
    scheduler finds what each producer still needs (scheduler/queue.py).
    Signed in or a public library's visitor, as it was."""
    raise GoneError(
        "GET /v1/assets/page is retired: list a library's clips with GET /v1/query (f=library:<id>). What each "
        "producer still needs (the missing_* filters) is the server's scheduler's to find, from the database.",
        ["GET /v1/query"],
    )


class RepairSummary(BaseModel):
    """Counts for a library: its clips; what's missing, by name (ADR-024): what scans left out (previews,
    lumiverb.preview; EXIF, lumiverb.metadata) and what each producer the scheduler runs still needs
    (MISSING_CONDITIONS, the rule its queue lists from; a plug-in's work, added while Lumiverb runs, too); faces
    without their vector; stale search entries; and failures waiting their turn (not in the counts above)."""

    total_assets: int = 0
    missing: dict[str, int] = {}
    faces_without_vectors: int = 0
    stale_search_sync: int = 0
    waiting_failures: int = 0


@router.get("/repair-summary", response_model=RepairSummary, dependencies=[Depends(require_signed_in)])
@names(sees=("query.library_id",))
def repair_summary(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    library_id: str,
) -> RepairSummary:
    """Count assets missing various pipeline outputs for a library."""
    lib = LibraryRepository(session).get_by_id(library_id)
    if lib is None:
        raise HTTPException(status_code=404, detail="Library not found")
    row = AssetRepository(session).repair_counts(library_id)
    return RepairSummary(total_assets=row["total"], missing=row["missing"],
                         faces_without_vectors=row["faces_without_vectors"],
                         waiting_failures=row["waiting_failures"], stale_search_sync=row["stale_search_sync"])


def _check_public_request(request: Request, session: Session, asset) -> None:
    """For a public page's request, raise unless its library or project shows this asset."""
    if not getattr(request.state, "is_public_request", False):
        return
    from src.server.api.routers.playback import _check_public

    q = request.query_params
    _check_public(session, asset, q.get("public_library_id"),
                  q.get("public_project_id"))


def _fill_described(session: Session, asset_id: str, response: AssetResponse) -> None:
    """The description, tags and OCR a clip shows (what a person wrote, else
    the machine's), and which a person wrote."""
    from src.server.repository.corrections import CorrectionsRepository, apply
    from src.server.repository.corrections import machine_tags as tags_in

    meta = AssetMetadataRepository(session).get_latest(asset_id=asset_id)
    data = (meta.data if meta else None) or {}
    description, tags, ocr_text, corrected = apply(
        CorrectionsRepository(session).get(asset_id), data.get("description") or None, tags_in(data),
        AssetOcrRepository(session).text_for(asset_id) or None)
    response.ai_description = description or None
    response.ai_tags = tags
    response.ocr_text = ocr_text or None
    response.corrected = corrected


def _asset_detail(session: Session, request: Request, asset: Asset) -> AssetResponse:
    """A clip's whole detail, as GET /v1/assets/{id} returns it (trimmed for a public page)."""
    response = _to_asset_response(asset)
    _fill_described(session, asset.asset_id, response)
    facet = AssetRepository(session).get_video_facet(asset.asset_id)
    # Stored rows are returned as they are (validation is for writes).
    response.video_facet = VideoFacetModel.model_construct(**facet) if facet else None
    from src.server.repository.live_photos import LivePhotoRepository

    response.live_photo = LivePhotoRepository(session).motion_of(asset) is not None
    _trim_public_transcript(request, session, response)
    if not getattr(request.state, "is_public_request", False):
        from src.server.repository.locations import for_asset
        from src.server.repository.plugin_outputs import facts_of

        location = for_asset(session, asset.asset_id)
        response.location = AssetLocation(**location) if location else None
        response.facts = [PluginFacts(**made) for made in facts_of(session, asset.asset_id)]
        response.cut_off = AssetRepository(session).is_cut_off(asset.asset_id)
    if getattr(request.state, "demo", False):
        # Trying it as a viewer is anyone at all: the note and the place are shown, never whose they are (a
        # person's email address).
        response.note_author = None
        if response.location is not None:
            response.location.set_by = None
    return response


def _project_visitor_view(response: AssetResponse) -> AssetResponse:
    """What a public page (a project's or a library's) may show of a clip: what its clip list gives
    (shape, time, length) and what's seen or heard in it. Not where it lives,
    where it was shot, what shot it, or the team's notes."""
    from src.server.api.routers.reports import reports_on

    return AssetResponse(
        can_report=reports_on(),
        asset_id=response.asset_id,
        library_id="",
        rel_path="",
        media_type=response.media_type,
        status=response.status,
        proxy_key=None,
        thumbnail_key=None,
        width=response.width,
        height=response.height,
        taken_at=response.taken_at,
        duration_sec=response.duration_sec,
        ai_description=response.ai_description,
        ai_tags=response.ai_tags,
        ocr_text=response.ocr_text,
        transcript_srt=response.transcript_srt,
        transcript_language=response.transcript_language,
        video_facet=response.video_facet,
        live_photo=response.live_photo,
    )


def _trim_public_transcript(request: Request, session: Session, response: AssetResponse) -> None:
    """A public page's transcript stops where its playback does, and it shows no notes:
    they're the team's working notes (Robert's call, Oct 8). Nor does it say
    what a person wrote: a visitor sees the result."""
    if not getattr(request.state, "is_public_request", False):
        return
    response.note = None
    response.note_author = None
    response.note_updated_at = None
    response.corrected = []
    response.transcript_source = None
    response.face_count = None  # who's in a clip is for signed-in people
    if not response.transcript_srt:
        return
    from src.server.api.routers.playback import srt_before
    from src.server.tenant_settings import playback_cap

    cap = playback_cap(session, public=True)
    if cap is not None:
        response.transcript_srt = srt_before(response.transcript_srt, cap)


def _to_asset_response(asset) -> AssetResponse:
    """Map an Asset ORM/model object to AssetResponse."""
    return AssetResponse(
        asset_id=asset.asset_id,
        library_id=asset.library_id,
        rel_path=asset.rel_path,
        media_type=asset.media_type,
        status=asset.status,
        proxy_key=asset.proxy_key,
        thumbnail_key=asset.thumbnail_key,
        width=asset.width,
        height=asset.height,
        file_size=asset.file_size,
        content_hash=asset.content_hash,
        exif_extracted_at=asset.exif_extracted_at.isoformat() if asset.exif_extracted_at else None,
        camera_make=asset.camera_make,
        camera_model=asset.camera_model,
        taken_at=asset.taken_at.isoformat() if asset.taken_at else None,
        gps_lat=asset.gps_lat,
        gps_lon=asset.gps_lon,
        gps_accuracy_m=asset.gps_accuracy_m,
        face_count=asset.face_count,
        iso=asset.iso,
        exposure_time_us=asset.exposure_time_us,
        aperture=asset.aperture,
        focal_length=asset.focal_length,
        focal_length_35mm=asset.focal_length_35mm,
        lens_model=asset.lens_model,
        flash_fired=asset.flash_fired,
        orientation=asset.orientation,
        video_preview_key=asset.video_preview_key,
        video_preview_generated_at=asset.video_preview_generated_at.isoformat()
        if asset.video_preview_generated_at
        else None,
        duration_sec=asset.duration_sec,
        transcript_srt=asset.transcript_srt,
        transcript_language=asset.transcript_language,
        transcript_source=asset.transcript_source,
        transcribed_at=asset.transcribed_at.isoformat() if asset.transcribed_at else None,
        note=asset.note,
        note_author=asset.note_author,
        note_updated_at=asset.note_updated_at.isoformat() if asset.note_updated_at else None,
    )


@router.get("/by-path", response_model=AssetResponse)
@names(sees=("query.library_id",))
def get_asset_by_path(
    library_id: str,
    rel_path: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> AssetResponse:
    """Return a single asset by library_id + rel_path. 404 if not found or trashed."""
    if getattr(request.state, "is_public_request", False):
        raise HTTPException(status_code=403, detail="Not available on public pages")  # a file-name probe
    rel_path = normalize_rel_path(rel_path)
    asset_repo = AssetRepository(session)
    asset = asset_repo.get_by_library_and_rel_path(library_id, rel_path)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail=f"Asset not found: {rel_path}")
    return _asset_detail(session, request, asset)


class ProjectUsageRequest(RequestModel):
    asset_ids: list[str] = Field(default_factory=list, max_length=MAX_IDS)
    # Every clip in these libraries, e.g. before emptying the library trash.
    library_ids: list[str] = Field(default_factory=list, max_length=MAX_IDS)


class ProjectUsageItem(BaseModel):
    project_id: str
    name: str
    status: str  # active | archived
    in_trash: bool
    clips: int  # how many of the asked-about clips it holds


class ProjectUsageResponse(BaseModel):
    assets_in_projects: int  # how many of the clips are in any project
    projects: list[ProjectUsageItem]  # the ones the caller can see
    other_projects: int  # the rest: counted, not named


@router.post("/project-usage", response_model=ProjectUsageResponse)
@names(sees=("body.asset_ids", "body.library_ids"))
def project_usage(
    body: ProjectUsageRequest,
    session: Annotated[Session, Depends(get_tenant_session)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> ProjectUsageResponse:
    """Which projects hold these clips, or any clip in these libraries: what
    deleting them for good would take them out of. Every project counts,
    archived, trashed and other people's included; names only for those the
    caller can see."""
    return project_usage_summary(session, user_id, asset_ids=body.asset_ids, library_ids=body.library_ids)


def project_usage_summary(
    session: Session, user_id: str | None, *, asset_ids: list[str] = (), library_ids: list[str] = ()  # type: ignore[assignment]
) -> ProjectUsageResponse:
    """See project_usage. Also what a permanent delete refuses with until
    the request says remove_from_projects."""
    from src.server.repository.projects import ProjectRepository

    rows, in_any = ProjectRepository(session).usage(list(asset_ids), list(library_ids))
    visible: list[ProjectUsageItem] = []
    other = 0
    for project, clips in rows:
        mine = project.owner_user_id in (None, user_id)
        shown = mine or (project.deleted_at is None and project.visibility in ("shared", "public"))
        if not shown:
            other += 1
            continue
        visible.append(ProjectUsageItem(
            project_id=project.project_id, name=project.name, status=project.status,
            in_trash=project.deleted_at is not None, clips=clips,
        ))
    return ProjectUsageResponse(assets_in_projects=in_any, projects=visible, other_projects=other)


def _ask_about_projects(session: Session, request: Request, asset_ids: list[str]) -> None:
    """409 in_projects when a person trashes clips that projects use: hidden
    there while in the trash, and gone from them once deleted for good."""
    usage = project_usage_summary(session, get_current_user_id(request), asset_ids=asset_ids)
    if usage.assets_in_projects:
        n = usage.assets_in_projects
        raise DecisionRequiredError(
            "in_projects",
            f"{n} of these clips {'is' if n == 1 else 'are'} in projects. In the trash they're hidden "
            "there; deleted for good, they leave those projects. Send remove_from_projects: true to go ahead.",
            usage.model_dump(),
        )


def _refresh_grids(session: Session, asset_ids: list[str]) -> None:
    """Bump the revision of every library these clips are in, so open grids and folder trees reload."""
    asset_repo, library_repo = AssetRepository(session), LibraryRepository(session)
    for library_id in asset_repo.library_ids_of(asset_ids):
        library_repo.bump_revision(library_id)


@router.delete("", response_model=BatchTrashResponse, dependencies=[Depends(require_editor)])
@names("body.asset_ids")
def batch_trash_assets(
    body: BatchTrashRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> BatchTrashResponse:
    """Take clips out of sight: a person's trash ("user"), or files a scan no longer finds ("missing").

    Needs an editor. A person's trash takes archived clips too (deleting an
    archived clip moves it to the trash), and asks first about clips that
    projects use (409 in_projects). Marking files missing asks first when it
    would take most of a library (409 mass_missing), and hands each over to
    an empty copy of its file when there is one (follow moves): the archive
    and the handovers commit together, or not at all.
    """
    from src.server.after_commit import AfterCommit

    reason = body.reason
    asset_repo = AssetRepository(session)
    if reason == "user":
        if not body.remove_from_projects:
            # Only about clips this would trash: one already in the trash needs no answer.
            _ask_about_projects(session, request, asset_repo.trashable(body.asset_ids))
    else:
        _ask_about_mass_missing(session, body.asset_ids, body.confirm_missing)
    trashed_ids, not_found_ids = asset_repo.trash_many(body.asset_ids, reason=reason, commit=False)
    handed_over: list[str] = []
    after = AfterCommit()
    if trashed_ids and reason == "missing":
        # Copy, then delete the original: the asset moves to its empty copy.
        from src.server.api.routers.trash import hand_over_to_copies
        from src.server.tenant_settings import get_follow_moves

        if get_follow_moves(session):
            handed_over = hand_over_to_copies(session, request, trashed_ids, after=after)
    # The archive and the handovers, together: an API that dies before this
    # leaves both undone, never a clip archived whose copy it should have taken.
    session.commit()
    after.run()
    if trashed_ids and reason == "user":
        _refresh_grids(session, trashed_ids)
    return BatchTrashResponse(trashed=trashed_ids, not_found=not_found_ids, handed_over=handed_over)


def _at_its_path_now(request: Request, session: Session, asset_id: str) -> str | None:
    """The clip in sight at the path of one that isn't: a link is to what's
    at the path (Robert, Dec 24). None when there is none, or a public page's
    visitor couldn't open it there. (Whoever is signed in sees the library:
    library_access.gate asked for the clip that's gone.)"""
    now = AssetRepository(session).at_the_path_of(asset_id)
    if now is None:
        return None
    try:
        _check_public_request(request, session, now)
    except HTTPException:
        return None
    return now.asset_id


@router.get("/{asset_id}", response_model=AssetResponse)
def get_asset(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    public_library_id: str | None = None,
) -> AssetResponse:
    """Return a single asset by id. 404 if not found or trashed: `replaced`, naming the clip at its path now, if
    there's one the caller can see. A public page's visitor's is the clip opened there, counted (ADR-025)."""
    from src.server import visits

    asset_repo = AssetRepository(session)
    asset = asset_repo.get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        if now := _at_its_path_now(request, session, asset_id):
            raise ApiError(404, "replaced", "Another file is at this clip's path now", {"asset_id": now})
        raise HTTPException(status_code=404, detail="Asset not found")
    _check_public_request(request, session, asset)
    response = _asset_detail(session, request, asset)
    if (place := visits.public_place(request)) is not None:
        visits.count(session, request, *place, visits.OPEN, clip_id=asset_id)
    # A visitor, by a public project or a public library, sees the same trimmed clip.
    return _project_visitor_view(response) if getattr(request.state, "is_public_request", False) else response


class VideoFacetSubmit(VideoFacetModel):
    """A probe result, with how it was made."""

    model_config = ConfigDict(extra="forbid")  # as RequestModel: VideoFacetModel is an answer's too

    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


@router.put("/{asset_id}/video-facet", response_model=VideoFacetModel, dependencies=[Depends(require_editor)])
@may_call("asset")
def put_video_facet(
    asset_id: str,
    body: VideoFacetSubmit,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> VideoFacetModel:
    """Store a video's probe result (replaces any earlier one). Sets duration_sec."""
    made = require_lineage(body.lineage, VIDEO_FORMAT)  # before anything is saved
    asset_repo = AssetRepository(session)
    asset = asset_repo.get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if asset.media_type != "video":
        raise HTTPException(status_code=400, detail="Video facets are only for video assets")
    facet = body.model_dump(exclude={"lineage"})
    asset_repo.upsert_video_facet(asset_id, facet)
    lineage.record(session, asset_id, VIDEO_FORMAT, made)
    LibraryRepository(session).bump_revision(asset.library_id)
    return VideoFacetModel(**facet)


class CaptureSubmit(RequestModel):
    """A clip's capture facts read from its file (the capture producer, ADR-017)."""

    taken_at: datetime | None = None  # the camera's wall clock, as UTC; None keeps the stored one
    taken_at_offset_min: int | None = Field(default=None, ge=-14 * 60, le=14 * 60)
    gps_accuracy_m: float | None = Field(default=None, ge=0, lt=1e7, allow_inf_nan=False)
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


class CaptureResponse(BaseModel):
    changed: bool  # taken_at or its zone differ from what was stored


@router.put("/{asset_id}/capture", response_model=CaptureResponse, dependencies=[Depends(require_reader)])
@may_call("asset")
def put_capture(
    asset_id: str,
    body: CaptureSubmit,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> CaptureResponse:
    """Store a clip's capture facts, read again from its file by its
    library's reader (the scheduler's capture producer, whose key is an
    admin's, or the device that reads it): when it was taken, its zone, and
    its GPS accuracy (only with the file's GPS). The file's GPS itself is
    the scan's and isn't touched."""
    made = require_lineage(body.lineage, CAPTURE_TIME)  # before anything is saved
    taken_at = body.taken_at
    if taken_at is not None and taken_at.tzinfo is None:
        from datetime import timezone

        taken_at = taken_at.replace(tzinfo=timezone.utc)
    stored = AssetRepository(session).set_capture(asset_id, taken_at, body.taken_at_offset_min, body.gps_accuracy_m)
    if stored is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    before, after = stored
    lineage.record(session, asset_id, CAPTURE_TIME, made, commit=False)
    # A new time on a fix rechecks the guesses from it and near it; on a clip without one, its own (ADR-017).
    from src.server.repository import locations

    locations.file_changed(session, asset_id, before, after)
    session.commit()
    return CaptureResponse(changed=(before["taken_at"], before["taken_at_offset_min"])
                           != (after["taken_at"], after["taken_at_offset_min"]))


class LivePhotoSubmit(RequestModel):
    """A clip's Live Photo identifier read from its file (the Live Photos producer): None, it has none."""

    live_photo_id: str | None = Field(default=None, max_length=64)
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


class LivePhotoResponse(BaseModel):
    hidden: int  # videos this made a photo's motion, out of sight as part of it


@router.put("/{asset_id}/live-photo", response_model=LivePhotoResponse, dependencies=[Depends(require_reader)])
@may_call("asset")
def put_live_photo(
    asset_id: str,
    body: LivePhotoSubmit,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> LivePhotoResponse:
    """Store a clip's Live Photo identifier, read again from its file by its
    library's reader, and pair it: a video a photo of its library shares it
    with is that photo's motion, out of sight as part of it
    (src/server/repository/live_photos.py). 422 for one that isn't an
    identifier."""
    from src.server.repository.live_photos import LivePhotoRepository
    from src.shared.live_photos import identifier

    made = require_lineage(body.lineage, LIVE_PHOTO)  # before anything is saved
    live_photo_id = identifier(body.live_photo_id) if body.live_photo_id is not None else None
    if body.live_photo_id is not None and live_photo_id is None:
        raise ApiError(422, "not_an_identifier", "live_photo_id is letters, digits and dashes, 64 at most.")
    repo = LivePhotoRepository(session)
    library_id = repo.set_identifier(asset_id, live_photo_id)
    if library_id is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    lineage.record(session, asset_id, LIVE_PHOTO, made, commit=False)
    hidden = repo.pair(library_id, [live_photo_id]) if live_photo_id else []
    if hidden:
        LibraryRepository(session).bump_revision(library_id)
    session.commit()
    return LivePhotoResponse(hidden=len(hidden))


class CutOffSubmit(RequestModel):
    """Whether a clip's file is missing its end (the Incomplete files producer); null: its kind of file doesn't say."""

    cut_off: bool | None
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


@router.put("/{asset_id}/cut-off", status_code=204, dependencies=[Depends(require_reader)])
@may_call("asset")
def put_cut_off(
    asset_id: str,
    body: CutOffSubmit,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> None:
    """Store whether a clip's file is cut off, read again from it by its library's reader."""
    made = require_lineage(body.lineage, CUT_OFF)  # before anything is saved
    stored = AssetRepository(session).set_cut_off(asset_id, body.cut_off)
    if stored is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    library_id, news = stored
    lineage.record(session, asset_id, CUT_OFF, made, commit=False)
    if news:
        LibraryRepository(session).bump_revision(library_id)
    session.commit()


@router.delete("/{asset_id}", status_code=204)
def trash_asset(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
    remove_from_projects: bool = False,
) -> None:
    """A person trashes one clip (in sight or archived); scans leave it trashed.

    404 if not found, already in the trash, or trashed with its library.
    409 in_projects as for DELETE /v1/assets.
    """
    asset_repo = AssetRepository(session)
    if not asset_repo.trashable([asset_id]):
        raise HTTPException(status_code=404, detail="Asset not found or already trashed")
    if not remove_from_projects:
        _ask_about_projects(session, request, [asset_id])
    if not asset_repo.trash(asset_id, reason="user"):
        raise HTTPException(status_code=404, detail="Asset not found or already trashed")
    _refresh_grids(session, [asset_id])


_NOT_THE_TRASH = {
    "archived": ("archived", "This clip is archived, not in the trash: unarchive it (POST /v1/assets/unarchive)."),
    "missing": ("file_missing", "This clip's file is missing; it comes back when the file does."),
    "library_trashed": ("library_trashed", "This clip went to the trash with its library; restore the library."),
    "path_taken": ("path_taken", "Another clip is at this clip's path now (a different file there is its own clip);"
                                 " this one stays in the trash."),
}


@router.post("/{asset_id}/restore", status_code=204)
def restore_asset(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
) -> None:
    """Take one clip out of the trash, back to where it was (in sight, or the
    archive if it was archived before). 404 if not found or not deleted;
    409 archived, file_missing or library_trashed for a clip that isn't in a
    person's trash."""
    asset_repo = AssetRepository(session)
    outcome = asset_repo.restore(asset_id)
    if outcome in _NOT_THE_TRASH:
        raise ConflictError(*_NOT_THE_TRASH[outcome])
    if outcome != "restored":
        raise HTTPException(status_code=404, detail="Asset not found or not trashed")
    _refresh_grids(session, [asset_id])


@router.post("/restore", response_model=RestoreResponse)
@names("body.asset_ids")
def restore_assets(
    body: RestoreRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
) -> RestoreResponse:
    """Take clips out of the trash, back to where they were: in sight, or the
    archive for those archived before they were trashed (to_archive).
    Anything else asked for is skipped: archived or missing clips, clips in
    sight, and clips whose library is in the trash."""
    restored, skipped, to_archive = AssetRepository(session).restore_many(body.asset_ids)
    _refresh_grids(session, restored)
    return RestoreResponse(restored=restored, skipped=skipped, to_archive=to_archive)


def _folder_library(session: Session, library_id: str) -> None:
    library = LibraryRepository(session).get_by_id(library_id)
    if library is None or library.status == "trashed":
        raise HTTPException(status_code=404, detail="Library not found")


@router.post("/archive", response_model=ArchiveResponse)
@names("body.asset_ids", "body.library_id")
def archive_assets(
    body: PickClipsRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
) -> ArchiveResponse:
    """Archive clips: out of sight, kept forever, with everything they have.
    Scans leave them archived while their files are on disk; unarchive brings
    them back. By id (clips not in sight are skipped) or every clip in sight
    under a folder."""
    repo = AssetRepository(session)
    if body.asset_ids is not None:
        archived, skipped = repo.archive(body.asset_ids)
    else:
        _folder_library(session, body.library_id)  # type: ignore[arg-type]
        archived, skipped = repo.archive_folder(body.library_id, body.path), []  # type: ignore[arg-type]
    _refresh_grids(session, archived)
    return ArchiveResponse(archived=archived, skipped=skipped)


@router.post("/unarchive", response_model=UnarchiveResponse)
@names("body.asset_ids", "body.library_id")
def unarchive_assets(
    body: PickClipsRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    _: Annotated[None, Depends(require_editor)],
) -> UnarchiveResponse:
    """Bring back clips a person archived, by id or under a folder. A missing
    file's clip isn't brought back: it returns when its file does."""
    repo = AssetRepository(session)
    if body.asset_ids is not None:
        back, skipped = repo.unarchive(body.asset_ids)
    else:
        _folder_library(session, body.library_id)  # type: ignore[arg-type]
        back, skipped = repo.unarchive_folder(body.library_id, body.path), []  # type: ignore[arg-type]
    _refresh_grids(session, back)
    return UnarchiveResponse(unarchived=back, skipped=skipped)


# A producer's results are saved a batch at a time (each producer: its
# work.py), so the per-clip routes they replaced answer 410, naming the batch
# route. Each keeps its role, so a viewer is still refused first.
def _batch_instead(kind: str) -> GoneError:
    return GoneError(f"POST /v1/assets/{{asset_id}}/{kind} is retired: save results with "
                     f"POST /v1/assets/batch-{kind} (one item or many, as the producers do).",
                     [f"POST /v1/assets/batch-{kind}"])


@router.post("/{asset_id}/vision", dependencies=[Depends(require_editor)], status_code=410)
@retired
def submit_vision(asset_id: str) -> None:
    """Retired (410 gone): POST /v1/assets/batch-vision."""
    raise _batch_instead("vision")


@router.post("/{asset_id}/ocr", dependencies=[Depends(require_editor)], status_code=410)
@retired
def submit_ocr(asset_id: str) -> None:
    """Retired (410 gone): POST /v1/assets/batch-ocr."""
    raise _batch_instead("ocr")


class BatchOcrItem(RequestModel):
    asset_id: str
    ocr_text: str
    source_hash: ContentHash | None = None  # the file it was made from; the batch's lineage otherwise


class BatchSaved(BaseModel):
    updated: int
    skipped: int  # not there, or in the trash


class BatchOcrRequest(RequestModel):
    items: list[BatchOcrItem]
    # The vision model that read them.
    model_id: str = Field(default="", max_length=200)
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


@router.post("/batch-ocr", status_code=200, dependencies=[Depends(require_editor)])
@names("body.items[].asset_id")
def submit_batch_ocr(
    body: BatchOcrRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> BatchSaved:
    """Submit OCR text for multiple assets in one request. Assets that don't
    exist (or are in the trash) are skipped."""
    made = require_lineage(body.lineage, TEXT)  # before anything is saved
    ocr_repo = AssetOcrRepository(session)
    asset_repo = AssetRepository(session)
    updated = 0
    skipped = 0

    for item in body.items:
        asset = asset_repo.get_by_id(item.asset_id)
        if asset is None or asset.deleted_at is not None:
            skipped += 1
            continue
        ocr_repo.upsert(item.asset_id, item.ocr_text, body.model_id, commit=False)
        lineage.record(session, item.asset_id, TEXT, with_source(made, item.source_hash),
                       outcome="ok" if item.ocr_text else "empty", commit=False)
        updated += 1
    session.commit()

    if updated > 0:
        from src.server.search.sync import sync_clips

        sync_clips(session, [item.asset_id for item in body.items])  # searchable now (else the sweep's)

        # Bump revision once per library
        lib_ids = {a.library_id for item in body.items if (a := asset_repo.get_by_id(item.asset_id))}
        lib_repo = LibraryRepository(session)
        for lid in lib_ids:
            lib_repo.bump_revision(lid)

    return BatchSaved(updated=updated, skipped=skipped)


class BatchVisionItem(RequestModel):
    asset_id: str
    model_id: str
    model_version: str = "1"
    description: str
    tags: list[str] = []
    source_hash: ContentHash | None = None  # the file it was made from; the batch's lineage otherwise


class BatchVisionRequest(RequestModel):
    items: list[BatchVisionItem]
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


@router.post("/batch-vision", status_code=200, dependencies=[Depends(require_editor)])
@names("body.items[].asset_id")
def submit_batch_vision(
    body: BatchVisionRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> BatchSaved:
    """Descriptions and tags, a photo's (its description producer's) or a video's (written from its scenes:
    the video description producer's), as the lineage says; each clip the kind its producer describes."""
    from src.server.api.errors import InvalidChoiceError

    sent = lineage_dict(body.lineage)
    artifact = VIDEO_DESCRIPTION if sent and sent.get("producer") == VIDEO_DESCRIPTION else DESCRIPTION
    made = require_lineage(body.lineage, artifact)  # before anything is saved
    media = "video" if artifact == VIDEO_DESCRIPTION else "image"
    meta_repo = AssetMetadataRepository(session)
    asset_repo = AssetRepository(session)
    updated = 0
    skipped = 0

    found = {item.asset_id: asset_repo.get_by_id(item.asset_id) for item in body.items}
    if wrong := sorted(i for i, a in found.items() if a is not None and a.media_type != media):
        raise InvalidChoiceError(
            "wrong_media_type", f"{artifact} describes {media}s only: {', '.join(wrong)} isn't one.",
            {"artifact": artifact, "asset_ids": wrong})
    for item in body.items:
        asset = found[item.asset_id]
        if asset is None or asset.deleted_at is not None:
            skipped += 1
            continue
        meta_repo.upsert(
            asset_id=item.asset_id,
            model_id=item.model_id,
            model_version=item.model_version,
            data={"description": item.description, "tags": item.tags},
        )
        asset_repo.set_status(item.asset_id, asset_status.DESCRIBED)
        lineage.record(session, item.asset_id, artifact, with_source(made, item.source_hash))
        updated += 1

    if updated > 0:
        from src.server.search.sync import sync_clips

        session.commit()
        sync_clips(session, [item.asset_id for item in body.items])  # searchable now (else the sweep's)

        lib_ids = {a.library_id for item in body.items if (a := asset_repo.get_by_id(item.asset_id))}
        lib_repo = LibraryRepository(session)
        for lid in lib_ids:
            lib_repo.bump_revision(lid)

    return BatchSaved(updated=updated, skipped=skipped)


class CorrectionsRequest(RequestModel):
    """Only the fields sent change. A string (or `tags`, the whole list) is
    what the person wrote: the one copy, which the machine never replaces
    (its value is dropped; a tag list stays as written). null removes what
    they wrote: none is left, and the machine makes it again."""

    description: str | None = Field(default=None, max_length=10_000)
    ocr_text: str | None = Field(default=None, max_length=20_000)
    tags: list[Annotated[str, Field(max_length=100)]] | None = Field(default=None, max_length=200)


@router.patch("/{asset_id}/corrections", response_model=AssetResponse, dependencies=[Depends(require_editor)])
def correct_asset(
    asset_id: str,
    body: CorrectionsRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> AssetResponse:
    """A person writes a clip's description, OCR or tags: the one copy
    (Robert, Oct 9: edits keep only the latest). Describing or reading the
    clip again never replaces it. Returns the clip's detail."""
    from src.server.repository.corrections import CorrectionsRepository

    asset = AssetRepository(session).get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")
    CorrectionsRepository(session).update(asset_id, body.model_dump(include=body.model_fields_set), user_id)

    from src.server.search.sync import try_sync_asset

    # Stale until search has it: undoing every correction leaves no row
    # whose time says so, and search may be down.
    AssetRepository(session).mark_unsynced(asset)
    session.commit()
    try_sync_asset(session, asset)
    LibraryRepository(session).bump_revision(asset.library_id)

    return _asset_detail(session, request, asset)


class TranscriptSubmitRequest(RequestModel):
    srt: str
    language: str | None = None
    # Whose it is, which every upload says: "manual" for a person's; a provider
    # id (e.g. "whisper") for machine output, which never replaces a person's.
    source: str = Field(min_length=1, max_length=64)
    # How a machine transcript was made (a person's needs none).
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


class TranscriptSubmitResponse(BaseModel):
    asset_id: str
    status: str


def _transcript_lineage(body: TranscriptSubmitRequest) -> dict:
    """record() arguments: a person's transcript is a person's (current,
    never made again over); a machine's must say how it was made (422
    lineage_required, checked before anything is saved)."""
    if body.source == "manual":
        return {"lineage": None, "person": True}
    return {"lineage": require_lineage(body.lineage, TRANSCRIPT)}


def _lock_transcript(session: Session, asset: Asset) -> None:
    """One write of a clip's transcript at a time (a person's and the
    machine's never cross), with the clip as it is now."""
    AssetRepository(session).lock_for_update(asset)


def _persons_transcript(session: Session, asset: Asset) -> bool:
    """The clip's transcript is a person's call: theirs is shown, or they
    removed the machine's for good (none shown, a person's lineage)."""
    if asset.transcript_source == "manual":
        return True
    if _shown_transcript(asset) is not None:
        return False
    return lineage.producer_of(session, asset.asset_id, TRANSCRIPT) == P_PERSON


def _shown_transcript(asset: Asset) -> str | None:
    """Whose transcript a clip shows: "manual" (a person's), "machine", or None."""
    if asset.transcript_source == "manual":
        return "manual"
    if asset.transcript_source or asset.transcript_srt or asset.transcribed_at:
        return "machine"
    return None


@router.post("/{asset_id}/transcript", response_model=TranscriptSubmitResponse, dependencies=[Depends(require_editor)])
def submit_transcript(
    asset_id: str,
    body: TranscriptSubmitRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> TranscriptSubmitResponse:
    """Upload or replace a video's SRT transcript. A clip has one: the
    latest (Robert, Oct 9). A person's ("manual", editors) replaces whatever
    is there; a machine's never replaces a person's (status kept_manual, and
    nothing of it is kept)."""
    from src.server.srt import parse_srt_to_text, validate_srt

    made = _transcript_lineage(body)  # a machine's says how it was made, before anything is saved
    asset_repo = AssetRepository(session)
    asset = asset_repo.get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if asset.media_type != "video":
        raise HTTPException(status_code=400, detail="Transcripts are only supported for video assets")
    _lock_transcript(session, asset)
    if body.source != "manual" and _persons_transcript(session, asset):
        return TranscriptSubmitResponse(asset_id=asset_id, status="kept_manual")

    # Empty SRT = "checked, no speech" (e.g., silent video processed by Whisper)
    if not body.srt or not body.srt.strip():
        asset_repo.set_transcript(asset, srt=None, text=None, language=body.language, source=body.source,
                                  has_transcript=False)
        session.commit()
        lineage.record(session, asset_id, TRANSCRIPT, **made, outcome="empty")
        _transcript_searched(session, request, asset)
        return TranscriptSubmitResponse(asset_id=asset_id, status="no_speech")

    if not validate_srt(body.srt):
        raise HTTPException(status_code=400, detail="Invalid SRT format")

    plain_text = parse_srt_to_text(body.srt)

    asset_repo.set_transcript(asset, srt=body.srt, text=plain_text, language=body.language, source=body.source,
                              has_transcript=bool(plain_text.strip()))
    session.commit()
    lineage.record(session, asset_id, TRANSCRIPT, **made, outcome="ok" if asset.has_transcript else "empty")
    _transcript_searched(session, request, asset)
    return TranscriptSubmitResponse(asset_id=asset_id, status="transcribed")


def _transcript_searched(session: Session, request: Request, asset: Asset) -> None:
    """Search has the clip's transcript as it is now (segments replaced), and its library changed."""
    from src.server.search.sync import index_transcript_segments, try_sync_asset

    # Stale until search has it (search may be down: the sweep catches up).
    AssetRepository(session).mark_unsynced(asset)
    session.commit()
    try_sync_asset(session, asset)
    tid = getattr(request.state, "tenant_id", None)
    if tid:
        try:
            index_transcript_segments(session, asset)  # the transcript as committed, or none
        except Exception as exc:  # noqa: BLE001 — search catches up on its own
            logger.warning("Transcript segment re-index failed for %s: %s", asset.asset_id, exc)
    LibraryRepository(session).bump_revision(asset.library_id)


@router.delete("/{asset_id}/transcript", status_code=204, dependencies=[Depends(require_editor)])
def delete_transcript(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    which: Annotated[Literal["manual", "machine"] | None, Query()] = None,
) -> None:
    """Remove the transcript a video shows (it has one: the latest).

    A person's: none is left, and the machine makes one again (it's missing
    again). The machine's: gone for good, a person's choice that nothing
    makes again. `which` (optional) says whose the caller means: when the
    clip shows the other one, 409 transcript_changed (a second click never
    removes both). When it shows none, there's nothing to do."""
    asset = AssetRepository(session).get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")
    _lock_transcript(session, asset)

    shown = _shown_transcript(asset)
    if shown is None:
        return
    if which is not None and shown != which:
        raise ConflictError(
            "transcript_changed",
            f"The clip now shows {'a person' if shown == 'manual' else 'the machine'}'s transcript, "
            f"not {'a person' if which == 'manual' else 'the machine'}'s. Nothing was removed.",
            {"shown": shown},
        )

    if shown == "manual":
        AssetRepository(session).clear_transcript(asset, has_transcript=None)  # missing again: the machine makes one
        lineage.forget(session, [asset_id], TRANSCRIPT, commit=False)
    else:
        AssetRepository(session).clear_transcript(asset, has_transcript=False)
        # A person removed the machine's: their choice stands, nothing makes it again.
        lineage.record(session, asset_id, TRANSCRIPT, None, person=True, outcome="empty", commit=False)
    session.commit()
    _transcript_searched(session, request, asset)


class NoteUpdateRequest(RequestModel):
    text: str
    # The note this one is written over, by its note_updated_at as the clip's detail gave it; null: there was none.
    # Left out, whatever is there is replaced.
    replaces: datetime | None = None


class NoteUpdateResponse(BaseModel):
    asset_id: str
    note: str | None
    note_author: str | None
    note_updated_at: str | None


@router.put("/{asset_id}/note", response_model=NoteUpdateResponse, dependencies=[Depends(require_editor)])
def update_note(
    asset_id: str,
    body: NoteUpdateRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> NoteUpdateResponse:
    """Add, update, or clear a freeform note on an asset.

    `replaces` (optional) says which note the writer started from: when the
    clip's note is another one by now, or gone, or there is one where there
    was none, 409 note_changed with the note as it is, and nothing is saved
    (nobody writes over a note they haven't seen)."""
    asset_repo = AssetRepository(session)
    asset = asset_repo.get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")

    if "replaces" in body.model_fields_set:
        asset_repo.lock_for_update(asset)  # looked at and written as one
        if asset.note_updated_at != body.replaces:  # as moments, however each is written; none is only none
            raise ConflictError(
                "note_changed",
                "The clip's note changed since this one was started. Nothing was saved.",
                {
                    "note": asset.note,
                    "note_author": asset.note_author,
                    "note_updated_at": asset.note_updated_at.isoformat() if asset.note_updated_at else None,
                },
            )

    text = body.text.strip() if body.text else ""
    # The author by email, for display.
    asset_repo.set_note(asset, text or None, getattr(request.state, "email", None) or user_id)
    session.commit()

    # Sync to search (works with or without vision metadata)
    from src.server.search.sync import try_sync_asset
    try_sync_asset(session, asset)

    LibraryRepository(session).bump_revision(asset.library_id)

    return NoteUpdateResponse(
        asset_id=asset_id,
        note=asset.note,
        note_author=asset.note_author,
        note_updated_at=asset.note_updated_at.isoformat() if asset.note_updated_at else None,
    )


@router.delete("/{asset_id}/note", status_code=204, dependencies=[Depends(require_editor)])
def delete_note(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> None:
    """Delete a note from an asset."""
    asset_repo = AssetRepository(session)
    asset = asset_repo.get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")

    asset_repo.set_note(asset, None, None)
    session.commit()

    from src.server.search.sync import try_sync_asset
    try_sync_asset(session, asset)

    LibraryRepository(session).bump_revision(asset.library_id)


@router.post("/{asset_id}/embeddings", dependencies=[Depends(require_editor)], status_code=410)
@retired
def submit_embedding(asset_id: str) -> None:
    """Retired (410 gone): POST /v1/assets/batch-embeddings."""
    raise _batch_instead("embeddings")


class BatchEmbeddingItem(RequestModel):
    asset_id: str
    model_id: str
    model_version: str
    vector: list[float]
    source_hash: ContentHash | None = None  # the file it was made from; the batch's lineage otherwise


class BatchEmbeddingRequest(RequestModel):
    items: list[BatchEmbeddingItem]
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


@router.post("/batch-embeddings", status_code=200, dependencies=[Depends(require_editor)])
@names("body.items[].asset_id")
def submit_batch_embeddings(
    body: BatchEmbeddingRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> BatchSaved:
    """Submit embedding vectors for multiple assets in one request. CLIP's
    (the producer's artifact) must say how they were made (lineage)."""
    from src.server.repository.assets import AssetEmbeddingRepository
    made = require_lineage(body.lineage, LIKENESS) if any(i.model_id == CLIP_MODEL_ID for i in body.items) else None
    asset_repo = AssetRepository(session)
    emb_repo = AssetEmbeddingRepository(session)
    updated = 0
    skipped = 0

    for item in body.items:
        asset = asset_repo.get_by_id(item.asset_id)
        if asset is None or asset.deleted_at is not None:
            skipped += 1
            continue
        emb_repo.upsert(
            asset_id=item.asset_id,
            model_id=item.model_id,
            model_version=item.model_version,
            vector=[float(x) for x in item.vector],
        )
        if item.model_id == CLIP_MODEL_ID:
            lineage.record(session, item.asset_id, LIKENESS, with_source(made, item.source_hash),
                           commit=False)
        updated += 1

    if updated > 0:
        session.commit()
        lib_ids = {a.library_id for item in body.items if (a := asset_repo.get_by_id(item.asset_id))}
        lib_repo = LibraryRepository(session)
        for lid in lib_ids:
            lib_repo.bump_revision(lid)

    return BatchSaved(updated=updated, skipped=skipped)


# The old scan protocol's writes (a client comparing and saying what changed)
# answer 410: scans compare on the server now, in a scan session (ADR-018
# decision 12, routers/scans.py), and a file becomes a clip when it's
# ingested. Each keeps its role, so a viewer is still refused first.
SCAN_SESSIONS = "POST /v1/libraries/{library_id}/scans"


@router.post("/batch-moves", dependencies=[Depends(require_editor)], status_code=410)
@retired
def submit_batch_moves() -> None:
    """Retired (410 gone): a scan session moves clips (routers/scans.py)."""
    raise GoneError(
        "POST /v1/assets/batch-moves is retired: a scan session finds the files that moved and moves their "
        "clips on the server (ADR-018).",
        [SCAN_SESSIONS],
    )


@router.post("/upsert", dependencies=[Depends(require_editor)], status_code=410)
@retired
def upsert_asset() -> None:
    """Retired (410 gone): a scan session decides, and ingest makes the clip."""
    raise GoneError(
        "POST /v1/assets/upsert is retired: a scan session decides what's new or changed on the server "
        "(ADR-018), and a file becomes a clip when it's ingested (POST /v1/ingest).",
        [SCAN_SESSIONS, "POST /v1/ingest"],
    )


# ---------------------------------------------------------------------------
# Face detection endpoints (ADR-009)
# ---------------------------------------------------------------------------


class FaceDetectionItem(RequestModel):
    """A single detected face submitted by any client.

    bounding_box: Normalized fractional coordinates (0.0–1.0).
        Canonical format: {x, y, w, h} — top-left origin, width/height.
        Also accepted: {x1, y1, x2, y2} — top-left and bottom-right corners.
        The server normalizes to {x, y, w, h} before storage.
    """
    bounding_box: dict[str, float]
    detection_confidence: float
    embedding: list[float] | None = None


class FacePerson(BaseModel):
    person_id: str
    display_name: str
    dismissed: bool


class FaceListItem(BaseModel):
    face_id: str
    bounding_box: FaceBox | None
    detection_confidence: float | None
    person: FacePerson | None = None
    # A video's face (one a person seen): the time of the frame its box is
    # in, and every time they were seen at. None for a photo's.
    frame_ms: int | None = None
    seen_ms: list[int] | None = None


class FaceListResponse(BaseModel):
    faces: list[FaceListItem]


def _generate_face_crops(
    tenant_id: str,
    asset: object,
    face_ids: list[str],
    faces_data: list[dict],
    session: object,
) -> None:
    """Generate 128x128 WebP face crop thumbnails from the asset proxy (a
    photo's: a video's faces bring their crops, cut from their frames)."""
    from src.server.images import rgb
    from src.server.storage import store as keys
    from src.server.storage.store import NotFound, get_store
    from src.shared.face_crop import face_crop

    store = get_store()
    proxy_key = asset.proxy_key  # type: ignore[union-attr]
    if not proxy_key:
        return
    try:
        proxy = store.read(proxy_key)
    except NotFound:
        return

    try:
        img = rgb(proxy)  # an image the server reads (src/server/images.py)
    except Exception as exc:
        logger.warning("Cannot open proxy for face crops: %s (%s)", proxy_key, exc)
        return

    try:
        for face_id, face_data in zip(face_ids, faces_data):
            bb = face_data.get("bounding_box")
            if not bb:
                continue

            try:
                crop_bytes = face_crop(img, bb)
                if crop_bytes is None:
                    continue
                crop_key = keys.face_crop_key(tenant_id, asset.library_id, face_id)  # type: ignore[union-attr]
                store.write(crop_key, crop_bytes)

                # Update face record
                from src.server.repository.faces import FaceRepository

                FaceRepository(session).set_crop_key(face_id, crop_key)  # type: ignore[arg-type]
            except Exception:
                logger.warning("Failed to generate crop for face %s", face_id, exc_info=True)

        session.commit()  # type: ignore[union-attr]
    finally:
        img.close()


class BatchFaceItem(RequestModel):
    asset_id: str
    detection_model: str = "insightface"
    detection_model_version: str = "buffalo_l"
    # The model that embedded the faces (the faces producer's `model`).
    embedding_model: str = Field(default="buffalo_l", max_length=100)
    faces: list[FaceDetectionItem]
    source_hash: ContentHash | None = None  # the file it was made from; the batch's lineage otherwise


class BatchFacesSaved(BaseModel):
    processed: int
    skipped: int  # not there, in the trash, or in a library that doesn't look for faces


class BatchFaceRequest(RequestModel):
    items: list[BatchFaceItem]
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


@router.post("/batch-faces", status_code=200, dependencies=[Depends(require_editor)])
@names("body.items[].asset_id")
def submit_batch_faces(
    body: BatchFaceRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> BatchFacesSaved:
    """Submit face detections for multiple assets in one request."""
    made = require_lineage(body.lineage, FACES)  # before anything is saved
    from src.server.repository.faces import FaceRepository

    asset_repo = AssetRepository(session)
    face_repo = FaceRepository(session)
    tenant_id = getattr(request.state, "tenant_id", None)
    processed = 0
    skipped = 0

    lib_ids: set[str] = set()
    for item in body.items:
        asset = asset_repo.get_by_id(item.asset_id)
        if asset is None or asset.deleted_at is not None:
            skipped += 1
            continue

        faces_data = [
            {
                "bounding_box": normal_box(f.bounding_box),
                "detection_confidence": f.detection_confidence,
                "embedding": [float(x) for x in f.embedding] if f.embedding else None,
            }
            for f in item.faces
        ]
        dropped = AfterCommit()
        face_ids = face_repo.submit_faces(
            asset_id=item.asset_id,
            detection_model=item.detection_model,
            detection_model_version=item.detection_model_version,
            faces=faces_data,
            embedding_model=item.embedding_model,
            after=dropped,
        )
        if face_ids is None:  # Find faces was turned off in its library meanwhile
            session.rollback()
            skipped += 1
            continue
        lineage.record(session, item.asset_id, FACES, with_source(made, item.source_hash),
                       outcome="ok" if faces_data else "empty")  # commits
        dropped.run()  # the crops of faces not found again

        if tenant_id and asset.proxy_key:
            _generate_face_crops(tenant_id, asset, face_ids, faces_data, session)

        lib_ids.add(asset.library_id)
        processed += 1

    # Bump revision once per library
    lib_repo = LibraryRepository(session)
    for lid in lib_ids:
        lib_repo.bump_revision(lid)

    return BatchFacesSaved(processed=processed, skipped=skipped)


@router.post("/{asset_id}/faces", dependencies=[Depends(require_editor)], status_code=410)
@retired
def submit_faces(asset_id: str) -> None:
    """Retired (410 gone): the scheduler's faces producers save faces
    (batch-faces for photos, routers/video.py for videos). An editor's, as it was."""
    raise GoneError(
        "POST /v1/assets/{asset_id}/faces is retired: the server's scheduler finds faces. Its faces producer saves "
        "a photo's with POST /v1/assets/batch-faces, and a video's with POST /v1/video/{asset_id}/faces.",
        ["POST /v1/assets/batch-faces", "POST /v1/video/{asset_id}/faces"],
    )


@router.get("/{asset_id}/faces", response_model=FaceListResponse, dependencies=[Depends(require_signed_in)])
def list_faces(
    asset_id: str,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> FaceListResponse:
    """List all detected faces for an asset."""
    from src.server.repository.faces import FaceRepository

    asset = AssetRepository(session).get_by_id(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")

    face_repo = FaceRepository(session)
    faces = face_repo.get_by_asset_id(asset_id)
    face_ids = [f.face_id for f in faces]
    persons_by_face = face_repo.get_persons_for_faces(face_ids)

    return FaceListResponse(
        faces=[
            FaceListItem(
                face_id=f.face_id,
                bounding_box=f.bounding_box_json,
                detection_confidence=f.detection_confidence,
                person=(
                    {"person_id": p.person_id, "display_name": p.display_name, "dismissed": p.dismissed}
                    if (p := persons_by_face.get(f.face_id)) else None
                ),
                frame_ms=f.frame_ms,
                seen_ms=list(f.seen_ms) if f.seen_ms is not None else None,
            )
            for f in faces
        ]
    )
