"""Filter capabilities endpoint — returns the list of known filter types."""

from fastapi import APIRouter
from pydantic import BaseModel

from src.server.models.filter_registry import capabilities

router = APIRouter(prefix="/v1/filters", tags=["filters"])


class FilterCapability(BaseModel):
    prefix: str
    label: str
    value_kind: str
    # Said only of those that are, or have them.
    faceted: bool = False
    enum_values: list[str] | None = None


class FilterCapabilities(BaseModel):
    filters: list[FilterCapability]


@router.get("/capabilities", response_model=FilterCapabilities, response_model_exclude_unset=True)
def get_filter_capabilities() -> dict:
    """Return all known filter types with their prefix, label, and value kind.

    Clients use this to render filter UI generically — no client-side knowledge
    of individual filter types is needed.
    """
    return {"filters": capabilities()}
