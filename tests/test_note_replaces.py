# ruff: noqa: F811 — pytest fixtures are named as parameters
"""A note is never written over one its writer hasn't seen.

PUT /v1/assets/{id}/note takes `replaces`: the note_updated_at of the note the
writer started from, null when there was none. When the clip's note is another
by then, 409 note_changed with the note as it is, and nothing is saved. Left
out, the note is saved whatever was there, as before the field.
"""

from __future__ import annotations

import pytest

from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_lineage_api import _ingest_with, _sha
from tests.test_reconciler import _library

pytestmark = pytest.mark.slow


def _clip(env, name: str) -> str:
    return _ingest_with(_library(env, name), "a.jpg", _sha())


def _put(env, clip: str, body: dict, status: int = 200) -> dict:
    client, headers, *_ = env
    r = client.put(f"/v1/assets/{clip}/note", json=body, headers=headers)
    assert r.status_code == status, r.text
    return r.json()


def _note(env, clip: str) -> dict:
    client, headers, *_ = env
    d = client.get(f"/v1/assets/{clip}", headers=headers).json()
    return {k: d[k] for k in ("note", "note_author", "note_updated_at")}


def _refused(env, clip: str, body: dict) -> dict:
    """The 409's details: the note as it is."""
    error = _put(env, clip, body, status=409)["error"]
    assert error["code"] == "note_changed"
    assert error["message"] == "The clip's note changed since this one was started. Nothing was saved."
    return error["details"]


def test_a_note_started_from_none_isnt_saved_over_one_thats_there(env):
    # "Add note" on a clip whose note the page didn't have.
    clip = _clip(env, "NoteOverUnseen")
    _put(env, clip, {"text": "Grandma's 80th"})
    there = _note(env, clip)
    assert _refused(env, clip, {"text": "Beach", "replaces": None}) == there
    assert _note(env, clip) == there


def test_a_note_is_saved_over_the_one_it_started_from_and_no_other(env):
    clip = _clip(env, "NoteOverSeen")
    first = _put(env, clip, {"text": "Grandma's 80th"})
    second = _put(env, clip, {"text": "Grandma's 80th birthday", "replaces": first["note_updated_at"]})
    assert second["note"] == "Grandma's 80th birthday"
    # Someone still looking at the first one:
    details = _refused(env, clip, {"text": "Beach", "replaces": first["note_updated_at"]})
    assert details["note"] == "Grandma's 80th birthday"
    assert details["note_updated_at"] == second["note_updated_at"]
    assert _note(env, clip)["note"] == "Grandma's 80th birthday"


def test_a_note_deleted_meanwhile_isnt_put_back_unasked(env):
    client, headers, *_ = env
    clip = _clip(env, "NoteDeletedMeanwhile")
    first = _put(env, clip, {"text": "Grandma's 80th"})
    assert client.delete(f"/v1/assets/{clip}/note", headers=headers).status_code == 204
    assert _refused(env, clip, {"text": "Grandma's 80th birthday", "replaces": first["note_updated_at"]}) == {
        "note": None, "note_author": None, "note_updated_at": None}
    assert _note(env, clip)["note"] is None
    # Told there's none now, it can be saved as a new one.
    assert _put(env, clip, {"text": "Grandma's 80th birthday", "replaces": None})["note"] == "Grandma's 80th birthday"


def test_clearing_a_note_is_held_to_it_too(env):
    clip = _clip(env, "NoteClearedOverUnseen")
    first = _put(env, clip, {"text": "Grandma's 80th"})
    second = _put(env, clip, {"text": "Grandma's 80th birthday"})
    assert _refused(env, clip, {"text": "", "replaces": first["note_updated_at"]})["note"] == "Grandma's 80th birthday"
    assert _put(env, clip, {"text": "", "replaces": second["note_updated_at"]})["note"] is None


def test_without_replaces_a_note_is_saved_whatever_was_there(env):
    # An app from before the field, or a script: as it always was.
    clip = _clip(env, "NoteAsBefore")
    _put(env, clip, {"text": "Grandma's 80th"})
    assert _put(env, clip, {"text": "Beach"})["note"] == "Beach"


def test_the_same_moment_written_another_way_is_the_same_note(env):
    clip = _clip(env, "NoteSameMoment")
    first = _put(env, clip, {"text": "Grandma's 80th"})
    assert first["note_updated_at"].endswith("+00:00")
    zulu = first["note_updated_at"].removesuffix("+00:00") + "Z"
    assert _put(env, clip, {"text": "Beach", "replaces": zulu})["note"] == "Beach"


def test_a_replaces_that_isnt_a_time_is_refused_and_nothing_saved(env):
    clip = _clip(env, "NoteBadReplaces")
    _put(env, clip, {"text": "Grandma's 80th"})
    error = _put(env, clip, {"text": "Beach", "replaces": "the old one"}, status=422)["error"]
    assert error["code"] == "invalid_request"
    assert _note(env, clip)["note"] == "Grandma's 80th"
