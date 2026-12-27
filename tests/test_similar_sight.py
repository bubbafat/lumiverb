# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Find similar without a library looks in every library the asker can see, and says nothing of the others
(GET /v1/similar, POST /v1/similar/search-by-vector and search-by-image; src/server/api/library_access.py seen).

A library they can't see holds the clips most like what's asked about, a face the same as the picture's, and a
person both libraries' photos show: nothing of it is found, counted, or told apart from a clip that never was. A
public page's visitor names its library, whatever else the address says, and learns nothing past what it shows."""

from __future__ import annotations

import base64
import io
import json
import uuid
from types import SimpleNamespace

import pytest
from PIL import Image
from sqlalchemy import text
from sqlmodel import Session

from src.producers.clip import CLIP_MODEL_ID
from src.server.repository.people import PersonRepository
from tests.made_keys import unasked
from tests.test_library_access import _key, _person, _set
from tests.test_scans_api import File, _library, _ok, _scan, env  # noqa: F401 — the shared fixture

pytestmark = pytest.mark.slow

MODEL = "ViT-B-32-openai"


def _toward(*first: float) -> list[float]:
    return [*first, *[0.0] * (512 - len(first))]


ASKED = _toward(1, 0, 0)
FACE = _toward(0, 0, 0, 1)


def _embed(env, clip: str, vector: list[float]) -> None:
    with env.db.begin() as conn:
        conn.execute(text("INSERT INTO asset_embeddings (embedding_id, asset_id, model_id, model_version,"
                          " embedding_vector, created_at) VALUES (:e, :a, :m, :v, CAST(:vec AS vector), now())"),
                     {"e": f"emb_{uuid.uuid4().hex}", "a": clip, "m": CLIP_MODEL_ID, "v": MODEL, "vec": str(vector)})


def _scene(env, clip: str, index: int, start_ms: int, vector: list[float]) -> None:
    with env.db.begin() as conn:
        conn.execute(text("INSERT INTO video_scenes (scene_id, asset_id, scene_index, start_ms, end_ms, rep_frame_ms,"
                          " likeness, likeness_model, created_at)"
                          " VALUES (:s, :a, :i, :b, :e, :b, CAST(:vec AS vector), :m, now())"),
                     {"s": f"scn_{uuid.uuid4().hex}", "a": clip, "i": index, "b": start_ms, "e": start_ms + 1000,
                      "vec": str(vector), "m": MODEL})


def _face(env, clip: str) -> str:
    face_id = f"fac_{uuid.uuid4().hex}"
    with env.db.begin() as conn:
        conn.execute(text("INSERT INTO faces (face_id, asset_id, detection_confidence, embedding_model,"
                          " embedding_vector, created_at)"
                          " VALUES (:f, :a, 0.9, 'buffalo_l', CAST(:vec AS vector), now())"),
                     {"f": face_id, "a": clip, "vec": str(FACE)})
    return face_id


@pytest.fixture(scope="module")
def places(env):
    """Two libraries the person sees, one they don't (its clips the most alike), and one in the trash."""
    near, far, hidden, trashed = (_library(env) for _ in range(4))
    clips = {}
    for library, names in ((near, ("asked", "near")), (far, ("far",)), (hidden, ("hidden", "hidden2")),
                           (trashed, ("trashed",))):
        files = [File(f"{name}.jpg", f"{name} of {library}") for name in names]
        if library in (far, hidden):
            files.append(File("film.mov", f"film of {library}"))
        up = _scan(env, library, files, headers=env.admin).uploaded
        clips |= {name: up[f"{name}.jpg"] for name in names}
        if "film.mov" in up:
            clips["film" if library == far else "hidden_film"] = up["film.mov"]
    for name, vector in (("asked", ASKED), ("near", _toward(0.8, 0.2)), ("far", _toward(0.6, 0.4)),
                         ("hidden", ASKED), ("hidden2", ASKED), ("trashed", ASKED)):
        _embed(env, clips[name], vector)
    _scene(env, clips["film"], 0, 0, _toward(0.7, 0.3))
    _scene(env, clips["hidden_film"], 0, 0, ASKED)
    faces = {name: _face(env, clips[name]) for name in ("far", "hidden")}
    assert env.client.delete(f"/v1/libraries/{trashed}", headers=env.admin).status_code in (200, 204)

    viewer = _person(env, f"looks-{uuid.uuid4().hex[:8]}@example.com", "viewer")
    _set(env, hidden, viewer, "none")
    sees_none = _person(env, f"none-{uuid.uuid4().hex[:8]}@example.com", "viewer", every_library=False)
    with env.db.connect() as conn:
        names = dict(conn.execute(text("SELECT library_id, name FROM libraries")).all())
    return SimpleNamespace(near=near, far=far, hidden=hidden, trashed=trashed, clips=clips, faces=faces, names=names,
                           viewer=_key(env, viewer, "viewer"), sees_none=_key(env, sees_none, "viewer"),
                           secrets=(hidden, names[hidden], clips["hidden"], clips["hidden2"], clips["hidden_film"],
                                    trashed, names[trashed], clips["trashed"], faces["hidden"]))


def _picture() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (120, 130, 140)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _asked(env, places, how: str, headers, **more):
    """The same question each way: like a clip, by a vector, with a picture sent."""
    if how == "like":
        return env.client.get("/v1/similar", params={"asset_id": places.clips["asked"], **more}, headers=headers)
    if how == "vector":
        return env.client.post("/v1/similar/search-by-vector", headers=headers, json={
            "vector": ASKED, "model_id": CLIP_MODEL_ID, "model_version": MODEL, **more})
    return env.client.post("/v1/similar/search-by-image", headers=headers, json={"image_b64": _picture(), **more})


@pytest.fixture
def seen_picture(monkeypatch):
    """What a sent picture looks like, and the face in it: the same as the libraries'. Counts how often it's asked."""
    from src.processing.workers.faces.insightface_provider import FaceDetection
    from src.server.embeddings import clip_provider

    asked = []
    assert clip_provider.MODEL_VERSION == MODEL

    class Provider:
        def embed_image(self, _image):
            asked.append("look")
            return ASKED

    def faces(_bytes):
        asked.append("who")
        return [FaceDetection(bounding_box={"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5}, detection_confidence=0.99,
                              embedding=FACE, sharpness=100.0)]

    monkeypatch.setattr(clip_provider, "CLIPEmbeddingProvider", Provider)
    monkeypatch.setattr("src.server.faces.server_face_provider.detect_faces_in_image", faces)
    return asked


def _found(r) -> list[str]:
    assert r.status_code == 200, r.text
    return [h["asset_id"] for h in r.json()["hits"]]


@pytest.mark.parametrize("how", ["like", "vector", "image"])
def test_every_library_they_can_see_and_nothing_of_the_others(env, places, seen_picture, how):
    c = places.clips
    r = _asked(env, places, how, places.viewer)
    seen = {c["near"], c["far"], c["film"]} | (set() if how == "like" else {c["asked"]})
    assert set(_found(r)) == seen and r.json()["total"] == len(seen)
    for secret in places.secrets:
        assert secret not in r.text, (how, secret)
    assert {h["asset_id"]: (h["library_id"], h["library_name"]) for h in r.json()["hits"]} == {
        clip: (library, places.names[library]) for clip, library in
        ((c["asked"], places.near), (c["near"], places.near), (c["far"], places.far), (c["film"], places.far))
        if clip in seen}


@pytest.mark.parametrize("how", ["like", "vector", "image"])
def test_a_short_page_is_filled_from_what_they_see(env, places, seen_picture, how):
    """The hidden clips are the most alike: left out after the search, they'd leave the page short."""
    r = _asked(env, places, how, places.viewer, limit=2)
    assert len(_found(r)) == 2
    assert not set(_found(r)) & {places.clips[n] for n in ("hidden", "hidden2", "hidden_film", "trashed")}


@pytest.mark.parametrize("how", ["like", "vector", "image"])
def test_an_account_admin_and_the_accounts_own_key_look_everywhere_but_the_trash(env, places, seen_picture, how):
    admin = _key(env, _person(env, f"admin-{uuid.uuid4().hex[:8]}@example.com", "admin"), "admin")
    for headers in (admin, env.admin):
        found = set(_found(_asked(env, places, how, headers, limit=50)))
        assert {places.clips[n] for n in ("hidden", "hidden2", "hidden_film", "near", "far", "film")} <= found
        assert places.clips["trashed"] not in found


@pytest.mark.parametrize("how", ["like", "vector", "image"])
def test_one_library_named_is_that_one_alone(env, places, seen_picture, how):
    r = _asked(env, places, how, places.viewer, library_id=places.near)
    assert places.clips["near"] in _found(r)
    assert {h["library_id"] for h in r.json()["hits"]} == {places.near}
    r = _asked(env, places, how, places.viewer, library_id=places.hidden)
    assert r.status_code == 404
    for secret in places.secrets[1:]:
        assert secret not in r.text


@pytest.mark.parametrize("how", ["vector", "image"])
def test_someone_who_sees_no_library_finds_nothing_and_nothing_is_worked_out(env, places, seen_picture, how):
    r = _asked(env, places, how, places.sees_none)
    assert _found(r) == [] and r.json()["total"] == 0
    assert seen_picture == [], "the picture isn't even looked at"
    assert _asked(env, places, "like", places.sees_none).status_code == 404


def test_someone_who_sees_no_library_sends_a_picture_with_a_vector(env, places, seen_picture):
    """The empty answer comes first: even something that isn't a picture isn't looked at."""
    r = _asked(env, places, "vector", places.sees_none, image_b64="bm90IGEgcGljdHVyZQ==")
    assert _found(r) == [] and seen_picture == []


def test_who_is_in_a_picture_keeps_to_what_was_asked_for(env, places, seen_picture):
    """The far photo has the picture's face in it, and isn't a video."""
    assert places.clips["far"] in _found(_asked(env, places, "image", places.viewer))
    assert _found(_asked(env, places, "image", places.viewer, asset_types=["video"])) == [places.clips["film"]]


def test_a_clip_they_cant_see_is_one_that_never_was(env, places):
    said = {name: env.client.get("/v1/similar", params={"asset_id": clip}, headers=places.viewer)
            for name, clip in (("hidden", places.clips["hidden"]), ("trashed", places.clips["trashed"]),
                               ("never", "ast_nonexistent"))}
    assert {r.status_code for r in said.values()} == {404}
    assert len({r.json()["error"]["message"] for r in said.values()}) == 1, {n: r.text for n, r in said.items()}


def test_a_person_in_a_library_they_cant_see_raises_nothing(env, places):
    """Clips that show a named person the asked clip shows come nearer. A face of theirs in the hidden library is
    no part of that: the distances are the same with it and without."""
    before = {h["asset_id"]: h["distance"] for h in _asked(env, places, "like", places.viewer).json()["hits"]}
    with Session(env.db) as session:
        person = PersonRepository(session).create("In the far one and the hidden one",
                                                  face_ids=[places.faces["far"], places.faces["hidden"]]).person_id
        session.commit()
    try:
        after = {h["asset_id"]: h["distance"] for h in _asked(env, places, "like", places.viewer).json()["hits"]}
        assert after == before, "the asked clip shows no one"
    finally:
        assert env.client.delete(f"/v1/people/{person}", headers=env.admin).status_code == 200


def test_a_shared_projects_clips_dont_widen_it(env, places):
    project = _ok(env.client.post("/v1/projects", headers=env.admin, json={
        "name": "mixed", "visibility": "shared", "asset_ids": [places.clips["near"], places.clips["hidden"]]}), 201)
    try:
        assert places.clips["hidden"] not in _found(_asked(env, places, "like", places.viewer))
        assert env.client.get("/v1/similar", params={"asset_id": places.clips["hidden"]},
                              headers=places.viewer).status_code == 404
    finally:
        env.client.delete(f"/v1/projects/{project['project_id']}", headers=env.admin)


@pytest.fixture
def public(env, places):
    """The near library is public, and a project with one of its clips too."""
    r = env.client.patch(f"/v1/libraries/{places.near}", json={"is_public": True}, headers=unasked(env.admin))
    assert r.status_code == 200, r.text
    project = _ok(env.client.post("/v1/projects", headers=unasked(env.admin), json={
        "name": f"open {uuid.uuid4().hex[:6]}", "visibility": "public", "asset_ids": [places.clips["asked"]]}),
        201)["project_id"]
    yield SimpleNamespace(library=places.near, project=project)
    env.client.delete(f"/v1/projects/{project}", headers=env.admin)
    env.client.patch(f"/v1/libraries/{places.near}", json={"is_public": False}, headers=env.admin)


def test_a_visitor_names_the_public_library_whatever_door_let_them_in(env, places, public):
    """The address's other names let a visitor past the middleware; none makes it every library, or a private one."""
    asked = ("asset_id", places.clips["asked"])
    doors = [("public_library_id", public.library), ("f", f"library:{public.library}"),
             ("public_project_id", public.project)]
    refused = [[asked], *([asked, door] for door in doors), [asked, *doors],
               [asked, ("library_id", "")], *([asked, ("library_id", ""), door] for door in doors),
               *([asked, ("library_id", library), door] for door in doors
                 for library in (places.hidden, places.far, places.trashed, "lib_nonexistent")),
               [("asset_id", places.clips["hidden"]), ("library_id", places.hidden), doors[0]],
               [asked, ("library_id", public.library), ("library_id", places.hidden)],
               [asked, ("library_id", public.library), ("library_id", "")]]
    for params in refused:
        r = env.client.get("/v1/similar", params=params)
        # 400: `f` isn't this route's (understood.py); 401: nothing in the address is public.
        assert r.status_code in (400, 401, 404), (params, r.status_code, r.text)
        assert "hits" not in r.text
        for secret in (*places.secrets, places.clips["far"], places.names[places.far]):
            assert secret not in r.text, (params, secret)
    for door in (doors[0], doors[2]):  # these get as far as the route, which refuses
        assert env.client.get("/v1/similar", params=[asked, door]).status_code == 404, door
    # Named twice, the one the route reads decides, and it's the public one: nothing else is searched.
    r = env.client.get("/v1/similar", params=[asked, ("library_id", places.hidden), ("library_id", public.library)])
    assert r.status_code in (401, 404) or _found(r) == [places.clips["near"]]
    for how in ("vector", "image"):
        assert _asked(env, places, how, None).status_code == 401
        assert _asked(env, places, how, None, library_id=public.library).status_code == 401


def test_a_visitor_finds_that_librarys_clips_and_learns_nothing_else(env, places, public):
    r = env.client.get("/v1/similar", params={"asset_id": places.clips["asked"], "library_id": public.library})
    assert _found(r) == [places.clips["near"]]
    hit = r.json()["hits"][0]
    assert (hit["library_id"], hit["library_name"], hit["rel_path"], hit["thumbnail_key"]) == ("", "", "", None)
    # A private clip can't be told from one that never was.
    said = [env.client.get("/v1/similar", params={"asset_id": clip, "library_id": public.library})
            for clip in (places.clips["hidden"], places.clips["far"], places.clips["trashed"], "ast_nonexistent")]
    assert {r.status_code for r in said} == {404}
    assert len({json.dumps({**r.json()["error"], "request_id": None}, sort_keys=True) for r in said}) == 1


def test_who_is_in_a_photo_changes_nothing_a_visitor_sees(env, places, public):
    """Signed in, a clip with the same named person comes nearer; a public page says nothing of who's in a photo."""
    params = {"asset_id": places.clips["asked"], "library_id": public.library}
    before = env.client.get("/v1/similar", params=params).json()["hits"]
    signed_in = env.client.get("/v1/similar", params=params, headers=env.admin).json()["hits"]
    faces = [_face(env, places.clips[name]) for name in ("asked", "near")]
    with Session(env.db) as session:
        person = PersonRepository(session).create("On both photos", face_ids=faces).person_id
        session.commit()
    try:
        assert env.client.get("/v1/similar", params=params).json()["hits"] == before
        nearer = env.client.get("/v1/similar", params=params, headers=env.admin).json()["hits"]
        assert nearer[0]["distance"] < signed_in[0]["distance"]
    finally:
        assert env.client.delete(f"/v1/people/{person}", headers=env.admin).status_code == 200
        with env.db.begin() as conn:
            conn.execute(text("DELETE FROM faces WHERE face_id = ANY(:f)"), {"f": faces})


def test_a_visitor_isnt_shown_a_video_by_what_the_page_doesnt_play(env, places, public):
    """A public page plays each video's first ten seconds (public_video_preview_max_seconds): a scene past that
    neither finds the video nor is what's asked about, as in word search."""
    film = _scan(env, places.near, [File("late.mov", "late"), File("asked.jpg", f"asked of {places.near}"),
                                    File("near.jpg", f"near of {places.near}")],
                 headers=env.admin).uploaded["late.mov"]
    _scene(env, film, 0, 0, _toward(0, 1))
    _scene(env, film, 1, 60_000, ASKED)
    params = {"asset_id": places.clips["asked"], "library_id": public.library}
    try:
        signed_in = {h["asset_id"]: h["at_ms"] for h in
                     env.client.get("/v1/similar", params=params, headers=env.admin).json()["hits"]}
        assert signed_in[film] == 60_000
        visitor = {h["asset_id"]: h["at_ms"] for h in env.client.get("/v1/similar", params=params).json()["hits"]}
        assert visitor[film] == 0
        like_it = {"asset_id": film, "library_id": public.library}
        nearest = [env.client.get("/v1/similar", params=like_it, headers=headers).json()["hits"][0]
                   for headers in (env.admin, None)]
        assert nearest[0]["distance"] < 0.01 < nearest[1]["distance"], "a visitor's is by its first scene"
    finally:
        env.client.delete(f"/v1/assets/{film}", headers=env.admin)
