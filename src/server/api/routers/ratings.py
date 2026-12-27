"""Asset ratings API: per-user favorites, stars, and color labels."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlmodel import Session

from src.server.api.answers import takes
from src.server.api.dependencies import get_current_user_id, get_tenant_session
from src.server.api.library_access import names, seen
from src.server.api.limits import MAX_IDS, MAX_PAGE
from src.server.models.request_model import RequestModel
from src.server.models.tenant import VALID_COLORS
from src.server.repository.assets import AssetRepository
from src.server.repository.libraries import LibraryRepository
from src.server.repository.projects import _SENTINEL
from src.server.repository.ratings import RatingRepository

router = APIRouter(prefix="/v1/assets", tags=["ratings"])


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class RatingUpdate(RequestModel):
    favorite: bool | None = None
    stars: int | None = None
    color: str | None = None

    # Sentinel: distinguish "color not provided" from "color = null (clear)"
    _color_provided: bool = False

    def model_post_init(self, __context: object) -> None:
        # Track whether color was explicitly in the payload
        # (Pydantic sets it to None both for missing and explicit null)
        pass

    @field_validator("stars")
    @classmethod
    def validate_stars(cls, v: int | None) -> int | None:
        if v is not None and (v < 0 or v > 5):
            raise ValueError("stars must be between 0 and 5")
        return v

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: str | None) -> str | None:
        if v is not None and v not in VALID_COLORS:
            raise ValueError(f"color must be one of: {', '.join(sorted(VALID_COLORS))}")
        return v


class BatchRatingUpdate(RequestModel):
    asset_ids: list[str] = Field(min_length=1, max_length=MAX_IDS)
    favorite: bool | None = None
    stars: int | None = None
    color: str | None = None

    _color_provided: bool = False

    @field_validator("stars")
    @classmethod
    def validate_stars(cls, v: int | None) -> int | None:
        if v is not None and (v < 0 or v > 5):
            raise ValueError("stars must be between 0 and 5")
        return v

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: str | None) -> str | None:
        if v is not None and v not in VALID_COLORS:
            raise ValueError(f"color must be one of: {', '.join(sorted(VALID_COLORS))}")
        return v


class RatingLookupRequest(RequestModel):
    asset_ids: list[str] = Field(max_length=MAX_IDS)


class RatingResponse(BaseModel):
    asset_id: str
    favorite: bool
    stars: int
    color: str | None


class BatchRated(BaseModel):
    updated: int


class Rating(BaseModel):
    favorite: bool
    stars: int
    color: str | None


class RatingsFound(BaseModel):
    ratings: dict[str, Rating]  # by asset_id; a clip nobody rated isn't in it


class FavoriteItem(BaseModel):
    asset_id: str
    library_id: str
    library_name: str
    rel_path: str
    file_size: int | None
    file_mtime: str | None
    media_type: str
    width: int | None
    height: int | None
    taken_at: str | None
    status: str
    duration_sec: float | None
    camera_make: str | None
    camera_model: str | None


class FavoritesResponse(BaseModel):
    items: list[FavoriteItem]
    next_cursor: str | None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _refused(e: ValidationError) -> RequestValidationError:
    """As FastAPI says it of a body it reads itself."""
    return RequestValidationError([{**error, "loc": ("body", *error["loc"])} for error in e.errors()])


def _parse_color(body: dict, raw_json: bytes) -> str | object:
    """Determine if color was explicitly provided in the request body."""
    import json
    try:
        parsed = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        return _SENTINEL
    if "color" in parsed:
        return parsed["color"]  # Could be None (explicit null) or a string
    return _SENTINEL


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.put("/{asset_id}/rating", **takes("application/json", RatingUpdate.model_json_schema(), required=False))
async def rate_asset(
    asset_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> RatingResponse:
    """Set or update rating on a single asset."""
    raw_body = await request.body()
    import json
    try:
        body_dict = json.loads(raw_body) if raw_body else {}
    except json.JSONDecodeError:
        body_dict = {}

    try:
        body = RatingUpdate.model_validate(body_dict)
    except ValidationError as e:
        raise _refused(e) from None

    # Verify asset exists and is active
    asset_repo = AssetRepository(session)
    asset = asset_repo.get_by_id(asset_id)
    if asset is None or asset.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Asset not found")

    color_value = _parse_color(body_dict, raw_body)
    rating_repo = RatingRepository(session)
    result = rating_repo.upsert(
        user_id,
        asset_id,
        favorite=body.favorite,
        stars=body.stars,
        color=color_value,
    )

    if result is None:
        return RatingResponse(asset_id=asset_id, favorite=False, stars=0, color=None)
    return RatingResponse(
        asset_id=asset_id,
        favorite=result.favorite,
        stars=result.stars,
        color=result.color,
    )


@router.put("/ratings", **takes("application/json", BatchRatingUpdate.model_json_schema()))
@names(sees=("body.asset_ids",))
async def batch_rate_assets(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> BatchRated:
    """Apply the same rating update to multiple assets."""
    raw_body = await request.body()
    import json
    try:
        body_dict = json.loads(raw_body) if raw_body else {}
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    try:
        body = BatchRatingUpdate.model_validate(body_dict)
    except ValidationError as e:
        raise _refused(e) from None

    # Verify all assets exist and are active
    asset_repo = AssetRepository(session)
    for aid in body.asset_ids:
        asset = asset_repo.get_by_id(aid)
        if asset is None or asset.deleted_at is not None:
            raise HTTPException(status_code=404, detail=f"Asset not found: {aid}")

    color_value = _parse_color(body_dict, raw_body)
    rating_repo = RatingRepository(session)
    updated = rating_repo.batch_upsert(
        user_id,
        body.asset_ids,
        favorite=body.favorite,
        stars=body.stars,
        color=color_value,
    )
    return BatchRated(updated=updated)


@router.post("/ratings/lookup")
@names(sees=("body.asset_ids",))
def lookup_ratings(
    body: RatingLookupRequest,
    session: Annotated[Session, Depends(get_tenant_session)],
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> RatingsFound:
    """Bulk read ratings for a list of assets. Returns map of asset_id → rating."""
    rating_repo = RatingRepository(session)
    ratings = rating_repo.get_for_assets(user_id, body.asset_ids)
    return RatingsFound(ratings={
        aid: Rating(favorite=r.favorite, stars=r.stars, color=r.color) for aid, r in ratings.items()
    })


@router.get("/favorites")
def list_favorites(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    user_id: Annotated[str, Depends(get_current_user_id)],
    after: str | None = None,
    limit: int = Query(default=200, ge=1, le=MAX_PAGE),
) -> FavoritesResponse:
    """List favorited assets across the libraries the caller can see, newest first."""

    rating_repo = RatingRepository(session)
    assets, next_cursor = rating_repo.list_favorites(user_id, after=after, limit=limit,
                                                     within=seen(request, session))

    # Look up library names for grouping
    lib_repo = LibraryRepository(session)
    lib_ids = list({a.library_id for a in assets})
    libs_by_id = {}
    for lid in lib_ids:
        lib = lib_repo.get_by_id(lid)
        if lib:
            libs_by_id[lid] = lib.name

    items = [
        FavoriteItem(
            asset_id=a.asset_id,
            library_id=a.library_id,
            library_name=libs_by_id.get(a.library_id, ""),
            rel_path=a.rel_path,
            file_size=a.file_size,
            file_mtime=a.file_mtime.isoformat() if a.file_mtime else None,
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

    return FavoritesResponse(items=items, next_cursor=next_cursor)
