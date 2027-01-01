"""Apps and servers at different versions (ADR-026, src/server/api/versions.py):
what GET /v1/server says, to whom, and an app too old for this server."""

from __future__ import annotations

import plistlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.server.api import versions
from src.server.api.exposure import DEMO
from src.server.api.main import app

pytestmark = pytest.mark.fast


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def takes_from_3(monkeypatch):
    monkeypatch.setattr(versions, "API", 5)
    monkeypatch.setattr(versions, "OLDEST_API", 3)


def test_a_server_says_its_numbers_to_anyone_and_nothing_else(client):
    r = client.get("/v1/server")
    assert r.status_code == 200 and r.json() == {"api": versions.API, "oldest_api": versions.OLDEST_API}
    assert r.headers["Cache-Control"] == "no-store"
    assert 1 <= versions.OLDEST_API <= versions.API


def test_a_token_that_has_run_out_doesn_t_stop_it(client):
    assert client.get("/v1/server", headers={"Authorization": "Bearer old"}).status_code == 200


def test_the_demo_answers_it():
    assert ("GET", "/v1/server") in DEMO


def test_an_app_too_old_is_told_so_before_anything_else(client, takes_from_3):
    r = client.get("/v1/libraries", headers={versions.HEADER: "2"})
    assert r.status_code == 426
    assert r.json()["error"]["code"] == "app_too_old"
    assert r.json()["error"]["details"] == {"api": 5, "oldest_api": 3}
    assert r.headers["X-Content-Type-Options"] == "nosniff"  # as every answer has
    login = client.post("/v1/auth/login", headers={versions.HEADER: "2"}, json={"email": "a@b.c", "password": "x"})
    assert login.status_code == 426


@pytest.mark.parametrize("said", [None, "", "3", "4", "99", "two", "-1", "2.5", "²", "9" * 50])
def test_a_request_that_says_no_number_or_one_that_s_fine_goes_on(client, takes_from_3, said):
    r = client.get("/v1/libraries", headers={} if said is None else {versions.HEADER: said.encode()})
    assert r.status_code == 401  # as ever, without a token


def test_an_app_too_old_can_still_ask_sign_out_and_play_what_it_was_given(client, takes_from_3):
    old = {versions.HEADER: "1"}
    assert client.get("/v1/server", headers=old).json() == {"api": 5, "oldest_api": 3}
    assert client.get("/health", headers=old).status_code == 200
    assert client.post("/v1/auth/logout", headers=old).status_code != 426
    assert client.get("/v1/stream/not-a-link", headers=old).status_code != 426


def test_the_apps_here_work_with_the_server_here():
    """The app's own numbers (clients/lumiverb-app): written for no newer an API than this one, still taken, and said in
    the header this server reads."""
    apps = Path(__file__).parents[1] / "clients/lumiverb-app/Sources"
    app_says = (apps / "LumiverbKit/Sources/LumiverbKit/API/Versions.swift").read_text()

    def number(name: str) -> int:
        return int(re.search(rf"static let {name} = (\d+)", app_says)[1])

    assert versions.OLDEST_API <= number("number") <= versions.API
    assert number("oldestServer") <= number("number")
    assert f'static let header = "{versions.HEADER}"' in app_says
    # One place makes a request, so none goes without it.
    made = {p.name: n for p in apps.rglob("*.swift") if "Tests" not in p.parts
            and (n := len(re.findall(r"URLRequest\(url:|\.data\(from:", p.read_text())))}
    assert made == {"Versions.swift": 1}


def test_the_part_ios_starts_is_of_the_apps_version():
    """Apple takes no app whose parts say another version than it does."""
    apps = Path(__file__).parents[1] / "clients/lumiverb-app/Sources"
    said = [plistlib.loads((apps / part / "Info.plist").read_bytes()) for part in ("iOS", "iOSUpload")]
    for key in ("CFBundleVersion", "CFBundleShortVersionString"):
        assert said[0][key] == said[1][key], key
