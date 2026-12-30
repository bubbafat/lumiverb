"""Video API: scene chunks (init, claim next, complete, fail), scenes, their
pictures' CLIP vectors, and a video's faces. All require tenant auth."""

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field, FiniteFloat, TypeAdapter, ValidationError
from sqlalchemy.orm.exc import StaleDataError
from sqlmodel import Session

from src.producers.clip import CLIP_MODEL_ID
from src.producers.names import SCENE_DESCRIPTIONS, SCENE_LIKENESS, SCENES, VIDEO_FACES
from src.server.after_commit import AfterCommit
from src.server.api.answers import normal_box
from src.server.api.content_hashes import why_not
from src.server.api.dependencies import get_tenant_session, require_editor
from src.server.api.errors import ApiError, ConflictError, GoneError, retired
from src.server.api.routers.producers import LineageIn, require_lineage, with_source
from src.server.models.request_model import RequestModel
from src.server.repository.assets import AssetMetadataRepository, AssetRepository
from src.server.repository.faces import FaceRepository
from src.server.repository.libraries import LibraryRepository
from src.server.repository.lineage import record as record_lineage
from src.server.repository.video import ChunksBusy, VideoIndexChunkRepository, VideoSceneRepository
from src.server.storage import store as stored
from src.server.storage.store import get_store

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/video", tags=["video"])


# ---------------------------------------------------------------------------
# Init chunks
# ---------------------------------------------------------------------------


class InitChunksRequest(RequestModel):
    duration_sec: float
    # The scene window (src/producers/scenes/detail.py window_sec): chunks
    # are whole windows, so none ends inside a scene.
    scene_sec: float = Field(gt=0, le=3600)
    # The clip's scenes were found another way than lineage says (a redo):
    # new ones are found beside them. The clip shows its scenes, described,
    # until the new ones are found and described, then the new ones
    # (ADR-016, principle 11); scenes hold no human data.
    redo: bool = False
    lineage: Any = None  # how they'll be found (LineageIn), when redo


class InitChunksResponse(BaseModel):
    chunk_count: int
    already_initialized: bool


@router.post("/{asset_id}/chunks", response_model=InitChunksResponse, dependencies=[Depends(require_editor)])
def init_chunks(
    asset_id: str,
    body: InitChunksRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> InitChunksResponse:
    """The clip's chunks, made once (idempotent). With redo: a new run, found
    beside the clip's scenes, when they were found another way than lineage
    says (422 lineage_required when it doesn't say); a redo sent again,
    while its run is under way or once it's found, changes nothing."""
    run = None
    if body.redo:
        made = require_lineage(body.lineage, SCENES)
        _now_current(session, made)
        run, dropped = VideoSceneRepository(session).found_beside(asset_id, made)
        if dropped is not None:
            _log.info("Scenes of %s found again beside the ones shown (%d staged by another run dropped)",
                      asset_id, dropped)
    chunk_repo = VideoIndexChunkRepository(session)
    created = chunk_repo.create_chunks_for_asset(asset_id, body.duration_sec, body.scene_sec, run=run)
    # A new run: chunks that failed in an earlier one are tried again (within
    # a run a failed chunk stays failed, so one bad chunk can't loop it).
    chunk_repo.retry_failed(asset_id)
    total = chunk_repo.chunk_count(asset_id)
    return InitChunksResponse(
        chunk_count=total,
        already_initialized=created == 0,
    )


def _now_current(session: Session, made: dict) -> None:
    """409 settings_changed unless made is how scenes are found now: a redo
    with settings read before they changed again would record stale ones."""
    from src.server.repository import lineage

    want = lineage.desired(session, SCENES)
    if (made["producer"], str(made.get("version") or ""), made.get("settings_hash")) != (
            want["producer"], want["version"], want["settings_hash"]):
        raise ConflictError("settings_changed", "Scenes are found with other settings now: read them again.",
                            {"settings_hash": want["settings_hash"]})


def _described_as(request: Request, session: Session) -> dict | None:
    """How the account's model describing scenes would record a scene's
    description now (a scene's lineage), or None when it has none: then
    nothing would describe a redo's scenes, so they're shown as soon as
    they're found."""
    from src.server.api.routers.producers import tenant_ai
    from src.server.repository import lineage
    from src.shared.producers import PRODUCERS

    models, _ = tenant_ai(request)
    if not models.get(PRODUCERS[SCENE_DESCRIPTIONS].job):
        return None
    return _scene_lineage(lineage.desired(session, SCENE_DESCRIPTIONS, models))


def _swap_in(request: Request, session: Session, asset_id: str, described: dict | None) -> bool:
    """A redo's found scenes become the ones the clip shows, in one step: the
    old ones go (and with them what search found of them), then their images
    (at keys the server derives, and not where a new scene's is). described:
    how the new ones were described (recorded for the clip), or None when
    nothing describes them. False when there's nothing to swap in (done already)."""
    swapped = VideoSceneRepository(session).swap_in(asset_id, described)
    if swapped is None:
        return False
    _log.info("Scenes of %s swapped in: %d new, %d old ones dropped", asset_id, swapped.new, swapped.old)
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        return True
    store = get_store()
    # Only the images at the keys the server derives (a scene's rep frame),
    # and not one a new scene shares (the same moment of the same video).
    for ms in swapped.old_frames - swapped.new_frames:  # best effort: only space
        try:
            store.delete(stored.scene_rep_key(tenant_id, swapped.library_id, asset_id, ms))
        except OSError as exc:  # Unavailable too: the daily sweep takes it once it can
            _log.warning("Couldn't delete a scene image of %s: %s", asset_id, exc)
    return True


# ---------------------------------------------------------------------------
# Claim next chunk
# ---------------------------------------------------------------------------


class ChunkWorkOrder(BaseModel):
    chunk_id: str
    worker_id: str
    chunk_index: int
    start_ts: float
    end_ts: float
    video_duration_sec: float
    is_last: bool


@router.post("/{asset_id}/chunks/next", response_model=ChunkWorkOrder, dependencies=[Depends(require_editor)],
             responses={204: {"description": "No chunk is left"}})
def claim_next_chunk(
    asset_id: str,
    session: Annotated[Session, Depends(get_tenant_session)],
    request: Request,
) -> Response | ChunkWorkOrder:
    worker_id = f"vid_{uuid.uuid4().hex[:12]}"
    chunk_repo = VideoIndexChunkRepository(session)
    asset_repo = AssetRepository(session)

    try:
        chunk = chunk_repo.claim_next_chunk(asset_id, worker_id)
    except ChunksBusy as e:
        if e.status == "claimed":  # another process has it (one stopped mid-chunk: until its lease runs out)
            raise ConflictError("chunk_under_way", f"Another chunk of this clip is under way ({e}).") from e
        raise ConflictError("chunk_failed", f"A chunk of this clip failed this run ({e}).") from e
    if chunk is None:
        return Response(status_code=204)

    asset = asset_repo.get_by_id(asset_id)
    total_chunks = chunk_repo.chunk_count(asset_id)
    video_duration_sec = asset.duration_sec if asset and asset.duration_sec is not None else 0.0

    return ChunkWorkOrder(
        chunk_id=chunk.chunk_id,
        worker_id=worker_id,
        chunk_index=chunk.chunk_index,
        start_ts=chunk.start_ms / 1000.0,
        end_ts=chunk.end_ms / 1000.0,
        video_duration_sec=video_duration_sec,
        is_last=(chunk.chunk_index == total_chunks - 1),
    )


# ---------------------------------------------------------------------------
# Complete chunk
# ---------------------------------------------------------------------------


class SceneResult(RequestModel):
    # The server numbers them (scene_index), after the clip's scenes already stored.
    start_ms: int
    end_ms: int
    rep_frame_ms: int
    rep_frame_sha256: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    sharpness_score: float | None = None
    keep_reason: str | None = None
    phash: str | None = None


class ChunkCompleteRequest(RequestModel):
    worker_id: str
    scenes: list[SceneResult]
    # How the scenes were found (with the level, its Detail); recorded when
    # the clip's last chunk completes, and the discard pass merges at that level.
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


class ChunkCompleteResponse(BaseModel):
    chunk_id: str
    scenes_saved: int
    all_complete: bool


@router.post("/chunks/{chunk_id}/complete", response_model=ChunkCompleteResponse, dependencies=[Depends(require_editor)])
def complete_chunk(
    chunk_id: str,
    body: ChunkCompleteRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> ChunkCompleteResponse:
    made = require_lineage(body.lineage, SCENES)  # how the scenes were found, before anything is saved
    chunk_repo = VideoIndexChunkRepository(session)
    chunk = chunk_repo.get_by_id(chunk_id)
    if chunk is None:
        raise HTTPException(status_code=404, detail="Chunk not found")

    # A clip that shows scenes already is a redo's: its scenes are found beside them.
    staged = "finding" if VideoSceneRepository(session).shows_scenes(chunk.asset_id) else None
    ok = chunk_repo.complete_chunk(
        chunk_id=chunk_id,
        worker_id=body.worker_id,
        scenes=[s.model_dump() for s in body.scenes],
        staged=staged,
    )
    if not ok:
        session.rollback()
        raise HTTPException(status_code=409, detail="Chunk not claimable by this worker")

    asset_id = chunk.asset_id
    all_done = chunk_repo.all_chunks_complete(asset_id)
    show_now = False
    shown_described: dict | None = None  # how the scenes shown now were described, recorded with them
    then_remade = False  # what's made from the scene descriptions (the video's own) made again after

    if all_done and asset_id:
        from src.producers.scenes.detail import detail, name_of
        from src.server.repository import lineage

        # The discard pass, with the last chunk, before the clip counts as
        # found: scene descriptions only ever see the scenes kept.
        found, kept = chunk_repo.merge_alike(asset_id, detail(name_of(made.get("level"))).same_within, staged)
        _log.info("Scenes of %s: %d found, %d kept (detail %s)", asset_id, found, kept, name_of(made.get("level")))
        # How they were found lands with them: a redo in between sees both or neither.
        record_lineage(session, asset_id, SCENES, made, commit=False)
        if staged:
            scenes = VideoSceneRepository(session)
            scenes.mark_found(asset_id)
            # A scene on a frame the clip's scenes have described keeps that description.
            same_frame = scenes.keep_descriptions(asset_id)
            described = _described_as(request, session)
            if described is None:
                # Nothing would describe them: shown as soon as they're found.
                lineage.start_over(session, [asset_id], SCENE_DESCRIPTIONS)
                show_now = True
            elif not scenes.undescribed_found(asset_id, described):
                # Every one described as it would be now: shown now, and the
                # video's own description made again unless they're the scenes it shows.
                show_now, shown_described = True, described
                then_remade = not scenes.found_as_shown(asset_id)
            else:
                # Found: described next, while the clip still shows its old ones,
                # then swapped in by the last description (update_scene_vision).
                lineage.start_over(session, [asset_id], SCENE_DESCRIPTIONS)
            _log.info("Scenes of %s found again: %d on a frame already described", asset_id, same_frame)
        else:
            AssetRepository(session).set_video_indexed(asset_id)
    session.commit()
    # Swapped in first, then what's made from them started over: nothing is
    # made from the old ones in between.
    if show_now and _swap_in(request, session, asset_id, shown_described) and then_remade:
        lineage.start_over(session, [asset_id], SCENE_DESCRIPTIONS, itself=False)
        session.commit()
    if all_done and asset_id and not staged:
        asset_repo = AssetRepository(session)
        # Inline search sync (best-effort)
        asset_obj = asset_repo.get_by_id(asset_id)
        if asset_obj:
            meta_obj = AssetMetadataRepository(session).get_latest(asset_id=asset_id)
            if meta_obj:
                from src.server.search.sync import try_sync_asset
                try_sync_asset(session, asset_obj)

    return ChunkCompleteResponse(
        chunk_id=chunk_id,
        scenes_saved=len(body.scenes),
        all_complete=all_done,
    )


# ---------------------------------------------------------------------------
# Fail chunk
# ---------------------------------------------------------------------------


class ChunkFailRequest(RequestModel):
    worker_id: str
    error_message: str


class ChunkFailed(BaseModel):
    chunk_id: str
    status: str


@router.post("/chunks/{chunk_id}/fail", dependencies=[Depends(require_editor)])
def fail_chunk(
    chunk_id: str,
    body: ChunkFailRequest,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> ChunkFailed:
    chunk_repo = VideoIndexChunkRepository(session)
    ok = chunk_repo.fail_chunk(chunk_id, body.worker_id, body.error_message)
    if not ok:
        raise HTTPException(status_code=409, detail="Chunk not owned by this worker")
    return ChunkFailed(chunk_id=chunk_id, status="failed")


# ---------------------------------------------------------------------------
# List scenes # ---------------------------------------------------------------------------


class SceneListItem(BaseModel):
    scene_id: str
    start_ms: int
    end_ms: int
    rep_frame_ms: int
    thumbnail_key: str | None
    description: str | None
    tags: list[str] | None
    sharpness_score: float | None
    keep_reason: str | None
    phash: str | None
    # How its description was made ({producer, version, settings_hash}); null
    # when it has none, or one made without saying. The worker describes a
    # scene again when this isn't what it would record.
    lineage: dict | None = None
    # The model its picture's CLIP vector is from ("ViT-B-32-openai"), null
    # when it has none (the vector itself isn't listed): the worker embeds a
    # scene whose model isn't the one in use (src/producers/scene_likeness).
    likeness_model: str | None = None


class ScenesResponse(BaseModel):
    scenes: list[SceneListItem]


@router.get("/{asset_id}/scenes", response_model=ScenesResponse)
def get_scenes_for_asset(
    asset_id: str,
    session: Annotated[Session, Depends(get_tenant_session)],
    describing: bool = False,
) -> ScenesResponse:
    """The scenes the video shows, ordered by start_ms. describing (the
    scene describer's): the ones to describe next, a redo's found scenes
    while it has them, else the ones shown."""
    scene_repo = VideoSceneRepository(session)
    scenes = scene_repo.get_scenes_for_asset(asset_id, describing=describing)
    return ScenesResponse(
        scenes=[
            SceneListItem(
                scene_id=s.scene_id,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                rep_frame_ms=s.rep_frame_ms,
                thumbnail_key=s.thumbnail_key,
                description=s.description,
                tags=s.tags,
                sharpness_score=s.sharpness_score,
                keep_reason=s.keep_reason,
                phash=s.phash,
                lineage=s.lineage,
                likeness_model=s.likeness_model,
            )
            for s in scenes
        ]
    )


# ---------------------------------------------------------------------------
# Update scene vision # ---------------------------------------------------------------------------


class SceneVisionUpdateRequest(RequestModel):
    model_id: str
    model_version: str
    description: str
    tags: list[str]
    lineage: Any = None  # how it was made (LineageIn): require_lineage judges it


class SceneVisionUpdateResponse(BaseModel):
    scene_id: str
    status: str


@router.patch("/scenes/{scene_id}", response_model=SceneVisionUpdateResponse, dependencies=[Depends(require_editor)])
def update_scene_vision(
    scene_id: str,
    body: SceneVisionUpdateRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> SceneVisionUpdateResponse:
    """Update vision results on a scene after describing its rep frame; it
    says how (422 lineage_required, before anything is saved). The last of a
    redo's found scenes described swaps them in for the ones the clip shows."""
    made = require_lineage(body.lineage, SCENE_DESCRIPTIONS)
    scene_repo = VideoSceneRepository(session)
    try:
        scene_repo.update_vision(
            scene_id=scene_id,
            model_id=body.model_id,
            model_version=body.model_version,
            description=body.description,
            tags=body.tags,
            lineage=_scene_lineage(made),
        )
    except (ValueError, StaleDataError) as exc:  # its clip's scenes were found again meanwhile
        if isinstance(exc, ValueError) and not str(exc).startswith("Scene not found"):
            raise
        session.rollback()
        raise _scene_gone(scene_id) from None
    # One record for the clip's scene descriptions, made once every scene's
    # description was made the same way: a video described half with old
    # settings and half with new isn't current, and its redo isn't done. A
    # redo's found scenes, all described, are swapped in with that record.
    run = scene_repo.run_of(scene_id, _scene_lineage(made))
    if run is not None and run.staged != "finding":
        if not run.undescribed and run.staged == "found":
            _swap_in(request, session, run.asset_id, made)
        elif not run.undescribed:
            record_lineage(session, run.asset_id, SCENE_DESCRIPTIONS, made)
    return SceneVisionUpdateResponse(scene_id=scene_id, status="updated")


def _scene_gone(scene_id: str) -> ConflictError:
    """409 scene_gone: the scene was dropped (its video's scenes were found
    again); the new ones are described next, so it's no failure."""
    return ConflictError("scene_gone", "This scene is gone: its video's scenes were found again.",
                         {"scene_id": scene_id})


def _scene_lineage(made: dict | None) -> dict:
    """A scene's own record of how its description was made (as the clip's
    is recorded: a write that doesn't say, or names another producer, is unknown's)."""
    from src.shared.producers import UNKNOWN

    made = made or {}
    if made.get("producer") != SCENE_DESCRIPTIONS:
        return {"producer": UNKNOWN, "version": "", "settings_hash": ""}
    return {"producer": made["producer"], "version": str(made.get("version") or ""),
            "settings_hash": str(made.get("settings_hash") or "")}


# ---------------------------------------------------------------------------
# Scenes' CLIP vectors (src/producers/scene_likeness)
# ---------------------------------------------------------------------------

# Scenes a request (the worker sends 50 at a time), and a vector's numbers (CLIP ViT-B-32's are 512).
MAX_LIKENESS_SCENES = 500
MAX_LIKENESS_NUMBERS = 4096


class SceneLikenessIn(RequestModel):
    scene_id: str = Field(max_length=100)
    vector: list[FiniteFloat] = Field(min_length=1, max_length=MAX_LIKENESS_NUMBERS)


class SceneLikenessRequest(RequestModel):
    scenes: list[SceneLikenessIn] = Field(max_length=MAX_LIKENESS_SCENES)
    model_id: str = Field(max_length=100)  # "clip": the vectors photos have (asset_embeddings' model_id)
    model_version: str = Field(min_length=1, max_length=100)  # "ViT-B-32-openai"
    lineage: Any = None  # how they were made (LineageIn): require_lineage judges it


class SceneLikenessResponse(BaseModel):
    saved: int  # scenes given their vector
    gone: int  # passed by: not one of the video's scenes now (they were found again meanwhile)
    made: bool  # every one of its scenes has its vector: the video's lineage is recorded


@router.post("/{asset_id}/scene-likeness", response_model=SceneLikenessResponse,
             dependencies=[Depends(require_editor)])
def submit_scene_likeness(
    asset_id: str,
    body: SceneLikenessRequest,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> SceneLikenessResponse:
    """Some of a video's scenes' pictures' CLIP vectors, with the model
    they're from, and how they were made (422 lineage_required, before
    anything is saved). A scene that's gone (its video's scenes were found
    again) is passed by, not refused. The video's lineage is recorded once
    every one of its scenes has its vector (the producer's made: a redo's
    found scenes while it has them, else the ones shown)."""
    from src.server.repository import lineage

    made = require_lineage(body.lineage, SCENE_LIKENESS)
    if body.model_id != CLIP_MODEL_ID:
        raise ApiError(400, "not_clip", f"A scene's vector is CLIP's (model_id {CLIP_MODEL_ID}), as photos' are.",
                       {"model_id": body.model_id[:100]})
    if len({len(i.vector) for i in body.scenes}) > 1:
        raise ApiError(400, "vectors_differ", "A request's vectors are one model's: each as long as the others.")
    asset = AssetRepository(session).get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if asset.media_type != "video":
        raise ApiError(400, "not_a_video", "Scenes are a video's; a photo's vector goes to /v1/assets/batch-embeddings.",
                       {"media_type": asset.media_type})
    saved = VideoSceneRepository(session).set_likeness(asset_id, [(i.scene_id, i.vector) for i in body.scenes],
                                                       body.model_version)
    done = lineage.made_now(session, asset_id, SCENE_LIKENESS)
    if done:
        record_lineage(session, asset_id, SCENE_LIKENESS, made, commit=False)
    session.commit()
    return SceneLikenessResponse(saved=saved, gone=len({i.scene_id for i in body.scenes}) - saved, made=done)


# ---------------------------------------------------------------------------
# Retired: a scene's search sync
# ---------------------------------------------------------------------------


@router.post("/scenes/{scene_id}/sync", dependencies=[Depends(require_editor)], status_code=410)
@retired
def sync_scene(scene_id: str) -> None:
    """Retired (410 gone): a scene's description and tags are searchable as
    soon as they're saved (ADR-019: its words are computed with its row)."""
    raise GoneError(
        "POST /v1/video/scenes/{scene_id}/sync is retired: a scene's description and tags are searchable "
        "as soon as they're saved.",
        ["PATCH /v1/video/scenes/{scene_id}"],
    )


# ---------------------------------------------------------------------------
# A video's faces (src/producers/video_faces)
# ---------------------------------------------------------------------------

# A video's people a request, and the times one was seen at (a frame every
# 3 s of a day-long video is 28,800).
MAX_VIDEO_FACES = 500
MAX_SEEN = 50_000
MAX_CROP_BYTES = 256 * 1024


class VideoFaceIn(BaseModel):
    """One person seen in a video: their face as shown (its box in the frame
    at frame_ms, {x, y, w, h} as fractions, or {x1, y1, x2, y2}), and every
    time (ms) they were seen at."""

    bounding_box: dict[str, float]
    detection_confidence: float
    embedding: list[float] | None = None
    frame_ms: int = Field(ge=0)
    seen_ms: list[int] = Field(min_length=1, max_length=MAX_SEEN)


class VideoFacesResponse(BaseModel):
    face_count: int
    face_ids: list[str]


def _webp(data: bytes) -> bool:
    """A WebP the server reads (src/server/images.py): only the WebP reader looks at it."""
    from src.server.images import opened

    try:
        with opened(data, formats=("WEBP",)) as img:
            img.verify()
    except Exception:  # noqa: BLE001 — not a WebP the server reads
        return False
    return True


@router.post("/{asset_id}/faces", response_model=VideoFacesResponse, dependencies=[Depends(require_editor)])
def submit_video_faces(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    faces: Annotated[str, Form()],
    lineage: Annotated[str, Form()] = "",
    detection_model: Annotated[str, Form(max_length=100)] = "insightface",
    detection_model_version: Annotated[str, Form(max_length=100)] = "buffalo_l",
    embedding_model: Annotated[str, Form(max_length=100)] = "buffalo_l",
    source_hash: Annotated[str, Form(max_length=300)] = "",
    crops: Annotated[list[UploadFile] | None, File()] = None,
) -> VideoFacesResponse:
    """A video's faces, one a person seen (multipart): faces, a JSON list of
    VideoFaceIn; crops, one 128 x 128 WebP a face in the same order, cut from
    its frame (the server has no frames); lineage, how they were found (JSON).
    Saved as a photo's are (FaceRepository.submit_faces): faces people named,
    or said aren't someone, are kept; the rest are found again. In a library
    that doesn't look for faces (find_faces off), nothing is saved: face_count 0."""
    from src.server.repository import lineage as lineage_repo

    made = require_lineage(lineage, VIDEO_FACES)  # before anything is saved
    if source_hash and (why := why_not(source_hash)) is not None:
        raise ApiError(400, "content_hash_not_valid", f"source_hash: {why}", {"source_hash": source_hash[:100]})
    try:
        items = TypeAdapter(list[VideoFaceIn]).validate_json(faces)
    except ValidationError as e:
        raise ApiError(400, "faces_not_valid", "faces is a JSON list of faces, each with bounding_box,"
                       " detection_confidence, embedding, frame_ms and seen_ms.",
                       {"errors": e.errors(include_url=False, include_context=False)[:5]}) from None
    if len(items) > MAX_VIDEO_FACES:
        raise ApiError(400, "too_many_faces", f"At most {MAX_VIDEO_FACES} faces a video.", {"sent": len(items)})
    crops = crops or []
    if len(crops) != len(items):
        raise ApiError(400, "crops_dont_match", "One crop a face, in the order of the faces.",
                       {"faces": len(items), "crops": len(crops)})
    images: list[bytes] = []
    for i, crop in enumerate(crops):
        data = crop.file.read(MAX_CROP_BYTES + 1)
        if len(data) > MAX_CROP_BYTES or not _webp(data):
            raise ApiError(400, "crop_not_valid", f"A crop is a WebP image, up to {MAX_CROP_BYTES // 1024} KB.",
                           {"index": i})
        images.append(data)

    asset = AssetRepository(session).get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if asset.media_type != "video":
        raise ApiError(400, "not_a_video", "Faces with times are a video's; a photo's go to /v1/assets/batch-faces.",
                       {"media_type": asset.media_type})

    dropped = AfterCommit()
    face_ids = FaceRepository(session).submit_faces(
        asset_id=asset_id,
        detection_model=detection_model,
        detection_model_version=detection_model_version,
        faces=[{"bounding_box": normal_box(f.bounding_box),
                "detection_confidence": f.detection_confidence,
                "embedding": [float(x) for x in f.embedding] if f.embedding else None,
                "frame_ms": f.frame_ms,
                "seen_ms": sorted({*f.seen_ms, f.frame_ms})} for f in items],
        embedding_model=embedding_model,
        after=dropped,
    )
    if face_ids is None:  # Find faces was turned off in its library meanwhile: nothing saved
        session.rollback()
        return VideoFacesResponse(face_count=0, face_ids=[])
    lineage_repo.record(session, asset_id, VIDEO_FACES, with_source(made, source_hash or None),
                        outcome="ok" if items else "empty")  # commits
    dropped.run()  # the crops of faces not found again

    tenant_id = getattr(request.state, "tenant_id", None)
    if tenant_id:
        store = get_store()
        for face_id, data in zip(face_ids, images, strict=True):
            key = stored.face_crop_key(tenant_id, asset.library_id, face_id)
            store.write(key, data)
            FaceRepository(session).set_crop_key(face_id, key)
    session.commit()
    LibraryRepository(session).bump_revision(asset.library_id)
    return VideoFacesResponse(face_count=asset.face_count or 0, face_ids=face_ids)  # read again: committed
