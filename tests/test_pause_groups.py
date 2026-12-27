# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Pausing by kind of work (Robert, Dec 22: "Pause… ▸ All / Scanning / AI and video").

Two group pauses, each a row of its own like Pause all (lineage.pauses):
"scans" holds every library's scans, "ai_video" every switch whose work is
an AI job's or holds the GPU video is decoded on (ai_video_targets). Taken
through POST /v1/producers/{scans|ai_video}/pause with minutes, as Pause
all. Whichever pause holds a thing longest holds it: a group never shortens
or ends a pause set on its own. What a group holds can't be resumed alone
(409 held_by), nor a group while Pause all is on.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine

from src.shared.producers import FOREVER, PRODUCERS, ai_video_targets, pause_targets
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_library_scans_pause import PAUSE as SCANS_PAUSE
from tests.test_library_scans_pause import RESUME as SCANS_RESUME
from tests.test_library_scans_pause import _row
from tests.test_processing_pause_api import _queue
from tests.test_reconciler import _library
from tests.test_timed_pause import (  # noqa: F401
    _about,
    _for,
    _paused,
    _rows,
    later,
    move_clock,
    resumed,  # noqa: F401
)

UNTIL_RESUMED = {"scope": "work", "minutes": FOREVER}
WORK = {"scope": "work"}
DESCRIBE, CAPTURE, PROXY = "lumiverb.image.description", "lumiverb.capture_time", "lumiverb.video.analysis_proxy"


def _switch(q: dict, target: str) -> dict:
    [s] = [s for s in q["switches"] if s["target"] == target]
    return s


# --- what each holds -------------------------------------------------------------------------------------


@pytest.mark.fast
def test_ai_video_holds_ai_jobs_and_gpu_video_work_never_the_light_ones_upkeep_or_plug_ins():
    held = set(ai_video_targets())
    for artifact in pause_targets():
        p = PRODUCERS.get(artifact)
        uses_ai_or_gpu = p is not None and bool(p.job or (p.pool and (p.pool.job or p.pool.gpu_hold)))
        assert (artifact in held) == (uses_ai_or_gpu and not p.plugin), artifact
    assert {"lumiverb.image.description", "lumiverb.image.likeness", "lumiverb.image.faces",
            "lumiverb.video.transcript", PROXY, "lumiverb.video.scenes"} <= held
    assert not {"upkeep", CAPTURE, "lumiverb.video.format", "lumiverb.live_photo",
                "lumiverb.location.guess"} & held
    assert held <= set(pause_targets())  # a switch each


@pytest.mark.fast
def test_a_plug_ins_work_is_never_held_by_ai_and_video(monkeypatch):
    from dataclasses import replace

    import src.shared.producers as shared

    real = dict(shared.PRODUCERS)
    plugin = replace(real[DESCRIBE], artifact="acme.describe", plugin="acme")
    monkeypatch.setattr(shared, "PRODUCERS", {**real, "acme.describe": plugin})
    assert "acme.describe" not in shared.ai_video_targets() and DESCRIBE in shared.ai_video_targets()


# --- pausing and reading -----------------------------------------------------------------------------------


@pytest.mark.slow
def test_ai_and_video_for_a_while_holds_its_switches_and_nothing_else(env, resumed):
    client, headers, library_id, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(120), headers=headers).status_code == 204
    q = _queue(env)
    switches, libraries = _paused(q)
    assert set(switches) == set(ai_video_targets()) and libraries == []
    assert q["state"] == "partly" and q["paused_all"] is False and q["ends_in"] == 0
    assert set(q["groups"]) == {"ai_video"} and _about(q["groups"]["ai_video"], 120)
    assert all(_about(_switch(q, t)["ends_in"], 120) for t in ai_video_targets())
    assert {s["target"] for s in q["switches"] if s["held_by"] == "ai_video"} == set(ai_video_targets())
    assert not any(s["held_by"] for s in q["switches"] if s["target"] not in ai_video_targets())
    assert not any(lib["held_by"] for lib in q["libraries"])
    assert ("ai_video", True, False) in _rows(env)  # a row of its own, not one per switch
    assert not {t for t, *_ in _rows(env)} & set(pause_targets())


@pytest.mark.slow
def test_scanning_for_a_while_holds_every_librarys_scans_and_nothing_else(env, resumed):
    client, headers, library_id, *_ = env
    other = _library(env, "HeldByScanning")[2]
    assert client.post("/v1/producers/scans/pause", json=_for(30), headers=headers).status_code == 204
    q = _queue(env)
    switches, libraries = _paused(q)
    assert switches == [] and {library_id, other} <= set(libraries)
    assert set(q["groups"]) == {"scans"} and _about(q["groups"]["scans"], 30)
    assert _about(_row(env, other)["ends_in"], 30) and _row(env, other)["held_by"] == "scans"
    assert not any(s["held_by"] for s in q["switches"])
    # A library added while it holds is held too: it's a row, not a pause written into each library.
    added = _library(env, "AddedWhileHeld")[2]
    assert _row(env, added)["paused"] is True
    r = client.post(f"/v1/libraries/{added}/scans", json={"scope": "", "media_type": "all", "moves": "skip"},
                    headers=headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "scans_paused", r.text


@pytest.mark.slow
def test_pausing_a_group_again_takes_the_latest_choice(env, resumed):
    client, headers, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(120), headers=headers).status_code == 204
    assert client.post("/v1/producers/ai_video/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    assert _queue(env)["groups"] == {"ai_video": FOREVER}
    assert client.post("/v1/producers/ai_video/pause", json=_for(10), headers=headers).status_code == 204
    assert _about(_queue(env)["groups"]["ai_video"], 10)


@pytest.mark.slow
def test_a_group_never_shortens_or_ends_a_pause_set_on_its_own(env, resumed):
    client, headers, library_id, *_ = env
    assert client.post(f"/v1/producers/{DESCRIBE}/pause", json=UNTIL_RESUMED, headers=headers).status_code == 204
    assert client.post(SCANS_PAUSE, json={"library_ids": [library_id], "minutes": FOREVER},
                       headers=headers).status_code == 204
    assert client.post(f"/v1/producers/{PROXY}/pause", json=_for(10), headers=headers).status_code == 204
    assert client.post("/v1/producers/ai_video/pause", json=_for(60), headers=headers).status_code == 204
    assert client.post("/v1/producers/scans/pause", json=_for(60), headers=headers).status_code == 204
    q = _queue(env)
    assert _switch(q, DESCRIBE)["ends_in"] == FOREVER  # its own, longer
    assert _about(_switch(q, PROXY)["ends_in"], 60)  # the group's, longer than its own 10 minutes
    assert _row(env, library_id)["ends_in"] == FOREVER
    for group in ("ai_video", "scans"):
        assert client.post(f"/v1/producers/{group}/resume", json=WORK, headers=headers).status_code == 204
    q = _queue(env)
    assert q["groups"] == {}
    assert _switch(q, DESCRIBE)["ends_in"] == FOREVER and _row(env, library_id)["ends_in"] == FOREVER
    assert _about(_switch(q, PROXY)["ends_in"], 10)  # its own again
    assert set(_paused(q)[0]) == {DESCRIBE, PROXY}


@pytest.mark.slow
def test_a_group_ends_by_itself(env, later, resumed):
    client, headers, library_id, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(2), headers=headers).status_code == 204
    assert client.post("/v1/producers/scans/pause", json=_for(2), headers=headers).status_code == 204
    later(3)
    q = _queue(env)
    assert q["groups"] == {} and _paused(q) == ([], []) and q["state"] == "running"


@pytest.mark.slow
def test_pause_all_and_a_group_hold_together_for_the_longer(env, later, resumed):
    client, headers, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(120), headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(30), headers=headers).status_code == 204
    q = _queue(env)
    assert _about(_switch(q, DESCRIBE)["ends_in"], 120) and _about(_switch(q, CAPTURE)["ends_in"], 30)
    later(31)
    q = _queue(env)
    assert set(_paused(q)[0]) == set(ai_video_targets()) and q["paused_all"] is False


# --- resuming ----------------------------------------------------------------------------------------------


@pytest.mark.slow
def test_what_a_group_holds_isnt_resumed_alone(env, resumed):
    client, headers, library_id, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(60), headers=headers).status_code == 204
    assert client.post("/v1/producers/scans/pause", json=_for(90), headers=headers).status_code == 204
    r = client.post(f"/v1/producers/{DESCRIBE}/resume", json=WORK, headers=headers)
    assert r.status_code == 409, r.text
    error = r.json()["error"]
    assert error["code"] == "held_by" and error["details"]["held_by"] == "ai_video"
    assert _about(error["details"]["ends_in"], 60) and "AI and video" in error["message"]
    for body in ({"library_ids": [library_id]}, {"all": True}):
        r = client.post(SCANS_RESUME, json=body, headers=headers)
        assert r.status_code == 409 and r.json()["error"]["details"]["held_by"] == "scans", r.text
    # What it doesn't hold resumes as ever.
    assert client.post(f"/v1/producers/{CAPTURE}/pause", json=_for(5), headers=headers).status_code == 204
    assert client.post(f"/v1/producers/{CAPTURE}/resume", json=WORK, headers=headers).status_code == 204
    q = _queue(env)
    assert set(_paused(q)[0]) == set(ai_video_targets()) and set(q["groups"]) == {"ai_video", "scans"}


@pytest.mark.slow
def test_a_group_isnt_resumed_while_pause_all_holds_it_and_pause_all_isnt_split(env, resumed):
    client, headers, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(60), headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(30), headers=headers).status_code == 204
    before = _rows(env)
    r = client.post("/v1/producers/ai_video/resume", json=WORK, headers=headers)
    assert r.status_code == 409 and r.json()["error"]["details"]["held_by"] == "all", r.text
    assert _about(r.json()["error"]["details"]["ends_in"], 30)
    r = client.post("/v1/producers/scans/resume", json=WORK, headers=headers)  # not on: Pause all still holds it
    assert r.status_code == 409 and r.json()["error"]["details"]["held_by"] == "all", r.text
    assert _rows(env) == before and _queue(env)["paused_all"] is True
    # Resume all ends every pause, the groups too.
    assert client.post("/v1/producers/all/resume", json=WORK, headers=headers).status_code == 204
    q = _queue(env)
    assert q["groups"] == {} and q["state"] == "running" and _rows(env) == []


@pytest.mark.slow
def test_resuming_what_pause_all_holds_alone_leaves_a_group_as_it_was(env, resumed):
    client, headers, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(120), headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(30), headers=headers).status_code == 204
    assert client.post(f"/v1/producers/{CAPTURE}/resume", json=WORK, headers=headers).status_code == 204
    q = _queue(env)
    assert q["paused_all"] is False and not _switch(q, CAPTURE)["paused"]
    assert _about(q["groups"]["ai_video"], 120) and _about(_switch(q, DESCRIBE)["ends_in"], 120)


@pytest.mark.slow
@pytest.mark.parametrize("pause_all", [30, FOREVER])
def test_splitting_pause_all_never_moves_a_groups_end_or_makes_it_pause_alls(env, later, resumed, pause_all):
    """A group ending before Pause all keeps its own end when Pause all is split (one switch resumed alone),
    isn't made Pause all's (of_all), and so outlives Pause all chosen again (table review, Dec 22)."""
    client, headers, *_ = env
    assert client.post("/v1/producers/ai_video/pause", json=_for(10), headers=headers).status_code == 204
    assert client.post("/v1/producers/scans/pause", json=_for(10), headers=headers).status_code == 204
    assert client.post("/v1/producers/all/pause", json=_for(pause_all), headers=headers).status_code == 204
    assert client.post(f"/v1/producers/{CAPTURE}/resume", json=WORK, headers=headers).status_code == 204
    rows = {r[0]: r for r in _rows(env)}
    assert rows["ai_video"] == ("ai_video", True, False) and rows["scans"] == ("scans", True, False), rows
    q = _queue(env)
    assert _about(q["groups"]["ai_video"], 10) and _about(q["groups"]["scans"], 10), q["groups"]
    # What's left of Pause all holds the rest for its own end, the group's switches too.
    left = (pause_all - 1) * 60 if pause_all != FOREVER else FOREVER
    assert _switch(q, DESCRIBE)["ends_in"] >= left and not _switch(q, CAPTURE)["paused"]
    # Pause all again: the groups are still there, theirs.
    assert client.post("/v1/producers/all/pause", json=_for(pause_all), headers=headers).status_code == 204
    rows = {r[0]: r for r in _rows(env)}
    assert rows["ai_video"] == ("ai_video", True, False) and rows["scans"] == ("scans", True, False), rows
    # And they end when they were set to, Pause all resumed meanwhile.
    assert client.post("/v1/producers/all/resume", json=WORK, headers=headers).status_code == 204
    assert _rows(env) == []


@pytest.mark.slow
def test_a_group_pauses_work_only_for_a_minute_to_a_week_or_until_resumed(env, resumed):
    client, headers, *_ = env
    for group in ("scans", "ai_video"):
        r = client.post(f"/v1/producers/{group}/pause", json={"scope": "redo"}, headers=headers)
        assert r.status_code == 422 and r.json()["error"]["code"] == "bad_scope", r.text
        r = client.post(f"/v1/producers/{group}/pause", json=WORK, headers=headers)
        assert r.status_code == 422 and r.json()["error"]["code"] == "minutes_required", r.text
        for minutes in (0, -1, 7 * 24 * 60 + 1, True):
            r = client.post(f"/v1/producers/{group}/pause", json=_for(minutes), headers=headers)
            assert r.status_code == 422, (minutes, r.text)
        r = client.post(f"/v1/producers/{group}/resume", json=_for(5), headers=headers)
        assert r.status_code == 422, r.text
    assert _rows(env) == []


# --- reader devices ----------------------------------------------------------------------------------------


@pytest.mark.slow
def test_a_reader_is_told_a_groups_end_for_what_it_holds(env, later, resumed):
    client, headers, library_id, *_ = env

    def changes() -> dict:
        r = client.get(f"/v1/libraries/{library_id}/reader-changes", params={"since": 0}, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    mark = changes()["mark"]
    assert client.post(f"/v1/producers/{PROXY}/pause", json=_for(10), headers=headers).status_code == 204
    assert client.post("/v1/producers/ai_video/pause", json=_for(60), headers=headers).status_code == 204
    told = changes()
    assert told["mark"] != mark  # a group's pause moves the reader's mark, as any pause does
    assert PROXY in told["paused"]["work"] and _about(told["paused"]["ends_in"][PROXY], 60)
    assert CAPTURE not in told["paused"]["work"]
    later(61)
    told = changes()
    assert PROXY not in told["paused"]["work"]


@pytest.mark.slow
def test_a_reader_scans_again_at_the_first_check_in_after_scanning_ends(env, later, resumed):
    """A reader device is told scans_paused at each check-in (check_ins.check_in asks lineage.pauses),
    about a minute apart: held while Scanning is on, free at the first check-in after it ends."""
    from sqlalchemy.orm import Session

    from src.server.repository import lineage

    client, headers, library_id, *_ = env
    assert client.post("/v1/producers/scans/pause", json=_for(2), headers=headers).status_code == 204
    engine = create_engine(env[5])
    try:
        with Session(engine) as session:
            assert lineage.pauses(session).scans_paused(library_id)
            later(3)
            assert not lineage.pauses(session).scans_paused(library_id)
    finally:
        engine.dispose()


# --- the graphics card ---------------------------------------------------------------------------------


@pytest.mark.fast
def test_ai_and_video_lets_go_of_the_built_in_models_at_once():
    from unittest.mock import MagicMock

    from src.server.scheduler.models import Models

    faces = MagicMock()
    models = Models(clip_factory=lambda m, p: object(), face_factory=lambda: faces, clock=lambda: 0.0)
    clip = models.clip("ViT-B-32", "openai")
    models.faces()
    models.let_go_of_idle()  # just used: kept
    faces.close_if_idle.assert_not_called()
    models.let_go_of_idle(at_once=True)
    faces.close_if_idle.assert_called_once()  # the process itself says no while a call is under way
    assert models.clip("ViT-B-32", "openai") is not clip


@pytest.mark.fast
def test_the_models_go_at_once_only_when_every_account_holds_ai_and_video_and_none_of_it_runs():
    from unittest.mock import MagicMock

    from src.server.scheduler.dispatch import Job
    from src.server.scheduler.service import ai_video_kinds
    from tests.test_scheduler_service import FakeAccount, Recorder, _scheduler

    accounts = {"t1": FakeAccount("t1"), "t2": FakeAccount("t2")}
    s = _scheduler(accounts, {}, Recorder(), held=set(ai_video_targets()))
    kinds = ai_video_kinds()
    from src.server.scheduler.kinds import KINDS

    assert {k.name for k in KINDS.values() if k.artifact == DESCRIBE} <= kinds  # its redo kind too
    assert not {k.name for k in KINDS.values() if k.artifact == CAPTURE} & kinds
    s._held = {"t1": set(kinds), "t2": set(kinds)}
    assert s._models_held(accounts)
    s._held["t2"] = set(kinds) - {sorted(kinds)[0]}
    assert not s._models_held(accounts)  # one account's work could still want them
    s._held["t2"] = set(kinds)
    s._running = {MagicMock(): Job("t1", sorted(kinds)[0], 0, ())}
    assert not s._models_held(accounts)  # a job of it still running: it finishes first
    s._running = {}
    assert not s._models_held({})

    # A tick reads what's paused, then lets go at once.
    s = _scheduler({"t1": FakeAccount("t1")}, {}, Recorder(), held=set(ai_video_targets()))
    s._models = MagicMock()
    s.tick()
    s._models.let_go_of_idle.assert_called_with(at_once=True)
    s = _scheduler({"t1": FakeAccount("t1")}, {}, Recorder(), held={CAPTURE})
    s._models = MagicMock()
    s.tick()
    s._models.let_go_of_idle.assert_called_with(at_once=False)


@pytest.mark.fast
def test_what_is_paused_not_read_holds_everything_but_never_lets_the_models_go_as_if_paused():
    """A failed read holds every kind so nothing starts, but nobody paused AI and video: the models aren't let go at
    once for it (table review, Dec 22); they go only when unused, as ever."""
    from unittest.mock import MagicMock

    from src.server.scheduler.service import ai_video_kinds
    from tests.test_scheduler_service import FakeAccount, Recorder, _scheduler

    s = _scheduler({"t1": FakeAccount("t1")}, {}, Recorder(), held=set(ai_video_targets()))
    s._models = MagicMock()
    s.tick()
    s._models.let_go_of_idle.assert_called_with(at_once=True)  # read: AI and video paused
    s._on_hold = MagicMock(side_effect=RuntimeError("the database is away"))
    held, everything = s._read_hold("t1")
    assert ai_video_kinds() <= held and everything  # nothing starts
    assert "t1" not in s._held and not s._models_held({"t1": FakeAccount("t1")})
    s._models.reset_mock()
    s.tick()
    s._models.let_go_of_idle.assert_called_with(at_once=False)


@pytest.mark.slow
def test_a_group_on_with_nothing_to_hold_yet_is_still_said(env, resumed, monkeypatch):
    """Scanning with no library yet: the queue says partly, so it's shown and resumed (table review, Dec 22)."""
    from src.server.repository.libraries import LibraryRepository

    client, headers, *_ = env
    monkeypatch.setattr(LibraryRepository, "active_brief", lambda self: [])
    assert _queue(env)["state"] == "running"
    assert client.post("/v1/producers/scans/pause", json=_for(30), headers=headers).status_code == 204
    q = _queue(env)
    assert q["state"] == "partly" and _about(q["groups"]["scans"], 30) and q["libraries"] == []


@pytest.mark.fast
def test_the_status_says_whether_this_server_uses_a_graphics_card():
    from unittest.mock import MagicMock

    from src.server.scheduler.service import Scheduler
    from tests.test_scheduler_service import FakeAccount

    def made(**kw) -> Scheduler:
        return Scheduler(lambda: {}, capacity={"scan": 1}, inline_refill=True, scan=MagicMock(),
                         write_status=lambda tenant_id, status: None, **kw)

    assert made().status("t1")["gpu_here"] is False
    # Renders decoding with Vulkan don't say: a software Vulkan driver (lavapipe) opens as a GPU would.
    assert made(gpu_decodes=1).status("t1")["gpu_here"] is False
    assert made(gpu_models=True).status("t1")["gpu_here"] is True  # the built-in models run on it
    s = made()
    sharing = FakeAccount("t1")
    sharing.shares_gpu = lambda: True  # an AI machine marked as sharing it (a local Ollama)
    s._share_the_gpu({"t1": sharing})
    assert s.status("t1")["gpu_here"] is True
    s._share_the_gpu({"t1": FakeAccount("t1")})
    assert s.status("t1")["gpu_here"] is False


@pytest.mark.fast
def test_an_account_shares_the_gpu_only_through_a_machine_marked_so_not_its_built_in_one():
    from types import SimpleNamespace

    from src.server.scheduler.account import Account

    def account(*machines) -> SimpleNamespace:
        pool = SimpleNamespace(machines=list(machines))
        return SimpleNamespace(guards={"a_job": SimpleNamespace(pool=pool)})  # by job; only the machines are read

    built_in = SimpleNamespace(shares_gpu=True, built_in=True)
    ollama = SimpleNamespace(shares_gpu=True, built_in=False)
    elsewhere = SimpleNamespace(shares_gpu=False, built_in=False)
    assert Account.shares_gpu(account(built_in, elsewhere)) is False
    assert Account.shares_gpu(account(ollama)) is True


@pytest.mark.fast
def test_the_queue_counts_running_ai_and_video_jobs():
    from src.server.api.routers.producers import _ai_video_running
    from src.server.scheduler.kinds import KINDS

    [describe] = [k.name for k in KINDS.values() if k.artifact == DESCRIBE and not k.redo]
    [capture] = [k.name for k in KINDS.values() if k.artifact == CAPTURE and not k.redo]
    assert _ai_video_running({describe: 2, capture: 3, "scan": 1, "gone": 4}) == 2
