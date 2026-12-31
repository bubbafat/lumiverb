"""What a request says and this server doesn't know is refused, never ignored
(ADR-026 decision 6, src/server/api/understood.py): held to every route, so
one added later can't take a field or a parameter and drop it."""

from __future__ import annotations

import re
import typing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import BaseModel

from src.server.api.errors import ApiError
from src.server.api.main import app
from src.server.api.routers.query import parsed_filters
from src.server.models.filter_registry import FilterNotUnderstoodError, parse_f_params

pytestmark = pytest.mark.fast

# The check-in takes what it doesn't know: it's where a computer that scans and its server settle which protocol
# they speak (routers/readers.py).
LENIENT = {"CheckInRequest", "LibrarySaid"}


def _bodies(dependant) -> typing.Iterator:
    for field in dependant.body_params:
        yield field.field_info.annotation
    for inner in dependant.dependencies:
        yield from _bodies(inner)


def _models(annotation, found: set[type[BaseModel]]) -> set[type[BaseModel]]:
    """Every model a body holds, at any depth."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation not in found:
            found.add(annotation)
            for field in annotation.model_fields.values():
                _models(field.annotation, found)
    else:
        for inner in typing.get_args(annotation):
            _models(inner, found)
    return found


def test_every_body_refuses_a_field_it_doesn_t_have():
    found: set[type[BaseModel]] = set()
    for context in iter_route_contexts(app.routes):
        for annotation in _bodies(context.dependant):
            _models(annotation, found)
    assert len(found) > 100
    drops = {m.__name__ for m in found if m.model_config.get("extra") != "forbid"}
    assert drops == LENIENT, "read a body as a RequestModel (src/server/models/request_model.py)"


def test_a_body_a_route_reads_itself_is_held_to_the_same():
    """The ratings' (which tell a colour left out from one taken off), and a chunk's or a phone's file's bytes, are the
    only ones: a route that read another itself would be missed above."""
    from src.server.api.routers import ratings

    reads = {(path.name, how) for path in Path(ratings.__file__).parent.glob("*.py")
             for how in re.findall(r"request\.(body|json|stream|form)\(", path.read_text(encoding="utf-8"))}
    assert reads == {("ratings.py", "body"), ("uploads.py", "stream"), ("phone_backup.py", "stream")}
    for model in (ratings.RatingUpdate, ratings.BatchRatingUpdate):
        assert model.model_config.get("extra") == "forbid"


def test_a_retired_route_says_so_whatever_its_sent():
    """An old app's request to one names things nothing takes any more: it's to be told what replaced the route."""
    routes = {(c.path, *sorted(c.methods or ())): c.endpoint for c in iter_route_contexts(app.routes)}
    marked = {route for route, handler in routes.items() if getattr(handler, "retired", False)}
    says = {route for route, handler in routes.items() if (handler.__doc__ or "").startswith("Retired (410")}
    assert marked == says and len(marked) > 10


@pytest.mark.parametrize(("method", "path"), [("PUT", "/v1/assets/ast_1/rating"), ("POST", "/v1/auth/login")])
def test_a_field_named_body_is_named(client, method, path):
    """However the route reads its body (a rating's reads its own)."""
    from src.server.api.dependencies import get_current_user_id, get_tenant_session

    app.dependency_overrides |= {get_current_user_id: lambda: "usr_1", get_tenant_session: lambda: None}
    try:
        r = client.request(method, path, json={"body": 1})
    finally:
        app.dependency_overrides.clear()
    assert r.json()["error"]["details"] == {"kind": "field", "name": "body"}, r.text


@pytest.fixture
def client(monkeypatch):
    """The app past sign-in: these are about what a request says, not who sends it."""
    from src.server.api import middleware

    monkeypatch.setattr(middleware, "_skip_tenant_middleware", lambda path: True)
    return TestClient(app, raise_server_exceptions=False)


def _refused(r) -> dict:
    assert r.status_code == 400, r.text
    error = r.json()["error"]
    assert error["code"] == "not_understood"
    assert error["details"]["name"] in error["message"]
    return error["details"]


def test_a_field_is_named_with_where_it_is_and_never_its_value(client):
    r = client.post("/v1/auth/login", json={"email": "a@b.c", "password": "s3cret", "code": "123456"})
    assert _refused(r) == {"kind": "field", "name": "code"}
    assert "123456" not in r.text and "s3cret" not in r.text


def test_an_unknown_field_is_said_before_what_else_is_wrong(client):
    assert _refused(client.post("/v1/auth/login", json={"mail": "a@b.c"}))["name"] == "mail"


def test_what_s_wrong_otherwise_is_still_a_422(client):
    r = client.post("/v1/auth/login", json={"email": "a@b.c"})
    assert (r.status_code, r.json()["error"]["code"]) == (422, "invalid_request")


def test_a_parameter_a_route_doesn_t_take_is_named(client):
    assert _refused(client.get("/v1/filters/capabilities?since=2")) == {"kind": "parameter", "name": "since"}


def test_a_public_page_s_requests_all_say_which_page(client):
    assert client.get("/v1/filters/capabilities?public_library_id=lib_1&public_project_id=prj_1").status_code == 200


def test_a_long_name_is_cut(client):
    details = _refused(client.get("/v1/filters/capabilities?" + "x" * 5000 + "=1"))
    assert details["name"] == "x" * 100 + "…"


@pytest.mark.parametrize(("f", "sort", "direction", "says"), [
    (["mood:happy"], "taken_at", "desc", {"kind": "filter", "name": "mood"}),
    (["media:image", "near:here"], "taken_at", "desc", {"kind": "filter_value", "name": "near"}),
    (["path:../etc"], "taken_at", "desc", {"kind": "filter_value", "name": "path"}),
    ([], "loudness", "desc", {"kind": "sort", "name": "loudness"}),
    ([], "taken_at", "sideways", {"kind": "dir", "name": "sideways"}),
])
def test_a_filter_or_sort_there_isn_t_is_refused(f, sort, direction, says):
    with pytest.raises(ApiError) as refused:
        parsed_filters(f, sort=sort, direction=direction)
    assert (refused.value.status_code, refused.value.code, refused.value.details) == (400, "not_understood", says)


def test_words_with_no_colon_are_searched_for_and_a_search_can_hold_one():
    assert [leaf.to_url_value() for leaf in parse_f_params(["beach", "query:at 10:30"]).leaves] == ["beach", "at 10:30"]
    with pytest.raises(FilterNotUnderstoodError):
        parse_f_params(["10:30"])


def test_a_route_s_dependencies_parameters_are_its_own():
    from fastapi import Depends

    from src.server.api import understood
    from src.server.api.errors import api_error_handler

    small = FastAPI(dependencies=[Depends(understood.gate)])
    small.add_exception_handler(ApiError, api_error_handler)

    def page(limit: int = 5) -> int:
        return limit

    @small.get("/things")
    def things(limit: int = Depends(page)) -> int:
        return limit

    client = TestClient(small)
    assert client.get("/things?limit=2").json() == 2
    assert _refused(client.get("/things?limit=2&dry_run=true"))["name"] == "dry_run"
