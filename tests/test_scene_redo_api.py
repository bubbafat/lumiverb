# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Scenes are found again when their settings change (ADR-016 phase 4).

A clip whose scenes were found another way gets new ones beside them: the
scheduler asks POST /v1/video/{id}/chunks with redo and how it will find
them. The clip shows its old scenes, described, with their images and
search entries, while the new ones are found and then described; the last
one described swaps them in, and only then do the old ones go (ADR-016,
principle 11). With no model to describe them, they're swapped in once
found. A new scene whose picture is a frame an old one was described on
keeps that description: found again with every scene so, they're shown at
once. Scenes hold no human data.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from src.producers.clip import CLIP_MODEL_ID
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_lineage_api import _db, _ingest_with, _sha, _want
from tests.test_reconciler import _counts, _library
from tests.test_redo_on_change import _due

pytestmark = pytest.mark.slow

OLD = "0ld5ce7e5"  # settings nothing finds scenes with now


def _find(lib, vid: str, made: dict, scenes: list[tuple[int, int]], frame: int | list[int] = 0) -> None:
    """Find the clip's scenes as `made` says, through the chunk API the indexer uses: each
    scene's picture `frame` ms after its start, or each its own (a redo's on frames no old
    scene was described on, unless a test means it to be)."""
    frames = frame if isinstance(frame, list) else [frame] * len(scenes)
    client, headers, *_ = lib
    while True:
        work = client.post(f"/v1/video/{vid}/chunks/next", headers=headers)
        if work.status_code == 204:
            return
        assert work.status_code == 200, work.text
        w = work.json()
        body = {"worker_id": w["worker_id"], "lineage": made, "scenes": [
                    {"start_ms": a, "end_ms": b, "rep_frame_ms": a + frames[i], "keep_reason": "phash"}
                    for i, (a, b) in enumerate(scenes) if w["chunk_index"] == 0]}
        r = client.post(f"/v1/video/chunks/{w['chunk_id']}/complete", json=body, headers=headers)
        assert r.status_code == 200, r.text


def _start(lib, vid: str, **body):
    client, headers, *_ = lib
    return client.post(f"/v1/video/{vid}/chunks", json={"duration_sec": 30.0, "scene_sec": 30.0, **body}, headers=headers)


def _video_found_the_old_way(lib) -> tuple[str, str]:
    """A video whose two scenes were found with old settings, each described, each with its image."""
    client, headers, library_id, storage, tenant_id, _ = lib
    sha = _sha()
    vid = _ingest_with(lib, "v.mov", sha, None, media_type="video")
    with _db(lib) as s:
        s.execute(text("UPDATE assets SET duration_sec = 30, analysis_proxy_key = 'k' WHERE asset_id = :a"),
                  {"a": vid})
        s.commit()
    assert _start(lib, vid).status_code == 200
    old = {**_want(lib, "lumiverb.video.scenes", sha), "settings_hash": OLD}
    _find(lib, vid, old, [(0, 12000), (12000, 30000)])
    for scene in client.get(f"/v1/video/{vid}/scenes", headers=headers).json()["scenes"]:
        storage.write(storage.scene_rep_key(tenant_id, library_id, vid, scene["rep_frame_ms"]), b"jpeg")
        r = client.patch(f"/v1/video/scenes/{scene['scene_id']}", json={
            "model_id": "m", "model_version": "1", "description": "a dog", "tags": [],
            "lineage": _want(lib, "lumiverb.video.scene_descriptions", sha)}, headers=headers)
        assert r.status_code == 200, r.text
    assert _counts(lib, "lumiverb.video.scenes")["stale"] == 1 and _counts(lib, "lumiverb.video.scene_descriptions")["current"] == 1
    return vid, sha


def _scenes(lib, vid: str, describing: bool = False) -> list[dict]:
    client, headers, *_ = lib
    return client.get(f"/v1/video/{vid}/scenes", params={"describing": describing},
                      headers=headers).json()["scenes"]


def _describe(lib, vid: str, sha: str, scenes: list[dict], text_: str = "a cat") -> list:
    """Describe scenes as the describer does: each one's image, then what the model said."""
    client, headers, library_id, storage, tenant_id, _ = lib
    answers = []
    for scene in scenes:
        storage.write(storage.scene_rep_key(tenant_id, library_id, vid, scene["rep_frame_ms"]), b"new jpeg")
        answers.append(client.patch(f"/v1/video/scenes/{scene['scene_id']}", json={
            "model_id": "m", "model_version": "1", "description": text_, "tags": [],
            "lineage": _want(lib, "lumiverb.video.scene_descriptions", sha)}, headers=headers))
    return answers


@pytest.fixture
def describer(monkeypatch):
    """The account has a model describing scenes (the tests' accounts have none),
    describing as the tests' describer does (_want's lineage)."""
    from src.server.api.routers import video
    from src.server.api.routers.producers import tenant_ai
    from src.server.repository import lineage

    monkeypatch.setattr(video, "_described_as", lambda request, session: video._scene_lineage(
        lineage.desired(session, "lumiverb.video.scene_descriptions", tenant_ai(request)[0])))


def _found(lib, words: str) -> dict[str, dict]:
    """What a search of the library finds: {asset_id: its search context}.
    A scene is found by its description and tags once the clip shows it."""
    client, headers, library_id, *_ = lib
    r = client.get("/v1/query", params=[("f", f"library:{library_id}"), ("f", f"query:{words}")], headers=headers)
    assert r.status_code == 200, r.text
    return {i["asset_id"]: i["search_context"] for i in r.json()["items"]}


def _search_hit(lib, vid: str, words: str) -> tuple:
    """Where a search finds the clip: (hit type, start, end, snippet)."""
    hit = _found(lib, words).get(vid)
    assert hit is not None, f"{words!r} doesn't find the clip"
    return hit["hit_type"], hit["start_ms"], hit["end_ms"], hit["snippet"]


def _lineage(lib, vid: str) -> set[str]:
    with _db(lib) as s:
        return {r[0] for r in s.execute(text("SELECT artifact FROM artifact_lineage WHERE asset_id = :a"
                                             " AND artifact IN ('lumiverb.video.scenes', 'lumiverb.video.scene_descriptions')"), {"a": vid})}


def test_detail_is_the_one_scene_setting_offered(env):
    p = {x["artifact"]: x for x in env[0].get("/v1/producers", params={"counts": "false"},
                                              headers=env[1]).json()["producers"]}["lumiverb.video.scenes"]
    assert p["redoable"] is True and p["why_not"] is None
    assert [(f["key"], f["kind"], f["choices"], f["value"], f["remakes"]) for f in p["fields"]] == [
        ("detail", "level", ["low", "normal", "high"], "normal", False)]
    assert p["level"] == 1 and p["part_of"] == "lumiverb.video.scene_descriptions" and p["settings"] == {}


def test_scene_descriptions_and_video_faces_say_they_need_scenes(env):
    # They apply only to videos whose scenes are found, so a video without
    # them isn't in their counts: the processing page says it waits for Scenes.
    listed = {x["artifact"]: x for x in env[0].get("/v1/producers", params={"counts": "false"},
                                                   headers=env[1]).json()["producers"]}
    assert listed["lumiverb.video.scene_descriptions"]["needs"] == ["lumiverb.video.analysis_proxy", "lumiverb.video.scenes"]
    assert listed["lumiverb.video.faces"]["needs"] == ["lumiverb.video.analysis_proxy", "lumiverb.video.scenes"]
    assert listed["lumiverb.video.scenes"]["needs"] == ["lumiverb.video.analysis_proxy"]
    assert listed["lumiverb.image.description"]["needs"] == ["lumiverb.preview"]


def test_a_redo_finds_new_scenes_beside_the_old_ones_and_swaps_them_in_once_described(env, describer):
    lib = _library(env, "SceneRedo")
    client, headers, library_id, storage, tenant_id, _ = lib
    vid, sha = _video_found_the_old_way(lib)
    old = _scenes(lib, vid)
    image = {s["rep_frame_ms"]: storage.abs_path(storage.scene_rep_key(tenant_id, library_id, vid, s["rep_frame_ms"]))
             for s in old}
    assert all(p.exists() for p in image.values())
    assert _due(lib, "redo:lumiverb.video.scenes") == [vid]

    new = _want(lib, "lumiverb.video.scenes", sha)
    r = _start(lib, vid, redo=True, lineage=new)
    assert r.status_code == 200 and r.json()["already_initialized"] is False, r.text
    _find(lib, vid, new, [(0, 30000)], frame=500)
    # Found: the clip still shows its old scenes, described, with their images.
    assert _scenes(lib, vid) == old and all(p.exists() for p in image.values())
    assert _counts(lib, "lumiverb.video.scenes")["current"] == 1 and _lineage(lib, vid) == {"lumiverb.video.scenes"}
    assert _counts(lib, "lumiverb.video.scene_descriptions")["missing"] == 1  # the new scene is described next
    (found,) = _scenes(lib, vid, describing=True)
    assert (found["start_ms"], found["end_ms"], found["description"]) == (0, 30000, None)
    assert _search_hit(lib, vid, "dog")[0] == "scene"  # the old ones are still found

    (r,) = _describe(lib, vid, sha, [found])
    assert r.status_code == 200, r.text
    # Described: swapped in, in one step; the old ones' images go, and they're no longer found.
    assert [(s["scene_id"], s["description"]) for s in _scenes(lib, vid)] == [(found["scene_id"], "a cat")]
    assert not image[0].exists() and not image[12000].exists()
    assert storage.abs_path(storage.scene_rep_key(tenant_id, library_id, vid, 500)).read_bytes() == b"new jpeg"
    assert _search_hit(lib, vid, "cat") == ("scene", 0, 30000, "a cat")
    assert vid not in _found(lib, "dog")
    assert _lineage(lib, vid) == {"lumiverb.video.scenes", "lumiverb.video.scene_descriptions"}
    assert _counts(lib, "lumiverb.video.scene_descriptions")["current"] == 1 and _counts(lib, "lumiverb.video.scenes")["current"] == 1


def _video_description_made(lib, vid: str, sha: str) -> None:
    """The video's own description, written from its scenes', saved as its producer saves it."""
    from tests.derived import saved

    client, headers, *_ = lib
    r = saved(client, "vision", vid, json={"model_id": "m", "model_version": "1", "description": "a day out",
                                          "tags": [], "lineage": _want(lib, "lumiverb.video.description", sha)},
              headers=headers)
    assert r.status_code == 200, r.text


def _made(lib, vid: str) -> set[str]:
    with _db(lib) as s:
        return {r[0] for r in s.execute(text("SELECT artifact FROM artifact_lineage WHERE asset_id = :a"
                                             " AND outcome = 'ok' AND artifact LIKE 'lumiverb.video.%'"), {"a": vid})}


def test_a_scene_found_again_on_a_frame_already_described_keeps_its_description(env, describer):
    # Its description is of that frame alone (scene_vision): the same frame
    # is described the same way, so only the new frames are described.
    lib = _library(env, "SceneKeepsDescription")
    client, headers, library_id, storage, tenant_id, _ = lib
    vid, sha = _video_found_the_old_way(lib)  # (0, 12 s) on 0 ms and (12 s, 30 s) on 12 s, "a dog"
    old = _scenes(lib, vid)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 20000), (20000, 30000)], frame=[0, 500])  # the first on 0 ms, as the first old one
    assert _scenes(lib, vid) == old  # still shown, until the new frame is described
    kept, fresh = _scenes(lib, vid, describing=True)
    described_now = {k: v for k, v in _want(lib, "lumiverb.video.scene_descriptions", sha).items()
                     if k in ("producer", "version", "settings_hash")}
    assert (kept["rep_frame_ms"], kept["description"], kept["lineage"]) == (0, "a dog", described_now)
    assert fresh["description"] is None
    assert _counts(lib, "lumiverb.video.scene_descriptions")["missing"] == 1

    (r,) = _describe(lib, vid, sha, [fresh])  # the describer passes the kept one by (scene_vision.described)
    assert r.status_code == 200, r.text
    assert [(s["start_ms"], s["end_ms"], s["description"]) for s in _scenes(lib, vid)] == [
        (0, 20000, "a dog"), (20000, 30000, "a cat")]
    key = lambda ms: storage.abs_path(storage.scene_rep_key(tenant_id, library_id, vid, ms))  # noqa: E731
    assert key(0).read_bytes() == b"jpeg" and not key(12000).exists()  # the kept frame's image stays
    assert _search_hit(lib, vid, "dog")[1:3] == (0, 20000)


def test_found_again_with_every_scene_on_a_frame_already_described_theyre_shown_at_once(env, describer):
    lib = _library(env, "SceneKeepsAll")
    client, headers, library_id, storage, tenant_id, _ = lib
    vid, sha = _video_found_the_old_way(lib)
    _video_description_made(lib, vid, sha)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 30000)])  # the two merged into one, on the first one's frame
    # Nothing to describe: shown now, described as they would be, and the
    # video's own description written again from the scenes it shows now.
    assert [(s["start_ms"], s["end_ms"], s["description"]) for s in _scenes(lib, vid)] == [(0, 30000, "a dog")]
    assert _scenes(lib, vid, describing=True) == _scenes(lib, vid)
    assert _counts(lib, "lumiverb.video.scene_descriptions")["current"] == 1
    assert _made(lib, vid) == {"lumiverb.video.scenes", "lumiverb.video.scene_descriptions"}
    c = _counts(lib, "lumiverb.video.description")
    assert (c["current"], c["stale"]) == (0, 1)  # written again
    assert not storage.abs_path(storage.scene_rep_key(tenant_id, library_id, vid, 12000)).exists()


def test_found_again_as_they_are_nothing_is_made_again(env, describer):
    lib = _library(env, "SceneSameAgain")
    vid, sha = _video_found_the_old_way(lib)
    _video_description_made(lib, vid, sha)
    old = _scenes(lib, vid)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 12000), (12000, 30000)])
    shown = _scenes(lib, vid)
    assert [(s["start_ms"], s["end_ms"], s["rep_frame_ms"], s["description"]) for s in shown] == [
        (s["start_ms"], s["end_ms"], s["rep_frame_ms"], s["description"]) for s in old]
    assert _made(lib, vid) == {"lumiverb.video.scenes", "lumiverb.video.scene_descriptions",
                               "lumiverb.video.description"}
    assert _counts(lib, "lumiverb.video.description")["current"] == 1


def test_a_scene_described_another_way_is_described_again_on_the_same_frame(env, describer):
    lib = _library(env, "SceneKeptButOld")
    client, headers, *_ = lib
    vid, sha = _video_found_the_old_way(lib)
    with _db(lib) as s:  # described with settings nothing describes with now
        s.execute(text("UPDATE video_scenes SET lineage = jsonb_set(lineage, '{settings_hash}', '\"0ld\"')"
                       " WHERE asset_id = :a"), {"a": vid})
        s.commit()
    old = _scenes(lib, vid)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 12000), (12000, 30000)])
    assert _scenes(lib, vid) == old  # not shown: described again first
    found = _scenes(lib, vid, describing=True)
    assert [(s["description"], s["lineage"]["settings_hash"]) for s in found] == [("a dog", "0ld")] * 2
    assert all(r.status_code == 200 for r in _describe(lib, vid, sha, found))
    assert [s["description"] for s in _scenes(lib, vid)] == ["a cat", "a cat"]


def test_with_nothing_to_describe_them_new_scenes_are_shown_once_found(env):
    lib = _library(env, "SceneRedoNoModel")
    vid, sha = _video_found_the_old_way(lib)
    assert _search_hit(lib, vid, "dog")[0] == "scene"
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 30000)], frame=500)
    (shown,) = _scenes(lib, vid)
    assert (shown["start_ms"], shown["end_ms"], shown["description"]) == (0, 30000, None)
    assert vid not in _found(lib, "dog")  # the old ones went, and what they said with them
    assert _lineage(lib, vid) == {"lumiverb.video.scenes"}  # described once a model is set


def test_a_failed_redo_leaves_the_scenes_shown(env, describer):
    lib = _library(env, "SceneRedoFails")
    client, headers, *_ = lib
    vid, sha = _video_found_the_old_way(lib)
    old = _scenes(lib, vid)
    assert _start(lib, vid, redo=True, lineage=_want(lib, "lumiverb.video.scenes", sha)).status_code == 200
    w = client.post(f"/v1/video/{vid}/chunks/next", headers=headers).json()
    r = client.post(f"/v1/video/chunks/{w['chunk_id']}/fail", json={"worker_id": w["worker_id"],
                                                                    "error_message": "no frames"}, headers=headers)
    assert r.status_code == 200, r.text
    assert _scenes(lib, vid) == old and _lineage(lib, vid) == {"lumiverb.video.scenes", "lumiverb.video.scene_descriptions"}


def test_a_redo_sent_again_changes_nothing(env, describer):
    lib = _library(env, "SceneRedoTwice")
    vid, sha = _video_found_the_old_way(lib)
    old = _scenes(lib, vid)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    # Under way beside the old ones: a second redo leaves the chunks to finish.
    client, headers, *_ = lib
    assert client.post(f"/v1/video/{vid}/chunks/next", headers=headers).status_code == 200
    r = _start(lib, vid, redo=True, lineage=new)
    assert r.status_code == 200 and r.json()["already_initialized"] is True, r.text
    with _db(lib) as s:
        s.execute(text("UPDATE video_index_chunks SET status = 'pending', worker_id = NULL WHERE asset_id = :a"),
                  {"a": vid})
        s.commit()
    _find(lib, vid, new, [(0, 30000)], frame=500)
    # Found this way already, waiting to be described: nothing to start again.
    r = _start(lib, vid, redo=True, lineage=new)
    assert r.status_code == 200 and r.json()["already_initialized"] is True, r.text
    assert _scenes(lib, vid) == old and len(_scenes(lib, vid, describing=True)) == 1
    assert _lineage(lib, vid) == {"lumiverb.video.scenes"}


def test_another_redo_drops_the_last_ones_staged_never_the_ones_shown(env, describer):
    lib = _library(env, "SceneRedoAgain")
    vid, sha = _video_found_the_old_way(lib)
    old = _scenes(lib, vid)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 30000)], frame=500)
    # Found by a run with settings that aren't the account's now (then changed again).
    with _db(lib) as s:
        s.execute(text("UPDATE video_index_chunks SET run = jsonb_set(run, '{settings_hash}', '\"0ther\"')"
                       " WHERE asset_id = :a"), {"a": vid})
        s.execute(text("UPDATE artifact_lineage SET settings_hash = '0ther' WHERE asset_id = :a"
                       " AND artifact = 'lumiverb.video.scenes'"), {"a": vid})
        s.commit()
    r = _start(lib, vid, redo=True, lineage=new)
    assert r.status_code == 200 and r.json()["already_initialized"] is False, r.text
    assert _scenes(lib, vid) == old and _scenes(lib, vid, describing=True) == old
    with _db(lib) as s:
        assert s.execute(text("SELECT count(*) FROM video_scenes WHERE asset_id = :a AND staged IS NOT NULL"),
                         {"a": vid}).scalar() == 0


# Scenes' CLIP vectors (src/producers/scene_likeness): of each one's frame alone, as its description is.
LIKENESS = "lumiverb.video.scene_likeness"
MODEL = "ViT-B-32-openai"


def _embed(lib, vid: str, sha: str, scenes: list[dict]) -> dict:
    """Each scene's picture's vector, saved as the producer saves them: 512 numbers, each its frame's
    seconds and a quarter (POST /v1/video/{id}/scene-likeness)."""
    client, headers, *_ = lib
    r = client.post(f"/v1/video/{vid}/scene-likeness", headers=headers, json={
        "scenes": [{"scene_id": s["scene_id"], "vector": [s["rep_frame_ms"] / 1000 + 0.25] * 512} for s in scenes],
        "model_id": CLIP_MODEL_ID, "model_version": MODEL, "lineage": _want(lib, LIKENESS, sha)})
    assert r.status_code == 200, r.text
    return r.json()


def _vector_from(lib, scene: dict) -> float | None:
    """The frame (its seconds) a scene's vector was made of, as _embed made it; None: it has none."""
    with _db(lib) as s:
        first = s.execute(text("SELECT (CAST(likeness AS real[]))[1] FROM video_scenes WHERE scene_id = :s"),
                          {"s": scene["scene_id"]}).scalar()
    return None if first is None else first - 0.25


def test_a_scene_found_again_on_a_frame_already_embedded_keeps_its_vector(env, describer):
    # Its vector is of that frame alone: the same frame makes the same vector, so only new frames are embedded.
    lib = _library(env, "SceneKeepsLikeness")
    vid, sha = _video_found_the_old_way(lib)  # (0, 12 s) on 0 ms and (12 s, 30 s) on 12 s, described
    assert _embed(lib, vid, sha, _scenes(lib, vid))["made"] is True
    assert _counts(lib, LIKENESS)["current"] == 1
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 20000), (20000, 30000)], frame=[0, 500])  # the first on 0 ms, as the first old one
    kept, fresh = _scenes(lib, vid, describing=True)
    assert (kept["likeness_model"], _vector_from(lib, kept)) == (MODEL, 0)
    assert (fresh["likeness_model"], _vector_from(lib, fresh)) == (None, None)
    # Its new frame has none: the video is missing its vectors (not current, though its lineage stays) until
    # that one is embedded; nothing goes with its scenes being found again.
    c = _counts(lib, LIKENESS)
    assert (c["current"], c["missing"], c["stale"]) == (0, 1, 0) and _due(lib, LIKENESS) == [vid]
    assert _embed(lib, vid, sha, [fresh]) == {"saved": 1, "gone": 0, "made": True}
    assert _counts(lib, LIKENESS)["current"] == 1 and _due(lib, LIKENESS) == []
    # Described: shown, each with its vector.
    (r,) = _describe(lib, vid, sha, [fresh])
    assert r.status_code == 200, r.text
    assert [(s["start_ms"], s["likeness_model"], _vector_from(lib, s)) for s in _scenes(lib, vid)] == [
        (0, MODEL, 0), (20000, MODEL, 20.5)]
    assert _counts(lib, LIKENESS)["current"] == 1


def test_found_again_on_frames_already_embedded_nothing_is_embedded_again(env, describer):
    lib = _library(env, "SceneLikenessAllKept")
    vid, sha = _video_found_the_old_way(lib)
    _embed(lib, vid, sha, _scenes(lib, vid))
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 30000)])  # the two merged into one, on the first one's frame: shown at once
    (shown,) = _scenes(lib, vid)
    assert (shown["start_ms"], shown["end_ms"], shown["likeness_model"], _vector_from(lib, shown)) == (
        0, 30000, MODEL, 0)
    assert _counts(lib, LIKENESS)["current"] == 1 and _due(lib, LIKENESS) == []


def test_while_a_redos_scenes_wait_to_be_described_theirs_are_the_vectors_made(env, describer):
    # The scenes shown go once the new ones are described: what's embedded is what the describer works on, so a
    # video whose shown scenes never had vectors isn't handed out again and again meanwhile.
    lib = _library(env, "SceneLikenessDuringRedo")
    vid, sha = _video_found_the_old_way(lib)  # shown and described, never embedded
    old = _scenes(lib, vid)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 30000)], frame=500)  # a new frame: described next, the old ones shown meanwhile
    (found,) = _scenes(lib, vid, describing=True)
    assert _due(lib, LIKENESS) == [vid]
    assert _embed(lib, vid, sha, [found]) == {"saved": 1, "gone": 0, "made": True}
    assert _due(lib, LIKENESS) == [] and _counts(lib, LIKENESS)["current"] == 1
    assert [s["likeness_model"] for s in _scenes(lib, vid)] == [None, None]  # still shown, until it's described
    (r,) = _describe(lib, vid, sha, [found])
    assert r.status_code == 200, r.text
    assert [(s["scene_id"], s["likeness_model"]) for s in _scenes(lib, vid)] == [(found["scene_id"], MODEL)]
    # The old scenes' vectors, sent late: passed by, they're gone.
    assert _embed(lib, vid, sha, old) == {"saved": 0, "gone": 2, "made": True}


def test_a_redo_must_say_how_the_scenes_will_be_found(env):
    lib = _library(env, "SceneRedoSays")
    vid, _ = _video_found_the_old_way(lib)
    r = _start(lib, vid, redo=True)
    assert r.status_code == 422 and r.json()["error"]["code"] == "lineage_required", r.text
    assert len(_scenes(lib, vid)) == 2  # nothing dropped


def _detail(lib, value):
    client, headers, *_ = lib
    r = client.put("/v1/producers/lumiverb.video.scenes/settings", json={"settings": {"detail": value}}, headers=headers)
    assert r.status_code == 200, r.text  # never a 409: a level redoes nothing by itself


def _found_at(lib, name: str, level: int) -> str:
    """A video whose scenes were found, as now but at this level (0 low, 1 normal, 2 high)."""
    client, headers, *_ = lib
    sha = _sha()
    vid = _ingest_with(lib, name, sha, None, media_type="video")
    with _db(lib) as s:
        s.execute(text("UPDATE assets SET duration_sec = 30, analysis_proxy_key = 'k' WHERE asset_id = :a"),
                  {"a": vid})
        s.commit()
    assert _start(lib, vid).status_code == 200
    _find(lib, vid, {**_want(lib, "lumiverb.video.scenes", sha), "level": level}, [(0, 30000)])
    return vid


def _level(lib, vid: str):
    with _db(lib) as s:
        return s.execute(text("SELECT level FROM artifact_lineage WHERE asset_id = :a AND artifact = 'lumiverb.video.scenes'"),
                         {"a": vid}).scalar()


def test_scenes_record_the_detail_they_were_found_at_and_must_say_it(env):
    lib = _library(env, "SceneLevel")
    vid = _found_at(lib, "high.mov", 2)
    assert _level(lib, vid) == 2
    client, headers, *_ = lib
    other = _ingest_with(lib, "unsaid.mov", _sha(), None, media_type="video")
    assert _start(lib, other).status_code == 200
    w = client.post(f"/v1/video/{other}/chunks/next", headers=headers).json()
    unsaid = {k: v for k, v in _want(lib, "lumiverb.video.scenes", None).items() if k != "level"}
    r = client.post(f"/v1/video/chunks/{w['chunk_id']}/complete",
                    json={"worker_id": w["worker_id"], "scenes": [], "lineage": unsaid}, headers=headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "lineage_required", r.text


def test_raising_detail_redoes_nothing_and_counts_the_videos_below_it(env):
    lib = _library(env, "SceneUp")
    vid = _found_at(lib, "normal.mov", 1)
    try:
        assert _counts(lib, "lumiverb.video.scenes")["current"] == 1
        _detail(lib, "high")
        c = _counts(lib, "lumiverb.video.scenes")
        assert (c["below"], c["current"], c["stale"], c["missing"]) == (1, 0, 0, 0)
        assert _due(lib, "redo:lumiverb.video.scenes") == [] and _due(lib, "lumiverb.video.scenes") == []  # out of date, not redone
        _detail(lib, "low")  # dialling down costs nothing: made higher is current
        c = _counts(lib, "lumiverb.video.scenes")
        assert (c["below"], c["current"]) == (0, 1)
    finally:
        _detail(lib, None)
    assert _level(lib, vid) == 1


def test_videos_below_the_detail_are_redone_only_when_asked_by_name_or_all(env):
    lib = _library(env, "SceneRedoBelow")
    client, headers, library_id, *_ = lib
    low, high = _found_at(lib, "low.mov", 0), _found_at(lib, "high.mov", 2)
    url = "/v1/producers/lumiverb.video.scenes/below/redo"
    try:
        _detail(lib, "high")
        assert _counts(lib, "lumiverb.video.scenes")["below"] == 1
        for body in ({}, {"asset_ids": [low], "all": True}):  # the target is named, never inferred
            r = client.post(url, json=body, headers=headers)
            assert r.status_code == 400 and r.json()["error"]["code"] == "scope_required", r.text
        r = client.post("/v1/producers/lumiverb.video.transcript/below/redo", json={"all": True}, headers=headers)
        assert r.status_code == 409 and r.json()["error"]["code"] == "no_level", r.text
        assert client.post(url, json={"asset_ids": [high]}, headers=headers).json()["redo"] == 0  # not below
        assert _due(lib, "redo:lumiverb.video.scenes") == []
        # Every one below in this library (the account's other libraries have theirs).
        r = client.post(url, json={"all": True, "library_id": library_id}, headers=headers)
        assert r.status_code == 200 and r.json()["redo"] == 1, r.text
        c = _counts(lib, "lumiverb.video.scenes")
        assert (c["below"], c["stale"]) == (0, 1)
        assert _due(lib, "redo:lumiverb.video.scenes") == [low]  # redone as any redo is, at the detail now
    finally:
        _detail(lib, None)


def test_scenes_alike_are_merged_when_the_last_chunk_completes(env):
    lib = _library(env, "SceneMerge")
    client, headers, *_ = lib
    sha = _sha()
    vid = _ingest_with(lib, "merge.mov", sha, None, media_type="video")
    with _db(lib) as s:
        s.execute(text("UPDATE assets SET duration_sec = 60, analysis_proxy_key = 'k' WHERE asset_id = :a"),
                  {"a": vid})
        s.commit()
    r = client.post(f"/v1/video/{vid}/chunks", json={"duration_sec": 60.0, "scene_sec": 15.0}, headers=headers)
    assert r.json()["chunk_count"] == 2  # two windows a chunk
    bits = lambda n: f"{(1 << n) - 1:016x}"  # noqa: E731 — a 64-bit hash, n bits from bits(0)
    # A talking head in two windows, then a cut to the beach, in two (Normal: alike within 14 bits).
    found = {0: [(0, 15000, bits(0)), (15000, 30000, bits(12))], 1: [(30000, 45000, bits(60)),
                                                                     (45000, 60000, bits(50))]}
    made = _want(lib, "lumiverb.video.scenes", sha)
    for _ in found:
        w = client.post(f"/v1/video/{vid}/chunks/next", headers=headers).json()
        r = client.post(f"/v1/video/chunks/{w['chunk_id']}/complete", json={
            "worker_id": w["worker_id"], "lineage": made,
            "scenes": [{"start_ms": a, "end_ms": b, "rep_frame_ms": a + 1000, "phash": h}
                       for a, b, h in found[w["chunk_index"]]]}, headers=headers)
        assert r.status_code == 200, r.text
        if w["chunk_index"] == 0:  # not found yet: nothing described sees the four
            assert len(_scenes(lib, vid)) == 2 and _counts(lib, "lumiverb.video.scene_descriptions")["applicable"] == 0
    scenes = _scenes(lib, vid)
    assert [(s["start_ms"], s["end_ms"], s["rep_frame_ms"]) for s in scenes] == [(0, 30000, 1000),
                                                                               (30000, 60000, 31000)]
    with _db(lib) as s:
        assert [r[0] for r in s.execute(text("SELECT scene_index FROM video_scenes WHERE asset_id = :a"
                                             " ORDER BY start_ms"), {"a": vid})] == [0, 1]
    assert _counts(lib, "lumiverb.video.scenes")["current"] == 1
    assert _counts(lib, "lumiverb.video.scene_descriptions")["missing"] == 1  # the two kept are described next


def test_a_redo_with_settings_that_arent_the_accounts_now_starts_nothing_over(env):
    """A scheduler that read the settings before they changed again: its redo
    would record settings already stale and be done twice."""
    lib = _library(env, "SceneRedoOld")
    vid, sha = _video_found_the_old_way(lib)
    r = _start(lib, vid, redo=True, lineage={**_want(lib, "lumiverb.video.scenes", sha), "settings_hash": "n0tn0w"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "settings_changed", r.text
    assert len(_scenes(lib, vid)) == 2


def test_only_editors_start_a_clip_over(env):
    from tests.test_archive_trash_safety import _key_with_role

    lib = _library(env, "SceneRedoViewer")
    vid, sha = _video_found_the_old_way(lib)
    client, *_ = lib
    r = client.post(f"/v1/video/{vid}/chunks", json={"duration_sec": 30.0, "scene_sec": 30.0, "redo": True,
                                                      "lineage": _want(lib, "lumiverb.video.scenes", sha)},
                    headers=_key_with_role(env, "viewer"))
    assert r.status_code == 403, r.text
    assert len(_scenes(lib, vid)) == 2


def test_a_chunk_from_before_the_redo_saves_nothing(env):
    lib = _library(env, "SceneRedoLate")
    client, headers, *_ = lib
    vid, sha = _video_found_the_old_way(lib)
    shown = _scenes(lib, vid)
    old = {**_want(lib, "lumiverb.video.scenes", sha), "settings_hash": OLD}
    # An old run's chunk, claimed again before the redo began.
    with _db(lib) as s:
        s.execute(text("UPDATE video_index_chunks SET status = 'pending', worker_id = NULL WHERE asset_id = :a"),
                  {"a": vid})
        s.commit()
    w = client.post(f"/v1/video/{vid}/chunks/next", headers=headers).json()
    with _db(lib) as s:  # back to found, as the old run left it
        s.execute(text("UPDATE video_index_chunks SET status = 'completed' WHERE asset_id = :a"), {"a": vid})
        s.commit()
    assert _start(lib, vid, redo=True, lineage=_want(lib, "lumiverb.video.scenes", sha)).status_code == 200
    r = client.post(f"/v1/video/chunks/{w['chunk_id']}/complete", headers=headers, json={
        "worker_id": w["worker_id"], "lineage": old,
        "scenes": [{"start_ms": 0, "end_ms": 30000, "rep_frame_ms": 0}]})
    assert r.status_code == 404, r.text
    assert _scenes(lib, vid) == shown and _scenes(lib, vid, describing=True) == shown


def _found_again_and_described(lib) -> tuple[str, str, list[dict]]:
    """A video whose scenes were found again and the new ones described, so
    they're shown: its id, its hash, and the old scenes, gone now."""
    vid, sha = _video_found_the_old_way(lib)
    old = _scenes(lib, vid)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 30000)], frame=500)
    assert all(r.status_code == 200 for r in _describe(lib, vid, sha, _scenes(lib, vid, describing=True)))
    assert [s["start_ms"] for s in _scenes(lib, vid)] == [0] and _scenes(lib, vid)[0]["end_ms"] == 30000
    return vid, sha, old


def test_describing_a_scene_that_was_dropped_says_its_gone(env, describer):
    lib = _library(env, "SceneGone")
    client, headers, *_ = lib
    vid, sha, old = _found_again_and_described(lib)
    r = client.patch(f"/v1/video/scenes/{old[0]['scene_id']}", json={
        "model_id": "m", "model_version": "1", "description": "late", "tags": [],
        "lineage": _want(lib, "lumiverb.video.scene_descriptions", sha)}, headers=headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "scene_gone", r.text
    assert _scenes(lib, vid)[0]["description"] == "a cat"
    assert vid not in _found(lib, "late") and _search_hit(lib, vid, "cat")[0] == "scene"


def test_a_scene_found_again_is_searchable_once_its_shown(env, describer):
    lib = _library(env, "SceneStagedSync")
    vid, sha = _video_found_the_old_way(lib)
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 20000), (20000, 30000)], frame=500)
    first, second = _scenes(lib, vid, describing=True)
    (r,) = _describe(lib, vid, sha, [first])
    assert r.status_code == 200, r.text
    # Described, but not shown yet: not found, and the scenes shown still are.
    assert len(_scenes(lib, vid)) == 2 and _scenes(lib, vid)[0]["description"] == "a dog"
    assert vid not in _found(lib, "cat")
    assert _search_hit(lib, vid, "dog")[0] == "scene"

    (r,) = _describe(lib, vid, sha, [second])  # the last one: swapped in, so found
    assert r.status_code == 200, r.text
    assert _search_hit(lib, vid, "cat")[0] == "scene" and vid not in _found(lib, "dog")


def test_found_again_deletes_only_images_at_keys_the_server_makes(env, tmp_path, describer):
    """A scene's proxy_key and thumbnail_key are what a client sent: never paths to delete."""
    lib = _library(env, "SceneRedoKeys")
    client, headers, library_id, storage, tenant_id, _ = lib
    sha = _sha()
    vid = _ingest_with(lib, "v.mov", sha, None, media_type="video")
    with _db(lib) as s:
        s.execute(text("UPDATE assets SET duration_sec = 30, analysis_proxy_key = 'k' WHERE asset_id = :a"),
                  {"a": vid})
        s.commit()
    outside = tmp_path / "not-a-scene.txt"  # named by an absolute key
    outside.write_text("keep me")
    beside = storage.abs_path("x").parent.parent / f"beside-{vid}.txt"  # named by a ../ key
    beside.write_text("keep me too")
    assert _start(lib, vid).status_code == 200
    w = client.post(f"/v1/video/{vid}/chunks/next", headers=headers).json()
    scene = {"start_ms": 0, "end_ms": 30000, "rep_frame_ms": 5000}
    for keys, status in (({"thumbnail_key": str(outside), "proxy_key": f"../{beside.name}"}, 400), ({}, 200)):
        r = client.post(f"/v1/video/chunks/{w['chunk_id']}/complete", headers=headers, json={
            "worker_id": w["worker_id"], "scenes": [{**scene, **keys}],
            "lineage": {**_want(lib, "lumiverb.video.scenes", sha), "settings_hash": OLD}})
        assert r.status_code == status, r.text
    image = storage.abs_path(storage.scene_rep_key(tenant_id, library_id, vid, 5000))
    storage.write(storage.scene_rep_key(tenant_id, library_id, vid, 5000), b"jpeg")
    new = _want(lib, "lumiverb.video.scenes", sha)
    assert _start(lib, vid, redo=True, lineage=new).status_code == 200
    _find(lib, vid, new, [(0, 30000)])
    assert all(r.status_code == 200 for r in _describe(lib, vid, sha, _scenes(lib, vid, describing=True)))
    assert [s["rep_frame_ms"] for s in _scenes(lib, vid)] == [0] and not image.exists()
    assert outside.read_text() == "keep me" and beside.read_text() == "keep me too"


def test_a_scenes_search_sync_is_retired(env, describer):
    """A scene is searchable once saved: a scheduler from before asking for
    its sync is told what replaced it, whether the scene is shown or dropped."""
    lib = _library(env, "SceneGoneSync")
    client, headers, *_ = lib
    vid, _, old = _found_again_and_described(lib)
    for scene_id in (old[0]["scene_id"], _scenes(lib, vid)[0]["scene_id"]):
        r = client.post(f"/v1/video/scenes/{scene_id}/sync", json={"asset_id": vid}, headers=headers)
        assert r.status_code == 410, r.text
        assert r.json()["error"]["code"] == "gone"
        assert r.json()["error"]["details"] == {"replaced_by": ["PATCH /v1/video/scenes/{scene_id}"]}
