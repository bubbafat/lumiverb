# ruff: noqa: F811 — pytest fixtures are named as parameters
"""The account's AI machines (ADR-016 phase 3): one list of GPU machines,
each with the jobs it does and how many requests it takes at once, and one
model per job (Robert's call, Oct 8).

An admin adds a machine by URL and optional key; Connect lists the models
it offers. A machine can do a job only if it offers that job's model, so
whatever machine made an artifact, it's the same model's (the machine is
the "where", out of lineage, like the encoder). The worker checks each
machine before sending it work and reports what it found per machine;
Settings shows it. Keys are never shown back: only an admin (the
scheduler's key is one) reads them, to send machines work.

Transcripts are the second job. Every account has a built-in machine: the
worker's own Whisper (no URL), doing transcripts one at a time, so they run
with nothing set up; transcription servers can share the work.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from tests.made_keys import PASSWORD, bearer, new_key, unasked
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_archive_trash_safety import _key_with_role
from tests.test_authz_hardening import _user
from tests.test_lineage_api import _ingest_with, _sha
from tests.test_system_health_api import _server_admin

GAMING_PC = "http://172.18.0.6:11434/v1"
STUDIO = "http://10.10.10.1:11434/v1"
QWEN, LLAVA = "qwen3-vl:8b", "llava:13b"
# A transcription server (speaches) lists faster-whisper's models by repo.
SPEACHES = "http://10.10.10.2:8000/v1"
SMALL_REPO, LARGE_REPO = "Systran/faster-whisper-small", "Systran/faster-whisper-large-v3"
KOKORO = "speaches-ai/Kokoro-82M-v1.0-ONNX"
SRT = "1\n00:00:00,000 --> 00:00:01,000\nhello\n"


def _machines(answers: dict):
    """Fake OpenAI-compatible GET /models per machine URL: a tuple of model
    ids, an HTTP status, or an exception to raise. Unknown URLs refuse."""
    seen: list[dict] = []

    def get(url, headers=None, timeout=None, fingerprint="", **_kwargs):
        seen.append({"url": url, "headers": headers or {}, "fingerprint": fingerprint})
        answer = answers.get(url.removesuffix("/models"), requests.ConnectionError("refused"))
        if isinstance(answer, BaseException):
            raise answer
        resp = MagicMock(status_code=answer if isinstance(answer, int) else 200)
        resp.json.return_value = {"object": "list",
                                  "data": [{"id": m, "object": "model"} for m in (answer if isinstance(answer, tuple) else ())]}
        return resp

    return patch("src.shared.ai_requests.get", side_effect=get), seen


def _ai(env, headers=None) -> dict:
    client, own, *_ = env
    r = client.get("/v1/ai", headers=headers or own)
    assert r.status_code == 200, r.text
    return r.json()


def _add(env, headers=None, **body):
    client, own, *_ = env
    body = {"name": "Gaming PC", "api_url": GAMING_PC, "jobs": ["vision"], "at_once": 2, **body}
    return client.post("/v1/ai/machines", json=body, headers=unasked(headers or own))


def _model(env, job: str, model: str, headers=None, redo: bool | None = None):
    client, own, *_ = env
    body = {"model": model} if redo is None else {"model": model, "redo": redo}
    return client.put(f"/v1/ai/jobs/{job}", json=body, headers=headers or own)


def _job(ai: dict, job: str) -> dict:
    return next(j for j in ai["jobs"] if j["job"] == job)


def _waiting(env, artifact: str) -> str | None:
    """Why the producer's work waits, as Settings → Processing says."""
    client, own, *_ = env
    r = client.get("/v1/producers", params={"counts": "false"}, headers=own)
    return {p["artifact"]: p for p in r.json()["producers"]}[artifact]["waiting"]


def _machine(ai: dict, name: str) -> dict:
    return next(m for m in ai["machines"] if m["name"] == name)


def _added(ai: dict) -> list[dict]:
    """The machines an admin added (all but the built-in one)."""
    return [m for m in ai["machines"] if not m["built_in"]]


def _built_in(ai: dict) -> dict:
    [m] = [m for m in ai["machines"] if m["built_in"]]
    return m


@pytest.fixture
def none(env):
    """Each test starts with no machines added and no vision model: only the
    built-in machine, as every account starts, doing CLIP, faces and transcripts with small."""
    from sqlalchemy import update

    from src.server.database import get_control_session
    from src.server.models.control_plane import AiMachine

    client, headers, *_ = env
    assert _model(env, "vision", "").status_code == 200
    assert _model(env, "transcripts", "").status_code == 200
    for m in _ai(env)["machines"]:
        if m["built_in"]:
            r = client.patch(f"/v1/ai/machines/{m['machine_id']}", headers=headers, json={
                "name": "Built in", "jobs": ["clip", "faces", "transcripts"], "at_once": 1, "enabled": True})
        else:
            r = client.delete(f"/v1/ai/machines/{m['machine_id']}", headers=headers)
        assert r.status_code == 200, r.text
    assert _model(env, "transcripts", "small").status_code == 200
    with get_control_session() as ctrl:  # not checked by a worker yet
        ctrl.execute(update(AiMachine).values(online=None, status_error="", models=[], checked_at=None))
        ctrl.commit()
    yield


@pytest.mark.slow
def test_connect_lists_what_a_machine_offers(env, none):
    client, headers, *_ = env
    fake, seen = _machines({GAMING_PC: (QWEN, LLAVA)})
    with fake:
        r = client.post("/v1/ai/connect", json={"api_url": GAMING_PC + "/", "api_key": "sk-1"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"models": [LLAVA, QWEN]}
    assert seen[0]["url"] == GAMING_PC + "/models" and seen[0]["headers"]["Authorization"] == "Bearer sk-1"


@pytest.mark.slow
@pytest.mark.parametrize("answer", [requests.ConnectionError("refused"), requests.Timeout(), 401, 404, ()])
def test_connect_says_the_same_whatever_went_wrong(env, none, answer, caplog):
    """One message for every failure, so Connect can't map a network; why is logged."""
    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: answer})
    with fake, caplog.at_level("WARNING", logger="src.shared.vision_endpoint"):
        r = client.post("/v1/ai/connect", json={"api_url": GAMING_PC}, headers=headers)
    assert r.status_code == 502, r.text
    error = r.json()["error"]
    assert (error["code"], error["message"]) == ("machine_unreachable", "Couldn't reach the AI machine.")
    assert GAMING_PC in caplog.text


@pytest.mark.slow
def test_a_server_admin_is_told_why_connect_failed(env, none):
    # Theirs is the log that says it (Admin › Logs); an account's admin, on an install with others, isn't told.
    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: 401})
    with fake:
        r = client.post("/v1/ai/connect", json={"api_url": GAMING_PC + "."}, headers=_server_admin(env))
        theirs = client.post("/v1/ai/connect", json={"api_url": GAMING_PC}, headers=headers)
    assert r.status_code == 502 and r.json()["error"] == {
        "code": "machine_unreachable", "details": {"api_url": GAMING_PC},
        "message": f"Couldn't reach the AI machine. {GAMING_PC}: /models answered HTTP 401"}, r.text
    assert theirs.json()["error"]["message"] == "Couldn't reach the AI machine."
    with fake:
        added = _add(env, headers=_server_admin(env), name="Sent away")
    assert added.status_code == 502 and GAMING_PC in added.json()["error"]["message"], "adding one says it too"


@pytest.mark.slow
@pytest.mark.parametrize("url", ["http://172.18.0.6:11434/v1?x=1", "http://172.18.0.6:11434/v1#x",
                                 "http://user:pw@172.18.0.6:11434/v1", "ftp://172.18.0.6/v1"])
def test_a_machine_url_is_plain_http(env, none, url):
    client, headers, *_ = env
    fake, seen = _machines({})
    with fake:
        r = client.post("/v1/ai/connect", json={"api_url": url}, headers=headers)
        assert _add(env, name="X", api_url=url).status_code == 422
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_url", r.text
    assert not seen


@pytest.mark.slow
def test_machines_each_with_their_jobs_and_how_many_at_once(env, none):
    fake, _ = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN, LLAVA)})
    with fake:
        assert _add(env, name="Gaming PC 3080", api_url=GAMING_PC + "/", at_once=2).status_code == 201
        r = _add(env, name="Mac Studio", api_url=STUDIO, api_key="sk-studio", at_once=4)
    assert r.status_code == 201, r.text
    assert "sk-studio" not in r.text  # never shown back
    ai = r.json()
    # The built-in first, then in the order added.
    assert [m["name"] for m in ai["machines"]] == ["Built in", "Gaming PC 3080", "Mac Studio"]
    _, gaming_pc, studio = ai["machines"]
    assert (gaming_pc["api_url"], gaming_pc["has_key"], gaming_pc["jobs"], gaming_pc["at_once"], gaming_pc["enabled"]) == (
        GAMING_PC, False, ["vision"], 2, True)
    assert (studio["has_key"], studio["at_once"]) == (True, 4)
    # What Connect found is what's known of it until the worker checks.
    assert studio["status"]["online"] is True and studio["status"]["models"] == [LLAVA, QWEN]
    assert _job(ai, "vision") == {"job": "vision", "label": "Descriptions & text", "model": "",
                                  "machines": 2, "offering": 0, "choices": [LLAVA, QWEN],
                                  "built_in": False, "fixed": None, "license": None}
    assert not gaming_pc["built_in"] and not studio["built_in"]


@pytest.mark.slow
@pytest.mark.parametrize("body", [
    {"at_once": 0}, {"at_once": 33}, {"jobs": ["audio"]}, {"name": ""}, {"api_url": ""},
])
def test_a_machine_needs_a_name_a_url_known_jobs_and_a_sane_limit(env, none, body):
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        assert _add(env, **body).status_code == 422


@pytest.mark.slow
def test_names_are_unique(env, none):
    fake, _ = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN,)})
    with fake:
        assert _add(env, name="GPU").status_code == 201
        r = _add(env, name="GPU", api_url=STUDIO)
    assert r.status_code == 409 and r.json()["error"]["code"] == "name_taken"


@pytest.mark.slow
def test_a_machine_doing_a_job_must_offer_its_model(env, none):
    fake, _ = _machines({GAMING_PC: (QWEN,), STUDIO: (LLAVA,)})
    with fake:
        _add(env, name="Gaming PC")
        assert _model(env, "vision", QWEN).status_code == 200
        r = _add(env, name="Studio", api_url=STUDIO)
        assert r.status_code == 409, r.text
        error = r.json()["error"]
        assert error["code"] == "model_not_offered"
        assert error["details"] == {"job": "vision", "model": QWEN, "models": [LLAVA]}
        # It can join without the job.
        assert _add(env, name="Studio", api_url=STUDIO, jobs=[]).status_code == 201
        studio = _machine(_ai(env), "Studio")["machine_id"]
        client, headers, *_ = env
        r = client.patch(f"/v1/ai/machines/{studio}", json={"jobs": ["vision"]}, headers=headers)
        assert r.status_code == 409 and r.json()["error"]["code"] == "model_not_offered"


@pytest.mark.slow
def test_a_jobs_model_must_be_offered_by_a_machine_doing_it(env, none):
    fake, _ = _machines({GAMING_PC: (QWEN, LLAVA), STUDIO: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC")
        _add(env, name="Studio", api_url=STUDIO)
    # The studio has gone offline since.
    fake, _ = _machines({GAMING_PC: (QWEN, LLAVA)})
    with fake:
        r = _model(env, "vision", "gpt-9")
        assert r.status_code == 409, r.text
        error = r.json()["error"]
        assert error["code"] == "model_not_offered" and error["details"]["model"] == "gpt-9"
        assert {m["name"]: m["models"] for m in error["details"]["machines"]} == {"Gaming PC": [LLAVA, QWEN], "Studio": []}
        assert "Couldn't reach" in next(m for m in error["details"]["machines"] if m["name"] == "Studio")["error"]

        r = _model(env, "vision", QWEN)
    assert r.status_code == 200, r.text
    ai = r.json()
    assert _job(ai, "vision") == {"job": "vision", "label": "Descriptions & text", "model": QWEN,
                                  "machines": 2, "offering": 1, "choices": [LLAVA, QWEN],
                                  "built_in": False, "fixed": None, "license": None}
    # What saving found is each machine's status until the worker checks.
    assert _machine(ai, "Gaming PC")["status"]["online"] is True
    studio = _machine(ai, "Studio")["status"]
    assert studio["online"] is False and "Couldn't reach" in studio["error"]


@pytest.mark.slow
def test_unknown_jobs_are_404(env, none):
    assert _model(env, "audio", "whisper-1").status_code == 404


@pytest.mark.slow
def test_the_saved_key_is_kept_and_used_until_replaced(env, none):
    client, headers, *_ = env
    fake, seen = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN,)})
    with fake:
        _add(env, api_key="sk-1")
        gaming_pc = _machine(_ai(env), "Gaming PC")["machine_id"]
        # Connect for a saved machine uses its key when none is given.
        assert client.post("/v1/ai/connect", json={"api_url": GAMING_PC, "machine_id": gaming_pc},
                           headers=headers).status_code == 200
        assert seen[-1]["headers"]["Authorization"] == "Bearer sk-1"
        # Another URL never gets it.
        client.post("/v1/ai/connect", json={"api_url": STUDIO, "machine_id": gaming_pc}, headers=headers)
        assert "Authorization" not in seen[-1]["headers"]
        r = client.patch(f"/v1/ai/machines/{gaming_pc}", json={"name": "Gaming PC 3080"}, headers=headers)
        assert r.status_code == 200 and _machine(r.json(), "Gaming PC 3080")["has_key"] is True
        r = client.patch(f"/v1/ai/machines/{gaming_pc}", json={"api_key": ""}, headers=headers)
        assert _machine(r.json(), "Gaming PC 3080")["has_key"] is False


@pytest.mark.slow
def test_the_scheduler_gets_a_jobs_machines_with_their_keys(env, none):
    """The scheduler's own key is an admin's: it reads each machine's key to send it work."""
    from src.processing.ai_pool import MachinePool
    from tests.producer_fakes import scheduler_client

    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC", api_key="sk-1", at_once=2)
        _add(env, name="Studio", api_url=STUDIO, at_once=4)
        _model(env, "vision", QWEN)
    gaming_pc, studio = (_machine(_ai(env), name)["machine_id"] for name in ("Gaming PC", "Studio"))
    scheduler = scheduler_client(env[4])
    assert scheduler.get("/v1/ai/jobs/vision").json() == {"job": "vision", "model": QWEN, "waits": "", "machines": [
        {"machine_id": gaming_pc, "name": "Gaming PC", "api_url": GAMING_PC, "api_key": "sk-1", "fingerprint": "",
         "at_once": 2, "built_in": False, "shares_gpu": False},
        {"machine_id": studio, "name": "Studio", "api_url": STUDIO, "api_key": "", "fingerprint": "", "at_once": 4,
         "built_in": False, "shares_gpu": False},
    ]}
    pool = MachinePool(scheduler, "vision")
    pool.load()
    assert [(m.name, m.api_key) for m in pool.machines] == [("Gaming PC", "sk-1"), ("Studio", None)]

    # A machine turned off gets no work.
    assert client.patch(f"/v1/ai/machines/{studio}", json={"enabled": False}, headers=headers).status_code == 200
    assert [m["name"] for m in scheduler.get("/v1/ai/jobs/vision").json()["machines"]] == ["Gaming PC"]
    assert _job(_ai(env), "vision")["machines"] == 1


@pytest.mark.slow
def test_an_editor_never_sees_an_ai_machines_key(env, none):
    """An editor, signed in or by key, still reads a job's machines and the
    vision model (the Mac app's), never a key nor an address; a viewer reads no job."""
    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC", api_key="sk-1")
        _model(env, "vision", QWEN)
    _, signed_in = _user(client, headers, "ai-keys-editor@example.com", "editor")
    for editor in (_key_with_role(env, "editor"), signed_in):
        r = client.get("/v1/ai/jobs/vision", headers=editor)
        assert r.status_code == 200, r.text
        [machine] = r.json()["machines"]
        assert (r.json()["model"], machine["name"], machine["api_url"], machine["api_key"]) == (
            QWEN, "Gaming PC", None, "")
        assert "sk-1" not in r.text
        r = client.get("/v1/tenant/context", headers=editor)
        assert r.status_code == 200, r.text
        ctx = r.json()
        assert (ctx["vision_api_url"], ctx["vision_api_key"], ctx["vision_model_id"]) == (None, "", QWEN)
        assert "sk-1" not in r.text

    viewer = _key_with_role(env, "viewer")
    assert client.get("/v1/ai/jobs/vision", headers=viewer).status_code == 403
    ctx = client.get("/v1/tenant/context", headers=viewer).json()
    assert (ctx["vision_api_url"], ctx["vision_api_key"], ctx["vision_model_id"]) == (None, "", QWEN)


@pytest.mark.slow
def test_a_machines_address_is_an_account_admins(env, none):
    """An address can name a host on the server's own network: an account admin reads each machine's (Settings ›
    AI, the vision endpoint, a job's machines, why it's offline), and so does the scheduler's own key, which sends
    them work. Anyone else, signed in or by a key, reads each machine's name, jobs and status: its address null,
    and said as its name where its status says why it's offline (an AI worker's too), as "the AI machine" where
    Processing says why a job's work waits and why a clip failed (ai_machines.address_for, unaddressed)."""
    from sqlalchemy import text

    from src.shared.utils import utcnow
    from tests.producer_fakes import scheduler_client
    from tests.test_lineage_api import _db
    from tests.test_scheduler_status_api import _write

    client, headers, *_ = env
    worker = "http://10.10.10.3:6366/v1"  # lumiverb-server ai-worker
    fake, _ = _machines({GAMING_PC: (QWEN,), worker: ("ViT-B-32", "buffalo_l")})
    with fake:
        assert _add(env, name="Gaming PC").status_code == 201
        assert _add(env, name="GPU box", api_url=worker, jobs=["clip", "faces"]).status_code == 201
        assert _model(env, "vision", QWEN, redo=False).status_code == 200
    scheduler = scheduler_client(env[4])
    # What the scheduler says, as it says it: a worker that didn't answer (ai_worker_client), why the job's work
    # waits (ai_pool), a clip a machine couldn't read.
    offline = f"{worker} didn't answer (ConnectionError)"
    scheduler.post(f"/v1/ai/machines/{_machine(_ai(env), 'GPU box')['machine_id']}/status",
                   json={"online": False, "error": offline, "models": []})
    waits = (f"No machine doing descriptions & text is online (Gaming PC: {GAMING_PC} doesn't offer {QWEN}.)."
             " Settings → AI shows each.")
    _write(env, {"at": utcnow().isoformat(), "running": {}, "waiting": {}, "pools": {}, "ai_waits": {"vision": waits}})
    try:
        _addresses_said(env, scheduler, worker, offline, waits)
    finally:  # the scheduler's word goes with the test
        with _db(env) as session:
            session.execute(text("DELETE FROM system_metadata WHERE key = 'scheduler.status'"))
            session.commit()


def _addresses_said(env, scheduler, worker: str, offline: str, waits: str) -> None:
    from src.server.repository import lineage
    from tests.test_lineage_api import _db
    from tests.test_reconciler import _library

    client, headers, *_ = env
    clip = _ingest_with(_library(env, "Addresses"), "a.jpg", _sha(), None)
    with _db(env) as session:
        lineage.record_failure(session, clip, "lumiverb.image.text", f"{GAMING_PC}/chat/completions couldn't read it")

    def said(who) -> dict:
        ai = client.get("/v1/ai", headers=who)
        description = {p["artifact"]: p for p in client.get("/v1/producers", headers=who).json()["producers"]}[
            "lumiverb.image.description"]
        [failure] = [f for f in client.get("/v1/producers/failures", headers=who).json()["items"]
                     if f["asset_id"] == clip]
        return {"text": ai.text, "machines": {m["name"]: m for m in ai.json()["machines"]},
                "context": client.get("/v1/tenant/context", headers=who).json()["vision_api_url"],
                "wait": next(w["message"] for w in description["waits"] if w["reason"] == "ai_machines"),
                "queue": client.get("/v1/producers/queue", headers=who).json()["ai_waits"]["vision"],
                "failure": failure["error"]}

    _, signed_in = _user(client, headers, "addresses-admin@example.com", "admin")
    for admin in (headers, signed_in):
        seen = said(admin)
        assert (seen["machines"]["Gaming PC"]["api_url"], seen["machines"]["GPU box"]["api_url"]) == (GAMING_PC, worker)
        assert seen["machines"]["GPU box"]["status"]["error"] == offline
        assert (seen["context"], seen["wait"], seen["queue"]) == (GAMING_PC, waits, waits)
        assert seen["failure"] == f"{GAMING_PC}/chat/completions couldn't read it"
    assert [m["api_url"] for m in scheduler.get("/v1/ai/jobs/clip").json()["machines"]] == ["", worker]
    assert scheduler.get("/v1/tenant/context").json()["vision_api_url"] == GAMING_PC

    _, editor = _user(client, headers, "addresses-editor@example.com", "editor")
    _, viewer = _user(client, headers, "addresses-viewer@example.com", "viewer")
    for someone in (_key_with_role(env, "editor"), editor, _key_with_role(env, "viewer"), viewer):
        seen = said(someone)
        assert GAMING_PC not in seen["text"] and "10.10.10.3" not in seen["text"], seen["text"]
        assert [m["api_url"] for m in seen["machines"].values()] == [None, None, None]
        gaming_pc, gpu_box = seen["machines"]["Gaming PC"], seen["machines"]["GPU box"]
        assert (gaming_pc["jobs"], gaming_pc["status"]["online"], gpu_box["jobs"]) == (["vision"], True, ["clip", "faces"])
        assert gpu_box["status"]["error"] == "GPU box didn't answer (ConnectionError)"
        assert seen["context"] is None
        assert seen["wait"] == seen["queue"] == (
            f"No machine doing descriptions & text is online (Gaming PC: the AI machine doesn't offer {QWEN}.)."
            " Settings → AI shows each.")
        assert seen["failure"] == "The AI machine couldn't read it"
    r = client.get("/v1/ai/jobs/clip", headers=editor)
    assert [m["api_url"] for m in r.json()["machines"]] == [None, None], r.text


@pytest.mark.fast
@pytest.mark.parametrize(("said", "name", "read"), [
    ("http://10.0.0.5:8000/v1/audio/transcriptions didn't finish 30 s of speech within 120 s.", None,
     "The AI machine didn't finish 30 s of speech within 120 s."),
    ("Couldn't reach http://10.0.0.5:8000/v1/audio/transcriptions: it didn't answer.", None,
     "Couldn't reach the AI machine: it didn't answer."),
    ("http://[fd00::5]:11434/v1 is at an address that isn't allowed.", "studio box",
     "studio box is at an address that isn't allowed."),
    ("No machine is online (A: http://a.lan/v1 answered 500.; B: https://b.example/v1 doesn't offer x.).",
     None, "No machine is online (A: the AI machine answered 500.; B: the AI machine doesn't offer x.)."),
    ("Offline. http://ollama.lan:11434/v1 refused the key.", None, "Offline. The AI machine refused the key."),
    ("Couldn't reach the AI machine.", "Studio", "Couldn't reach the AI machine."),
])
def test_an_address_in_whats_said_of_a_machine_is_said_another_way(said, name, read):
    """What the scheduler says of a machine, as anyone but an account admin reads it: the address, with whatever
    path it was asked at, said as the machine's name (as it's spelled) or "the AI machine", the sentence's own end
    left."""
    from src.server.repository.ai_machines import unaddressed

    assert unaddressed(said, name) == read


@pytest.mark.slow
def test_only_the_schedulers_own_key_reads_ai_machines_keys(env, none):
    """Keys are write-only: an account admin, signed in or by a key, never reads one back (Settings → AI says
    only whether one is saved), nor any key made by no person but the scheduler's own (the account's first key,
    one the server admin's API made, one those made): it's known by a mark only it gets (api_keys.scheduler), so
    it reads the key to send the machine work. No other key may be labelled "scheduler", in any case."""
    from tests.producer_fakes import scheduler_client

    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC", api_key="sk-1")
        _model(env, "vision", QWEN)
    _, signed_in = _user(client, headers, "ai-keys-admin@example.com", "admin")
    for label in ("scheduler", " Scheduler "):
        refused = client.post("/v1/keys", json={"label": label, "role": "admin"}, headers=signed_in)
        assert (refused.status_code, refused.json()["error"]["code"]) == (400, "scheduler_label"), refused.text
    by_install = client.post(f"/v1/admin/tenants/{env[4]}/keys", json={"name": "SCHEDULER"}, headers=_server_admin(env))
    assert (by_install.status_code, by_install.json()["error"]["code"]) == (400, "scheduler_label"), by_install.text
    ops = client.post(f"/v1/admin/tenants/{env[4]}/keys", json={"name": "ops", "current_password": PASSWORD},
                      headers=_server_admin(env))
    assert ops.status_code == 200, ops.text
    ops_key = {"Authorization": f"Bearer {ops.json()['api_key']}"}
    unmade = bearer(new_key(ops_key, "cron", "admin"))  # no maker either
    for admin in (headers, signed_in, ops_key, unmade):
        r = client.get("/v1/ai/jobs/vision", headers=admin)
        assert r.json()["machines"][0]["api_key"] == "" and "sk-1" not in r.text
        assert client.get("/v1/tenant/context", headers=admin).json()["vision_api_key"] == ""
    shown = _machine(_ai(env, headers=signed_in), "Gaming PC")
    assert shown["has_key"] is True and "api_key" not in shown
    scheduler = scheduler_client(env[4])
    [machine] = scheduler.get("/v1/ai/jobs/vision").json()["machines"]
    assert machine["api_key"] == "sk-1"
    assert scheduler.get("/v1/tenant/context").json()["vision_api_key"] == "sk-1"
    listed = [k for k in client.get("/v1/keys", headers=headers).json()["keys"] if k["label"] == "scheduler"]
    assert len(listed) == 1, "the scheduler's own, as people see it"


@pytest.mark.slow
def test_a_key_labelled_scheduler_from_before_is_no_schedulers_and_goes_at_its_next_start(env, none):
    """A key labelled "scheduler" before the label was kept for the scheduler's own, made by no person and not
    marked (the migration marks only what today's rule took for the scheduler's), reads no machine's key; the
    scheduler's next start revokes it with its own old one."""
    from src.server.database import get_control_session
    from src.server.models.control_plane import ApiKey
    from src.server.repository.control_plane import ApiKeyRepository
    from src.server.scheduler.service import scheduler_key

    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC", api_key="sk-1")
        _model(env, "vision", QWEN)
    with get_control_session() as ctrl:
        plaintext = "lv_from_before_" + "x" * 24
        ctrl.add(ApiKey(key_id="key_from_before", key_hash=ApiKeyRepository._hash_key(plaintext), tenant_id=env[4],
                        name="scheduler", label="scheduler", role="admin"))
        ctrl.commit()
    old = {"Authorization": f"Bearer {plaintext}"}
    r = client.get("/v1/ai/jobs/vision", headers=old)
    assert r.status_code == 200 and r.json()["machines"][0]["api_key"] == "", r.text
    first = {"Authorization": f"Bearer {scheduler_key(env[4])}"}
    assert client.get("/v1/ai/jobs/vision", headers=old).status_code == 401, "revoked at the scheduler's start"
    assert client.get("/v1/ai/jobs/vision", headers=first).json()["machines"][0]["api_key"] == "sk-1"
    second = {"Authorization": f"Bearer {scheduler_key(env[4])}"}
    assert client.get("/v1/ai/jobs/vision", headers=first).status_code == 401, "its previous one revoked"
    assert client.get("/v1/ai/jobs/vision", headers=second).json()["machines"][0]["api_key"] == "sk-1"


def _stored_key(env, name: str) -> str:
    from sqlalchemy import text

    from src.server.database import get_control_session

    with get_control_session() as session:
        return session.execute(text("SELECT api_key FROM ai_machines WHERE tenant_id = :t AND name = :n"),
                               {"t": env[4], "n": name}).scalar_one()


@pytest.mark.slow
def test_a_machines_key_is_kept_sealed_and_one_another_install_sealed_is_asked_again(env, none, monkeypatch):
    """Sealed with the install's key (src/server/sealing.py): the database holds nothing readable, the
    scheduler still sends it; restored where another key is (a backup elsewhere), it's said as unreadable."""
    from cryptography.fernet import Fernet

    from src.server import sealing
    from tests.producer_fakes import scheduler_client

    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        assert _add(env, name="Gaming PC", api_key="sk-1").status_code == 201
        _model(env, "vision", QWEN)
    stored = _stored_key(env, "Gaming PC")
    assert stored.startswith("lv1:") and "sk-1" not in stored
    scheduler = scheduler_client(env[4])
    assert scheduler.get("/v1/ai/jobs/vision").json()["machines"][0]["api_key"] == "sk-1"
    assert _machine(_ai(env), "Gaming PC")["key_readable"] is True
    monkeypatch.setattr(sealing, "_key", lambda: Fernet.generate_key().decode())
    shown = _machine(_ai(env), "Gaming PC")
    assert (shown["has_key"], shown["key_readable"]) == (True, False), "Settings › AI asks for it again"
    assert scheduler.get("/v1/ai/jobs/vision").json()["machines"][0]["api_key"] == ""


@pytest.mark.slow
def test_a_key_stored_before_sealing_is_read_then_sealed_by_upkeep(env, none):
    from sqlalchemy import text

    from src.server.database import get_control_session
    from src.server.repository.ai_machines import seal_stored
    from tests.producer_fakes import scheduler_client

    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        assert _add(env, name="Gaming PC").status_code == 201
        _model(env, "vision", QWEN)
    with get_control_session() as session:
        session.execute(text("UPDATE ai_machines SET api_key = 'sk-plain' WHERE tenant_id = :t AND name = 'Gaming PC'"),
                        {"t": env[4]})
        session.commit()
    scheduler = scheduler_client(env[4])
    assert scheduler.get("/v1/ai/jobs/vision").json()["machines"][0]["api_key"] == "sk-plain", "read as it is"
    with get_control_session() as session:
        assert seal_stored(session) >= 1 and seal_stored(session) == 0
    assert _stored_key(env, "Gaming PC").startswith("lv1:")
    assert scheduler.get("/v1/ai/jobs/vision").json()["machines"][0]["api_key"] == "sk-plain"


@pytest.mark.slow
def test_without_the_installs_key_a_machines_key_isnt_kept(env, none, monkeypatch):
    from src.server import sealing

    monkeypatch.setattr(sealing, "_key", lambda: "")
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        r = _add(env, name="Gaming PC", api_key="sk-1")
    assert r.status_code == 503 and r.json()["error"]["code"] == "secrets_key_missing", r.text
    assert "LUMIVERB_SECRETS_KEY" in r.json()["error"]["message"]
    assert all(m["name"] != "Gaming PC" for m in _ai(env)["machines"]), "nothing kept unsealed"


@pytest.mark.slow
def test_editing_a_machine_without_its_key_keeps_the_key(env, none):
    """Settings → AI never has the key to send back: its edit leaves it out,
    and the key the scheduler sends the machine stays."""
    from tests.producer_fakes import scheduler_client

    client, headers, *_ = env
    fake, seen = _machines({GAMING_PC: (QWEN,)})
    _, admin = _user(client, headers, "ai-keys-edit@example.com", "admin")
    with fake:
        _add(env, name="Gaming PC", api_key="sk-1")
        _model(env, "vision", QWEN)
        gaming_pc = _machine(_ai(env, headers=admin), "Gaming PC")["machine_id"]
        # The web's whole form, as it saves an edit with the key field left blank.
        r = client.patch(f"/v1/ai/machines/{gaming_pc}", headers=admin, json={
            "name": "Gaming PC 3080", "api_url": GAMING_PC, "jobs": ["vision"], "at_once": 3, "enabled": True,
            "shares_gpu": False})
        assert r.status_code == 200, r.text
        assert _machine(r.json(), "Gaming PC 3080")["has_key"] is True
        # Turned off and on, it's asked again with the saved key.
        assert client.patch(f"/v1/ai/machines/{gaming_pc}", json={"enabled": False}, headers=admin).status_code == 200
        assert client.patch(f"/v1/ai/machines/{gaming_pc}", json={"enabled": True}, headers=admin).status_code == 200
        assert seen[-1]["headers"]["Authorization"] == "Bearer sk-1"
    [machine] = scheduler_client(env[4]).get("/v1/ai/jobs/vision").json()["machines"]
    assert (machine["name"], machine["api_key"]) == ("Gaming PC 3080", "sk-1")


@pytest.mark.slow
def test_only_admins_change_machines_or_models(env, none):
    client, headers, *_ = env
    editor = _key_with_role(env, "editor")
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        assert _add(env).status_code == 201
        gaming_pc = _machine(_ai(env), "Gaming PC")["machine_id"]
        assert client.post("/v1/ai/connect", json={"api_url": GAMING_PC}, headers=editor).status_code == 403
        assert _add(env, name="Other", headers=editor).status_code == 403
        assert client.patch(f"/v1/ai/machines/{gaming_pc}", json={"at_once": 3}, headers=editor).status_code == 403
        assert client.delete(f"/v1/ai/machines/{gaming_pc}", headers=editor).status_code == 403
        assert _model(env, "vision", QWEN, headers=editor).status_code == 403
    viewer = _machine(_ai(env, headers=_key_with_role(env, "viewer")), "Gaming PC")
    assert viewer["has_key"] is False and "api_key" not in viewer


@pytest.mark.slow
def test_the_workers_check_shows_per_machine_until_fixed(env, none):
    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC")
        _add(env, name="Studio", api_url=STUDIO)
        _model(env, "vision", QWEN)
    studio = _machine(_ai(env), "Studio")["machine_id"]
    worker = _key_with_role(env, "admin")  # the scheduler's key
    r = client.post(f"/v1/ai/machines/{studio}/status",
                    json={"online": False, "error": f"Couldn't reach {STUDIO}: ConnectionError.", "models": []},
                    headers=worker)
    assert r.status_code == 204, r.text
    status = _machine(_ai(env), "Studio")["status"]
    assert status["online"] is False and "Couldn't reach" in status["error"] and status["checked_at"]
    assert _job(_ai(env), "vision")["offering"] == 1
    for role in ("viewer", "editor"):  # only the scheduler reports
        assert client.post(f"/v1/ai/machines/{studio}/status", json={"online": True, "models": [QWEN]},
                           headers=_key_with_role(env, role)).status_code == 403
    assert client.post("/v1/ai/machines/aim_nope/status", json={"online": True, "models": []},
                       headers=worker).status_code == 404

    client.post(f"/v1/ai/machines/{studio}/status", json={"online": True, "models": [QWEN]}, headers=worker)
    assert _machine(_ai(env), "Studio")["status"]["online"] is True
    assert _job(_ai(env), "vision")["offering"] == 2

    # A machine moved to another URL: what was known of the old one goes, and Connect's answer stands.
    with fake:
        r = client.patch(f"/v1/ai/machines/{studio}", json={"api_url": GAMING_PC + "/"},
                         headers=unasked(headers))
    assert r.status_code == 200, r.text
    assert _machine(r.json(), "Studio")["status"]["models"] == [QWEN]


@pytest.mark.slow
@pytest.mark.parametrize("answer", ["error", "redirect"])
def test_what_a_machine_answers_its_work_with_is_the_logs_not_its_status(env, none, tmp_path, caplog, answer):
    """Every signed-in person sees a machine's status (GET /v1/ai): it says what went wrong in Lumiverb's words.
    What the machine said is the log's (Admin › Logs, the server admin's), as Connect's detail is; a redirect is
    followed nowhere. The machine is a real server on this computer, asked by the scheduler's own code."""
    from PIL import Image

    from src.processing.vision_guard import VisionGuard
    from src.processing.workers.captions.base import CaptionError
    from src.processing.workers.captions.openai_caption import OpenAICompatibleCaptionProvider
    from tests.ai_machine_server import local_machine
    from tests.producer_fakes import scheduler_client

    secret = "upstream db 10.1.2.3:5432 refused user admin"
    with local_machine() as elsewhere, local_machine(
            (500, {"error": {"message": secret}}, {}) if answer == "error"
            else (307, b"", {"Location": elsewhere.url + "/chat/completions"})) as machine:
        assert _add(env, name="Studio", api_url=machine.url).status_code == 201
        assert _model(env, "vision", QWEN, redo=False).status_code == 200
        guard = VisionGuard(scheduler_client(env[4]))
        assert guard.check() is True, guard.error
        picture = tmp_path / "picture.jpg"
        Image.new("RGB", (16, 16)).save(picture)
        with patch.object(OpenAICompatibleCaptionProvider, "_sleep_with_countdown"), \
                caplog.at_level("WARNING"), pytest.raises(CaptionError) as raised:
            guard.provider().describe(picture)
    assert raised.value.endpoint_fault and elsewhere.asked == []
    says = "answered 500." if answer == "error" else "answered with a redirect, which Lumiverb doesn't follow."
    status = _machine(_ai(env), "Studio")["status"]
    assert status["online"] is False and status["error"] == f"{machine.url}/chat/completions {says}", status
    viewer = _key_with_role(env, "viewer")
    status = _machine(_ai(env, viewer), "Studio")["status"]
    assert status["error"] == f"Studio {says}", "its address is an admin's"
    seen = _ai_text(env, viewer)
    assert secret not in seen and elsewhere.url not in seen and machine.url not in seen
    assert (secret if answer == "error" else elsewhere.url + "/chat/completions") in caplog.text


def _ai_text(env, headers) -> str:
    client, *_ = env
    return client.get("/v1/ai", headers=headers).text


@pytest.mark.slow
def test_leaving_a_job_without_a_machine_never_asks_and_processing_says_it_waits(env, none):
    """Robert, Oct 9: "Never ask". Turning off, un-jobbing or removing the last
    machine doing a job just does it; the job's work waits, and Settings →
    Processing says why."""
    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC")
        _add(env, name="Studio", api_url=STUDIO)
        _model(env, "vision", QWEN, redo=True)
    gaming_pc, studio = (m["machine_id"] for m in _added(_ai(env)))
    assert _waiting(env, "lumiverb.image.description") is None
    for method, path, body in (("patch", f"/v1/ai/machines/{studio}", {"enabled": False}),
                               ("patch", f"/v1/ai/machines/{gaming_pc}", {"jobs": []}),
                               ("delete", f"/v1/ai/machines/{gaming_pc}", None)):
        r = client.request(method.upper(), path, json=body, headers=headers)
        assert r.status_code == 200, (method, body, r.text)
    assert _job(_ai(env), "vision")["machines"] == 0
    assert _waiting(env, "lumiverb.image.description") == ("No machine does descriptions & text: its work waits until an admin "
                                       "adds one in Settings → AI.")
    assert _waiting(env, "lumiverb.image.text") == _waiting(env, "lumiverb.image.description")  # every producer of the job
    with fake:
        _model(env, "vision", "")
    assert _waiting(env, "lumiverb.image.description") == ("Descriptions & text are off: no model is chosen in Settings → AI.")
    assert _waiting(env, "lumiverb.image.likeness") is None  # the built-in machine does CLIP


@pytest.mark.slow
def test_a_job_whose_machines_are_all_offline_says_so_in_processing(env, none):
    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        _add(env, name="Gaming PC")
        _model(env, "vision", QWEN, redo=True)
    gaming_pc = _machine(_ai(env), "Gaming PC")["machine_id"]
    worker = _key_with_role(env, "admin")  # the scheduler's key
    client.post(f"/v1/ai/machines/{gaming_pc}/status", json={"online": False, "error": "Couldn't reach it."},
                headers=worker)
    assert _waiting(env, "lumiverb.image.description") == ("No machine doing descriptions & text is online: its work waits. "
                                       "Settings → AI shows why.")
    client.post(f"/v1/ai/machines/{gaming_pc}/status", json={"online": True, "models": [QWEN]}, headers=worker)
    assert _waiting(env, "lumiverb.image.description") is None


@pytest.mark.slow
def test_removing_a_machine(env, none):
    client, headers, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        _add(env)
    gaming_pc = _machine(_ai(env), "Gaming PC")["machine_id"]
    r = client.delete(f"/v1/ai/machines/{gaming_pc}", headers=headers)
    assert r.status_code == 200 and _added(r.json()) == []
    assert client.delete(f"/v1/ai/machines/{gaming_pc}", headers=headers).status_code == 404


@pytest.mark.slow
def test_no_model_turns_the_job_off(env, none):
    client, *_ = env
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        _add(env)
        _model(env, "vision", QWEN)
        r = _model(env, "vision", "")
    assert r.status_code == 200 and _job(r.json(), "vision")["model"] == ""
    assert client.get("/v1/ai/jobs/vision", headers=_key_with_role(env, "editor")).json()["model"] == ""


@pytest.mark.slow
def test_changing_the_model_makes_descriptions_stale(env, none):
    from tests.test_lineage_api import _want
    from tests.test_reconciler import _counts, _describe, _library

    lib = _library(env, "AiStale")
    fake, _ = _machines({GAMING_PC: (QWEN, LLAVA)})
    with fake:
        _add(env)
        _model(env, "vision", QWEN)
    sha = _sha()
    clip = _ingest_with(lib, "a.jpg", sha, None)
    assert _want(env, "lumiverb.image.description", sha)["settings_hash"]
    _describe(lib, clip, sha)
    assert _counts(lib, "lumiverb.image.description")["current"] == 1
    with fake:
        r = _model(env, "vision", LLAVA)  # asks first, with the count
        assert r.status_code == 409 and r.json()["error"]["code"] == "redo_on_change", r.text
        assert r.json()["error"]["details"]["clips"] >= 1
        assert _counts(lib, "lumiverb.image.description")["stale"] == 0  # nothing changed yet
        assert _model(env, "vision", LLAVA, redo=True).status_code == 200
    assert _counts(lib, "lumiverb.image.description")["stale"] == 1


@pytest.mark.slow
def test_a_machine_moved_to_another_url_leaves_its_key_behind(env, none):
    client, headers, *_ = env
    fake, seen = _machines({GAMING_PC: (QWEN,), STUDIO: (QWEN,)})
    with fake:
        _add(env, name="Box", api_key="sk-gaming-pc")
        box = _machine(_ai(env), "Box")["machine_id"]
        r = client.patch(f"/v1/ai/machines/{box}", json={"api_url": STUDIO}, headers=unasked(headers))
    assert r.status_code == 200, r.text
    assert "Authorization" not in seen[-1]["headers"]  # never sent to the new host
    assert _machine(r.json(), "Box")["has_key"] is False


WORKER = "https://10.10.10.3:6366/v1"
PINNED = ":".join(["7F"] * 32)


@pytest.mark.slow
def test_an_https_machine_is_reached_by_the_certificate_it_was_added_with_alone(env, none, tmp_path):
    """A machine on this computer serving HTTPS with a certificate signed by nobody, as Lumiverb's AI worker does:
    added with its fingerprint (typed any way, kept one way), it's asked, checked by the scheduler and given work
    by that certificate alone; another's is said plainly, and none is checked as any https site's is."""
    from src.processing.ai_pool import MachinePool
    from src.shared.vision_endpoint import NOT_ITS_CERTIFICATE, UNTRUSTED
    from tests.ai_machine_server import MODEL, certificate, local_machine
    from tests.producer_fakes import scheduler_client

    client, headers, *_ = env
    (files, pinned), (_, another) = certificate(tmp_path / "worker"), certificate(tmp_path / "another")
    with local_machine(tls=files) as machine:
        for fingerprint, says in ((another, NOT_ITS_CERTIFICATE), ("", UNTRUSTED)):
            r = _add(env, name="Worker", api_url=machine.url, fingerprint=fingerprint)
            assert r.status_code == 502 and r.json()["error"]["message"] == says, r.text
            r = client.post("/v1/ai/connect", json={"api_url": machine.url, "fingerprint": fingerprint},
                            headers=headers)
            assert r.status_code == 502 and r.json()["error"]["message"] == says, r.text
        assert machine.asked == [], "nothing was asked of it without its own certificate"
        r = _add(env, name="Worker", api_url=machine.url, fingerprint=pinned.lower().replace(":", ""))
        assert r.status_code == 201, r.text
        m = _machine(r.json(), "Worker")
        assert (m["api_url"], m["fingerprint"], m["status"]["online"]) == (machine.url, pinned, True)
        assert _model(env, "vision", MODEL, redo=False).status_code == 200

        scheduler = scheduler_client(env[4])
        [worker] = scheduler.get("/v1/ai/jobs/vision").json()["machines"]
        assert worker["fingerprint"] == pinned
        pool = MachinePool(scheduler, "vision")
        assert pool.check() is True, pool.error
        assert [(m.name, m.fingerprint, m.online) for m in pool.machines] == [("Worker", pinned, True)]

        # Given another certificate's, it's asked again, and says so.
        r = client.patch(f"/v1/ai/machines/{m['machine_id']}", json={"fingerprint": another},
                         headers=unasked(headers))
        assert r.status_code == 502 and r.json()["error"]["message"] == NOT_ITS_CERTIFICATE, r.text
        assert _machine(_ai(env), "Worker")["fingerprint"] == pinned, "nothing changed"


@pytest.mark.slow
def test_a_fingerprint_is_an_https_machines_certificate_alone(env, none):
    client, headers, *_ = env
    moved = WORKER.replace("10.10.10.3", "10.10.10.4")
    fake, seen = _machines({GAMING_PC: (QWEN,), WORKER: (QWEN,), moved: (QWEN,)})
    with fake:
        for url, fingerprint in ((GAMING_PC, PINNED), (WORKER, "7F:7F"), (WORKER, "sha256:" + "7f" * 32)):
            r = _add(env, name="Worker", api_url=url, fingerprint=fingerprint)
            assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_fingerprint", r.text
        assert seen == [], "nothing asked"
        assert _add(env, name="Worker", api_url=WORKER, fingerprint=PINNED).status_code == 201
        assert seen[-1]["fingerprint"] == PINNED
        worker = _machine(_ai(env), "Worker")["machine_id"]
        # Moved to another address over HTTPS (a new one from the router): the same certificate, asked by it.
        r = client.patch(f"/v1/ai/machines/{worker}", json={"api_url": moved}, headers=unasked(headers))
        assert r.status_code == 200 and _machine(r.json(), "Worker")["fingerprint"] == PINNED
        assert seen[-1] == {"url": moved + "/models", "headers": {}, "fingerprint": PINNED}
        # At an http address, it has none: nothing to compare.
        r = client.patch(f"/v1/ai/machines/{worker}", json={"api_url": GAMING_PC}, headers=unasked(headers))
        assert r.status_code == 200 and _machine(r.json(), "Worker")["fingerprint"] == ""
        assert seen[-1] == {"url": GAMING_PC + "/models", "headers": {}, "fingerprint": ""}
        r = client.patch(f"/v1/ai/machines/{worker}", json={"fingerprint": PINNED}, headers=headers)
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_fingerprint"
    built_in = _built_in(_ai(env))["machine_id"]
    r = client.patch(f"/v1/ai/machines/{built_in}", json={"fingerprint": PINNED}, headers=headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "built_in_machine"


@pytest.mark.slow
def test_an_ai_worker_switched_to_https_keeps_its_key(env, none):
    """Its address the same but https://, as a worker that served plain HTTP before is switched: its key goes along
    (the same machine, now encrypted), with the fingerprint it prints. Connect for it asks with both."""
    client, headers, *_ = env
    before = WORKER.replace("https://", "http://")
    fake, seen = _machines({before: (QWEN,), WORKER: (QWEN,)})
    with fake:
        assert _add(env, name="Worker", api_url=before, api_key="sk-worker").status_code == 201
        worker = _machine(_ai(env), "Worker")["machine_id"]
        r = client.post("/v1/ai/connect", json={"api_url": WORKER, "fingerprint": PINNED, "machine_id": worker},
                        headers=headers)
        assert r.status_code == 200 and seen[-1]["headers"]["Authorization"] == "Bearer sk-worker"
        assert seen[-1]["fingerprint"] == PINNED
        r = client.patch(f"/v1/ai/machines/{worker}", json={"api_url": WORKER, "fingerprint": PINNED},
                         headers=unasked(headers))
        assert r.status_code == 200, r.text
        m = _machine(r.json(), "Worker")
        assert (m["api_url"], m["has_key"], m["fingerprint"]) == (WORKER, True, PINNED)
        assert seen[-1] == {"url": WORKER + "/models", "headers": {"Authorization": "Bearer sk-worker"},
                            "fingerprint": PINNED}
        # Connect for a saved machine, nothing given: its key and its certificate.
        assert client.post("/v1/ai/connect", json={"api_url": WORKER, "machine_id": worker},
                           headers=headers).status_code == 200
        assert seen[-1]["fingerprint"] == PINNED and seen[-1]["headers"]["Authorization"] == "Bearer sk-worker"


@pytest.mark.slow
def test_a_machine_that_cant_answer_can_still_be_renamed_or_given_another_limit(env, none):
    """The web form sends every field; only real changes to where it is, its
    key, the jobs it's given, or turning it on, ask it again."""
    client, headers, *_ = env
    fake, _ = _machines({STUDIO: (QWEN,)})
    with fake:
        _add(env, name="Studio", api_url=STUDIO, at_once=4)
        _model(env, "vision", QWEN)
    studio = _machine(_ai(env), "Studio")["machine_id"]
    asleep, _ = _machines({})
    with asleep:
        r = client.patch(f"/v1/ai/machines/{studio}", json={
            "name": "Mac Studio", "api_url": STUDIO + "/", "jobs": ["vision"], "at_once": 2, "enabled": True},
            headers=headers)
        assert r.status_code == 200, r.text
        assert (_machine(r.json(), "Mac Studio")["at_once"]) == 2
        # Giving it a job it hasn't got, or turning it back on, needs it to answer.
        client.patch(f"/v1/ai/machines/{studio}", json={"enabled": False}, headers=headers)
        r = client.patch(f"/v1/ai/machines/{studio}", json={"enabled": True}, headers=headers)
        assert r.status_code == 502 and r.json()["error"]["code"] == "machine_unreachable"


@pytest.mark.slow
def test_a_tenant_made_with_a_vision_url_gets_its_first_machine(env, none):
    from src.server.api.routers.ai import first_vision_machine
    from src.server.database import get_control_session
    from src.server.repository.ai_machines import key_of

    client, *_ = env
    with patch("src.server.accounts.provision_tenant_database"):
        r = client.post("/v1/admin/tenants", json={"name": "WithVision", "vision_api_url": GAMING_PC + "/",
                                                   "vision_api_key": "sk-v"},
                        headers={"Authorization": "Bearer test-admin-analysis"})
    assert r.status_code == 200, r.text
    with get_control_session() as ctrl:
        machine = first_vision_machine(ctrl, r.json()["tenant_id"])
        assert (machine.api_url, key_of(machine), machine.jobs, machine.name) == (GAMING_PC, "sk-v", ["vision"], "172.18.0.6:11434")
        assert machine.api_key.startswith("lv1:"), "kept sealed"


@pytest.mark.slow
def test_the_admin_vision_url_never_clashes_with_a_machines_name(env, none):
    client, headers, _lib, _storage, tenant_id, _url = env
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        assert _add(env, name="172.18.0.6:11434", jobs=[]).status_code == 201  # not doing vision
    r = client.patch(f"/v1/admin/tenants/{tenant_id}", json={"vision_api_url": GAMING_PC},
                     headers={"Authorization": "Bearer test-admin-analysis"})
    assert r.status_code == 200, r.text
    assert sorted(m["name"] for m in _added(_ai(env))) == ["172.18.0.6:11434", "172.18.0.6:11434 (2)"]


# ---------------------------------------------------------------------------
# Transcripts: the built-in Whisper, and transcription servers
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_every_account_starts_with_the_built_in_whisper_doing_transcripts(env, none):
    from src.shared.whisper_models import BUILT_IN_MODELS

    ai = _ai(env)
    built_in = _built_in(ai)
    assert ai["machines"][0] == built_in
    assert {k: built_in[k] for k in ("name", "api_url", "has_key", "jobs", "at_once", "enabled", "status")} == {
        "name": "Built in", "api_url": "", "has_key": False, "jobs": ["clip", "faces", "transcripts"], "at_once": 1,
        "enabled": True, "status": None}
    assert _job(ai, "transcripts") == {"job": "transcripts", "label": "Transcripts", "model": "small",
                                       "machines": 1, "offering": 0, "choices": BUILT_IN_MODELS,
                                       "built_in": True, "fixed": None, "license": None}
    # CLIP too (ADR-022): the scheduler's own, its one model fixed.
    assert _job(ai, "clip") == {"job": "clip", "label": "Visual search (CLIP)", "model": "ViT-B-32",
                                "machines": 1, "offering": 0, "choices": ["ViT-B-32"], "built_in": True,
                                "fixed": "Another model makes every photo's vectors again; not offered yet.",
                                "license": None}


@pytest.mark.slow
def test_a_new_account_gets_its_built_in_whisper(env, none):
    from src.server.database import get_control_session
    from src.server.models.control_plane import Tenant
    from src.server.repository.ai_machines import job_model, machines

    client, *_ = env
    with patch("src.server.accounts.provision_tenant_database"):
        r = client.post("/v1/admin/tenants", json={"name": "FreshWhisper"},
                        headers={"Authorization": "Bearer test-admin-analysis"})
    assert r.status_code == 200, r.text
    tenant_id = r.json()["tenant_id"]
    with get_control_session() as ctrl:
        [m] = machines(ctrl, tenant_id)
        assert (m.built_in, m.name, m.api_url, m.api_key, m.jobs, m.at_once, m.enabled) == (
            True, "Built in", "", "", ["clip", "faces", "transcripts"], 1, True)
        # Transcripts start at the model the job declares (kept by the job's name once chosen).
        assert job_model(ctrl.get(Tenant, tenant_id), "transcripts") == "small"


@pytest.mark.slow
def test_the_built_in_whisper_stays_and_only_transcribes(env, none):
    client, headers, *_ = env
    built_in = _built_in(_ai(env))["machine_id"]
    r = client.delete(f"/v1/ai/machines/{built_in}", headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "built_in_machine" and "turn it off" in r.json()["error"]["message"]
    for body in ({"api_url": SPEACHES}, {"api_key": "sk-1"}, {"jobs": ["vision", "transcripts"]}):
        r = client.patch(f"/v1/ai/machines/{built_in}", json=body, headers=headers)
        assert r.status_code == 409, (body, r.text)
        assert r.json()["error"]["code"] == "built_in_machine"
    assert _built_in(_ai(env))["jobs"] == ["clip", "faces", "transcripts"]
    # Adding one takes a URL: there's only the one built in.
    assert _add(env, name="Another", api_url="", jobs=["transcripts"]).status_code == 422


@pytest.mark.slow
def test_the_built_in_whisper_can_be_renamed_given_more_at_once_or_turned_off(env, none):
    client, headers, *_ = env
    built_in = _built_in(_ai(env))["machine_id"]
    fake, seen = _machines({})
    with fake:
        r = client.patch(f"/v1/ai/machines/{built_in}", json={"name": "Server Whisper", "at_once": 2},
                         headers=headers)
        assert r.status_code == 200, r.text
        # Turning off the only machine doing transcripts: done, and they wait.
        r = client.patch(f"/v1/ai/machines/{built_in}", json={"enabled": False}, headers=headers)
        assert r.status_code == 200, r.text
        assert client.get("/v1/ai/jobs/transcripts", headers=_key_with_role(env, "editor")).json()["machines"] == []
        # Back on: nothing to ask (it has no URL); the worker checks it.
        r = client.patch(f"/v1/ai/machines/{built_in}", json={"enabled": True}, headers=headers)
        assert r.status_code == 200, r.text
    assert seen == []
    m = _built_in(r.json())
    assert (m["name"], m["at_once"], m["enabled"], m["status"]) == ("Server Whisper", 2, True, None)


@pytest.mark.slow
def test_a_transcription_server_offers_whisper_by_its_repo_name(env, none):
    client, headers, *_ = env
    fake, _ = _machines({SPEACHES: (SMALL_REPO, KOKORO), GAMING_PC: (QWEN,)})
    with fake:
        r = client.post("/v1/ai/connect", json={"api_url": SPEACHES}, headers=headers)
        assert r.status_code == 200 and r.json() == {"models": ["small", KOKORO]}
        r = _add(env, name="Speaches", api_url=SPEACHES, jobs=["transcripts"], at_once=2)
        assert r.status_code == 201, r.text
        # An Ollama box doesn't do Whisper.
        r = _add(env, name="Gaming PC", jobs=["vision", "transcripts"])
        assert r.status_code == 409, r.text
        assert r.json()["error"]["details"] == {"job": "transcripts", "model": "small", "models": [QWEN]}
    ai = _ai(env)
    assert _machine(ai, "Speaches")["status"]["models"] == ["small", KOKORO]
    # The built-in hasn't been checked by a worker yet.
    assert (_job(ai, "transcripts")["machines"], _job(ai, "transcripts")["offering"]) == (2, 1)


@pytest.mark.slow
def test_the_transcripts_model_is_one_a_machine_doing_them_offers(env, none):
    from src.shared.whisper_models import BUILT_IN_MODELS

    client, headers, *_ = env
    fake, _ = _machines({SPEACHES: (SMALL_REPO, LARGE_REPO, "deepdml/faster-whisper-large-v3-turbo-ct2")})
    with fake:
        _add(env, name="Speaches", api_url=SPEACHES, jobs=["transcripts"])
        # Either name: kept by its one name.
        r = _model(env, "transcripts", LARGE_REPO)
        assert r.status_code == 200, r.text
        assert _job(r.json(), "transcripts")["model"] == "large-v3"
        assert "deepdml/faster-whisper-large-v3-turbo-ct2" in _job(r.json(), "transcripts")["choices"]
        # No machine doing transcripts offers OpenAI's.
        r = _model(env, "transcripts", "whisper-1")
        assert r.status_code == 409, r.text
        error = r.json()["error"]
        assert error["code"] == "model_not_offered"
        asked = {m["name"]: m for m in error["details"]["machines"]}
        assert asked["Built in"]["models"] == BUILT_IN_MODELS and asked["Built in"]["error"] == ""
        assert asked["Speaches"]["models"] == ["deepdml/faster-whisper-large-v3-turbo-ct2", "large-v3", "small"]
    # Saving asks the servers; the built-in is the worker's to check.
    assert _built_in(_ai(env))["status"] is None
    from tests.producer_fakes import scheduler_client

    worker = scheduler_client(env[4]).get("/v1/ai/jobs/transcripts").json()  # the scheduler's own key
    assert worker["model"] == "large-v3"
    assert [(m["name"], m["api_url"], m["at_once"], m["built_in"]) for m in worker["machines"]] == [
        ("Built in", "", 1, True), ("Speaches", SPEACHES, 2, False)]


@pytest.mark.slow
def test_the_workers_check_of_the_built_in_whisper_shows(env, none):
    from src.shared.whisper_models import BUILT_IN_MODELS

    client, *_ = env
    built_in = _built_in(_ai(env))["machine_id"]
    worker = _key_with_role(env, "admin")  # the scheduler's key
    r = client.post(f"/v1/ai/machines/{built_in}/status", json={"online": True, "models": BUILT_IN_MODELS},
                    headers=worker)
    assert r.status_code == 204, r.text
    assert _job(_ai(env), "transcripts")["offering"] == 1
    client.post(f"/v1/ai/machines/{built_in}/status",
                json={"online": False, "error": "faster-whisper isn't installed on the server."}, headers=worker)
    status = _built_in(_ai(env))["status"]
    assert status["online"] is False and "faster-whisper" in status["error"]
    assert _job(_ai(env), "transcripts")["offering"] == 0


@pytest.mark.slow
def test_changing_the_transcripts_model_makes_transcripts_stale(env, none):
    from tests.test_lineage_api import _want
    from tests.test_reconciler import _counts, _library

    lib = _library(env, "TranscriptsStale")
    client, headers, *_ = lib
    sha = _sha()
    clip = _ingest_with(lib, "talk.mov", sha, None, media_type="video")
    client.put(f"/v1/assets/{clip}/video-facet", json={"duration_sec": 5.0, "lineage": _want(lib, "lumiverb.video.format", sha)},
               headers=headers)
    r = client.post(f"/v1/assets/{clip}/transcript", json={
        "srt": SRT, "source": "whisper", "lineage": _want(lib, "lumiverb.video.transcript", sha)}, headers=headers)
    assert r.status_code == 200, r.text
    assert _counts(lib, "lumiverb.video.transcript")["current"] == 1
    r = _model(env, "transcripts", "medium")  # asks first, with the count
    assert r.status_code == 409 and r.json()["error"]["details"]["job"] == "transcripts", r.text
    assert _counts(lib, "lumiverb.video.transcript")["stale"] == 0
    assert _model(env, "transcripts", "medium", redo=True).status_code == 200
    assert _counts(lib, "lumiverb.video.transcript")["stale"] == 1
    r = client.get("/v1/producers", params={"counts": "false"}, headers=headers)
    assert {p["artifact"]: p for p in r.json()["producers"]}["lumiverb.video.transcript"]["settings"] == {
        "model": "medium", "vad_min_silence_ms": 500, "language": "detect"}
    # The vision model is the vision job's alone.
    fake, _ = _machines({GAMING_PC: (QWEN,)})
    with fake:
        _add(env)
        assert _model(env, "vision", QWEN, redo=True).status_code == 200
    r = client.get("/v1/producers", params={"counts": "false"}, headers=headers)
    settings = {p["artifact"]: p["settings"] for p in r.json()["producers"]}
    assert settings["lumiverb.video.transcript"]["model"] == "medium" and settings["lumiverb.image.description"]["model"] == QWEN


@pytest.mark.slow
def test_the_built_in_takes_transcripts_back_only_with_a_model_it_knows(env, none):
    client, headers, *_ = env
    built_in = _built_in(_ai(env))["machine_id"]
    fake, _ = _machines({SPEACHES: ("whisper-1",)})
    with fake:
        assert _model(env, "transcripts", "").status_code == 200
        assert _add(env, name="Server", api_url=SPEACHES, jobs=["transcripts"]).status_code == 201
        assert client.patch(f"/v1/ai/machines/{built_in}", json={"jobs": []}, headers=headers).status_code == 200
        assert _model(env, "transcripts", "whisper-1", redo=True).status_code == 200
    r = client.patch(f"/v1/ai/machines/{built_in}", json={"jobs": ["transcripts"]}, headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "model_not_offered" and r.json()["error"]["details"]["model"] == "whisper-1"


@pytest.mark.slow
def test_the_workers_report_of_a_server_is_kept_by_one_name(env, none):
    client, *_ = env
    fake, _ = _machines({SPEACHES: (SMALL_REPO,)})
    with fake:
        _add(env, name="Speaches", api_url=SPEACHES, jobs=["transcripts"])
    sp = _machine(_ai(env), "Speaches")["machine_id"]
    r = client.post(f"/v1/ai/machines/{sp}/status", json={"online": True, "models": [SMALL_REPO, LARGE_REPO, KOKORO]},
                    headers=_key_with_role(env, "admin"))
    assert r.status_code == 204
    assert _machine(_ai(env), "Speaches")["status"]["models"] == ["large-v3", "small", KOKORO]


@pytest.mark.slow
def test_no_machine_can_take_the_built_ins_name(env, none):
    fake, _ = _machines({SPEACHES: (SMALL_REPO,)})
    with fake:
        r = _add(env, name="Built in", api_url=SPEACHES, jobs=["transcripts"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "name_taken"


@pytest.mark.slow
def test_clips_model_is_fixed_and_a_worker_offering_it_shares_it(env, none):
    """ADR-022: CLIP's model can't be changed (one model for a library's vectors), and a Lumiverb
    AI worker listing it can be given the job beside the built-in machine."""
    client, headers, *_ = env
    r = _model(env, "clip", "ViT-L-14")
    assert r.status_code == 409 and r.json()["error"]["code"] == "model_fixed", r.text
    assert r.json()["error"]["details"] == {"job": "clip", "model": "ViT-B-32"}
    assert _model(env, "clip", "ViT-B-32").status_code == 200  # the same: nothing to ask
    worker = "http://10.10.10.3:6366/v1"  # lumiverb-server ai-worker
    fake, _ = _machines({worker: ("ViT-B-32", "buffalo_l"), GAMING_PC: (QWEN,)})
    with fake:
        r = _add(env, name="GPU box", api_url=worker, jobs=["clip"], at_once=4)
        assert r.status_code == 201, r.text
        r = _add(env, name="Gaming PC", jobs=["clip"])  # Ollama serves no CLIP
        assert r.status_code == 409 and r.json()["error"]["details"]["job"] == "clip", r.text
    clip = _job(_ai(env), "clip")
    assert clip["machines"] == 2 and "ViT-B-32" in clip["choices"]
    machines = client.get("/v1/ai/jobs/clip", headers=headers).json()["machines"]
    assert sorted((m["built_in"], m["api_url"]) for m in machines) == [(False, worker), (True, "")]


@pytest.mark.slow
def test_faces_model_is_fixed_and_a_worker_offering_it_shares_it(env, none):
    """ADR-022 phase 3: face detection's model can't be changed (one model for a library's people),
    and a Lumiverb AI worker listing it can be given the job beside the built-in machine."""
    client, headers, *_ = env
    r = _model(env, "faces", "antelopev2")
    assert r.status_code == 409 and r.json()["error"]["code"] == "model_fixed", r.text
    assert r.json()["error"]["details"] == {"job": "faces", "model": "buffalo_l"}
    worker = "http://10.10.10.3:6366/v1"  # lumiverb-server ai-worker
    fake, _ = _machines({worker: ("ViT-B-32", "buffalo_l")})
    with fake:
        r = _add(env, name="GPU box", api_url=worker, jobs=["clip", "faces"], at_once=4)
        assert r.status_code == 201, r.text
    faces = _job(_ai(env), "faces")
    assert faces["machines"] == 2 and faces["built_in"] and faces["fixed"]

