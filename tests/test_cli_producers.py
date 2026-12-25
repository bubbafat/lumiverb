"""`lumiverb producers`: each producer's counts, pausing and resuming, and stopping or resuming a redo.

Mirrors Settings → Processing (ADR-016 phase 4): stale clips are made again
after anything missing, since changing a setting was the approval; an admin
can stop that per producer and resume it. An admin can also pause all
processing, or one producer's, and resume it (Robert, Oct 9).
"""

from __future__ import annotations

import importlib
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

pytestmark = pytest.mark.fast


def _producer(artifact="lumiverb.image.description", title="Descriptions and tags", **over) -> dict:
    p = {"artifact": artifact, "version": "1", "title": title, "media": ["image"],
         "uniform": False, "settings": {"model": "qwen3-vl:8b-instruct"}, "settings_hash": "h",
         "counts": {"applicable": 10, "current": 6, "stale": 3, "missing": 1, "failing": 0},
         "redoable": True, "why_not": None, "redo_stopped": False, "redo_stopped_by": None, "redo_stopped_at": None,
         "paused": False, "paused_by": None, "paused_at": None}
    p.update(over)
    return p


def _response(status: int, body: dict | None = None) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body or {}
    r.text = str(body)
    return r


LIBRARIES = [{"library_id": "lib_1", "name": "Footage"}]
PROJECTS = {"items": [{"project_id": "col_1", "name": "Wedding"}]}


def _get(path, params=None):
    r = MagicMock()
    if path == "/v1/libraries":
        r.json.return_value = LIBRARIES
    elif path == "/v1/projects":
        assert params == {"status": "all"}  # archived projects can be named too
        r.json.return_value = PROJECTS
    else:
        r.json.return_value = {"producers": [_producer()]}
    return r


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mod = importlib.import_module("src.client.cli.commands.producers")
    c = MagicMock()
    c.get.side_effect = _get
    monkeypatch.setattr(mod, "LumiverbClient", lambda: c)
    return c


def _run(*args: str):
    main = importlib.import_module("src.client.cli.main")
    return CliRunner().invoke(main.app, ["producers", *args])


def test_lists_each_producer_with_its_counts_and_its_redo(client):
    def get(path, params=None):
        r = MagicMock()
        r.json.return_value = {"producers": [
            _producer(),
            _producer("lumiverb.image.text", "Text in images (OCR)", redo_stopped=True),
            _producer("lumiverb.image.faces", "Faces", paused=True),
            _producer("lumiverb.video.scenes", "Scenes", redoable=False, why_not="Not yet."),
            _producer("lumiverb.image.likeness", "Visual search (CLIP)",
                      counts={"applicable": 4, "current": 4, "stale": 0, "missing": 0, "failing": 0}),
        ]}
        return r

    client.get.side_effect = get
    result = _run()
    assert result.exit_code == 0, result.output
    client.get.assert_any_call("/v1/producers", params={})
    out = result.output
    assert "Descriptions and tags" in out and "(image.description)" in out and "redoing" in out
    # Each by the name of what it makes, as a person types it (ADR-024 phase 1 part 2).
    assert "stopped" in out and "lumiverb producers redo resume image.text" in out
    assert "Faces: paused" in out and "lumiverb resume image.faces" in out
    assert "Scenes isn't made again yet: Not yet." in out
    assert "after anything missing" in out


def test_lists_one_library_or_project(client):
    assert _run("--library", "Footage").exit_code == 0
    client.get.assert_any_call("/v1/producers", params={"library_id": "lib_1"})
    assert _run("--project", "Wedding").exit_code == 0
    client.get.assert_any_call("/v1/producers", params={"project_id": "col_1"})


def test_an_unknown_library_or_project(client):
    result = _run("--library", "Nope")
    assert result.exit_code == 1 and "Library not found" in result.output
    result = _run("--project", "Nope")
    assert result.exit_code == 1 and "Project not found" in result.output


def test_library_and_project_together_are_refused(client):
    result = _run("--library", "Footage", "--project", "Wedding")
    assert result.exit_code == 2


def _queue_get(queue: dict, producers: list | None = None):
    def get(path, params=None):
        r = MagicMock()
        r.json.return_value = queue if path == "/v1/producers/queue" else {"producers": producers or [_producer()]}
        return r
    return get


SWITCHES = [{"target": "scans", "title": "Scans", "paused": False},
            {"target": "upkeep", "title": "Upkeep", "paused": False},
            {"target": "lumiverb.image.description", "title": "Descriptions and tags", "paused": False}]


def test_the_listing_says_the_state_and_each_switch_that_is_paused(client):
    switches = [{**SWITCHES[0], "paused": True}, SWITCHES[1], {**SWITCHES[2], "paused": True}]
    client.get.side_effect = _queue_get({"state": "partly", "switches": switches},
                                        [_producer(paused=True)])
    result = _run()
    assert result.exit_code == 0, result.output
    out = " ".join(result.output.split())
    assert "Processing: Partly paused" in out
    assert "Scans: Paused" in out and "Upkeep: Running" in out
    assert "Descriptions and tags: paused; lumiverb resume image.description carries on." in out


@pytest.mark.parametrize(("state", "says"), [("running", "Processing: Running"), ("paused", "Processing: Paused")])
def test_the_listing_says_running_or_paused(client, state, says):
    client.get.side_effect = _queue_get({"state": state, "switches": [
        {**sw, "paused": state == "paused"} for sw in SWITCHES]})
    result = _run()
    assert result.exit_code == 0 and says in " ".join(result.output.split())


def test_the_redo_column_says_a_paused_producers_redo_waits():
    mod = importlib.import_module("src.client.cli.commands.producers")
    assert mod._redo(_producer()) == "redoing"
    assert mod._redo(_producer(paused=True)) == "paused"
    assert mod._redo(_producer(redo_stopped=True, paused=True)) == "stopped"


def test_pause_and_resume_are_no_longer_under_producers(client):
    for args in (["pause"], ["resume", "vision"]):
        assert _run(*args).exit_code != 0
    client.raw.assert_not_called()


def test_stop_and_resume_a_redo(client):
    client.raw.return_value = _response(204)
    result = _run("redo", "stop", "image.description")
    assert result.exit_code == 0, result.output
    # Sent as the server lists it: by name (ADR-024).
    client.raw.assert_called_with("POST", "/v1/producers/lumiverb.image.description/pause", json={"scope": "redo"})
    assert "Stopped redoing image.description" in result.output
    assert "lumiverb producers redo resume image.description" in " ".join(result.output.split())
    result = _run("redo", "resume", "lumiverb.image.description")
    assert result.exit_code == 0, result.output
    client.raw.assert_called_with("POST", "/v1/producers/lumiverb.image.description/resume", json={"scope": "redo"})
    assert "Redoing image.description again" in result.output


def test_an_old_word_is_refused_here_saying_the_name_to_type(client):
    # Since ADR-024's part 5: nothing is sent, and the name is said.
    for typed, name in (("vision", "image.description"), ("plugin_geonames", "geonames")):
        result = _run("redo", "stop", typed)
        assert result.exit_code == 2, result.output
        assert f"{typed} is called {name} now: type that" in " ".join(result.output.split())
    client.raw.assert_not_called()
    client.raw.return_value = _response(204)
    for typed in ("image.description", "lumiverb.image.description"):
        result = _run("redo", "stop", typed)
        assert result.exit_code == 0, result.output
        client.raw.assert_called_with("POST", "/v1/producers/lumiverb.image.description/pause", json={"scope": "redo"})


def test_a_word_nothing_listed_is_called_is_refused_here(client):
    result = _run("redo", "stop", "teleport")
    assert result.exit_code == 2 and "No producer is called teleport: one of image.description" in result.output
    client.raw.assert_not_called()


def test_the_old_stop_command_is_gone(client):
    client.raw.return_value = _response(204)
    assert _run("stop", "vision").exit_code == 2  # no such command
    client.raw.assert_not_called()


@pytest.mark.parametrize(("args", "status", "body", "says"), [
    (["redo", "stop", "image.description"], 409,
     {"error": {"code": "cant_redo", "message": "Scenes isn't made again yet."}}, "Scenes isn't made again yet."),
    (["redo", "stop", "image.description"], 403, {"detail": "Admins only"}, "Admins only"),
    (["redo", "resume", "image.description"], 404, {"detail": "No such artifact"}, "No such artifact"),
])
def test_refusals_say_why(client, args, status, body, says):
    client.raw.return_value = _response(status, body)
    result = _run(*args)
    assert result.exit_code == 1 and says in result.output


def test_the_upgrade_commands_are_gone(client):
    assert _run("upgrade", "vision").exit_code != 0
    assert _run("cancel", "vision").exit_code != 0


FAILING = {"items": [
    {"asset_id": "ast_1", "artifact": "lumiverb.image.description", "title": "Descriptions and tags", "rel_path": "Day 1/a.jpg",
     "library_id": "lib_1", "library_name": "Footage", "media_type": "image", "error": "the model said nothing",
     "attempts": 10, "failed_at": "2026-10-09T01:00:00Z", "retry_at": None, "given_up": True},
    {"asset_id": "ast_2", "artifact": "lumiverb.image.text", "title": "Text in images (OCR)", "rel_path": "b.jpg",
     "library_id": "lib_1", "library_name": "Footage", "media_type": "image", "error": "timed out",
     "attempts": 2, "failed_at": "2026-10-09T01:00:00Z", "retry_at": "2026-10-09T01:10:00Z", "given_up": False}],
    "next_cursor": None}


def test_failures_say_why_and_when_the_next_try_is(client):
    client.raw.return_value = _response(200, FAILING)
    result = _run("failures")
    assert result.exit_code == 0, result.output
    # The table folds long cells at 80 columns: compare without the spacing and borders.
    out = "".join(ch for ch in result.output if ch.isalnum() or ch in ":-")
    assert "themodelsaid" in out and "givenup" in out and "2026-10-09" in out and "01:10" in out and "timedout" in out
    assert "imagedescripti" in out and "imagetext" in out  # each by its name (folded at 80 columns)
    assert client.raw.call_args.args == ("GET", "/v1/producers/failures")
    assert client.raw.call_args.kwargs["params"] == {"limit": 50}


def test_failures_of_one_producer_in_one_library(client):
    client.raw.return_value = _response(200, {"items": [], "next_cursor": None})
    result = _run("failures", "image.description", "--library", "Footage")
    assert "Nothing is failing." in result.output
    assert client.raw.call_args.kwargs["params"] == {"limit": 50, "artifact": "lumiverb.image.description",
                                                     "library_id": "lib_1"}


def test_retry_some_or_all(client):
    client.raw.return_value = _response(200, {"retried": 1})
    result = _run("retry", "image.description", "--asset", "ast_1")
    assert result.exit_code == 0 and "1 clip will be tried again shortly." in result.output
    assert client.raw.call_args.kwargs["json"] == {"artifact": "lumiverb.image.description", "asset_ids": ["ast_1"]}
    client.raw.return_value = _response(200, {"retried": 0})
    result = _run("retry", "all", "--all")
    assert "Nothing was failing." in result.output
    assert client.raw.call_args.kwargs["json"] == {"all": True}


def test_retry_names_what_it_tries_again_never_infers_all(client):
    """Robert, Oct 9: an impactful action needs an explicit target; all is named."""
    for args in ((), ("image.description",), ("all",), ("image.description", "--all", "--asset", "ast_1")):
        result = _run("retry", *args)
        assert result.exit_code == 2 and "Usage" in result.output, args
    client.raw.assert_not_called()


def test_retry_refused_says_why(client):
    client.raw.return_value = _response(403, {"detail": "Editors only"})
    result = _run("retry", "all", "--all")
    assert result.exit_code == 1 and "Editors only" in result.output


# --- lumiverb producers settings: mirrors the form in Settings → Processing

_FIELDS = [
    {"key": "model", "label": "Model", "kind": "text", "value": "small", "default": "small", "minimum": None,
     "maximum": None, "unit": "", "advanced": False, "fixed": "Chosen in Settings → AI, for every producer its machines run."},
    {"key": "vad_min_silence_ms", "label": "Shortest silence skipped", "kind": "int", "value": 500, "default": 500,
     "minimum": 100, "maximum": 2000, "unit": "ms", "advanced": False, "fixed": None},
]


@pytest.fixture
def settings_client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mod = importlib.import_module("src.client.cli.commands.producers")
    c = MagicMock()
    c.get.return_value.json.return_value = {"producers": [
        _producer("lumiverb.video.transcript", "Transcripts", fields=_FIELDS, settings={"model": "small", "vad_min_silence_ms": 500})]}
    monkeypatch.setattr(mod, "LumiverbClient", lambda: c)
    return c


def _settings(*args: str, input: str | None = None):
    from src.client.cli.main import app

    return CliRunner().invoke(app, ["producers", "settings", *args], input=input)


def test_settings_lists_each_with_what_it_can_be(settings_client):
    result = _settings("video.transcript")
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())  # the table wraps at 80 columns
    assert "Shortest" in flat and "100–2000" in flat and "fixed" in flat


def test_settings_changes_one(settings_client):
    settings_client.raw.return_value = _response(200, {"settings": {"vad_min_silence_ms": 800}})
    result = _settings("video.transcript", "vad_min_silence_ms=800")
    assert result.exit_code == 0, result.output
    settings_client.raw.assert_called_once_with("PUT", "/v1/producers/lumiverb.video.transcript/settings",
                                                json={"settings": {"vad_min_silence_ms": 800}})
    assert "vad_min_silence_ms = 800" in result.output


_REMAKE = {"error": {"code": "redo_on_change", "message": "12 clips of transcripts were made with the old settings.",
                     "details": {"clips": 12, "question": "remake"}}}


@pytest.mark.parametrize("typed,redo", [("r", True), ("n", False), ("", False)])
def test_settings_asks_whether_to_remake_or_make_new_files_only_as_the_server_does(settings_client, typed, redo):
    # ADR-018 decision 6: new files only is the default.
    settings_client.raw.side_effect = [_response(409, _REMAKE), _response(200, {"settings": {"vad_min_silence_ms": 800}})]
    result = _settings("video.transcript", "vad_min_silence_ms=800", input=f"{typed}\n")
    assert result.exit_code == 0, result.output
    assert "12 clips" in result.output
    assert settings_client.raw.call_args_list[1].kwargs["json"] == {"settings": {"vad_min_silence_ms": 800}, "redo": redo}


def test_settings_says_no_and_nothing_changes(settings_client):
    settings_client.raw.return_value = _response(409, _REMAKE)
    result = _settings("video.transcript", "vad_min_silence_ms=800", input="c\n")
    assert result.exit_code == 0 and "Nothing changed" in result.output
    assert settings_client.raw.call_count == 1


def test_settings_asks_yes_or_no_before_something_is_dropped(settings_client):
    settings_client.raw.side_effect = [
        _response(409, {"error": {"code": "redo_on_change", "message": "New settings remove location guesses from 3 clips.",
                                  "details": {"clips": 3, "question": "remove"}}}),
        _response(200, {"settings": {"vad_min_silence_ms": 800}})]
    result = _settings("video.transcript", "vad_min_silence_ms=800", input="y\n")
    assert result.exit_code == 0, result.output
    assert settings_client.raw.call_args_list[1].kwargs["json"]["redo"] is True


@pytest.mark.parametrize("flag,redo", [("--remake", True), ("--yes", True), ("--new-only", False)])
def test_settings_answers_ahead_when_told(settings_client, flag, redo):
    settings_client.raw.return_value = _response(200, {"settings": {"vad_min_silence_ms": 800}})
    assert _settings("video.transcript", "vad_min_silence_ms=800", flag).exit_code == 0
    assert settings_client.raw.call_args.kwargs["json"] == {"settings": {"vad_min_silence_ms": 800}, "redo": redo}
    assert _settings("video.transcript", "vad_min_silence_ms=800", "--remake", "--new-only").exit_code == 2


def test_settings_takes_a_notch_by_its_name(settings_client):
    settings_client.get.return_value.json.return_value = {"producers": [_producer(
        "lumiverb.video.analysis_proxy", "Analysis proxies", settings={"crf": 28},
        fields=[{"key": "quality", "label": "Quality", "kind": "notch", "value": "better", "default": "better",
                 "minimum": None, "maximum": None, "unit": "", "advanced": False, "fixed": None,
                 "choices": ["good", "better", "best"]}])]}
    settings_client.raw.return_value = _response(200, {"settings": {"crf": 23}, "fields": [
        {"key": "quality", "value": "best"}]})
    result = _settings("video.analysis_proxy", "quality=best", "--new-only")
    assert result.exit_code == 0, result.output
    assert settings_client.raw.call_args.kwargs["json"] == {"settings": {"quality": "best"}, "redo": False}
    assert "quality = best" in result.output
    assert _settings("video.analysis_proxy", "quality=superb").exit_code == 2
    listed = " ".join(_settings("video.analysis_proxy").output.split())
    assert "good / better / best" in listed


def test_settings_puts_one_back_to_its_default(settings_client):
    settings_client.raw.return_value = _response(200, {"settings": {"vad_min_silence_ms": 500}})
    _settings("video.transcript", "vad_min_silence_ms=")
    assert settings_client.raw.call_args.kwargs["json"] == {"settings": {"vad_min_silence_ms": None}}


def test_settings_refuses_what_isnt_a_setting_or_a_number(settings_client):
    assert _settings("video.transcript", "silence=800").exit_code == 2
    assert _settings("video.transcript", "vad_min_silence_ms=lots").exit_code == 2
    assert _settings("teleport").exit_code == 2
    settings_client.raw.assert_not_called()


def test_settings_says_why_the_server_refused(settings_client):
    settings_client.raw.return_value = _response(
        422, {"error": {"code": "bad_setting", "message": "Shortest silence skipped is from 100 to 2000 ms"}})
    result = _settings("video.transcript", "vad_min_silence_ms=50")
    assert result.exit_code == 1 and "is from 100 to 2000 ms" in result.output


_AI_FIELDS = [
    {"key": "prompt", "label": "Prompt", "kind": "text", "value": "Describe it. " * 10 + "Answer as key=value.",
     "default": "Describe it.", "minimum": None, "maximum": None, "unit": "", "advanced": False, "fixed": None},
    {"key": "temperature", "label": "Temperature", "kind": "float", "value": 0.2, "default": 0.2, "minimum": 0,
     "maximum": 2, "unit": "", "advanced": True, "fixed": None},
]


@pytest.fixture
def vision_client(settings_client: MagicMock) -> MagicMock:
    settings_client.get.return_value.json.return_value = {"producers": [
        _producer("lumiverb.image.description", "Descriptions and tags", fields=_AI_FIELDS, settings={})]}
    return settings_client


def test_settings_shows_a_long_prompt_whole_below_the_table(vision_client):
    result = _settings("image.description")
    assert result.exit_code == 0, result.output
    assert "Answer as key=value." in " ".join(result.output.split())


def test_a_value_keeps_its_own_equals_signs(vision_client):
    vision_client.raw.return_value = _response(200, {"settings": {"prompt": "a=b, c=d"}})
    assert _settings("image.description", "prompt=a=b, c=d").exit_code == 0
    assert vision_client.raw.call_args.kwargs["json"]["settings"] == {"prompt": "a=b, c=d"}


def test_yes_doesnt_ask(vision_client):
    vision_client.raw.return_value = _response(200, {"settings": {"temperature": 0.5}})
    result = _settings("image.description", "temperature=0.5", "--yes")
    assert result.exit_code == 0, result.output
    vision_client.raw.assert_called_once_with("PUT", "/v1/producers/lumiverb.image.description/settings",
                                              json={"settings": {"temperature": 0.5}, "redo": True})


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "1e400"])
def test_a_number_that_isnt_finite_is_refused_here(vision_client, raw):
    result = _settings("image.description", f"temperature={raw}")
    assert result.exit_code == 2 and "finite number" in result.output, result.output
    vision_client.raw.assert_not_called()


def test_a_whole_number_may_be_written_800_point_0(settings_client):
    settings_client.raw.return_value = _response(200, {"settings": {"vad_min_silence_ms": 800}})
    assert _settings("video.transcript", "vad_min_silence_ms=800.0").exit_code == 0
    assert settings_client.raw.call_args.kwargs["json"]["settings"] == {"vad_min_silence_ms": 800}
    assert _settings("video.transcript", "vad_min_silence_ms=800.5").exit_code == 2


def test_a_fixed_setting_is_refused_saying_why(settings_client):
    settings_client.raw.return_value = _response(
        422, {"error": {"code": "setting_fixed", "message": "Model: Chosen in Settings → AI"}})
    result = _settings("video.transcript", "model=large-v3")
    assert result.exit_code == 1 and "Settings → AI" in result.output



def test_says_how_long_until_each_and_everything_is_made(client):
    def get(path, params=None):
        r = MagicMock()
        if path == "/v1/producers/queue":
            r.json.return_value = {"live": True, "eta": {"producers": {"lumiverb.image.description": 7500.0, "lumiverb.image.text": None},
                                                          "pools": {}, "caught_up": 7500.0, "jobs": []}}
        else:
            r.json.return_value = {"producers": [_producer(), _producer("lumiverb.image.text", "Text in images (OCR)")]}
        return r

    client.get.side_effect = get
    result = _run()
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())
    assert "About 2 h 5 min left." in flat and "2 h 5 min" in flat.split("About")[0]


def test_one_library_says_no_time_left_its_the_whole_accounts(client):
    # The queue is still read: what's paused is the whole account's too, and said for one library.
    base = client.get.side_effect

    def get(path, params=None):
        if path == "/v1/producers/queue":
            r = MagicMock()
            r.json.return_value = {"live": True, "state": "paused", "eta": {"producers": {"lumiverb.image.description": 7500.0},
                                                                         "pools": {}, "caught_up": 7500.0, "jobs": []}}
            return r
        return base(path, params)

    client.get.side_effect = get
    result = _run("--library", "Footage")
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())
    assert "Caught up" not in flat and "Left" not in flat and "Processing: Paused" in flat


def _left_out(*which: tuple[str, str]) -> list[dict]:
    return [{"artifact": title, "title": title, "why": why} for title, why in which]


@pytest.mark.parametrize(("caught_up", "left_out", "says"), [
    (0, [], ["Caught up."]),
    (None, [], ["Working out how long is left."]),
    (40 * 86400.0, [], ["Over a month left."]),
    (20.0, [], ["Under a minute left."]),
    # Robert's own install, Dec 25.
    (0, [("Descriptions and tags", "off"), ("Faces", "license"), ("Text in images (OCR)", "off")],
     ["Caught up. 3 features are off.", "  2 need an AI model: Descriptions and tags, Text in images (OCR)",
      "  1 needs a license accepted: Faces"]),
    (7500.0, [("Transcripts", "no_machine")], ["About 2 h 5 min left. 1 feature is off.", "  1 needs a machine: Transcripts"]),
    (None, [("Faces", "paused")], ["Caught up. 1 feature is paused.", "  1 is paused: Faces"]),
    # Its work is stuck: nothing says "Caught up."
    (0, [("Faces", "offline"), ("Transcripts", "unusable")],
     ["2 features aren't running.", "  1 waits for a machine that's offline: Faces",
      "  1 has a machine that can't be used: Transcripts"]),
    (None, [("Faces", "not_known_yet"), ("Transcripts", "off")],
     ["Working out how long is left. 1 feature is off.", "  1 needs an AI model: Transcripts"]),
    (600.0, [("Faces", "not_known_yet")], ["About 10 min left.", "  1 has no estimate yet: Faces"]),
])
def test_the_headline_says_how_long_is_left_then_what_isnt_running(caught_up, left_out, says) -> None:
    from src.client.cli.commands.producers import _headline

    assert _headline({"caught_up": caught_up, "not_counted": _left_out(*left_out)}) == says
    assert _headline({"caught_up": caught_up, "not_counted": _left_out(*left_out)}, all_paused=True) == ["Paused."]


def test_the_command_line_and_the_page_give_the_same_reasons() -> None:
    import re
    from pathlib import Path

    from src.client.cli.commands.producers import NOT_RUNNING

    page = (Path(__file__).parents[1] / "src/ui/web/src/pages/settings/NotRunning.tsx").read_text()
    said = re.findall(r'why: "(\w+)", one: "([^"]+)", many: "([^"]+)"', page)
    assert {why: (one, many) for why, one, many in said if why != "not_known_yet"} == NOT_RUNNING


def test_a_paused_producers_left_says_paused(client):
    def get(path, params=None):
        r = MagicMock()
        if path == "/v1/producers/queue":
            r.json.return_value = {"live": True, "eta": {
                "producers": {"lumiverb.image.description": None, "lumiverb.image.text": 1800.0}, "pools": {"vision": 1800.0}, "caught_up": 1800.0,
                "jobs": [], "not_counted": [{"artifact": "lumiverb.image.description", "title": "Descriptions and tags", "why": "paused"}]}}
        else:
            r.json.return_value = {"producers": [_producer(paused=True), _producer("lumiverb.image.text", "Text in images (OCR)")]}
        return r

    client.get.side_effect = get
    result = _run()
    assert result.exit_code == 0, result.output
    assert "Paused" in result.output and "promis" not in result.output  # the Left cell (the title's mark is lowercase)
    assert "About 30 min left. 1 feature is paused." in " ".join(result.output.split())


_FACE_FIELDS = [
    {"key": "merge_close_clusters", "label": "Merge close groups", "kind": "bool", "value": True, "default": True,
     "minimum": None, "maximum": None, "unit": "", "advanced": False, "fixed": None, "remakes": False},
]


@pytest.fixture
def faces_client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mod = importlib.import_module("src.client.cli.commands.producers")
    c = MagicMock()
    c.get.return_value.json.return_value = {"producers": [
        _producer("lumiverb.image.faces", "Faces", fields=_FACE_FIELDS, settings={})]}
    monkeypatch.setattr(mod, "LumiverbClient", lambda: c)
    return c


@pytest.mark.parametrize("raw, value", [("off", False), ("false", False), ("on", True), ("yes", True)])
def test_a_yes_or_no_setting_takes_on_off_true_false(faces_client, raw, value):
    faces_client.raw.return_value = _response(200, {"settings": {}, "fields": [{**_FACE_FIELDS[0], "value": value}]})
    result = _settings("image.faces", f"merge_close_clusters={raw}")
    assert result.exit_code == 0, result.output
    assert faces_client.raw.call_args.kwargs["json"] == {"settings": {"merge_close_clusters": value}}
    assert f"merge_close_clusters = {value}" in result.output


def test_a_yes_or_no_setting_refuses_anything_else(faces_client):
    result = _settings("image.faces", "merge_close_clusters=maybe")
    assert result.exit_code == 2 and "true or false" in result.output
    faces_client.raw.assert_not_called()


# ---------------------------------------------------------------------------
# --compare: the gate around an upgrade (ADR-024 phase 1), two saved GET /v1/producers?counts=true answers
# ---------------------------------------------------------------------------


def _saved(tmp_path, name: str, *producers: dict):
    import json

    path = tmp_path / name
    path.write_text(json.dumps({"producers": list(producers)}))
    return str(path)


def test_compare_says_nothing_changed_by_name_whatever_each_is_called(client, tmp_path):
    # Before: today's ids; after: names (part 3), and a plug-in's work by its id. The same producers.
    before = _saved(tmp_path, "before.json", _producer("vision"), _producer("ocr"), _producer("plugin_geonames"))
    after = _saved(tmp_path, "after.json", _producer("lumiverb.image.description"), _producer("lumiverb.image.text"),
                   _producer("geonames"))
    result = _run("--compare", before, after)
    assert result.exit_code == 0, result.output
    assert "Nothing changed." in result.output
    client.get.assert_not_called()


@pytest.mark.parametrize("change, says", [
    ({"counts": {"applicable": 10, "current": 5, "stale": 4, "missing": 1, "failing": 0}}, "lumiverb.image.description counts"),
    ({"settings": {"model": "other"}}, "lumiverb.image.description settings"),
    ({"settings_hash": "h2"}, "lumiverb.image.description settings_hash: h → h2"),
    ({"paused": True}, "lumiverb.image.description paused: False → True"),
    ({"redo_stopped": True}, "lumiverb.image.description redo_stopped: False → True"),
    ({"new_version": True}, "lumiverb.image.description new_version: None → True"),
])
def test_compare_says_each_change_and_exits_1(client, tmp_path, change, says):
    before = _saved(tmp_path, "before.json", _producer("vision"))
    after = _saved(tmp_path, "after.json", _producer("lumiverb.image.description", **change))
    result = _run("--compare", before, after)
    assert result.exit_code == 1, result.output
    assert says in result.output and "1 changed." in result.output


def test_compare_says_a_producer_gone_or_new(client, tmp_path):
    from src.client.cli.commands.producers import compare

    assert compare({"producers": [_producer("vision"), _producer("ocr")]},
                   {"producers": [_producer("lumiverb.image.description"), _producer("plugin_facts")]}) == [
        "facts: new", "lumiverb.image.text: gone"]
    assert compare({"producers": []}, {"producers": []}) == []
