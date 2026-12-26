# ruff: noqa: F811 — pytest fixtures are named as parameters
"""AI work that will most likely never work is skipped sooner (Robert, Dec 25).

A photo the model has no usable answer for (it repeats itself until it runs
out of room, say) was asked about ten times over two days, up to a minute
each, while the other photos waited. When the model answered and the reason
is the same three times in a row, the clip is skipped until what the model
is asked with changes (the model, its settings, the producer's version, the
file) or someone asks. What may only have gone wrong this time (a preview
that couldn't be read, a machine that refused) still gets its ten tries.
"""

from __future__ import annotations

import itertools

import pytest
from sqlalchemy import text

from src.server.config import get_settings
from src.server.scheduler.service import _hold_new_versions_in_database
from tests.derived import saved
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_crashes_and_new_versions import _set_model
from tests.test_failures_you_can_see import _due, _failures
from tests.test_lineage_api import _db, _ingest_with, _sha, _want
from tests.test_reconciler import _counts, _fail, _library

pytestmark = pytest.mark.slow

TEXT = "lumiverb.image.text"
QWEN = "qwen3-vl:8b-instruct"
_NUMBER = itertools.count()
ROOM = "It ran out of room: it used all 2000 tokens."


@pytest.fixture
def lib(env):
    _set_model(env, "vision", QWEN)
    client, headers, *_ = env
    library = _library(env, f"Skipped {next(_NUMBER)}")
    yield library
    _set_model(env, "vision", QWEN)
    client.put(f"/v1/producers/{TEXT}/settings", json={"settings": {"temperature": None}, "redo": False},
               headers=headers)


def _photo(lib) -> str:
    return _ingest_with(lib, "a.jpg", _sha(), None)


def _answered(lib, clip: str, *errors: str, artifact: str = TEXT, asked: dict | None = None) -> None:
    """The model answered each time with nothing usable, asked as a worker would now (or with asked)."""
    asked = _asked(lib, artifact) if asked is None else asked
    for error in errors:
        r = _fail(lib, [{"asset_id": clip, "artifact": artifact, "error": error, "asked": asked}])
        assert r.status_code == 200, r.text


def _asked(lib, artifact: str = TEXT, varies: bool = True) -> dict:
    want = _want(lib, artifact, None)
    return {"version": want["version"], "settings_hash": want["settings_hash"], "varies": varies}


def _skipped(lib) -> bool:
    [item] = _failures(lib, library_id=lib[2])["items"]
    return item["given_up"]


def _set(lib, **settings) -> None:
    client, headers, *_ = lib
    r = client.put(f"/v1/producers/{TEXT}/settings", json={"settings": settings, "redo": False}, headers=headers)
    assert r.status_code == 200, r.text


def test_three_in_a_row_for_the_same_reason_and_its_skipped(lib):
    clip = _photo(lib)
    _answered(lib, clip, ROOM, ROOM)
    assert not _skipped(lib)
    _answered(lib, clip, ROOM)
    assert _skipped(lib)
    assert _counts(lib, TEXT)["given_up"] == 1 and _due(lib, TEXT) == []


@pytest.mark.parametrize(("errors", "skipped"), [
    ([ROOM, ROOM, "The model said nothing."], False),
    ([ROOM, "The model said nothing.", ROOM, ROOM], False),
    (["http://10.0.0.1:11434/v1 made no sense.", "http://10.0.0.2:11434/v1 made no sense."] * 2, True),
    ([f"No JSON object found in response ({n} chars)" for n in (812, 4096, 77)], True),
    (["3 of 40 scenes failed: no", "3 of 3 scenes failed: no", "2 of 3 scenes failed: no"], False),
], ids=["another_reason", "not_in_a_row", "whichever_machine", "however_long", "getting_there"])
def test_what_counts_as_the_same_reason(lib, errors, skipped):
    clip = _photo(lib)
    _answered(lib, clip, *errors)
    assert _skipped(lib) is skipped


def test_what_only_went_wrong_gets_its_ten_tries_and_starts_the_count_over(lib):
    clip = _photo(lib)
    _answered(lib, clip, ROOM, ROOM)
    _fail(lib, [{"asset_id": clip, "artifact": TEXT, "error": ROOM}])  # not a machine's answer
    _answered(lib, clip, ROOM, ROOM)
    assert not _skipped(lib)
    other = _library(lib, "Skipped not")
    clip = _photo(other)
    for _ in range(9):
        _fail(other, [{"asset_id": clip, "artifact": TEXT, "error": "no proxy"}])
    assert not _skipped(other)


def test_reasons_that_take_turns_still_end_after_ten(lib):
    clip = _photo(lib)
    _answered(lib, clip, *[ROOM, "The model said nothing."] * 5)
    assert _skipped(lib)


def test_the_same_answer_every_time_is_asked_for_once(lib):
    clip = _photo(lib)
    _answered(lib, clip, ROOM, asked=_asked(lib, varies=False))
    assert _skipped(lib)


def test_a_failure_from_before_the_model_changed_doesnt_count_against_the_new_one(lib):
    clip = _photo(lib)
    before = _asked(lib)
    _set_model(lib, "vision", "another-model:12b")
    _answered(lib, clip, ROOM, ROOM, ROOM, asked=before)  # reported late
    assert _skipped(lib)
    _hold_new_versions_in_database(lib[4])
    assert _due(lib, TEXT) == [clip]


@pytest.mark.parametrize(("tries", "failed", "skipped"), [(0, 9, False), (0, 10, True), (5, 4, False), (5, 5, True)])
def test_how_many_tries_is_the_env_files_to_say(lib, monkeypatch, tries, failed, skipped):
    monkeypatch.setattr(get_settings(), "lumiverb_ai_tries", tries)
    clip = _photo(lib)
    _answered(lib, clip, *[ROOM] * failed)
    assert _skipped(lib) is skipped


@pytest.mark.parametrize("change", ["nothing", "model", "setting", "file", "off and on"])
def test_its_tried_again_once_what_its_asked_with_changes(lib, change):
    clip = _photo(lib)
    _answered(lib, clip, ROOM, ROOM, ROOM)
    if change == "model":
        _set_model(lib, "vision", "another-model:12b")
    elif change == "setting":
        _set(lib, temperature=0.7)
    elif change == "file":
        with _db(lib) as s:
            s.execute(text("UPDATE assets SET content_hash = :h WHERE asset_id = :a"), {"h": _sha(), "a": clip})
            s.commit()
    elif change == "off and on":
        _set_model(lib, "vision", "")
        _hold_new_versions_in_database(lib[4])
        _set_model(lib, "vision", QWEN)
    _hold_new_versions_in_database(lib[4])  # what the scheduler does every minute
    again = change in ("model", "setting", "file")
    assert (_due(lib, TEXT) == [clip]) is again and _skipped(lib) is not again
    if again:  # from the start: three more
        _answered(lib, clip, ROOM, ROOM)
        assert not _skipped(lib)
        _answered(lib, clip, ROOM)
        assert _skipped(lib)


def test_asking_gives_it_three_more(lib):
    client, headers, *_ = lib
    clip = _photo(lib)
    _answered(lib, clip, ROOM, ROOM, ROOM)
    r = client.post("/v1/producers/failures/retry", json={"asset_ids": [clip]}, headers=headers)
    assert r.json() == {"retried": 1} and _due(lib, TEXT) == [clip]
    _answered(lib, clip, ROOM, ROOM)
    assert not _skipped(lib)
    _answered(lib, clip, ROOM)
    assert _skipped(lib)


def test_a_clip_made_after_all_starts_clean(lib):
    client, headers, *_ = lib
    sha = _sha()
    clip = _ingest_with(lib, "a.jpg", sha, None)
    description = "lumiverb.image.description"
    _answered(lib, clip, ROOM, ROOM, artifact=description)
    r = saved(client, "vision", clip, json={"model_id": "m", "description": "a dog",
                                            "lineage": _want(lib, description, sha)}, headers=headers)
    assert r.status_code == 200, r.text
    with _db(lib) as s:
        assert s.execute(text("SELECT attempts, failed_alike, asked_with FROM artifact_lineage WHERE asset_id = :a"
                              " AND artifact = :t"), {"a": clip, "t": description}).one() == (0, 0, None)


# ---------------------------------------------------------------------------
# Which failures count: only what the model answered, asked as it was
# ---------------------------------------------------------------------------


def _said(content: str, finish: str = "stop") -> dict:
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


@pytest.mark.parametrize("read", ["describe", "extract_text"])
@pytest.mark.parametrize(("reply", "temperature", "answered", "varies"), [
    ((200, _said("tea, tea, tea, tea", "length"), {}), 0.2, True, True),
    ((200, _said("tea, tea, tea, tea", "length"), {}), 0, True, False),
    ((400, {"error": {"message": "the request is longer than its context"}}, {}), 0, False, False),
    ((500, {"error": {"message": "no memory"}}, {}), 0.2, False, True),
    (None, 0.2, False, True),
], ids=["ran_out_of_room", "the_same_every_time", "refused", "broken", "a_preview_that_cant_be_read"])
def test_only_what_the_model_answered_counts(tmp_path, monkeypatch, read, reply, temperature, answered, varies):
    from PIL import Image

    from src.processing.workers.captions.base import CaptionError
    from src.processing.workers.captions.openai_caption import OpenAICompatibleCaptionProvider
    from tests.ai_machine_server import local_machine

    monkeypatch.setattr(OpenAICompatibleCaptionProvider, "_sleep_with_countdown", staticmethod(lambda seconds: None))
    preview = tmp_path / "a.jpg"
    if reply is None:
        preview.write_bytes(b"half a jpeg")
    else:
        Image.new("RGB", (64, 64)).save(preview)
    with local_machine(reply or (200, _said("never asked"), {})) as machine:
        provider = OpenAICompatibleCaptionProvider(machine.url, QWEN)
        for settings in (provider._vision, provider._ocr):
            settings["temperature"] = temperature
        with pytest.raises(CaptionError) as said:
            getattr(provider, read)(preview)
    assert (said.value.answered, said.value.varies) == (answered, varies)


def test_a_machine_that_takes_no_temperature_varies_whatever_the_setting(tmp_path):
    from src.processing.workers.captions.base import OutOfRoomError
    from src.processing.workers.captions.openai_caption import OpenAICompatibleCaptionProvider

    provider = OpenAICompatibleCaptionProvider("http://127.0.0.1:9/v1", QWEN)
    ran_out = OutOfRoomError(2000, said_nothing=False)
    assert provider._failed(ran_out, {"temperature": 0}).varies is False
    provider._sends_temperature = False  # it refused one: it answers with its own
    assert provider._failed(ran_out, {"temperature": 0}).varies is True


@pytest.mark.parametrize(("errors", "answered", "varies"), [
    (["said", "said"], True, True), (["sure", "sure"], True, False), (["sure", "said"], True, True),
    (["said", "no frame"], False, True), (["no frame", "said"], False, True),
])
def test_a_videos_scenes_count_when_the_model_answered_them_all(errors, answered, varies):
    from src.processing.workers.captions.base import CaptionError
    from src.producers.scene_vision.work import ScenesFailed

    made = {"said": CaptionError("no", endpoint_fault=False, answered=True),
            "sure": CaptionError("no", endpoint_fault=False, answered=True, varies=False), "no frame": ValueError("no")}
    failed = ScenesFailed([made[e] for e in errors], 4)
    assert (failed.answered, failed.varies, str(failed)) == (answered, varies, "2 of 4 scenes failed: no")


def test_a_failure_the_model_answered_is_reported_with_what_it_was_asked_with(lib):
    """What a worker sends is what the server compares with (try_changed), for each kind of work a model answers."""
    from types import SimpleNamespace

    from src.processing.producer_settings import ProducerSettings
    from src.processing.workers.captions.base import CaptionError
    from src.producers.ocr.work import Ocr
    from src.producers.scene_vision.work import SceneVision
    from src.producers.video_description.work import VideoDescription
    from src.producers.vision.work import Vision

    settings = ProducerSettings(_Reads(lib))
    for work in (Ocr, Vision, SceneVision, VideoDescription):
        one = work.__new__(work)
        one.acct = SimpleNamespace(producers=settings)
        one.used = settings.with_model(work.artifact, QWEN)
        said = one.asked(CaptionError(ROOM, endpoint_fault=False, answered=True, varies=False))
        assert said == _asked(lib, work.artifact, varies=False), work.artifact
        assert one.asked(CaptionError("no preview", endpoint_fault=False)) is None and one.asked("no proxy") is None


class _Reads:
    """The API as the scheduler's client reads it."""

    def __init__(self, lib) -> None:
        self.client, self.headers = lib[0], lib[1]

    def get(self, path: str, **kwargs):
        return self.client.get(path, headers=self.headers, **kwargs)
