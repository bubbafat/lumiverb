"""The check that a change doesn't break an app that's out (scripts/api_check.py, ADR-026 decision 8): what it calls
a break and what it doesn't, on a small API of its own; what's kept, here and on main; the tool it fetches; and that
Lumiverb's API describes what it takes and answers, since what isn't described can't be compared."""

from __future__ import annotations

import copy
import datetime as dt
import importlib.util
import inspect
import io
import json
import os
import re
import subprocess
import sys
import tarfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from fastapi import FastAPI, Query, Response
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel

from src.server.api.downloads import sends
from src.server.api.errors import retired
from src.server.api.versions import API, OLDEST_API
from src.server.models.request_model import RequestModel

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("api_check", REPO / "scripts" / "api_check.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["api_check"] = module
    spec.loader.exec_module(module)
    return module


api_check = _load()


@pytest.fixture(scope="module")
def tool() -> Path:
    """oasdiff, where the check has fetched it: a test fetches nothing itself. GitHub's run of the check comes first."""
    path = api_check.kept_tool()
    if not path.exists():
        assert not os.environ.get("GITHUB_ACTIONS"), "run scripts/api_check.py first"
        pytest.skip("oasdiff isn't here yet: python scripts/api_check.py fetches it")
    return path


# ---------------------------------------------------------------------------
# A small API
# ---------------------------------------------------------------------------

class Owner(BaseModel):
    title: str  # a field called what a schema's own title is
    since: int


class Thing(BaseModel):
    thing_id: str
    size: int
    kind: Literal["photo", "video"]
    owner: Owner | None
    count: int = 0


class Things(BaseModel):
    items: list[Thing]


class NewThing(RequestModel):
    name: str
    note: str | None = None


def _small() -> dict[str, Any]:
    app = FastAPI()

    @app.get("/v1/things")
    def things(limit: int = Query(default=50, le=500), kind: str | None = None) -> Things: ...

    @app.post("/v1/things")
    def new(body: NewThing) -> Thing: ...

    @app.delete("/v1/things/{thing_id}", status_code=204)
    def gone(thing_id: str) -> Response: ...

    @app.get("/v1/things/{thing_id}/picture", **sends("image/webp"))
    def picture(thing_id: str) -> Response: ...

    @app.get("/v1/old", status_code=410)
    @retired
    def old() -> None: ...

    @app.get("/health")
    def health() -> None: ...

    return api_check.trimmed(app.openapi(), 1, {
        "out": None, "sorts": ["size", "taken_at"],
        "filters": {"camera": {"saved_as": "camera_make", "kind": "text", "values": None},
                    "media": {"saved_as": "media", "kind": "enum", "values": ["photo", "video"]}},
    })


SMALL = _small()
Change = Callable[[dict[str, Any]], object]


def _schemas(api: dict[str, Any]) -> dict[str, Any]:
    return api["components"]["schemas"]


def _field(schema: str, name: str, value: dict[str, Any]) -> Change:
    return lambda api: _schemas(api)[schema]["properties"].update({name: value})


def _no_field(schema: str, name: str) -> Change:
    def change(api: dict[str, Any]) -> None:
        del _schemas(api)[schema]["properties"][name]
        if name in _schemas(api)[schema]["required"]:
            _schemas(api)[schema]["required"].remove(name)
    return change


def _parameter(name: str, **changed: Any) -> Change:
    def change(api: dict[str, Any]) -> None:
        [found] = [p for p in api["paths"]["/v1/things"]["get"]["parameters"] if p["name"] == name]
        found["schema"].update(changed)
    return change


def _more_parameters(*, required: bool) -> Change:
    return lambda api: api["paths"]["/v1/things"]["get"]["parameters"].append(
        {"name": "new", "in": "query", "required": required, "schema": {"type": "string"}})


def _renamed(old: str, new: str) -> Change:
    def change(api: dict[str, Any]) -> None:
        renamed = json.loads(json.dumps(api).replace(f'/schemas/{old}"', f'/schemas/{new}"'))
        _schemas(renamed)[new] = _schemas(renamed).pop(old)
        api.update(renamed)
    return change


NULL = {"type": "null"}
BREAKS: dict[str, Change] = {
    "a route removed": lambda api: api["paths"].pop("/v1/things/{thing_id}"),
    "a method removed": lambda api: api["paths"]["/v1/things"].pop("post"),
    "a parameter removed": lambda api: api["paths"]["/v1/things"]["get"]["parameters"].pop(),
    "a parameter that must be sent": _more_parameters(required=True),
    "a parameter's other default": _parameter("limit", default=20),
    "a parameter's lower most": _parameter("limit", maximum=100),
    "a request field removed": _no_field("NewThing", "note"),
    "a request field that must be sent": lambda api: _schemas(api)["NewThing"]["required"].append("note"),
    "a new request field that must be sent": lambda api: (
        _field("NewThing", "why", {"type": "string"})(api), _schemas(api)["NewThing"]["required"].append("why")),
    "a request field that can't be null": _field("NewThing", "note", {"type": "string"}),
    "an answer's field removed": _no_field("Thing", "size"),
    "an answer's field with a default removed": _no_field("Thing", "count"),
    "a field removed inside one that can be null": _no_field("Owner", "title"),
    "an answer's field of another type": _field("Thing", "size", {"type": "string"}),
    "an answer's field that can be null": _field("Thing", "size", {"anyOf": [{"type": "integer"}, NULL]}),
    "an answer's field that can be missing": lambda api: _schemas(api)["Thing"]["required"].remove("size"),
    "an answer that's another": lambda api: _schemas(api).update(Things=_schemas(api)["Owner"]),
    "a success of another code": lambda api: api["paths"]["/v1/things/{thing_id}"]["delete"].update(
        responses={"200": {"description": "200"}}),
    "a picture of another kind": lambda api: api["paths"]["/v1/things/{thing_id}/picture"]["get"]["responses"]["200"]
        .update(content={"image/avif": {"schema": {"type": "string", "format": "binary"}}}),
    "a filter removed": lambda api: api["x-lumiverb"]["filters"].pop("camera"),
    "a filter's value removed": lambda api: api["x-lumiverb"]["filters"]["media"]["values"].pop(),
    "a filter that took anything takes a few now": lambda api: api["x-lumiverb"]["filters"]["camera"].update(
        values=["canon"]),
    "a filter that takes something else": lambda api: api["x-lumiverb"]["filters"]["camera"].update(kind="date"),
    "a filter of another name in a saved search": lambda api: api["x-lumiverb"]["filters"]["camera"].update(
        saved_as="make"),
    "a sort removed": lambda api: api["x-lumiverb"]["sorts"].pop(),
}
FITS: dict[str, Change] = {
    "nothing": lambda api: None,
    "a new route": lambda api: api["paths"].update({"/v1/more": copy.deepcopy(api["paths"]["/v1/things"])}),
    "a new parameter": _more_parameters(required=False),
    "a parameter's higher most": _parameter("limit", maximum=1000),
    "a new request field": _field("NewThing", "why", {"anyOf": [{"type": "string"}, NULL]}),
    "a new field in an answer": _field("Thing", "new", {"type": "string"}),
    "a new value in an answer": lambda api: _schemas(api)["Thing"]["properties"]["kind"]["enum"].append("audio"),
    "an answer's field never null now": _field("Thing", "owner", {"$ref": "#/components/schemas/Owner"}),
    "a class renamed": _renamed("Thing", "Item"),
    "a class renamed, of a field that can be null": _renamed("Owner", "Person"),
    "a new filter": lambda api: api["x-lumiverb"]["filters"].update(
        lens={"saved_as": "lens", "kind": "text", "values": None}),
    "a filter that takes any value now": lambda api: api["x-lumiverb"]["filters"]["media"].update(values=None),
    "a new sort": lambda api: api["x-lumiverb"]["sorts"].append("rating"),
}


def _changed(change: Change) -> dict[str, Any]:
    api = copy.deepcopy(SMALL)
    change(api)
    return api


@pytest.mark.parametrize("change", BREAKS.values(), ids=BREAKS)
def test_breaks(change, tool):
    assert api_check.broken(SMALL, _changed(change), tool)


@pytest.mark.parametrize("change", FITS.values(), ids=FITS)
def test_fits(change, tool):
    assert api_check.broken(SMALL, _changed(change), tool) == []


def test_each_change_of_one_filter_is_told():
    now = _changed(lambda api: api["x-lumiverb"]["filters"]["camera"].update(saved_as="make", kind="enum", values=["a"]))
    assert len(api_check.names_gone(SMALL, now)) == 3


def test_what_an_app_relies_on_is_kept_and_nothing_else():
    assert set(SMALL["paths"]) == {"/v1/things", "/v1/things/{thing_id}", "/v1/things/{thing_id}/picture"}
    assert set(_schemas(SMALL)["Owner"]["properties"]) == {"title", "since"}  # a field, not the schema's own title
    assert "title" not in _schemas(SMALL)["Owner"]


def test_whats_marked_deprecated_first_still_cant_go():
    """oasdiff lets it: an app that's out still uses it."""
    operation = {"deprecated": True, "responses": {"200": {}},
                 "parameters": [{"name": "a", "in": "query", "schema": {"type": "string", "deprecated": True}}]}
    assert "deprecated" not in json.dumps(api_check._operation(operation))


# ---------------------------------------------------------------------------
# What's kept
# ---------------------------------------------------------------------------

def _as(api: dict[str, Any], number: int = 1, out: str | None = None) -> dict[str, Any]:
    api = copy.deepcopy(api)
    api["info"]["version"] = str(number)
    api["x-lumiverb"]["out"] = out
    return api


GONE, MORE = _changed(BREAKS["a route removed"]), _changed(FITS["a new route"])
OUT = "2027-02-01"


def _check(now, here, main, tool, breaks="", mains_breaks="", oldest=1):
    return api_check.check(now, here, main, breaks, mains_breaks, oldest, tool)


def test_a_pull_request_cant_change_what_its_compared_with(tool):
    found = _check(GONE, {1: GONE}, {1: SMALL}, tool)
    assert [b.where for b in found.breaks] == ["DELETE /v1/things/{thing_id}"]


def test_a_break_written_down_with_why_is_told_and_lets_it_through(tool):
    [broke] = _check(GONE, {1: GONE}, {1: SMALL}, tool).breaks
    found = _check(GONE, {1: GONE}, {1: SMALL}, tool, breaks=f"- 2026-12-26 {broke} — nobody uses it\n")
    assert found == ([], [broke], [])
    for not_why in (f"{broke}", f"- 2026-12-26 {broke}", f"- 2026-12-26 {broke} — ", f"<!-- - 2026-12-26 {broke} — x -->"):
        assert _check(GONE, {1: GONE}, {1: SMALL}, tool, breaks=not_why).breaks == [broke]


def test_what_was_written_down_once_isnt_free_to_go_again(tool):
    """A route taken away, and back since: its old line is main's by now, and says nothing of this change."""
    [broke] = _check(GONE, {1: GONE}, {1: SMALL}, tool).breaks
    line = f"- 2026-12-26 {broke} — nobody uses it\n"
    assert _check(GONE, {1: GONE}, {1: SMALL}, tool, breaks=line, mains_breaks=line).breaks == [broke]
    # But an app that was out by then stays broken by it, change after change.
    for out, breaks in (("2026-12-01", []), ("2027-02-01", [broke])):
        kept = _as(SMALL, out=out)
        found = _check(_as(GONE, 2), {1: kept, 2: _as(GONE, 2)}, {1: kept}, tool, breaks=line, mains_breaks=line)
        assert found.breaks == breaks


def test_an_app_thats_out_keeps_what_it_relies_on(tool):
    out = _as(SMALL, out=OUT)
    assert _check(SMALL, {1: out}, {1: out}, tool) == ([], [], [])
    for here in ({}, {1: SMALL}, {1: _as(MORE, out=OUT)}):
        assert "docs/api/1.json was changed" in _check(SMALL, here, {1: out}, tool).wrong[0]
    # It's compared with whatever number the API has reached.
    assert _check(_as(GONE, 3), {1: out, 3: _as(GONE, 3)}, {1: out}, tool).breaks


def test_turning_an_app_away_is_a_break_while_someone_has_it(tool):
    now, out = _as(GONE, 2), _as(SMALL, out=OUT)
    assert _check(now, {1: out, 2: now}, {1: out}, tool, oldest=2).breaks == [
        ("apps", "an app written for 1 is turned away")]
    assert _check(now, {2: now}, {1: SMALL}, tool, oldest=2) == ([], [], [])  # nobody has it


def test_what_the_api_gains_is_kept_too(tool):
    """Or the next app would rely on something nothing holds."""
    assert "run keep" in _check(MORE, {1: SMALL}, {1: SMALL}, tool).wrong[0]
    out = _as(SMALL, out=OUT)
    assert "raise API" in _check(MORE, {1: out}, {1: out}, tool).wrong[0]
    assert _check(_as(MORE, 2), {1: out, 2: _as(MORE, 2)}, {1: out}, tool) == ([], [], [])
    for renamed in ("a class renamed", "a class renamed, of a field that can be null"):
        assert _check(_changed(FITS[renamed]), {1: out}, {1: out}, tool) == ([], [], [])  # nothing an app would see


@pytest.fixture
def repo(tmp_path, monkeypatch, tool) -> Path:
    """A checkout with the small API kept on main, and the API as a change has it."""
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    kept = tmp_path / "docs" / "api"
    kept.mkdir(parents=True)
    (kept / "1.json").write_text(json.dumps(SMALL))
    (kept / "breaks.md").write_text("# Breaks on purpose\n\n")
    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "main")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setattr(api_check, "REPO", tmp_path)
    monkeypatch.setattr(api_check, "the_tool", lambda: tool)
    return tmp_path


def _now(monkeypatch, api: dict[str, Any]) -> None:
    monkeypatch.setattr(api_check, "describe", lambda: copy.deepcopy(api))


def test_a_break_is_refused_until_its_said_why(repo, monkeypatch, capsys):
    _now(monkeypatch, SMALL)
    assert api_check.main([]) == 0
    _now(monkeypatch, GONE)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert api_check.main([]) == 1
    assert "::error title=API::`DELETE /v1/things/{thing_id}`" in capsys.readouterr().out
    assert api_check.main(["keep"]) == 1
    with pytest.raises(SystemExit):
        api_check.main(["keep", "--because", " "])
    assert json.loads((repo / "docs/api/1.json").read_text()) == SMALL  # nothing kept

    assert api_check.main(["keep", "--because", "it never\nworked — ask anyone"]) == 0
    [line] = [x for x in (repo / "docs/api/breaks.md").read_text().splitlines() if x.startswith("- ")]
    assert line.startswith(f"- {dt.date.today().isoformat()} `DELETE /v1/things") and line.endswith("— it never worked — ask anyone")
    capsys.readouterr()
    assert api_check.main([]) == 0
    assert "::warning title=API::" in capsys.readouterr().out  # said on the pull request all the same


def test_an_app_goes_out_and_the_api_goes_on(repo, monkeypatch):
    _now(monkeypatch, SMALL)
    assert api_check.main(["keep", "--out", OUT]) == 0
    subprocess.run("git add . && git -c user.name=t -c user.email=t@example.test commit -qm out && "
                   "git update-ref refs/remotes/origin/main HEAD", shell=True, cwd=repo, check=True)
    assert api_check.main([]) == 0
    went_out = (repo / "docs/api/1.json").read_text()
    assert api_check.main(["keep"]) == 0  # nothing to keep
    assert api_check.main(["keep", "--out", "2027-03-01"]) == 1
    _now(monkeypatch, MORE)
    assert api_check.main(["keep"]) == 1  # still 1: what that app relies on isn't written over
    assert (repo / "docs/api/1.json").read_text() == went_out
    for number in (2, 3):
        _now(monkeypatch, _as(MORE, number))
        assert api_check.main(["keep"]) == 0
        assert api_check.main([]) == 0
        assert sorted(f.stem for f in (repo / "docs/api").glob("*.json")) == ["1", str(number)]
    assert json.loads((repo / "docs/api/1.json").read_text())["x-lumiverb"]["out"] == OUT


def test_not_being_able_to_check_isnt_passing(repo, monkeypatch, capsys):
    _now(monkeypatch, SMALL)
    assert api_check.main(["--against", "nowhere"]) == 2
    monkeypatch.setattr(api_check, "the_tool", lambda: Path("/usr/bin/false"))
    assert api_check.main([]) == 2
    assert "Couldn't check" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# The tool
# ---------------------------------------------------------------------------

def test_a_download_that_isnt_the_one_named_is_never_kept(tmp_path):
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        entry = tarfile.TarInfo("oasdiff")
        entry.size = 5
        tar.addfile(entry, io.BytesIO(b"hello"))
    data = packed.getvalue()
    with pytest.raises(api_check.CheckError, match="isn't oasdiff"):
        api_check.unpack(data, "0" * 64, tmp_path / "cache")
    assert not (tmp_path / "cache").exists()
    api_check.unpack(data, api_check.hashlib.sha256(data).hexdigest(), tmp_path / "cache")
    kept = tmp_path / "cache" / "oasdiff"
    assert kept.read_bytes() == b"hello" and os.access(kept, os.X_OK)
    assert [f.name for f in kept.parent.iterdir()] == ["oasdiff"]


def test_every_computer_lumiverb_runs_on_has_its_tool():
    assert {system for system, _ in api_check.FILES} == {"Darwin", "Linux"}
    assert {machine for system, machine in api_check.FILES if system == "Linux"} == {"x86_64", "aarch64"}
    assert all(len(sha256) == 64 for _, sha256 in api_check.FILES.values())


# ---------------------------------------------------------------------------
# Lumiverb's own API
# ---------------------------------------------------------------------------

# Parts of requests and answers said only as "an object" or "anything": what's in them depends on a plug-in, a producer
# or a guess's reasons, so the check can't see a change there. The iPhone and Mac apps read and send none of them.
# (And how a thing was made, `lineage`, in whatever a producer sends.) What iOS asks before and while it sends a phone's
# file by itself is answered in headers. Never one more without a reason.
VAGUE = {
    "ClipInputs.inputs", "GuessIn.basis", "LibraryPreviews.moving",
    "LibraryScans.waits", "MadeWith.settings", "OutputItem.outputs", "PauseSwitch.waits", "ProducerItem.plugin",
    "ProducerItem.settings", "SchedulerStatus.jobs", "SettingField.default", "SettingField.value",
    "SettingsIn.settings", "TenantUpgradeExecuteResponse.ran_steps", "TenantUpgradeStatusResponse.steps",
    "Tried.result", "Wait",
    "GET /v1/assets/locations/context/{asset_id}", "POST /v1/assets/locations/clocks",
    "HEAD /v1/phone-backup/files/{file_id}", "OPTIONS /v1/phone-backup/file",
}


def _vague(schema: dict[str, Any], where: str) -> Iterator[str]:
    """The parts of it that don't say what they hold."""
    fields = {**schema.get("properties", {})}
    for name, field in fields.items():
        yield from _vague(field, f"{where}.{name}")
    for part in [*schema.get("anyOf", []), *schema.get("oneOf", []), *schema.get("allOf", [])]:
        yield from _vague(part, where)
    for key in ("items", "additionalProperties"):
        if isinstance(schema.get(key), dict):
            yield from _vague(schema[key], where)
    if not set(schema) - {"default"} or schema.get("type") == "object" and not fields and not isinstance(
            schema.get("additionalProperties"), dict) or schema.get("type") == "array" and "items" not in schema:
        yield where


READS = re.compile(r"request\.(body|json|stream|form)\(\)")  # a route that reads its request's body itself


def test_what_a_request_takes_and_an_answer_holds_is_described():
    api = json.loads((REPO / "docs/api" / f"{API}.json").read_text())
    vague = {v for name, schema in api["components"]["schemas"].items() for v in _vague(schema, name)}
    for path, item in api["paths"].items():
        for method, operation in item.items():
            for code, answer in operation["responses"].items():
                assert "content" in answer or code == "204", f"{method} {path}"
            for said in (*operation["responses"].values(), operation.get("requestBody", {})):
                for content in said.get("content", {}).values():
                    vague |= set(_vague(content["schema"], f"{method.upper()} {path}"))
    assert {v for v in vague if not v.endswith(".lineage")} == VAGUE


def test_a_body_a_route_reads_itself_is_described():
    from src.server.api.main import app

    described = app.openapi()["paths"]
    reads = [(context.path, method.lower()) for context in iter_route_contexts(app.routes)
             if isinstance(context.original_route, APIRoute)
             and READS.search(inspect.getsource(inspect.unwrap(context.original_route.endpoint)))
             for method in context.methods or ()]
    assert reads
    assert [r for r in reads if "requestBody" not in described[r[0]][r[1]]] == []


def test_the_oldest_app_promised_is_one_there_has_been():
    kept = {int(f.stem) for f in (REPO / "docs/api").glob("*.json")}
    assert API in kept and OLDEST_API <= API
