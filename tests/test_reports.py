# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Reports (src/server/api/routers/reports.py): a public page's visitor tells the admins about a photo on it, where
the server has LUMIVERB_REPORTS on. Through the real API and database."""

from __future__ import annotations

import pytest

from src.server.api.rate_limit import RateLimiter
from src.server.api.routers import reports
from src.server.config import get_settings
from src.server.repository.clip_reports import MOST_NOTES
from tests.made_keys import new_person, unasked
from tests.test_analysis_proxy_api import _ingest, env  # noqa: F401 — the shared server fixture

pytestmark = pytest.mark.slow


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(get_settings(), "lumiverb_reports", True)
    monkeypatch.setattr(reports, "report_limiter", RateLimiter(max_requests=1000, window_seconds=60))


@pytest.fixture
def page(env):
    """A public project of two photos."""
    client, headers, *_ = env
    headers = unasked(headers)  # a person's: a key makes nothing public
    photos = [_ingest(env, f"Reports/{name}.jpg", "image") for name in ("beach", "waves")]
    r = client.post("/v1/projects", json={"name": "Beach day", "asset_ids": photos, "visibility": "public"},
                    headers=headers)
    assert r.status_code == 201, r.text
    yield r.json()["project_id"], *photos
    for item in _waiting(env):
        client.delete(f"/v1/reports/{item['place']}/{item['place_id']}/{item['asset_id']}", headers=headers)


def _send(env, project_id: str, asset_id: str, reason: str = "me", note: str = "") -> int:
    client, *_ = env
    return client.post("/v1/public/reports", params={"public_project_id": project_id},
                       json={"asset_id": asset_id, "reason": reason, "note": note}).status_code


def _waiting(env) -> list[dict]:
    client, headers, *_ = env
    r = client.get("/v1/reports", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_reports_of_a_photo_are_one_line_for_an_admin(env, page):
    project_id, beach, waves = page
    assert _send(env, project_id, beach, "me", "  Please take it down.  ") == 204
    assert _send(env, project_id, waves, "harmful") == 204
    for i in range(MOST_NOTES + 1):
        assert _send(env, project_id, beach, "mine", f"note {i}") == 204
    first, second = _waiting(env)
    assert first.pop("last_at") > second.pop("last_at")
    assert first == {
        "place": "project", "place_id": project_id, "place_name": "Beach day", "asset_id": beach,
        "library_id": first["library_id"], "file_name": "beach.jpg", "media_type": "image",
        "reasons": {"me": 1, "mine": MOST_NOTES + 1},
        "notes": ["Please take it down.", *(f"note {i}" for i in range(MOST_NOTES - 1))]}
    assert (second["asset_id"], second["reasons"], second["notes"]) == (waves, {"harmful": 1}, [])


def test_dismissed_its_gone_and_can_be_reported_again(env, page):
    client, headers, *_ = env
    project_id, beach, _ = page
    _send(env, project_id, beach, note="Once")
    assert client.delete(f"/v1/reports/project/{project_id}/{beach}", headers=headers).status_code == 204
    assert _waiting(env) == []
    _send(env, project_id, beach, note="Again")
    assert [(r["reasons"], r["notes"]) for r in _waiting(env)] == [({"me": 1}, ["Again"])]


def test_a_photo_gone_from_the_page_closes_its_report(env, page):
    client, headers, *_ = env
    project_id, beach, waves = page
    _send(env, project_id, beach)
    _send(env, project_id, waves)
    r = client.request("DELETE", f"/v1/projects/{project_id}/assets", json={"asset_ids": [beach]},
                       headers=unasked(headers))
    assert r.status_code < 300, r.text
    assert [r["asset_id"] for r in _waiting(env)] == [waves]
    assert client.patch(f"/v1/projects/{project_id}", json={"visibility": "private"},
                        headers=unasked(headers)).status_code == 200
    assert _waiting(env) == []


def test_only_what_the_page_shows_can_be_reported(env, page):
    client, headers, *_ = env
    project_id, beach, _ = page
    elsewhere = _ingest(env, "Reports/not-shared.jpg", "image")
    assert _send(env, project_id, elsewhere) == 403
    assert _send(env, project_id, "ast_none") == 404
    assert _send(env, "col_none", beach) == 401  # no such page: as for anything else that isn't public
    assert _send(env, project_id, beach, "because") == 422
    assert _send(env, project_id, beach, note="x" * 501) == 422
    # Signed in, or naming no page: there's none to report from.
    for page_, who in (({"public_project_id": project_id}, headers), ({}, headers)):
        r = client.post("/v1/public/reports", params=page_, json={"asset_id": beach, "reason": "me"}, headers=who)
        assert r.status_code == 404
    assert _waiting(env) == []


def test_one_address_past_its_limit_hears_the_same_and_nothing_is_kept(env, page, monkeypatch):
    project_id, beach, waves = page
    monkeypatch.setattr(reports, "report_limiter", RateLimiter(max_requests=1, window_seconds=60))
    assert (_send(env, project_id, beach), _send(env, project_id, waves)) == (204, 204)
    assert [r["asset_id"] for r in _waiting(env)] == [beach]


def test_a_full_list_takes_more_of_whats_on_it_and_nothing_new(env, page, monkeypatch):
    project_id, beach, waves = page
    monkeypatch.setattr("src.server.repository.clip_reports.MOST_OPEN", 1)
    for photo in (beach, waves, beach):
        assert _send(env, project_id, photo) == 204
    assert [(r["asset_id"], r["reasons"]) for r in _waiting(env)] == [(beach, {"me": 2})]
    client, headers, *_ = env
    assert client.get("/v1/reports", headers=headers).json()["full"] is True
    client.delete(f"/v1/reports/project/{project_id}/{beach}", headers=headers)
    assert client.get("/v1/reports", headers=headers).json()["full"] is False


def test_off_nobody_can_report_and_what_was_sent_stays(env, page, monkeypatch):
    client, headers, *_ = env
    project_id, beach, _ = page

    def offered() -> bool:
        r = client.get(f"/v1/assets/{beach}", params={"public_project_id": project_id})
        return r.json()["can_report"]

    _send(env, project_id, beach)
    assert offered() is True
    assert client.get(f"/v1/assets/{beach}", headers=headers).json()["can_report"] is False  # signed in
    monkeypatch.setattr(get_settings(), "lumiverb_reports", False)
    assert offered() is False and _send(env, project_id, beach) == 404
    r = client.get("/v1/reports", headers=headers).json()
    assert (r["on"], len(r["items"])) == (False, 1)
    # Nor on a demo, whatever it says: its visitors' reports would reach nobody.
    with monkeypatch.context() as demo:
        demo.setattr(get_settings(), "lumiverb_reports", True)
        demo.setattr(get_settings(), "lumiverb_exposure", "demo")
        assert reports.reports_on() is False


def test_a_public_librarys_photo_too(env):
    client, headers, library_id, *_ = env
    headers = unasked(headers)
    photo = _ingest(env, "Reports/library.jpg", "image")

    def public(yes: bool) -> None:
        assert client.patch(f"/v1/libraries/{library_id}", json={"is_public": yes}, headers=headers).status_code == 200

    public(True)
    try:
        r = client.post("/v1/public/reports", params={"public_library_id": library_id},
                        json={"asset_id": photo, "reason": "other", "note": "Wrong name"})
        assert r.status_code == 204, r.text
        [item] = _waiting(env)
        assert (item["place"], item["place_id"], item["asset_id"], item["notes"]) == (
            "library", library_id, photo, ["Wrong name"])
        # Out of sight, however an admin does it, it's off the page.
        for hide in ({"method": "POST", "url": "/v1/assets/archive"}, {"method": "DELETE", "url": "/v1/assets"}):
            photo = _ingest(env, f"Reports/{hide['method']}.jpg", "image")
            params = {"public_library_id": library_id}
            assert client.get(f"/v1/assets/{photo}", params=params).json()["can_report"] is True
            body = {"asset_id": photo, "reason": "me"}
            assert client.post("/v1/public/reports", params=params, json=body).status_code == 204
            assert photo in [r["asset_id"] for r in _waiting(env)]
            hidden = client.request(**hide, headers=headers, json={"asset_ids": [photo]} | (
                {"reason": "user"} if hide["method"] == "DELETE" else {}))
            assert hidden.status_code == 200, hidden.text
            assert photo not in [r["asset_id"] for r in _waiting(env)]
            assert client.post("/v1/public/reports", params=params, json=body).status_code == 404
    finally:
        public(False)
    assert _waiting(env) == []  # no page any more


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_only_admins_see_or_dismiss_reports(env, page, role):
    client, headers, *_ = env
    project_id, beach, _ = page
    _send(env, project_id, beach)
    person = new_person(headers, role)
    assert client.get("/v1/reports", headers=person).status_code == 403
    assert client.delete(f"/v1/reports/project/{project_id}/{beach}", headers=person).status_code == 403
    assert client.get("/v1/reports").status_code == 401
    assert len(_waiting(env)) == 1
