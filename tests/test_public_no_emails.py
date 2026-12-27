"""A public visitor never sees an email address, anywhere (Robert's rule).

Seeds a public library and a public project whose data carries emails
wherever one can live: a note (note_author), a person's location, a
correction, a transcript, the project's owner, the file's EXIF (Artist,
Copyright) and the users who did it. Then calls every GET route a visitor
can reach, found from the app's routes and the middleware's public
allow-list (so a new public route is covered by itself), and asserts no
response body or header holds an email address.

Nor does someone trying it as a viewer (a demo session, src/server/demo.py:
anyone at all, signed in as the viewer the server names): every GET a demo
server answers (src/server/api/exposure.py DEMO) is called as one, and none
holds an address but the session's own, in GET /v1/me and in its token.
They see a clip's note and where it was, as a viewer does, not whose those
are.

Either walk shows only what the seeded data fills: a new place for an
address needs a row here that holds one.
"""

from __future__ import annotations

import base64
import io
import json
import os
import random
import re

import pytest
from fastapi.routing import iter_route_contexts
from PIL import Image

from src.server.api import understood
from src.server.api.exposure import DEMO
from src.server.api.main import app
from src.server.api.middleware import _PUBLIC_ELIGIBLE_PATH
from src.server.config import get_settings
from tests.app_routes import api_routes
from tests.faces import plant_faces
from tests.machine_lineage import ingest_made, made_json
from tests.made_keys import unasked
from tests.test_public_library_middleware import public_lib_client  # noqa: F401 — the shared server fixture
from tests.videos import playable

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
EDITOR = "seed.editor@example.com"
OWNER = "seed.owner@example.com"  # the public project's
ARTIST = "photographer@example.org"
VIEWER = "seed.viewer@example.com"  # who a demo session is signed in as
TIDE = "the tide was out"  # a note that holds no address: its author's is the only one about it


def public_get_routes() -> list[str]:
    """Every GET route an unauthenticated visitor's request can reach."""
    out = []
    for path, methods in api_routes(app):
        if "GET" not in methods:
            continue
        sample = re.sub(r"\{[^}]+\}", "x", path)
        if _PUBLIC_ELIGIBLE_PATH.match(sample) or sample.startswith(("/v1/public/projects/", "/v1/stream/")):
            out.append(path)
    return out


def _ingest(client, auth, library_id: str, rel_path: str, media_type: str) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (32, 18), color=(40, 50, 60)).save(buf, format="JPEG")
    buf.seek(0)
    exif = {"content_hash": "sha256:" + os.urandom(32).hex(), "gps_lat": 40.7, "gps_lon": -74.0, "camera_make": "Acme",
            "exif": {"Artist": ARTIST, "Copyright": f"(c) {ARTIST}"}}
    r = client.post("/v1/ingest", data={"library_id": library_id, "rel_path": rel_path, "file_size": "10",
                                        "media_type": media_type, "width": "32", "height": "18",
                                        "exif": json.dumps(exif), "lineage": ingest_made()},
                    files={"lumiverb.preview": ("p.jpg", buf, "image/jpeg")}, headers=auth)
    assert r.status_code == 200, r.text
    return r.json()["asset_id"]


@pytest.fixture(scope="module")
def seeded(public_lib_client):
    client, api_key, library_id, private_library_id = public_lib_client
    admin = {"Authorization": f"Bearer {api_key}"}

    def signed_in(email: str, role: str) -> dict:
        r = client.post("/v1/users", json={"email": email, "password": "correct-horse-battery-staple", "role": role},
                        headers=unasked(admin))
        assert r.status_code == 201, r.text
        r = client.post("/v1/auth/login", json={"email": email, "password": "correct-horse-battery-staple"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    editor = signed_in(EDITOR, "editor")
    owner = signed_in(OWNER, "admin")  # only an admin makes a project public

    photo = _ingest(client, admin, library_id, "emails/photo.jpg", "image")
    clip = _ingest(client, admin, library_id, "emails/clip.mov", "video")
    shared = _ingest(client, admin, private_library_id, "emails/shared.jpg", "image")
    for asset_id in (photo, clip, shared):
        assert client.put(f"/v1/assets/{asset_id}/note", json={"text": f"ask {EDITOR}"},
                          headers=editor).status_code == 200
        assert client.patch(f"/v1/assets/{asset_id}/corrections", json={"description": "A street."},
                            headers=editor).status_code == 200
    r = client.put("/v1/assets/locations", json={"asset_ids": [photo, clip, shared], "lat": 1.5, "lon": 2.5,
                                                 "replace": "all"}, headers=editor)
    assert r.status_code == 200, r.text
    srt = "1\n00:00:01,000 --> 00:00:02,000\nhello\n"
    assert client.post(f"/v1/assets/{clip}/transcript", json={"source": "manual", "srt": srt, "language": "en"},
                       headers=editor).status_code == 200
    r = client.post("/v1/projects", json={"name": "Reel", "asset_ids": [shared, photo], "visibility": "public"},
                    headers=unasked(owner))
    assert r.status_code == 201, r.text
    # Signed in, the email is there to find (the test would prove nothing otherwise).
    detail = client.get(f"/v1/assets/{photo}", headers=editor).json()
    assert detail["note_author"] == EDITOR and detail["location"]["set_by"] == EDITOR

    # For a demo session, which reads what a viewer reads: clips whose note holds no address itself (a note's
    # words are shown as written), a link to one, someone the editor named in one, a video that plays, and a
    # view the viewer saved.
    viewer = signed_in(VIEWER, "viewer")
    noted = (_ingest(client, admin, library_id, "emails/tide.jpg", "image"),
             _ingest(client, admin, library_id, "emails/tide.mov", "video"))
    for asset_id in noted:
        assert client.put(f"/v1/assets/{asset_id}/note", json={"text": TIDE}, headers=editor).status_code == 200
        assert client.patch(f"/v1/assets/{asset_id}/corrections", json={"description": "A street."},
                            headers=editor).status_code == 200
    placed = client.put("/v1/assets/locations", json={"asset_ids": list(noted), "lat": 1.5, "lon": 2.5,
                                                      "replace": "all"}, headers=editor)
    assert placed.status_code == 200, placed.text
    assert client.post(f"/v1/assets/{noted[1]}/transcript", json={"source": "manual", "srt": srt, "language": "en"},
                       headers=editor).status_code == 200
    link = client.post("/v1/links", json={"name": "tide", "asset_id": noted[0]}, headers=editor)
    assert link.status_code == 201, link.text
    detail = client.get(f"/v1/assets/{noted[0]}", headers=editor).json()
    assert detail["note_author"] == EDITOR and detail["location"]["set_by"] == EDITOR
    looks = random.Random(7)
    [face] = plant_faces(client, noted[0], [{"bounding_box": {"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.4},
                                             "detection_confidence": 0.9,
                                             "embedding": [looks.uniform(-1.0, 1.0) for _ in range(512)]}],
                         headers=admin)
    person = client.post("/v1/people", json={"display_name": "Sam", "face_ids": [face]}, headers=editor)
    assert person.status_code == 201, person.text
    for kind in ("lumiverb.video.preview", "lumiverb.video.analysis_proxy"):
        sent = client.post(f"/v1/assets/{noted[1]}/artifacts/{kind}", data={"lineage": made_json(kind)},
                           files={"file": ("a.mp4", io.BytesIO(playable()), "video/mp4")}, headers=admin)
        assert sent.status_code == 200, sent.text
    view = client.post("/v1/views", json={"name": "Tide", "query_params": "f=query:tide"}, headers=viewer)
    assert view.status_code in (200, 201), view.text
    return {"library_id": library_id, "project_id": r.json()["project_id"], "assets": (photo, clip, shared),
            "noted": noted, "link": link.json()["name"], "person_id": person.json()["person_id"], "face_id": face,
            "client": client}


def _urls(path: str, s: dict, asset_id: str) -> list[str]:
    url = (path.replace("{library_id}", s["library_id"]).replace("{asset_id}", asset_id)
           .replace("{project_id}", s["project_id"]).replace("{artifact_type}", "lumiverb.preview")
           .replace("{name}", s["link"]).replace("{person_id}", s["person_id"]).replace("{face_id}", s["face_id"]))
    return [re.sub(r"\{[^}]+\}", "x", url)]


def _param_sets(s: dict, asset_id: str) -> list[list[tuple[str, str]]]:
    lib, proj = s["library_id"], s["project_id"]
    return [
        [("public_library_id", lib), ("library_id", lib), ("f", f"library:{lib}"), ("asset_id", asset_id),
         ("rel_path", "emails/photo.jpg")],
        [("public_library_id", lib), ("library_id", lib), ("f", f"library:{lib}"), ("f", "query:street")],
        [("public_project_id", proj), ("asset_id", asset_id)],
    ]


def _taken(path: str, sets: list[list[tuple[str, str]]]) -> list[list[tuple[str, str]]]:
    """Each set, without what the route doesn't take: a 400 would hide what it answers."""
    route = next(c for c in iter_route_contexts(app.routes) if c.path == path and "GET" in (c.methods or ()))
    takes = set(understood._takes(route.dependant)) | understood.ON_ANY_ROUTE
    return [[(name, value) for name, value in params if name in takes] for params in sets]


@pytest.mark.slow
def test_no_public_response_holds_an_email(seeded):
    client = seeded["client"]
    routes = public_get_routes()
    # The allow-list as it stands: if these go, the enumeration broke. (/v1/assets/page is still
    # walked, but it's retired: a visitor gets 410 gone, no data; tests/test_retired_endpoints.py.)
    for must in ("/v1/query", "/v1/assets/{asset_id}", "/v1/assets/by-path", "/v1/similar",
                 "/v1/libraries/{library_id}/directories", "/v1/public/projects/{project_id}",
                 "/v1/public/projects/{project_id}/assets", "/v1/assets/{asset_id}/playback",
                 "/v1/stream/{token}", "/v1/assets/facets"):
        assert must in routes, must

    answered: set[str] = set()
    leaks = []
    for path in routes:
        for asset_id in seeded["assets"]:
            for url in _urls(path, seeded, asset_id):
                for params in _taken(path, _param_sets(seeded, asset_id)):
                    r = client.get(url, params=params)
                    if r.status_code == 200:
                        answered.add(path)
                    seen = [f"{k}: {v}" for k, v in r.headers.items()]
                    ctype = r.headers.get("content-type", "")
                    if "json" in ctype or ctype.startswith("text/"):
                        seen.append(r.text)
                    if r.status_code == 200 and path == "/v1/assets/{asset_id}/playback":
                        link = r.json().get("url") or ""
                        if link:
                            s = client.get(link)
                            seen += [f"{k}: {v}" for k, v in s.headers.items()]
                    for text in seen:
                        if EMAIL.search(text) or EDITOR in text or OWNER in text or ARTIST in text:
                            leaks.append(f"{url} {params} -> {r.status_code}: {EMAIL.search(text)}")
    assert not leaks, "Emails on public responses:\n" + "\n".join(leaks)
    # The routes that matter answered the visitor (a test of 401s would prove nothing).
    for must in ("/v1/query", "/v1/assets/{asset_id}",  # by-path refuses visitors (403)
                 "/v1/public/projects/{project_id}", "/v1/public/projects/{project_id}/assets", "/v1/assets/facets",
                 "/v1/libraries/{library_id}/directories", "/v1/libraries/{library_id}"):
        assert must in answered, (must, sorted(answered))


def demo_get_routes() -> list[str]:
    """Every GET route a demo server answers: what its visitors' pages call (exposure.DEMO)."""
    return sorted(path for method, path in DEMO if method == "GET")


def _demo_param_sets(s: dict, asset_id: str) -> list[list[tuple[str, str]]]:
    lib = s["library_id"]
    return [
        [("library_id", lib), ("f", f"library:{lib}"), ("asset_id", asset_id), ("rel_path", "emails/tide.jpg"),
         ("day", "2026-06-01")],
        [("f", f"library:{lib}"), ("f", "query:street")],
        [],
    ]


def _addresses(*texts: str) -> set[str]:
    return {found.group(0) for text in texts for found in EMAIL.finditer(text)}


def _said(r) -> list[str]:
    """Everything an answer says: its headers, those of any redirect before it, and its words."""
    seen = [f"{k}: {v}" for answer in (*r.history, r) for k, v in answer.headers.items()]
    ctype = r.headers.get("content-type", "")
    if "json" in ctype or ctype.startswith("text/"):
        seen.append(r.text)
    return seen


def _claims(token: str) -> str:
    """What a session's token says, to whoever holds it."""
    payload = token.split(".")[1]
    return base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode()


@pytest.mark.slow
def test_no_demo_response_holds_an_email(seeded, monkeypatch):
    client, noted = seeded["client"], seeded["noted"]
    monkeypatch.setattr(get_settings(), "lumiverb_demo_viewer", VIEWER)

    def authorless(demo: dict) -> None:
        """What a viewer reads is there, a clip's note and where it was: not whose they are."""
        detail = client.get(f"/v1/assets/{noted[0]}", headers=demo).json()
        assert (detail["note"], detail["location"]["lat"], detail["location"]["lon"]) == (TIDE, 1.5, 2.5)
        assert (detail["note_author"], detail["location"]["set_by"]) == (None, None)

    # Starting one, and carrying it on, names nobody but the viewer it is, and that only inside its token.
    r = client.post("/v1/auth/demo", headers={"Authorization": ""})
    assert r.status_code == 200, r.text
    assert not _addresses(*_said(r)) and _addresses(_claims(r.json()["access_token"])) <= {VIEWER}
    demo = {"Authorization": f"Bearer {r.json()['access_token']}"}
    authorless(demo)
    r = client.post("/v1/auth/refresh", headers=demo)
    assert r.status_code == 200, r.text
    assert not _addresses(*_said(r)) and _addresses(_claims(r.json()["access_token"])) <= {VIEWER}
    demo = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/v1/me", headers=demo).json()["demo"] is True
    authorless(demo)

    # The seeded rows are there for it to read (an empty list would show nothing).
    assert [p["display_name"] for p in client.get("/v1/people", headers=demo).json()["items"]] == ["Sam"]
    assert [v["name"] for v in client.get("/v1/views", headers=demo).json()["items"]] == ["Tide"]
    assert seeded["face_id"] in client.get(f"/v1/assets/{noted[0]}/faces", headers=demo).text

    routes = demo_get_routes()
    answered: set[str] = set()
    leaks = []
    for path in routes:
        for asset_id in noted:
            for url in _urls(path, seeded, asset_id):
                for params in _taken(path, _demo_param_sets(seeded, asset_id)):
                    r = client.get(url, params=params, headers=demo)
                    if r.status_code == 200:
                        answered.add(path)
                    seen = _said(r)
                    if path == "/v1/me":
                        # Their own address, in the one field that says who they are: nothing else of that answer.
                        me = r.json()
                        assert me.pop("email") == VIEWER
                        seen[-1] = json.dumps(me)
                    if r.status_code == 200 and path == "/v1/assets/{asset_id}/playback":
                        played = client.get(r.json()["url"])
                        if played.status_code in (200, 206):
                            answered.add("/v1/stream/{token}")
                        seen += [f"{k}: {v}" for k, v in played.headers.items()]
                    for text in seen:
                        if EMAIL.search(text) or any(who in text for who in (EDITOR, OWNER, ARTIST, VIEWER)):
                            leaks.append(f"{url} {params} -> {r.status_code}: {EMAIL.search(text)}")
    assert not leaks, "Emails on a demo session's responses:\n" + "\n".join(leaks)
    # The routes that matter answered the demo session (a walk of refusals would prove nothing).
    for must in ("/v1/me", "/v1/libraries", "/v1/libraries/{library_id}", "/v1/query", "/v1/assets/facets",
                 "/v1/assets/{asset_id}", "/v1/links/{name}", "/v1/tenant/settings", "/v1/views", "/v1/people",
                 "/v1/people/{person_id}", "/v1/people/{person_id}/faces", "/v1/assets/{asset_id}/faces",
                 "/v1/assets/{asset_id}/playback", "/v1/stream/{token}"):
        assert must in answered, (must, sorted(answered))

    r = client.post("/v1/auth/logout", headers=demo)
    assert r.status_code < 300 and not _addresses(*_said(r)), r.text
