# ruff: noqa: F811 — pytest fixtures are named as parameters
"""A library's error log: kept whole by the scheduler (src/server/scheduler/error_logs.py), downloaded as a
spreadsheet (GET /v1/libraries/{id}/scan-errors). The status says only counts and the first few."""

from __future__ import annotations

import csv
import io
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text

from src.processing.failures import FileFailure
from src.server.api.downloads import as_csv
from src.server.database import get_control_session
from src.server.repository.control_plane import PublicLibraryRepository
from src.server.scheduler.error_logs import KEY, ErrorLogs
from src.server.scheduler.scans import Failed, Failures, ScanState
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_library_access import _key, _person, _set, _tenant_of
from tests.test_lineage_api import _db

AT = 1_791_878_400.0  # 2026-10-13 08:00 UTC
SEEN = (100, "2026-10-13T08:00:00+00:00")


def _failed(error: str, tries: int = 3) -> Failed:
    return Failed(FileFailure(error, own=True, seen=SEEN), tries, AT, 600.0, AT + 600)


CUT = _failed("VipsJpeg: premature end of JPEG image")
FILES = {
    "Día 1/broken.jpg": CUT, "=1+1.jpg": CUT, "odd \udcff.jpg": CUT,
    "crash.png": _failed("No preview made: it crashed the process reading it (SIGSEGV)"),
    "again.mov": _failed("clip was busy", tries=1),
    "": Failed(FileFailure("This folder couldn't be listed"), 0, AT, 600.0, AT + 600, folder=True),
}


@pytest.mark.fast
def test_logs_are_written_only_when_a_scan_changed_them() -> None:
    wrote: list[tuple[dict[str, int], list[str]]] = []
    logs = ErrorLogs(lambda tenant, changed, keep: wrote.append(({i: len(f) for i, f in changed.items()}, keep)))
    state = ScanState(failed={"lib_1": Failures(dict(FILES)), "lib_2": Failures(names=("a\nb.jpg",)),
                              "lib_away": Failures({"a.jpg": CUT})})
    logs.save("t", state, ["lib_1", "lib_2", "lib_3"])
    assert wrote == [({"lib_1": 6, "lib_2": 1}, ["lib_1", "lib_2"])]
    logs.save("t", state, ["lib_1", "lib_2", "lib_3"])
    state.failed["lib_1"] = Failures(dict(FILES))  # a scan that found the same
    logs.save("t", state, ["lib_1", "lib_2", "lib_3"])
    assert len(wrote) == 1
    state.failed["lib_1"] = Failures({**FILES, "new.jpg": CUT})
    logs.save("t", state, ["lib_1", "lib_2", "lib_3"])
    del state.failed["lib_2"]
    logs.save("t", state, ["lib_1", "lib_2", "lib_3"])
    assert wrote[1:] == [({"lib_1": 7}, ["lib_1", "lib_2"]), ({}, ["lib_1"])]
    # The first time, even with nothing: what a library that's gone left behind is removed.
    ErrorLogs(lambda *said: wrote.append(said[1:])).save("t", None, [])
    assert wrote[-1] == ({}, [])


@pytest.mark.fast
def test_a_write_that_failed_is_tried_again() -> None:
    tried: list[int] = []

    def write(*_) -> None:
        tried.append(1)
        if len(tried) == 1:
            raise RuntimeError("the database is restarting")

    logs, state = ErrorLogs(write), ScanState(failed={"lib_1": Failures({"a.jpg": CUT})})
    with pytest.raises(RuntimeError):
        logs.save("t", state, ["lib_1"])
    logs.save("t", state, ["lib_1"])
    logs.save("t", state, ["lib_1"])
    assert len(tried) == 2


@pytest.mark.fast
@pytest.mark.parametrize("name", ["=1+1", " =1+1", "+1", "-1", "@SUM(1)", "\t=1", "\r=1", "\n=1", "\uff1d1+1"])
def test_a_files_name_is_never_a_formula(name: str) -> None:
    _, [cell] = csv.reader(io.StringIO(as_csv(("File",), [(name,)]).decode("utf-8-sig"), newline=""))
    assert cell == "'" + name


@pytest.mark.slow
def test_the_whole_log_is_downloaded_as_a_spreadsheet(env) -> None:
    client, headers, *_ = env
    r = client.post("/v1/libraries", json={"name": "Año/2026", "root_path": "/tmp/errors"}, headers=headers)
    assert r.status_code == 200, r.text
    library_id = r.json()["library_id"]
    tenant_id = _tenant(headers)
    with _db(env) as s:
        s.execute(text("INSERT INTO system_metadata (key, value, updated_at) VALUES (:k, '[]', now())"),
                  {"k": KEY + "lib_gone"})
        s.commit()
    logs = ErrorLogs()
    names = ("Caf\udce9/", "a\x00b.jpg", "new\nline.jpg")
    logs.save(tenant_id, ScanState(failed={library_id: Failures(dict(FILES), names=names)}), [library_id])
    with _db(env) as s:
        kept = s.execute(text("SELECT key FROM system_metadata WHERE starts_with(key, :k)"), {"k": KEY}).scalars().all()
    assert kept == [KEY + library_id]

    url = f"/v1/libraries/{library_id}/scan-errors"
    assert client.get(url).status_code == 401
    r = client.get(url, headers=headers)
    assert r.status_code == 200 and r.headers["content-type"] == "text/csv; charset=utf-8"
    assert 'filename="Ano_2026 error log ' in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf"), "Excel reads it as UTF-8"
    head, *rows = _rows(r)
    assert head == ["File", "What went wrong", "Error", "Failures in a row", "Last failed (UTC)", "Next try (UTC)"]
    assert rows[0] == ["(the library's folder)", "Folder can't be listed", "This folder couldn't be listed", "0",
                       "2026-10-13 08:00:00", "2026-10-13 08:10:00"]
    assert {row[0] for row in rows[1:6]} == {"Día 1/broken.jpg", "'=1+1.jpg", "odd \\xff.jpg", "crash.png", "again.mov"}
    hidden = "Line break or hidden character in the name"
    assert rows[6:] == [["Caf\\xe9/", "Name isn't UTF-8 text", "Name isn't UTF-8 text", "0", "", "Skipped"],
                        ["a\\x00b.jpg", hidden, hidden, "0", "", "Skipped"],
                        ["new\\nline.jpg", hidden, hidden, "0", "", "Skipped"]]
    assert {row[0]: row[5] for row in rows}["crash.png"] == "Skipped"

    def files(**params) -> list[str]:
        return [row[0] for row in _rows(client.get(url, params=params, headers=headers))[1:]]

    crashes = {"kind": "skipped", "cause": "Crashes the program that reads it"}
    assert files(**crashes) == ["crash.png"]
    assert "error log, Crashes the program that reads it, 20" in (
        client.get(url, params=crashes, headers=headers).headers["content-disposition"])
    assert len(files(kind="skipped")) == 4 and set(files(kind="retried")) == {"(the library's folder)", "again.mov"}
    assert files(kind="name", cause=hidden) == ["a\\x00b.jpg", "new\\nline.jpg"] and len(files(kind="name")) == 3

    logs.save(tenant_id, ScanState(), [library_id])
    assert len(_rows(client.get(url, headers=headers))) == 1, "taken in since: only the headings are left"
    assert client.get("/v1/libraries/lib_nope/scan-errors", headers=headers).status_code == 404


@pytest.mark.slow
def test_only_who_sees_the_library_gets_its_log(env) -> None:
    client, headers, *_ = env
    made = [client.post("/v1/libraries", json={"name": n, "root_path": f"/tmp/{n}"}, headers=headers).json()["library_id"]
            for n in ("errors-seen", "errors-hidden")]
    seen, hidden = made
    ErrorLogs().save(_tenant(headers), ScanState(failed={i: Failures(dict(FILES)) for i in made}), made)
    who = SimpleNamespace(client=client, admin={"Authorization": headers["Authorization"]}, db=create_engine(env[-1]))
    person = _person(who, "errors@example.com", "viewer")
    _set(who, hidden, person, "none")
    theirs = _key(who, person, "viewer")
    assert len(_rows(client.get(f"/v1/libraries/{seen}/scan-errors", headers=theirs))) == 1 + len(FILES)
    r = client.get(f"/v1/libraries/{hidden}/scan-errors", headers=theirs)
    assert r.status_code == 404 and "broken.jpg" not in r.text
    # A public library's visitors see its photos, not its errors.
    with _db(env) as s, get_control_session() as control:
        s.execute(text("UPDATE libraries SET is_public = true WHERE library_id = :i"), {"i": seen})
        s.commit()
        PublicLibraryRepository(control).upsert(seen, _tenant(headers))
    assert client.get(f"/v1/libraries/{seen}").status_code == 200
    assert client.get(f"/v1/libraries/{seen}/scan-errors").status_code == 401


def _rows(r) -> list[list[str]]:
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))


def _tenant(headers: dict) -> str:
    return _tenant_of(SimpleNamespace(admin={"Authorization": headers["Authorization"]}))
