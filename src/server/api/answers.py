"""Parts of answers more than one route gives, and what a route that reads its body itself takes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, model_validator


def takes(kind: str, schema: dict[str, Any], required: bool = True) -> dict[str, Any]:
    """For the decorator of a route that reads its body itself: what it takes, in the API's description (which knows
    only what FastAPI reads)."""
    return {"openapi_extra": {"requestBody": {"required": required, "content": {kind: {"schema": schema}}}}}


class Done(BaseModel):
    ok: bool = True


def normal_box(bb: dict[str, float]) -> dict[str, float]:
    """A face's box as {x, y, w, h}: its top-left corner and size, fractions
    of the picture (0.0 to 1.0).

    Takes that, as the faces producer sends it (InsightFace), or two corners,
    {x1, y1, x2, y2}, as the macOS app sent it (Apple Vision).
    """
    if "x" in bb:
        return bb
    return {
        "x": bb["x1"],
        "y": bb["y1"],
        "w": bb["x2"] - bb["x1"],
        "h": bb["y2"] - bb["y1"],
    }


class FaceBox(BaseModel):
    """Where a face is in its picture: normal_box's, whichever way it was kept."""

    x: float
    y: float
    w: float
    h: float

    @model_validator(mode="before")
    @classmethod
    def _corners(cls, box: Any) -> Any:
        return normal_box(box) if isinstance(box, dict) and "x1" in box else box


class License(BaseModel):
    text: str  # "CC BY 4.0"
    url: str


class Credit(BaseModel):
    """Who to credit for what a plug-in finds, and its license when it names one."""

    text: str
    url: str | None = None
    license: License | None = None
