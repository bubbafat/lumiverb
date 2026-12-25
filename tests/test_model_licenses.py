# ruff: noqa: F811 — pytest fixtures are named as parameters
"""A model Lumiverb fetches but doesn't own is downloaded and used only once a server admin accepts its license
(Robert 2026-12-24: "I just want people to ack the license"): InsightFace's face model.

One yes for the whole server, kept with who, which text and when. Until then faces' work waits, uncharged and saying
why, no machine is asked for the model (tests/test_faces_guard.py), and a search by picture goes by its look alone.
Faces already found, and their names, are never touched."""

from __future__ import annotations

import base64
import io
from datetime import timedelta

import pytest
from PIL import Image
from sqlalchemy import text

from src.server.database import get_control_session, get_tenant_session
from src.server.repository.model_licenses import (
    LicenseNotAcceptedError,
    accepted,
    require_accepted,
    to_accept,
)
from src.shared.model_licenses import MODEL_LICENSES
from src.shared.producers import PRODUCERS
from src.shared.utils import utcnow
from tests.licensed import faces_accepted
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_authz_hardening import _user
from tests.test_lineage_api import _ingest_with, _sha
from tests.test_reconciler import _library
from tests.test_scheduler_status_api import _write
from tests.test_system_health_api import _server_admin

pytestmark = pytest.mark.slow

LICENSE = "/v1/ai/jobs/faces/license"
WAITS = "Faces wait until a server admin accepts InsightFace's license in Settings → AI."


@pytest.fixture(autouse=True)
def nothing_accepted(env):
    with get_control_session() as ctrl:
        ctrl.execute(text("DELETE FROM model_licenses_accepted"))
        ctrl.commit()


def _faces(env, headers=None) -> dict:
    client, own, *_ = env
    r = client.get("/v1/ai", headers=headers or own)
    assert r.status_code == 200, r.text
    return next(j for j in r.json()["jobs"] if j["job"] == "faces")


def _kept() -> list[tuple]:
    with get_control_session() as ctrl:
        return [tuple(r) for r in ctrl.execute(text(
            "SELECT model, version, accepted_by FROM model_licenses_accepted ORDER BY id")).all()]


def _wait(env, artifact: str = "lumiverb.image.faces", library_id: str | None = None) -> str | None:
    client, headers, *_ = env
    rows = client.get("/v1/producers", params={"library_id": library_id or env[2]}, headers=headers).json()["producers"]
    row = next(r for r in rows if r["artifact"] == artifact)
    return next((w["message"] for w in row["waits"] if w["reason"] == "ai_machines" and w["why"] == "license"), None)


def test_a_server_admin_accepts_it_once_for_the_whole_server(env):
    from tests.producer_fakes import scheduler_client

    client, _, _, _, tenant_id, _ = env
    admin = _server_admin(env)
    scheduler = scheduler_client(tenant_id)
    ack = MODEL_LICENSES["buffalo_l"]

    # Not yet: its whole text is there to read, and the scheduler is told to ask no machine for the model.
    before = _faces(env, admin)["license"]
    assert (before["model"], before["version"], before["title"], before["text"]) == (
        "buffalo_l", ack.version, ack.title, ack.text)
    assert "non-commercial research only" in before["text"] and before["links"][0]["url"].startswith("https://github.com/deepinsight/")
    assert (before["accepted"], before["accepted_at"], before["accepted_by"]) == (False, None, None)
    asked = scheduler.get("/v1/ai/jobs/faces").json()
    assert asked["waits"] == WAITS and asked["model"] == "buffalo_l" and asked["machines"]
    assert _wait(env) == _wait(env, "lumiverb.video.faces") == WAITS

    # The version shown is what's accepted: none, or another, gets the text again.
    for body in ({}, {"accepted": "0"}, {"accepted": "2"}):
        r = client.put(LICENSE, json=body, headers=admin)
        assert (r.status_code, r.json()["error"]["code"]) == (409, "acknowledgment_required"), r.text
        assert r.json()["error"]["details"] == {
            "job": "faces", "model": "buffalo_l", "version": ack.version, "title": ack.title, "text": ack.text,
            "links": [{"label": link.label, "url": link.url} for link in ack.links]}
    assert _kept() == []

    r = client.put(LICENSE, json={"accepted": ack.version}, headers=admin)
    assert r.status_code == 200, r.text
    after = next(j for j in r.json()["jobs"] if j["job"] == "faces")["license"]
    assert after["accepted"] is True and after["accepted_by"] == "server-admin@example.com" and after["accepted_at"]
    me = client.get("/v1/me", headers=admin).json()["user_id"]
    assert _kept() == [("buffalo_l", ack.version, me)]
    assert scheduler.get("/v1/ai/jobs/faces").json()["waits"] == ""
    assert _wait(env) is None and _wait(env, "lumiverb.video.faces") is None

    # Accepted again: the first yes is the one kept.
    assert client.put(LICENSE, json={"accepted": ack.version}, headers=admin).status_code == 200
    assert len(_kept()) == 1


def test_only_a_server_admin_accepts_it_and_reads_who_did(env):
    client, own, *_ = env
    version = MODEL_LICENSES["buffalo_l"].version
    admin = _server_admin(env)
    people = {role: _user(client, admin, f"license-{role}@example.com", role)[1] for role in ("admin", "editor", "viewer")}
    for headers in (own, *people.values()):  # own: a key an admin made
        r = client.put(LICENSE, json={"accepted": version}, headers=headers)
        assert (r.status_code, r.json()["error"]["code"]) == (403, "server_admin_required"), r.text
    assert client.put(LICENSE, json={"accepted": version}).status_code == 401
    assert _kept() == []

    assert client.put(LICENSE, json={"accepted": version}, headers=admin).status_code == 200
    said = {role: _faces(env, headers)["license"] for role, headers in people.items()}
    assert all(s["accepted"] and s["accepted_at"] for s in said.values())
    assert {s["accepted_by"] for s in said.values()} == {None}, "one account's admin isn't told another's email"
    assert _faces(env, admin)["license"]["accepted_by"] == "server-admin@example.com"


def test_a_job_whose_model_is_free_asks_nothing(env):
    client, own, *_ = env
    r = client.get("/v1/ai", headers=own).json()
    assert {j["job"]: bool(j["license"]) for j in r["jobs"]} == {
        "vision": False, "transcripts": False, "clip": False, "faces": True}
    for job in ("clip", "vision", "nothing"):
        r = client.put(f"/v1/ai/jobs/{job}/license", json={"accepted": "1"}, headers=_server_admin(env))
        assert r.status_code == 404, job


def test_it_is_asked_again_only_when_its_new_text_says_so(env, monkeypatch):
    from dataclasses import replace

    faces_accepted()
    ack = MODEL_LICENSES["buffalo_l"]
    with get_control_session() as ctrl:
        assert to_accept(ctrl, "buffalo_l") is None
        monkeypatch.setitem(MODEL_LICENSES, "buffalo_l", replace(ack, version="2"))
        assert accepted(ctrl, "buffalo_l").version == "1", "its wording changed: the yes still stands"
        monkeypatch.setitem(MODEL_LICENSES, "buffalo_l", replace(ack, version="2", reaccept_from="2"))
        assert to_accept(ctrl, "buffalo_l").version == "2", "its terms changed: asked again"
    assert _faces(env)["license"]["accepted"] is False
    faces_accepted()
    assert [(m, v) for m, v, _ in _kept()] == [("buffalo_l", "1"), ("buffalo_l", "2")], "both kept"


def test_the_model_the_search_starts_is_the_one_accepted():
    from src.processing.workers.faces.insightface_provider import MODEL_VERSION
    from src.shared.ai_jobs import AI_JOBS

    assert AI_JOBS["faces"].default_model == MODEL_VERSION and MODEL_VERSION in MODEL_LICENSES


def test_who_accepted_it_gone_since_it_still_stands(env):
    faces_accepted(by="usr_gone")
    said = _faces(env, _server_admin(env))["license"]
    assert said["accepted"] is True and said["accepted_by"] is None
    require_accepted("buffalo_l")
    require_accepted("a-model-of-our-own")


def test_a_search_by_picture_never_starts_the_model_until_then(env, monkeypatch):
    """It answers by the picture's look, as it does when no face is found, and the picture goes to no face process."""
    from src.server.faces import server_face_provider

    client, headers, library_id, *_ = env
    handed: list[bytes] = []

    class Child:
        def detect(self, image, settings):
            handed.append(image)
            return {"faces": []}

    monkeypatch.setattr(server_face_provider, "_the_detector", Child)
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (120, 130, 140)).save(buf, format="PNG")
    body = {"library_id": library_id, "vector": [1.0] + [0.0] * 511, "model_id": "clip", "model_version": "ViT-B-32",
            "image_b64": base64.b64encode(buf.getvalue()).decode()}
    r = client.post("/v1/similar/search-by-vector", json=body, headers=headers)
    assert r.status_code == 200, r.text
    assert handed == []
    with pytest.raises(LicenseNotAcceptedError):
        server_face_provider.detect_faces_in_image(buf.getvalue())

    faces_accepted()
    assert client.post("/v1/similar/search-by-vector", json=body, headers=headers).status_code == 200
    assert handed == [buf.getvalue()]


def test_faces_and_names_from_before_stay_while_new_photos_wait(env):
    """An install that found faces before this: nothing it has changes, and a photo added now waits, uncharged."""
    from src.server.repository.faces import FaceRepository

    lib = _library(env, "Licensed")
    client, headers, library_id, _, tenant_id, _ = lib
    named, new = (_ingest_with(lib, name, _sha(), None) for name in ("before.jpg", "after.jpg"))
    with get_tenant_session(tenant_id) as session:
        FaceRepository(session).submit_faces(
            asset_id=named, detection_model="insightface", detection_model_version="buffalo_l",
            faces=[{"bounding_box": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}, "detection_confidence": 0.95,
                    "embedding": [1.0] + [0.0] * 511}])
        session.commit()
    [face] = client.get(f"/v1/assets/{named}/faces", headers=headers).json()["faces"]
    person = client.post("/v1/people", json={"display_name": "Someone", "face_ids": [face["face_id"]]}, headers=headers)
    assert person.status_code in (200, 201), person.text

    assert _wait(env, library_id=library_id) == WAITS
    [still] = client.get(f"/v1/assets/{named}/faces", headers=headers).json()["faces"]
    assert still["face_id"] == face["face_id"] and still["person"]["display_name"] == "Someone"
    failing = client.get("/v1/producers/failures", params={"library_id": library_id}, headers=headers).json()
    assert new not in str(failing)


def test_the_queue_and_health_say_its_a_license_not_a_broken_machine(env):
    lib = _library(env, "LicensedQueue")
    _ingest_with(lib, "a.jpg", _sha(), None)
    client, headers, *_ = env
    now = utcnow()
    slots = {p.pool.name: [0, 1] for p in PRODUCERS.values() if p.pool is not None}
    _write(env, {"at": now.isoformat(), "running": {}, "waiting": {}, "pools": {**slots, "faces": [0, 0]},
                 "pace": {"lumiverb.image.faces": 0.5}, "jobs": [], "ai_waits": {"faces": WAITS}})
    from src.server.api.routers import producers as producers_router
    from src.server.api.routers import system

    def said() -> tuple[str | None, dict]:
        producers_router._work_left_cache.clear()
        system._cache.clear()
        eta = client.get("/v1/producers/queue", headers=headers).json()["eta"]
        why = {n["artifact"]: n["why"] for n in eta["not_counted"]}
        rows = client.get("/v1/system/health", headers=_server_admin(env)).json()["rows"]
        return why.get("lumiverb.image.faces"), next(r for r in rows if r["key"] == "ai")

    why, row = said()
    assert why == "license"
    assert "Faces wait for a license to be accepted." in row["reason"] and "No machine can do faces" not in row["reason"]
    faces_accepted()
    # Accepted, and the scheduler hasn't looked again yet (it does within a minute): nothing's wrong, so nothing says so.
    why, row = said()
    assert why == "not_known_yet" and "aces" not in row["reason"], row
    waits = client.get("/v1/producers", params={"library_id": lib[2]}, headers=headers).json()["producers"]
    assert "accepts" not in str([w for r in waits for w in r["waits"]])
    _write(env, {"at": (now - timedelta(minutes=2)).isoformat(), "running": {}, "waiting": {}, "pools": {}})


def test_a_running_scheduler_takes_up_faces_within_a_minute_of_the_yes(env):
    """The scheduler's own account and faces guard over the real API, no restart and nobody asking: a picture is found
    waiting, no model is asked for it, and at the first check after the yes it's looked at (by a stand-in)."""
    from src.server.scheduler.account import REFRESH_SEC, Account
    from src.server.scheduler.scans import ScanState
    from tests.producer_fakes import scheduler_client
    from tests.test_faces_guard import FOUND, SETTINGS, FakeFaces, _models, _png

    now = [1000.0]
    acct = Account(env[4], scheduler_client(env[4]), ScanState(), clock=lambda: now[0])
    faces = FakeFaces()
    guard = acct.guards["faces"]
    acct.refresh(force=True)
    assert acct.ready["faces"] is False and guard.error == WAITS and guard.pool.capacity() == 0
    now[0] += REFRESH_SEC
    acct.refresh()
    assert acct.ready["faces"] is False, "still: only a yes starts it"

    faces_accepted()
    now[0] += REFRESH_SEC
    acct.refresh()
    assert acct.ready["faces"] is True and guard.error is None
    assert faces.calls == []
    assert guard.detector(_models(faces)).detect(_png(), SETTINGS)["faces"] == FOUND["faces"]
    assert len(faces.calls) == 1
