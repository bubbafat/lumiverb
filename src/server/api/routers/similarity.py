"""Similarity search: find visually similar assets via pgvector."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from src.producers.clip import CLIP_MODEL_ID
from src.server import images
from src.server.api.dependencies import get_tenant_session
from src.server.api.errors import ApiError
from src.server.api.library_access import names, seen
from src.server.api.limits import MAX_IMAGE_B64, MAX_SIMILAR, MAX_SIMILAR_OFFSET
from src.server.api.rate_limit import (
    anonymous_search_limited,
    image_search_limited,
    image_search_limiter,
)
from src.server.models.request_model import RequestModel
from src.server.models.similarity import CameraSpec, DateRange, SimilarityScope
from src.server.repository.assets import AssetEmbeddingRepository, AssetRepository
from src.server.repository.libraries import LibraryRepository
from src.server.tenant_settings import playback_cap

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/similar", tags=["similarity"])

# The longest embedding a client sends (CLIP is 512 or 768; Apple's feature print up to 2048).
MAX_VECTOR = 4096
# A video's scenes compared, at most (spread over it): a long walk-around has hundreds.
MOST_SOURCE_SCENES = 12


def _decode_image(image_b64: str) -> bytes:
    """The image's bytes; 422 invalid_image when it isn't base64."""
    import base64
    import binascii

    try:
        return base64.b64decode(image_b64, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(422, "invalid_image", "image_b64 isn't base64.") from None


def _invalid_image(exc: images.NotAnImageError) -> ApiError:
    """422 invalid_image for an image the server doesn't read (src/server/images.py)."""
    return ApiError(422, "invalid_image", f"image_b64 {exc}.",
                    {"formats": list(images.FORMATS), "max_pixels": images.MAX_PIXELS})


def _looked_in(request: Request, session: Session, library_id: str | None) -> list[str] | None:
    """The libraries a search looks in: the one it names (in sight: library_access.gate), or without one those the
    asker can see. None: every library. A visitor names a public page's, always: `seen` has no limit for one."""
    if getattr(request.state, "is_public_request", False):
        lib = LibraryRepository(session).get_by_id(library_id) if library_id else None
        if lib is None or not lib.is_public:
            raise HTTPException(status_code=404, detail="Not found")
        return [lib.library_id]
    return seen(request, session) if library_id is None else [library_id]


class SimilarHit(BaseModel):
    asset_id: str
    # The library it's in; empty for a visitor.
    library_id: str = ""
    library_name: str = ""
    rel_path: str
    thumbnail_key: str | None
    proxy_key: str | None
    distance: float  # cosine distance, lower = more similar
    media_type: str | None = None
    file_size: int | None = None
    width: int | None = None
    height: int | None = None
    # A video found by its scenes: where the scene most like it starts.
    at_ms: int | None = None


class SimilarityResponse(BaseModel):
    source_asset_id: str
    hits: list[SimilarHit]
    total: int
    embedding_available: bool


class ImageSimilarityRequest(RequestModel):
    library_id: str | None = None  # without one, every library the asker can see
    # base64-encoded JPEG, PNG or WebP, already resized by client; not base64,
    # or not an image the server reads (src/server/images.py), is a 422
    # invalid_image.
    image_b64: str = Field(min_length=1, max_length=MAX_IMAGE_B64)
    model_id: str | None = None  # defaults to "clip"
    model_version: str | None = None  # defaults to server CLIP version
    limit: int = Field(default=20, ge=1, le=MAX_SIMILAR)
    offset: int = Field(default=0, ge=0, le=MAX_SIMILAR_OFFSET)
    # Scope filters — mirrors the GET endpoint's query params as a structured body
    from_ts: float | None = None
    to_ts: float | None = None
    asset_types: list[Literal["image", "video"]] | None = None
    cameras: list[CameraSpec] | None = None


class VectorSimilarityRequest(RequestModel):
    """Search by pre-computed embedding vector (for clients that embed locally).

    When `image_b64` is also supplied, the server runs face detection on
    the image, embeds each face with ArcFace, and fuses the per-face
    identity matches with the scene-vector cosine results via Reciprocal
    Rank Fusion. Without `image_b64` the endpoint behaves exactly as
    before — pure scene similarity. The optional bytes are *additive*,
    not a replacement, so legacy callers keep working unchanged.
    """
    library_id: str | None = None  # without one, every library the asker can see
    vector: list[float] = Field(min_length=1, max_length=MAX_VECTOR)
    model_id: str
    model_version: str
    limit: int = Field(default=20, ge=1, le=MAX_SIMILAR)
    offset: int = Field(default=0, ge=0, le=MAX_SIMILAR_OFFSET)
    from_ts: float | None = None
    to_ts: float | None = None
    asset_types: list[Literal["image", "video"]] | None = None
    cameras: list[CameraSpec] | None = None
    # optional JPEG, PNG or WebP for hybrid identity search; a 422 invalid_image
    # as by image
    image_b64: str | None = Field(default=None, min_length=1, max_length=MAX_IMAGE_B64)


class ImageSimilarityResponse(BaseModel):
    hits: list[SimilarHit]
    total: int


@router.get("", response_model=SimilarityResponse, dependencies=[Depends(anonymous_search_limited)])
@names(sees=("query.asset_id", "query.library_id"))
def find_similar(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    library_id: str | None = Query(
        default=None,
        description="Look in this library alone. Without it, in every library you can see. A visitor must name it.",
    ),
    limit: int = Query(default=20, ge=1, le=MAX_SIMILAR),
    offset: int = Query(default=0, ge=0, le=MAX_SIMILAR_OFFSET),
    model_id: str | None = Query(default=None, description="Embedding model ID. Defaults to 'clip'."),
    model_version: str | None = Query(default=None, description="Embedding model version. Defaults to server CLIP version."),
    from_ts: float | None = Query(default=None, description="Unix timestamp (seconds), inclusive start of capture-time range."),
    to_ts: float | None = Query(default=None, description="Unix timestamp (seconds), inclusive end of capture-time range."),
    asset_types: str | None = Query(
        default=None,
        description="Comma-separated: image, video. Restrict results to these types (by media_type prefix).",
    ),
    camera_make: list[str] | None = Query(
        default=None,
        description="Camera make(s); pair with camera_model by index. OR across pairs.",
    ),
    camera_model: list[str] | None = Query(
        default=None,
        description="Camera model(s); pair with camera_make by index. OR across pairs.",
    ),
    ) -> SimilarityResponse:
    library_ids = _looked_in(request, session, library_id)  # first: a visitor's request is refused before anything
    if from_ts is not None and to_ts is not None and from_ts > to_ts:
        raise HTTPException(
            status_code=422,
            detail="from_ts must be less than or equal to to_ts",
        )
    allowed = {"image", "video"}
    asset_types_list: list[str] | None = None
    if asset_types is not None and asset_types.strip():
        parsed = [s.strip().lower() for s in asset_types.split(",") if s.strip()]
        asset_types_list = [t for t in parsed if t in allowed]
        if not asset_types_list:
            asset_types_list = None

    # Build list of (make, model) pairs from repeated params; OR across pairs
    cameras_list: list[CameraSpec] | None = None
    if camera_make is not None or camera_model is not None:
        makes = camera_make or []
        models = camera_model or []
        if makes or models:
            n = max(len(makes), len(models))
            cameras_list = [
                CameraSpec(
                    make=makes[i] if i < len(makes) else None,
                    model=models[i] if i < len(models) else None,
                )
                for i in range(n)
            ]
            # Drop pairs that are both None
            cameras_list = [c for c in cameras_list if c.make is not None or c.model is not None]
            if not cameras_list:
                cameras_list = None

    scope: SimilarityScope | None = None
    if from_ts is not None or to_ts is not None or asset_types_list is not None or cameras_list is not None:
        scope = SimilarityScope(
            date_range=DateRange(from_ts=from_ts, to_ts=to_ts) if (from_ts is not None or to_ts is not None) else None,
            asset_types=asset_types_list if asset_types_list is not None else "all",
            cameras=cameras_list,
        )

    asset_repo = AssetRepository(session)
    emb_repo = AssetEmbeddingRepository(session)

    # A visitor sees no camera, so a filter mustn't reveal it; nor what of a video the page doesn't play.
    is_visitor = getattr(request.state, "is_public_request", False)
    before_ms = None
    if is_visitor:
        if camera_make or camera_model:
            raise HTTPException(status_code=403, detail="Camera filters aren't available on public pages")
        cap = playback_cap(session, public=True)
        before_ms = None if cap is None else cap * 1000

    source = asset_repo.get_by_id(asset_id)
    # The same words for one in another library: a visitor can't ask whether a private clip exists.
    if source is None or (library_id is not None and source.library_id != library_id):
        raise HTTPException(status_code=404, detail="Asset not found")

    # Fetch top-(limit*3) candidates for re-ranking pool
    K = min(limit * 3, 100)

    if (source.media_type or "").startswith("video"):
        # A video by its scenes' pictures (src/producers/scene_likeness): clips like any of them.
        shown = emb_repo.scene_vectors(asset_id, MOST_SOURCE_SCENES, before_ms)
        if shown is None:
            return SimilarityResponse(source_asset_id=asset_id, hits=[], total=0, embedding_available=False)
        resolved_model_id, (resolved_model_version, vectors) = CLIP_MODEL_ID, shown
    else:
        # Auto-detect embedding model from source asset when not specified
        if model_id and model_version:
            source_emb = emb_repo.get(asset_id, model_id, model_version)
        elif model_id:
            # model_id given but no version — find any embedding with that model
            source_emb = emb_repo.get_any(asset_id)
            if source_emb and source_emb.model_id != model_id:
                source_emb = None
        else:
            # No model specified — use whatever embedding the asset has
            source_emb = emb_repo.get_any(asset_id)

        if source_emb is None:
            return SimilarityResponse(
                source_asset_id=asset_id,
                hits=[],
                total=0,
                embedding_available=False,
            )
        resolved_model_id = source_emb.model_id
        resolved_model_version = source_emb.model_version
        vectors = [[float(x) for x in source_emb.embedding_vector]]

    # Photos by their vectors, videos by their scenes' (find_alike).
    alike = emb_repo.find_alike(
        library_ids=library_ids,
        model_id=resolved_model_id,
        model_version=resolved_model_version,
        vectors=vectors,
        limit=K,
        exclude_asset_id=asset_id,
        scope=scope,
        before_ms=before_ms,
    )
    scores: dict[str, float] = {a.asset_id: a.distance for a in alike}
    moments = {a.asset_id: a.at_ms for a in alike}

    # Person-based rerank: boost candidates that share a named person with source. Not for a visitor: who's in a
    # photo isn't on a public page.
    if scores and not is_visitor:
        from src.server.repository.faces import FaceRepository

        faces = FaceRepository(session)
        if source_pids := faces.people_in(asset_id):
            for aid in faces.clips_with(list(scores.keys()), list(source_pids)):
                if aid in scores:
                    scores[aid] *= 0.85  # lower distance = more similar

    # Sort by score ascending (lower = more similar), apply offset/limit
    ranked = sorted(scores.items(), key=lambda x: x[1])[offset : offset + limit]

    if not ranked:
        return SimilarityResponse(
            source_asset_id=asset_id, hits=[], total=0, embedding_available=True
        )

    hits = _hits(session, ranked, moments)
    if is_visitor:
        # A visitor sees no paths or storage keys (as on a public project's page), nor which library.
        hits = [h.model_copy(update={"rel_path": "", "thumbnail_key": None, "proxy_key": None, "file_size": None,
                                     "library_id": "", "library_name": ""})
                for h in hits]

    return SimilarityResponse(
        source_asset_id=asset_id,
        hits=hits,
        total=len(hits),
        embedding_available=True,
    )


def _hits(session: Session, ranked: list[tuple[str, float]], moments: dict[str, int | None]) -> list[SimilarHit]:
    """The clips found, in their order, each with its distance and its library."""
    assets = {a.asset_id: a for a in AssetRepository(session).get_by_ids([aid for aid, _ in ranked])}
    libraries = LibraryRepository(session)
    library_names = {lid: lib.name for lid in {a.library_id for a in assets.values()}
                     if (lib := libraries.get_by_id(lid)) is not None}
    return [
        SimilarHit(
            asset_id=asset.asset_id,
            library_id=asset.library_id,
            library_name=library_names.get(asset.library_id, ""),
            rel_path=asset.rel_path,
            thumbnail_key=asset.thumbnail_key,
            proxy_key=asset.proxy_key,
            distance=distance,
            media_type=asset.media_type,
            file_size=asset.file_size,
            width=asset.width,
            height=asset.height,
            at_ms=moments.get(asset_id),
        )
        for asset_id, distance in ranked
        if (asset := assets.get(asset_id)) is not None
    ]


@router.post("/search-by-image", response_model=ImageSimilarityResponse, dependencies=[Depends(image_search_limited)])
@names(sees=("body.library_id",))
def search_by_image(
    body: ImageSimilarityRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> ImageSimilarityResponse:
    """Clips like a picture: the server embeds it with CLIP, and looks for
    faces in it too, fusing the clips with those people in (as by vector
    with the picture). A picture with no faces, or a face path that fails,
    is searched by its look alone. Without a library, in every library the
    asker can see."""
    from src.server.embeddings.clip_provider import MODEL_VERSION as CLIP_VERSION
    from src.server.embeddings.clip_provider import CLIPEmbeddingProvider

    resolved_model_id = body.model_id or "clip"
    resolved_model_version = body.model_version or CLIP_VERSION

    # Validate timestamps
    if body.from_ts is not None and body.to_ts is not None and body.from_ts > body.to_ts:
        raise HTTPException(status_code=422, detail="from_ts must be <= to_ts")

    # Decode image and embed server-side (only works for models the server has)
    if resolved_model_id != "clip":
        raise HTTPException(
            status_code=422,
            detail=f"Server can only embed with model 'clip'. Use /search-by-vector for '{resolved_model_id}'.",
        )

    library_ids = _looked_in(request, session, body.library_id)
    if library_ids == []:  # the asker sees none: the picture isn't looked at
        return ImageSimilarityResponse(hits=[], total=0)
    image_bytes = _decode_image(body.image_b64)
    try:
        pil_image = images.rgb(image_bytes)
    except images.NotAnImageError as exc:
        raise _invalid_image(exc) from None
    try:
        provider = CLIPEmbeddingProvider()
        vector = provider.embed_image(pil_image)
    finally:
        pil_image.close()

    return _search_by_vector(
        session, library_ids, vector, resolved_model_id, resolved_model_version,
        body.limit, body.offset, body.from_ts, body.to_ts, body.asset_types, body.cameras,
        image_bytes=image_bytes,
    )


@router.post("/search-by-vector", response_model=ImageSimilarityResponse)
@names(sees=("body.library_id",))
def search_by_vector(
    body: VectorSimilarityRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> ImageSimilarityResponse:
    """Search by pre-computed embedding vector. For clients that embed
    locally (e.g. Apple Vision feature prints, on-device CLIP).

    When `image_b64` is also supplied, the server runs face detection
    on the image, embeds each face, and fuses the identity matches with
    the scene cosine results via RRF — turning a scene-only search into
    a hybrid that surfaces "looks like this place" *and* "contains this
    person" candidates in one ranked list. Without a library, it looks in
    every library the asker can see.
    """
    if body.from_ts is not None and body.to_ts is not None and body.from_ts > body.to_ts:
        raise HTTPException(status_code=422, detail="from_ts must be <= to_ts")

    library_ids = _looked_in(request, session, body.library_id)
    if library_ids == []:
        return ImageSimilarityResponse(hits=[], total=0)
    image_bytes = None
    if body.image_b64 is not None:
        # The face model looks at the picture, as a search by picture's does: it counts as one (rate_limit).
        image_search_limiter.check(request)
        image_bytes = _decode_image(body.image_b64)
        try:  # refused here, as by image, rather than skipped by the face path
            images.opened(image_bytes).close()
        except images.NotAnImageError as exc:
            raise _invalid_image(exc) from None

    return _search_by_vector(
        session, library_ids, body.vector, body.model_id, body.model_version,
        body.limit, body.offset, body.from_ts, body.to_ts, body.asset_types, body.cameras,
        image_bytes=image_bytes,
    )


# ---------------------------------------------------------------------------
# Reciprocal Rank Fusion
# ---------------------------------------------------------------------------

# RRF constant — Cormack et al. 2009 used k=60 in the original paper and
# it remains the standard default. Lower k weights top results more
# aggressively; higher k flattens the curve.
RRF_K = 60


def _rrf_fuse(
    *ranked_lists: list[tuple[str, float]],
    k: int = RRF_K,
) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion. Each input is an `(asset_id, distance)`
    list sorted by distance ascending. Returns a unified ranking sorted
    by RRF score descending — assets that show up high in *any* list
    rank well, assets that show up high in *multiple* lists dominate.

    Distances are intentionally ignored: RRF operates on ranks only,
    which dodges the calibration trap of comparing CLIP cosine to
    ArcFace cosine (different distributions, different magnitudes).
    The returned floats are RRF scores (not distances) — higher = more
    relevant. The caller must sort/slice on `score DESC`, not ASC.
    """
    rrf_scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, (asset_id, _dist) in enumerate(ranked):
            rrf_scores[asset_id] = rrf_scores.get(asset_id, 0.0) + 1.0 / (k + rank + 1)
    return sorted(rrf_scores.items(), key=lambda kv: kv[1], reverse=True)


def _search_by_vector(
    session: Session,
    library_ids: list[str] | None,
    vector: list[float],
    model_id: str,
    model_version: str,
    limit: int,
    offset: int,
    from_ts: float | None,
    to_ts: float | None,
    asset_types: list[str] | None,
    cameras: list[CameraSpec] | None,
    image_bytes: bytes | None = None,
) -> ImageSimilarityResponse:
    scope: SimilarityScope | None = None
    date_range = (
        DateRange(from_ts=from_ts, to_ts=to_ts)
        if (from_ts is not None or to_ts is not None)
        else None
    )
    at = asset_types if asset_types else "all"
    if date_range is not None or cameras is not None or asset_types is not None:
        scope = SimilarityScope(
            date_range=date_range,
            asset_types=at,
            cameras=cameras,
        )

    emb_repo = AssetEmbeddingRepository(session)

    # Pull a wider candidate set for the scene path when we're going
    # to fuse — RRF needs enough headroom on both lists for the
    # reciprocal-rank math to do its job. Without bytes the old
    # behavior is preserved exactly.
    scene_pool_size = max(limit * 5, 100) if image_bytes else limit
    scene_offset = 0 if image_bytes else offset

    # Photos by their vectors, videos by their scenes' (find_alike).
    alike = emb_repo.find_alike(
        library_ids=library_ids,
        model_id=model_id,
        model_version=model_version,
        vectors=[vector],
        limit=scene_pool_size + scene_offset,
        scope=scope,
    )[scene_offset:]
    scene_candidates = [(a.asset_id, a.distance) for a in alike]
    moments = {a.asset_id: a.at_ms for a in alike}

    # ── Identity path: only runs when the client uploaded image bytes ──
    # We could surface face errors to the caller, but the failure mode
    # we care about — InsightFace not installed, model download failing
    # mid-query, no faces detected — should all degrade gracefully to
    # scene-only ranking, not break the search outright.
    face_candidates: list[tuple[str, float]] = []
    if image_bytes:
        from src.server.repository.model_licenses import LicenseNotAcceptedError

        try:
            from src.server.faces.server_face_provider import detect_faces_in_image
            from src.server.repository.faces import FaceRepository

            detections = detect_faces_in_image(image_bytes)
            face_repo = FaceRepository(session)

            # Per-face vector search → aggregate per asset (best face
            # match wins, since FaceRepository.find_similar_by_vector
            # already collapses to one row per asset).
            per_asset_best: dict[str, float] = {}
            for det in detections:
                hits = face_repo.find_similar_by_vector(
                    library_ids=library_ids,
                    vector=det.embedding,
                    limit=scene_pool_size,
                    scope=scope,
                )
                for aid, dist in hits:
                    if aid not in per_asset_best or dist < per_asset_best[aid]:
                        per_asset_best[aid] = dist

            face_candidates = sorted(per_asset_best.items(), key=lambda kv: kv[1])
            logger.debug(  # every similar-photos request
                "hybrid similarity: %d faces detected, %d face-candidate assets",
                len(detections), len(face_candidates),
            )
        except LicenseNotAcceptedError:  # by looks alone until a server admin accepts the face model's (Settings → AI)
            face_candidates = []
        except Exception as exc:
            logger.warning("hybrid similarity face path failed, falling back to scene-only: %s", exc)
            face_candidates = []

    # ── Fuse and slice ─────────────────────────────────────────────────
    if face_candidates:
        fused = _rrf_fuse(scene_candidates, face_candidates)
        # `fused` is (asset_id, rrf_score) — score is *higher = better*,
        # opposite of distance. Slice the requested page off the top.
        page = fused[offset : offset + limit]
        # Re-attach a representative distance for the response. We use
        # the scene cosine when present (most callers visualize the
        # field), falling back to the face distance otherwise. RRF
        # itself is not a distance and shouldn't be exposed as one.
        scene_dist = {aid: d for aid, d in scene_candidates}
        face_dist = {aid: d for aid, d in face_candidates}

        def _representative_distance(aid: str) -> float:
            if aid in scene_dist:
                return scene_dist[aid]
            return face_dist.get(aid, 1.0)

        ranked = [(aid, _representative_distance(aid)) for aid, _score in page]
    else:
        ranked = scene_candidates[: limit]  # already offset-applied above when no fusion

    hits = _hits(session, ranked, moments)
    return ImageSimilarityResponse(hits=hits, total=len(hits))

