"""How long an AI machine's answer about a photo is waited for: as long as words keep coming, however slow the
computer, and no longer than LUMIVERB_AI_SILENT_MIN once they stop. (On 25 December 2026 a fixed minute per answer
put a whole library's text on hold: one photo in sixty makes the model repeat itself, a Mac sent two at once and
answering one at a time needed longer than that for those, and after three tries its model counted as offline.)"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import requests

from src.processing import machine
from src.processing.workers.captions.base import CaptionError
from src.processing.workers.captions.openai_caption import OpenAICompatibleCaptionProvider
from src.processing.workers.captions.repeats import said_once
from tests.ai_machine_server import LocalMachine, Written, local_machine

SILENT_SEC = 1.0


@pytest.fixture(autouse=True)
def _soon_silent(monkeypatch) -> None:
    monkeypatch.setattr(OpenAICompatibleCaptionProvider, "_sleep_with_countdown", staticmethod(lambda _: None))
    machine.use(machine.Machine(ai_silent_min=SILENT_SEC / 60))  # the defaults again after each test (conftest)


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    from PIL import Image

    path = tmp_path / "photo.jpg"
    Image.new("RGB", (16, 16)).save(path)
    return path


def _asked(server: LocalMachine) -> list[dict]:
    return [json.loads(sent) for sent in server.sent]


def _provider(server: LocalMachine) -> OpenAICompatibleCaptionProvider:
    return OpenAICompatibleCaptionProvider(server.url, "qwen3-vl:8b")


def test_a_slow_answer_is_waited_for_while_words_keep_coming(photo) -> None:
    words = [part for word in ('{"text": [', '"OPEN', " 24", ' HOURS"', ', "CAFÉ', ' \u2028 BAR"', "]", "}")
             for part in (0.25, word)]
    with local_machine((200, Written(*words), {})) as server:
        started = time.monotonic()
        assert _provider(server).extract_text(photo) == "OPEN 24 HOURS\nCAFÉ \u2028 BAR"
        assert time.monotonic() - started > SILENT_SEC, "longer than it may be silent"
    assert [asked["stream"] for asked in _asked(server)] == [True], "asked once, for the words as they're written"


def test_a_description_is_read_the_same_way(photo) -> None:
    with local_machine((200, Written('{"description": "A beach', ' at dusk.", "tags": ["beach"]}'), {})) as server:
        assert _provider(server).describe(photo) == {"description": "A beach at dusk.", "tags": ["beach"]}


def test_a_model_that_thinks_first_is_at_work_while_it_thinks(photo) -> None:
    thinking = [part for _ in range(6)
                for part in (0.25, {"choices": [{"delta": {"reasoning_content": "Hm."}, "finish_reason": None}]})]
    with local_machine((200, Written(*thinking, "NONE"), {})) as server:
        assert _provider(server).extract_text(photo) == ""


def test_an_answer_that_runs_long_is_asked_again_with_twice_the_room(photo) -> None:
    def answer(asked: dict) -> tuple:
        whole = asked["max_tokens"] > 1000
        return 200, Written('{"text": ["A MENU"]}' if whole else '{"text": ["A ME',
                            finish="stop" if whole else "length"), {}

    with local_machine(answer) as server:
        assert _provider(server).extract_text(photo) == "A MENU"
    assert [asked["max_tokens"] for asked in _asked(server)] == [1000, 2000]


def _again_and_again(start: str, again: str) -> Written:
    """An answer that says `again` until its room is used up, a few words at a time, as the photos' ones did."""
    return Written(start, *[again] * 200, finish="length")


@pytest.mark.parametrize("answer, text", [
    pytest.param(_again_and_again('{"text": ["HARBOR CAFÉ", "Open late", "No. 7"', ', "No. 7"'),
                 "HARBOR CAFÉ\nOpen late\nNo. 7", id="one text of its list"),
    pytest.param(_again_and_again('{\n  "text": [\n    "MENU"', ',\n    "Soup",\n    "Bread"'), "MENU\nSoup\nBread",
                 id="a few of them in turn"),
    pytest.param(_again_and_again("HARBOR CAFÉ\n", "Open late\n"), "HARBOR CAFÉ\nOpen late", id="lines, not a list"),
    pytest.param(_again_and_again("HARBOR CAFÉ\n", "Open late "), "HARBOR CAFÉ\nOpen late Open late", id="within a line"),
])
def test_an_answer_that_repeats_itself_is_stopped_and_what_it_read_before_is_kept(photo, answer, text) -> None:
    with local_machine((200, answer, {})) as server:
        assert _provider(server).extract_text(photo) == text
        assert len(server.sent) == 1, "not asked again, with twice the room to repeat itself in"


def test_no_more_of_it_is_waited_for(photo) -> None:
    """Closing the request is what stops the model: the words still to come would have taken 20 seconds."""
    slowly = [part for _ in range(200) for part in (', "No. 7"', 0.1)]
    with local_machine((200, Written('{"text": ["No. 7"', ', "No. 7"' * 100, *slowly), {})) as server:
        started = time.monotonic()
        assert _provider(server).extract_text(photo) == "No. 7"
        assert time.monotonic() - started < 5


def test_so_is_a_description_and_one_sent_whole(photo) -> None:
    tags = '{"description": "A beach at dusk.", "tags": ["beach"' + ', "sea"' * 200
    with local_machine((200, Written(tags, finish="length"), {})) as server:
        assert _provider(server).describe(photo) == {"description": "A beach at dusk.", "tags": ["beach", "sea"]}
        assert len(server.sent) == 1
    details = '{"gist": "A day out", "details": ["They swim."' + ', "They eat."' * 200
    with local_machine((200, Written(details, finish="length"), {})) as server:
        assert _provider(server).describe(photo) == {"description": "A day out. They swim. They eat.", "tags": []}
    whole = {"choices": [{"message": {"content": '{"text": ["No. 7"' + ', "No. 7"' * 200}, "finish_reason": "length"}]}
    with local_machine((200, whole, {})) as server:
        assert _provider(server).extract_text(photo) == "No. 7"
        assert len(server.sent) == 1


@pytest.mark.parametrize("ask, answer", [
    pytest.param("extract_text", Written(*["no no "] * 300), id="text"),
    pytest.param("extract_text", Written('```json\n{"lines": ["No. 7"', *[', "No. 7"'] * 200), id="not as asked"),
    pytest.param("extract_text", Written(*[{"choices": [{"delta": {"reasoning_content": "Wait. "}, "finish_reason": None}]}]
                                         * 300), id="its thinking"),
    pytest.param("describe", Written('{"description": "A beach', *[", a beach"] * 200), id="description"),
])
def test_with_nothing_to_keep_it_failed_and_isnt_asked_again(photo, ask, answer) -> None:
    with local_machine((200, answer, {})) as server:
        with pytest.raises(CaptionError, match="It repeated itself instead of answering.") as e:
            getattr(_provider(server), ask)(photo)
        assert (e.value.endpoint_fault, e.value.answered) == (False, True), "the clip's failure: skipped after three"
        assert len(server.sent) == 1


# What Ollama does (Dec 27: two menus in Robert's library): after the same piece a hundred times in a row its answer
# just ends, with no error, no reason and no [DONE], well before Lumiverb would stop it.
DOTS = [".."] * 101


@pytest.mark.parametrize("stops_at", [machine.AI_REPEATS_CHARS, 0])
@pytest.mark.parametrize("ask, answer", [
    pytest.param("extract_text", ['{"text": ["Soup ', *DOTS], id="text"),
    # The rest of the menu wasn't read: what came before isn't its text.
    pytest.param("extract_text", ['{"text": ["HARBOR CAFÉ", "Soup ', *DOTS], id="text, partway"),
    pytest.param("describe", ['{"description": "A menu: Soup ', *DOTS], id="description"),
])
def test_an_answer_its_machine_stopped_for_repeating_itself_is_the_photos_failure(photo, ask, answer, stops_at) -> None:
    """A menu's row of dots, copied and never ended. Called the machine's fault, it put every photo's work on hold."""
    machine.use(machine.Machine(ai_silent_min=SILENT_SEC / 60, ai_repeats_chars=stops_at))
    with local_machine((200, Written(*answer, finish=""), {})) as server:
        with pytest.raises(CaptionError, match="It repeated itself instead of answering.") as e:
            getattr(_provider(server), ask)(photo)
        assert (e.value.endpoint_fault, e.value.answered) == (False, True), "skipped after three, and listed"
        assert len(server.sent) == 1


@pytest.mark.parametrize("answer", [
    pytest.param(Written('{"text": ["Soup ', *DOTS, finish="", cut=True), id="the connection dropped"),
    pytest.param(Written('{"text": ["Soup ', *DOTS, {"error": {"message": "out of memory"}}), id="it says it failed"),
    pytest.param(Written('{"text": ["Soup ', *DOTS, b'data: {"choices": [{"del\n\n', finish=""), id="a garbled line"),
    pytest.param(Written('{"text": ["Soup ', *DOTS[:40], finish=""), id="hardly begun to repeat itself"),
    pytest.param(Written('{"text": ["Soup ', *DOTS, ' 4.99", "Bread', finish=""), id="it had gone on"),
])
def test_one_that_broke_off_for_anything_else_is_still_the_machines(photo, answer) -> None:
    with local_machine((200, answer, {})) as server:
        with pytest.raises(CaptionError, match="broke off before the end of its answer") as e:
            _provider(server).extract_text(photo)
        assert e.value.endpoint_fault


def test_a_long_answer_that_doesnt_repeat_itself_is_never_stopped(photo) -> None:
    """A price list, a timetable, a page of the same few words: long, alike, and all of it there."""
    prices = [f"Item {n} $4.99" for n in range(200)]
    seats = ["Row A", "Row B"] * 20 + ["Exit"]
    for texts in (prices, seats):
        with local_machine((200, Written(*[json.dumps({"text": texts})[at:at + 7] for at in range(0, 9000, 7)]), {})) as server:
            assert _provider(server).extract_text(photo) == "\n".join(dict.fromkeys(texts))


def test_how_soon_its_stopped_can_be_set_and_turned_off(photo) -> None:
    def answer(asked: dict) -> tuple:
        return 200, _again_and_again('{"text": ["No. 7"', ', "No. 7"'), {}

    machine.use(machine.Machine(ai_silent_min=SILENT_SEC / 60, ai_repeats_chars=0))
    with local_machine(answer) as server:
        with pytest.raises(CaptionError, match="ran out of room"):
            _provider(server).extract_text(photo)
        assert [asked["max_tokens"] for asked in _asked(server)] == [1000, 2000]


@pytest.mark.parametrize("text, once", [
    ("abc" + "xy" * 50, "abcxyxy"),
    ("abc" + "xy" * 50 + "x", "abcxyxy"),  # in the middle of saying it again
    ("a" * 100, "aa"),
    ("abc" + "xy" * 49 + "!", None),  # it went on to something else
    ("abc" + "xy" * 20, None),  # not for long enough
    ("A long passage, said whole four times. " * 4, None),
    ("", None),
])
def test_what_was_said_once(text: str, once: str | None) -> None:
    assert said_once(text, 60) == once


@pytest.mark.parametrize("answer", [
    pytest.param(Written('{"text": ["OPEN', 30.0), id="in the middle of its answer"),
    pytest.param(Written(30.0), id="before its first word"),
    pytest.param(Written(*[part for _ in range(100) for part in (0.2, b": still here\n\n")]),
                 id="only keeping the connection open"),
])
def test_a_machine_that_goes_silent_is_at_fault_and_isnt_asked_again(photo, answer) -> None:
    with local_machine((200, answer, {})) as server:
        started = time.monotonic()
        with pytest.raises(CaptionError) as e:
            _provider(server).extract_text(photo)
        assert time.monotonic() - started < 10
        assert e.value.endpoint_fault
        # What its status in Settings says: how long, as set (a second here).
        assert str(e.value) == (f"{server.url}/chat/completions stopped answering: nothing came for "
                                f"{SILENT_SEC / 60:g} minutes.")
        assert len(server.sent) == 1


def test_one_that_never_begins_to_answer_is_silent_too(photo) -> None:
    with local_machine() as server:
        server.delay = 3.0
        with pytest.raises(CaptionError, match="stopped answering") as e:
            _provider(server).describe(photo)
        assert e.value.endpoint_fault and len(server.sent) == 1


@pytest.mark.parametrize("answer", [
    pytest.param(Written('{"text": ["OPEN"]}', finish="", cut=True), id="the connection drops"),
    pytest.param(Written("NONE", finish=""), id="it ends without saying it's finished"),
    pytest.param(Written({"choices": [{"delta": {"role": "assistant"}, "finish_reason": None}]}, b"data: [DONE]\n\n",
                         finish=""), id="it's finished before it began"),
    pytest.param(Written("NONE", b'data: {"choices": [{"delta": {"cont', finish=""), id="it ends in the middle of a line"),
    pytest.param(Written("NONE", {"error": {"message": "the model crashed on /home/someone"}}), id="it says it failed"),
])
def test_the_start_of_an_answer_is_never_taken_for_all_of_it(photo, answer) -> None:
    with local_machine((200, answer, {})) as server:
        with pytest.raises(CaptionError) as e:
            _provider(server).extract_text(photo)
        assert e.value.endpoint_fault
        assert str(e.value) == f"{server.url}/chat/completions broke off before the end of its answer."
        assert len(server.sent) == 3, "tried again: it may have been restarted"


def test_a_machine_that_wont_send_words_as_they_come_is_asked_for_the_whole_from_then_on(photo) -> None:
    def answer(asked: dict) -> tuple:
        if asked.get("stream"):
            return 400, {"error": {"message": "Your organization must be verified to stream this model."}}, {}
        return 200, {"choices": [{"message": {"content": "OPEN"}, "finish_reason": "stop"}]}, {}

    with local_machine(answer) as server:
        provider = _provider(server)
        assert [provider.extract_text(photo), provider.extract_text(photo)] == ["OPEN", "OPEN"]
    assert [asked.get("stream") for asked in _asked(server)] == [True, None, None]


def test_a_photo_it_wont_read_doesnt_end_answers_as_theyre_written(photo) -> None:
    """A 400 about the photo may say "stream" too: asked for whole it's the same 400, so that wasn't why."""
    refusals = iter([True, True])

    def answer(asked: dict) -> tuple:
        if next(refusals, False):
            return 400, {"error": {"message": "corrupt image stream"}}, {}
        return 200, Written("NONE") if asked.get("stream") else b"{}", {}

    with local_machine(answer) as server:
        assert _provider(server).extract_text(photo) == ""
    assert [asked.get("stream") for asked in _asked(server)] == [True, None, True]


def test_someone_waiting_for_an_answer_waits_no_longer_than_they_said() -> None:
    """A search and Settings' Test: by the clock, whatever a job's work is given."""
    machine.use(machine.Machine(ai_silent_min=5))
    with local_machine() as server:
        server.delay = 3.0
        for ask in (lambda p: p.answer("beach?", max_tokens=50, timeout=0.3),
                    lambda p: p.tried("describe_text", text="Waves.", timeout=0.3)):
            started = time.monotonic()
            with pytest.raises(requests.Timeout):
                ask(_provider(server))
            assert time.monotonic() - started < 2
    assert all("stream" not in asked for asked in _asked(server))
    # One that sends its answer as it writes it all the same is read, not taken for silent.
    with local_machine((200, Written(b": hello\n\n", "yes"), {})) as server:
        assert _provider(server).answer("beach?", max_tokens=50, timeout=5) == "yes"
