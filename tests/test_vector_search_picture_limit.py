"""A search by vector with a picture counts against the picture rate limit, as a search by picture does: the
face model looks at the picture either way (rate_limit.image_search_limiter). Without one, nothing is counted.
The route is called as FastAPI would, with the search itself stood in for, so no database is needed."""
from __future__ import annotations

import base64
import io

import pytest
from fastapi import HTTPException
from PIL import Image
from starlette.requests import Request

pytestmark = pytest.mark.fast


def _request(address: str = "203.0.113.7") -> Request:
    return Request({"type": "http", "method": "POST", "path": "/v1/similar/search-by-vector", "headers": [],
                    "client": (address, 40000)})


def _jpeg_b64() -> str:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (90, 120, 200)).save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


def _body(*, picture: bool):
    from src.server.api.routers.similarity import VectorSimilarityRequest

    return VectorSimilarityRequest(library_id="lib_1", vector=[0.1, 0.2, 0.3, 0.4], model_id="apple_vision",
                                   model_version="feature_print_v1", image_b64=_jpeg_b64() if picture else None)


@pytest.fixture
def searched(monkeypatch) -> list:
    """Two pictures a minute per address; what each search was given, in place of searching."""
    from src.server.api import rate_limit
    from src.server.api.routers import similarity

    monkeypatch.setattr(rate_limit.image_search_limiter, "max_requests", 2)
    monkeypatch.setattr(rate_limit.image_search_limiter, "_hits", {})
    given: list = []
    monkeypatch.setattr(similarity, "_search_by_vector", lambda *args, **kw: given.append(kw["image_bytes"]) or "found")
    return given


def test_a_vector_search_with_a_picture_counts_as_a_search_by_picture(searched) -> None:
    from src.server.api.routers.similarity import search_by_vector

    request = _request()
    assert [search_by_vector(_body(picture=True), request, session=None) for _ in range(2)] == ["found", "found"]
    with pytest.raises(HTTPException) as refused:
        search_by_vector(_body(picture=True), request, session=None)
    assert refused.value.status_code == 429
    assert len(searched) == 2, "the third picture wasn't looked at"


def test_a_vector_search_without_a_picture_counts_nothing(searched) -> None:
    from src.server.api import rate_limit
    from src.server.api.routers.similarity import search_by_vector

    assert [search_by_vector(_body(picture=False), _request(), session=None) for _ in range(3)] == ["found"] * 3
    assert searched == [None, None, None]
    assert not rate_limit.image_search_limiter._hits


def test_both_ways_of_searching_by_picture_share_one_count_per_address(searched) -> None:
    from src.server.api import rate_limit
    from src.server.api.routers.similarity import search_by_vector

    rate_limit.image_search_limited(_request())  # two by picture (the other route's dependency)
    rate_limit.image_search_limited(_request())
    with pytest.raises(HTTPException) as refused:
        search_by_vector(_body(picture=True), _request(), session=None)
    assert refused.value.status_code == 429
    assert search_by_vector(_body(picture=True), _request("198.51.100.4"), session=None) == "found", \
        "another address has its own count"
