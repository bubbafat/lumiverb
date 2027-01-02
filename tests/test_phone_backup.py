# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Phone backup (ADR-027; src/server/phone_backup/, routers/phone_backup.py), against the real API, databases and
folders: who sets it up, what a phone's key reaches, a file sent in pieces, cut, damaged, sent twice at once, sent
again by another phone, named, checked against the disk, and cleaned up; and that nothing in the library's folder is
ever overwritten."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.routing import iter_route_contexts
from sqlalchemy import text
from sqlmodel import Session

from src.server.api.main import app
from src.server.api.middleware import _skip_tenant_middleware
from src.server.database import get_control_session
from src.server.phone_backup import finishing, hashes, names, record
from src.server.phone_backup.landing import INCOMING, Landing
from src.shared.utils import utcnow
from tests.made_keys import PASSWORD, new_device, new_person
from tests.test_scans_api import _error, _ok, env  # noqa: F401 — the shared fixture

BLOCK = hashes.BLOCK
TAKEN = "2026-12-31T23:30:00-05:00"
BYTES = {"Content-Type": "application/octet-stream"}


def _sha(data: bytes) -> str:
    """Worked out apart from the server's code, as the phone does."""
    return hashlib.sha256(b"".join(hashlib.sha256(data[i:i + BLOCK]).digest()
                                   for i in range(0, len(data), BLOCK))).hexdigest()


@pytest.fixture
def boss(env) -> dict:
    """A server admin, signed in."""
    headers = new_person(env.admin, "admin")
    me = _ok(env.client.get("/v1/me", headers=headers))
    with get_control_session() as ctrl:
        ctrl.execute(text("UPDATE users SET server_admin = true WHERE email = :e"), {"e": me["email"]})
        ctrl.commit()
    return headers


@pytest.fixture
def phones(env, boss, tmp_path):
    """Phone backup on, into a library whose folder is this test's, and a way to add phones."""
    folder, name = tmp_path / "Phone", f"phone-{uuid.uuid4().hex[:8]}"
    (folder / "Trip").mkdir(parents=True)
    r = env.client.post("/v1/libraries", json={"name": name, "root_path": str(folder)},
                        headers=env.admin)
    library = _ok(r)["library_id"]
    _ok(env.client.put("/v1/phone-backup/settings", json={"library_id": library}, headers=boss))

    def add(name: str = "Ada's iPhone") -> Phone:
        made = _ok(env.client.post("/v1/phone-backup/phones", json={"name": name, "current_password": PASSWORD},
                                   headers=boss))
        return Phone(env, made["phone_id"], {"Authorization": f"Bearer {made['key']}"})

    yield SimpleNamespace(folder=folder, library=library, name=name, boss=boss, add=add, client=env.client, db=env.db)
    with env.db.begin() as conn:
        for table in ("phone_files", "phone_photos", "phones"):
            conn.execute(text(f"DELETE FROM {table}"))
    env.client.put("/v1/phone-backup/settings", json={"library_id": None}, headers=boss)


class Phone:
    """A phone's side: the calls the app makes."""

    def __init__(self, env, phone_id: str, headers: dict) -> None:
        self.env, self.phone_id, self.headers = env, phone_id, headers

    def begin(self, data: bytes, photo: str = "A/L0/001", file: str = "photo", name: str = "IMG_0001.HEIC", **more):
        return self.env.client.post("/v1/phone-backup/files", headers=self.headers, json={
            "photo": photo, "file": file, "name": name, "size": len(data), "taken_at": TAKEN, "sha": _sha(data),
            **more})

    def piece(self, file_id: str, data: bytes, offset: int = 0):
        return self.env.client.patch(f"/v1/phone-backup/files/{file_id}", content=data,
                                     headers={**self.headers, **BYTES, "Upload-Offset": str(offset)})

    def send(self, data: bytes, **which) -> dict:
        begun = _ok(self.begin(data, **which))
        if begun["state"] == "sending":
            begun = _ok(self.piece(begun["file_id"], data[begun["received"]:], begun["received"]), 201)
        return begun

    def known(self, *photos: str) -> list[dict]:
        return _ok(self.env.client.post("/v1/phone-backup/known", json={"photos": list(photos)},
                                        headers=self.headers))["files"]


def _there(phones) -> dict[str, bytes]:
    """Every file in the library's folder, but for those on their way."""
    return {str(p.relative_to(phones.folder)): p.read_bytes() for p in phones.folder.rglob("*")
            if p.is_file() and INCOMING not in p.parts}


def _on_their_way(phones) -> list[str]:
    return sorted(os.listdir(phones.folder / INCOMING))


# -- Pure ----------------------------------------------------------------------------------------------------------------

def test_the_hash_is_the_apps():
    """The iPhone app's test has the same three (BackupTests.swift): the two sides must agree to the byte."""
    assert hashes.of([b"lumiverb"])[0] == "c5c95644f7a86e12d95eba25eb64b361c8a63f7569be3ecc669330e43910d654"
    assert hashes.of([bytes(i * 31 & 255 for i in range(BLOCK + 1000))])[0] == \
        "1c20c8fc72f9c72752efa136202126432758ffbef1068e2e0317f1bfd7e8cc3e"
    assert hashes.of([bytes(BLOCK)])[0] == "b12afdbdd738c61e47acbf38d93b350c7c5e555bae5762d122d8eeb54a82aa2a"


@pytest.mark.fast
@pytest.mark.parametrize("size", [1, BLOCK - 1, BLOCK, BLOCK + 1, 2 * BLOCK, 2 * BLOCK + 7])
def test_the_hash_is_the_same_however_the_bytes_come(size):
    data = os.urandom(1024) * (size // 1024 + 1)
    data = data[:size]
    assert hashes.of([data]) == (_sha(data), size)
    assert hashes.of(data[i:i + 1_000_003] for i in range(0, size, 1_000_003)) == (_sha(data), size)
    # Put down in the middle, and picked up from what was kept.
    first = hashes.Blocks()
    first.feed(data[:size // 2])
    kept = first.take()
    then = hashes.Blocks(size // 2)
    then.again(data[then.begins(size // 2):size // 2])
    then.feed(data[size // 2:])
    then.end()
    assert hashes.of_blocks(kept + then.take()) == _sha(data)


@pytest.mark.fast
@pytest.mark.parametrize(("said", "stem", "ext"), [
    ("IMG_0001.HEIC", "IMG_0001", ".HEIC"),
    ("../../etc/IMG_1.jpg", "IMG_1", ".jpg"),
    ("..\\..\\IMG_1.jpg", "IMG_1", ".jpg"),
    ("a:b*c?.mov", "a_b_c_", ".mov"),
    ("con.jpg", "_con", ".jpg"),
    ("LPT1.old.jpg", "_LPT1.old", ".jpg"),
    (" . .jpg", "photo", ".jpg"),
    ("trip. .png", "trip", ".png"),
    ("caf\u0065\u0301.dng", "caf\u00e9", ".dng"),
    ("tab\there\n.mp4", "tab_here_", ".mp4"),
    ("x" * 300 + ".aae", "x" * 100, ".aae"),
])
def test_a_name_from_the_phone_is_cleaned(said, stem, ext):
    assert names.cleaned(said) == (stem, ext)


@pytest.mark.fast
@pytest.mark.parametrize("said", ["run.sh", "index.html", "noext", ".jpg/", "photo.jpg.exe", "IMG.HEIC.part"])
def test_a_kind_of_file_a_phone_doesnt_take_isnt_kept(said):
    with pytest.raises(names.NotKeptError):
        names.cleaned(said)


@pytest.mark.fast
def test_a_photo_is_filed_under_the_month_it_was_where_it_was_taken():
    now = datetime(2027, 1, 1, 4, 31, tzinfo=UTC)
    assert names.folder(datetime.fromisoformat(TAKEN), now) == "2026/2026-12"  # already January in UTC
    assert names.folder(None, now) == "2027/2027-01"
    assert names.folder(datetime(1601, 1, 1, tzinfo=UTC), now) == "2027/2027-01"
    assert names.folder(datetime(2090, 1, 1, tzinfo=UTC), now) == "2027/2027-01"


# -- Who sets it up, and what a phone's key reaches -----------------------------------------------------------------------

def test_a_server_admin_sets_it_up_and_nobody_else(env, boss, phones):
    admin = new_person(env.admin, "admin")
    for headers in (env.admin, env.editor, env.viewer, admin):
        for method, path in (("GET", "settings"), ("PUT", "settings"), ("GET", "phones"), ("POST", "phones"),
                             ("DELETE", "phones/pho_1")):
            body = {"json": {"name": "x"} if path == "phones" else {}} if method in ("PUT", "POST") else {}
            r = env.client.request(method, f"/v1/phone-backup/{path}", headers=headers, **body)
            assert r.status_code == 403, (method, path, r.text)
    _error(env.client.post("/v1/phone-backup/phones", json={"name": "x"}, headers=boss), 400, "password_needed")
    assert _ok(env.client.get("/v1/phone-backup/settings", headers=boss)) == {
        "library_id": phones.library, "library_name": phones.name, "keep_days": 30,
        "problem": None, "https": None}


def test_a_mac_says_whether_phones_are_served_https(env, phones, tmp_path, monkeypatch):
    """Only where nginx is Lumiverb's own: another's isn't Lumiverb's to say."""
    from src.server.config import get_settings
    from src.server.lifecycle import network

    def https() -> bool | None:
        return _ok(env.client.get("/v1/phone-backup/settings", headers=phones.boss))["https"]

    assert https() is None
    conf, settings = tmp_path / "nginx.conf", get_settings()
    conf.write_text(network.include_line(tmp_path))
    for name, value in (("data_dir", str(tmp_path)), ("nginx_config", str(conf)), ("web_port", 6464)):
        monkeypatch.setattr(settings, name, value)
    assert https() is False
    network.set_choice(tmp_path, network.Choice(other_devices=True, https=True))
    assert https() is True


def test_which_library_it_can_be(env, boss, phones, tmp_path):
    def choose(library_id):
        return env.client.put("/v1/phone-backup/settings", json={"library_id": library_id}, headers=boss)

    def library(name: str, **more) -> str:
        return _ok(env.client.post("/v1/libraries", headers=env.admin, json={
            "name": f"{name}-{uuid.uuid4().hex[:8]}", "root_path": str(tmp_path / name), **more}))["library_id"]

    assert choose("lib_none").status_code == 404
    _error(choose(library("missing")), 422, "cannot_write_there")
    (tmp_path / "locked").mkdir(mode=0o555)
    _error(choose(library("locked")), 422, "cannot_write_there")
    (tmp_path / "public").mkdir()
    public = library("public")
    with env.db.begin() as conn:
        conn.execute(text("UPDATE libraries SET is_public = true WHERE library_id = :l"), {"l": public})
    _error(choose(public), 422, "library_not_for_phones")
    device = new_device(env.admin, "Ada's Mac")
    _error(choose(library("elsewhere", reader=device["device_id"])), 422, "library_not_for_phones")
    # The one phones back up into can't be made public.
    r = env.client.patch(f"/v1/libraries/{phones.library}", json={"is_public": True, "current_password": PASSWORD},
                         headers=boss)
    _error(r, 409, "phones_back_up_here")


def test_a_phones_key_backs_up_and_does_nothing_else(env, phones):
    phone, device = phones.add(), new_device(env.admin, "Ada's Mac")
    computer = {"Authorization": f"Bearer {device['key']}"}
    theirs = set()
    for route in iter_route_contexts(app.routes):
        for method in route.methods or ():
            path = re.sub(r"\{[^}]*\}", "x", route.path)
            if not path.startswith("/v1") or _skip_tenant_middleware(path) or path.startswith("/v1/admin/"):
                continue
            if method == "OPTIONS":  # iOS's question, without a key: the same answer for anyone
                continue
            r = env.client.request(method, path, headers=phone.headers)
            code = r.json()["error"]["code"] if method != "HEAD" and r.status_code == 403 else None
            if r.status_code == 403 and (method == "HEAD" or code == "not_for_phones"):
                continue
            theirs.add((method, route.path))
            for others in (computer, env.admin, phones.boss):
                assert env.client.request(method, path, headers=others).status_code == 403, (method, path)
    prefix = "/v1/phone-backup"
    assert theirs == {("GET", f"{prefix}/me"), ("POST", f"{prefix}/known"), ("POST", f"{prefix}/files"),
                      ("PATCH", f"{prefix}/files/{{file_id}}"), ("PUT", f"{prefix}/files/{{file_id}}"),
                      ("HEAD", f"{prefix}/files/{{file_id}}")}
    # Nor is it a computer that scans.
    listed = _ok(env.client.get("/v1/devices", headers=env.admin))["devices"]
    assert phone.phone_id not in {d["device_id"] for d in listed}


def test_a_removed_phones_key_is_dead_and_what_it_sent_stays(env, phones):
    phone = phones.add()
    phone.send(b"one")
    listed = _ok(env.client.get("/v1/phone-backup/phones", headers=phones.boss))["phones"]
    assert [(p["name"], p["has_key"], p["safe"], p["unfinished"], p["bytes"]) for p in listed] == [
        ("Ada's iPhone", True, 1, 0, 3)]
    assert env.client.delete(f"/v1/phone-backup/phones/{phone.phone_id}", headers=phones.boss).status_code == 204
    assert env.client.get("/v1/phone-backup/me", headers=phone.headers).status_code == 401
    assert _ok(env.client.get("/v1/phone-backup/phones", headers=phones.boss)) == {"phones": []}
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": b"one"}


def test_nothing_goes_over_plain_http_but_on_this_machine(env, phones):
    phone = phones.add()
    over_http = {"X-Forwarded-Proto": "http"}
    r = env.client.get("/v1/phone-backup/me", headers={**phone.headers, **over_http, "Host": "studio"})
    _error(r, 403, "https_needed")
    r = env.client.post("/v1/phone-backup/phones", json={"name": "x", "current_password": PASSWORD},
                        headers={**phones.boss, **over_http, "Host": "studio"})
    _error(r, 403, "https_needed")
    _ok(env.client.get("/v1/phone-backup/me", headers={**phone.headers, **over_http, "Host": "localhost"}))
    _ok(env.client.get("/v1/phone-backup/me", headers={**phone.headers, "X-Forwarded-Proto": "https", "Host": "studio"}))


@pytest.mark.parametrize(("a_macs", "says"), [(True, "Settings › Network"), (False, "on the server itself")])
def test_it_says_where_https_comes_from_on_this_kind_of_install(env, phones, monkeypatch, a_macs, says):
    from src.server.phone_backup import own_port

    monkeypatch.setattr(own_port, "here", lambda: a_macs)
    r = env.client.get("/v1/phone-backup/me",
                       headers={**phones.add().headers, "X-Forwarded-Proto": "http", "Host": "studio"})
    _error(r, 403, "https_needed")
    assert says in r.json()["error"]["message"]


# -- Sending -------------------------------------------------------------------------------------------------------------

def test_a_photo_in_one_go_is_kept_under_its_month_with_its_own_time(phones):
    phone = phones.add()
    data = os.urandom(300_000)
    begun = _ok(phone.begin(data))
    assert (begun["received"], begun["state"], begun["safe"]) == (0, "sending", False)
    assert phone.known("A/L0/001") == [begun]
    kept = _ok(phone.piece(begun["file_id"], data), 201)
    assert kept == {**begun, "received": len(data), "state": "kept", "sha": _sha(data), "safe": True}
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": data}
    path = phones.folder / "2026/2026-12/IMG_0001.HEIC"
    assert path.stat().st_mtime == datetime.fromisoformat(TAKEN).timestamp()
    assert _on_their_way(phones) == []
    # Said again, it's there still, and nothing is sent.
    assert _ok(phone.begin(data)) == kept
    assert phone.known("A/L0/001", "never/seen") == [kept]


def test_a_big_file_in_pieces_goes_on_where_it_was_cut(phones):
    phone = phones.add()
    data = os.urandom(BLOCK * 2 + 12_345)
    begun = _ok(phone.begin(data, name="IMG_0002.MOV", file="video"))
    first = _ok(phone.piece(begun["file_id"], data[:BLOCK + 99]))
    assert (first["received"], first["state"]) == (BLOCK + 99, "sending")
    # From anywhere else: told where, and nothing is written.
    r = phone.piece(begun["file_id"], data[BLOCK:], BLOCK)
    assert _error(r, 409, "upload_gap")["details"] == {"received": BLOCK + 99}
    assert (r.headers["upload-offset"], r.headers["upload-complete"]) == (str(BLOCK + 99), "?0")  # as iOS reads it
    again = _ok(phone.begin(data, name="IMG_0002.MOV", file="video"))
    assert again == {**begun, "received": BLOCK + 99}
    kept = _ok(phone.piece(begun["file_id"], data[BLOCK + 99:], BLOCK + 99), 201)
    assert kept["safe"] and kept["sha"] == _sha(data)
    assert _there(phones) == {"2026/2026-12/IMG_0002.MOV": data}


def test_a_photos_files_share_its_name_and_nothing_there_is_touched(phones):
    phone = phones.add()
    month = phones.folder / "2026/2026-12"
    month.mkdir(parents=True)
    (month / "img_0001.jpg").write_bytes(b"someone else's")  # the same name, but for its case and kind
    (month / "IMG_0001-2.MOV").write_bytes(b"theirs too")
    phone.send(b"still", photo="A")
    phone.send(b"raw", photo="A", file="raw", name="IMG_0001.DNG")
    phone.send(b"another photo", photo="B")
    # A file that turns up at the very name a photo's next file would get.
    (month / "IMG_0001-3.AAE").write_bytes(b"put there meanwhile")
    phone.send(b"edits", photo="A", file="adjustments", name="IMG_0001.AAE")
    assert _there(phones) == {f"2026/2026-12/{k}": v for k, v in {
        "img_0001.jpg": b"someone else's", "IMG_0001-2.MOV": b"theirs too",
        "IMG_0001-3.HEIC": b"still", "IMG_0001-3.DNG": b"raw", "IMG_0001-4.HEIC": b"another photo",
        "IMG_0001-3.AAE": b"put there meanwhile", "IMG_0001-3-2.AAE": b"edits"}.items()}


def test_another_phone_sends_nothing_the_library_has(phones):
    data = os.urandom(BLOCK + 5)
    phones.add().send(data)
    second = phones.add("Ada's new iPhone")
    kept = _ok(second.begin(data, photo="B/L0/001", name="IMG_9999.HEIC"))
    assert (kept["state"], kept["safe"], kept["received"]) == ("kept", True, len(data))
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": data} and _on_their_way(phones) == []


def test_a_kept_file_changed_since_isnt_taken_for_this_one(phones):
    data = os.urandom(5000)
    phones.add().send(data)
    path = phones.folder / "2026/2026-12/IMG_0001.HEIC"
    path.write_bytes(data[:-1] + b"?")
    second = phones.add("Ada's new iPhone")
    assert _ok(second.begin(data, photo="B"))["state"] == "sending"
    assert second.send(data, photo="B")["safe"]
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": data[:-1] + b"?", "2026/2026-12/IMG_0001-2.HEIC": data}


def test_what_isnt_what_the_phone_said_is_sent_again_and_never_named(phones):
    phone = phones.add()
    data = os.urandom(4000)
    begun = _ok(phone.begin(data))
    r = _ok(phone.piece(begun["file_id"], data[:-1] + bytes([data[-1] ^ 1])))
    assert (r["state"], r["received"]) == ("sending", 0) and r["file_id"] != begun["file_id"]
    assert _there(phones) == {} and _on_their_way(phones) == []
    assert _ok(phone.piece(r["file_id"], data), 201)["safe"]


def test_a_disk_that_changes_what_was_written_is_found_out(phones, monkeypatch):
    phone = phones.add()
    data = os.urandom(BLOCK + 4000)
    begun = _ok(phone.begin(data))
    _ok(phone.piece(begun["file_id"], data[:BLOCK + 10]))
    part = next((phones.folder / INCOMING).iterdir())
    with open(part, "r+b") as f:
        f.seek(100)
        f.write(bytes([data[100] ^ 1]))
    r = _ok(phone.piece(begun["file_id"], data[BLOCK + 10:], BLOCK + 10))
    assert (r["state"], r["received"]) == ("sending", 0)
    assert phone.send(data)["safe"] and _there(phones) == {"2026/2026-12/IMG_0001.HEIC": data}


def test_a_file_that_is_another_each_time_is_given_up_on(phones):
    phone = phones.add()
    for i in range(record.TIMES_WRONG):
        assert phone.begin(b"x" * (i + 1)).status_code == 200
    _error(phone.begin(b"another"), 409, "phone_file_keeps_changing")


def test_bytes_that_change_on_the_way_are_given_up_on_for_a_day(phones):
    """A phone, or a disk, that damages what it's given would send it for ever."""
    phone = phones.add()
    file_id = _ok(phone.begin(b"data"))["file_id"]
    for _ in range(record.TIMES_WRONG):
        now = _ok(phone.piece(file_id, b"dat?"))
        assert (now["state"], now["received"]) == ("sending", 0) and now["file_id"] != file_id
        file_id = now["file_id"]
    _error(phone.piece(file_id, b"data"), 409, "sent_elsewhere")
    _error(phone.begin(b"data"), 409, "phone_file_keeps_changing")
    _state(phones, file_id, last_byte_at=utcnow() - record.WRONG_FOR)
    assert phone.send(b"data")["safe"]


def test_bytes_from_the_wrong_place_dont_stop_the_one_sending(phones):
    from src.server.phone_backup.arriving import Arriving

    phone = phones.add()
    begun = _ok(phone.begin(b"0123456789"))
    with Session(phones.db) as one:
        first = Arriving(one, Landing(phones.folder), begun["file_id"], 0)
        first.write(b"01234")
        assert _error(phone.piece(begun["file_id"], b"9", 9), 409, "upload_gap")["details"] == {"received": 0}
        first.write(b"56789")
        assert first.close()


def test_a_full_disk_says_so(phones, monkeypatch):
    import errno

    phone = phones.add()
    begun = _ok(phone.begin(b"data"))

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(os, "pwrite", full)
        _error(phone.piece(begun["file_id"], b"data"), 507, "drive_full")
    assert _ok(phone.piece(begun["file_id"], b"data"), 201)["safe"]


def test_another_file_for_the_same_photo_has_its_own_name(phones):
    phone = phones.add()
    phone.send(b"first")
    phone.send(b"second", name="IMG_0001.JPG")
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": b"first", "2026/2026-12/IMG_0001.JPG": b"second"}


def test_a_later_sender_takes_the_file_over(phones, env):
    """A piece whose connection dropped is still pouring in when the app goes on with the file."""
    from src.server.phone_backup.arriving import Arriving, TakenOverError

    phone = phones.add()
    data = os.urandom(100_000)
    begun = _ok(phone.begin(data))
    landing = Landing(phones.folder)
    with Session(env.db) as one:
        first = Arriving(one, landing, begun["file_id"], 0)
        first.write(data[:40_000])
        first.count()
        first.write(data[40_000:60_000])
        assert _ok(phone.piece(begun["file_id"], data[40_000:], 40_000), 201)["safe"]
        with pytest.raises(TakenOverError):
            first.close()
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": data}


def test_more_than_was_said_is_refused(phones):
    phone = phones.add()
    begun = _ok(phone.begin(b"four"))
    _error(phone.piece(begun["file_id"], b"fours"), 413, "too_large")
    assert _ok(phone.piece(begun["file_id"], b"four"), 201)["safe"]


@pytest.mark.parametrize("wrong", [{"file": "edited"}, {"size": 0}, {"name": ""}, {"photo": "a\nb"}, {"photo": "a\0b"}, {"sha": "ab"}, {"sha": None},
                                   {"taken_at": "2026-12-31T10:00:00"}, {"extra": 1}])
def test_a_start_that_doesnt_say_what_it_is(phones, wrong):
    assert phones.add().begin(b"data", **wrong).status_code in (400, 422)


def test_a_kind_it_doesnt_take_says_so(phones):
    _error(phones.add().begin(b"data", name="run.sh"), 422, "kind_not_kept")


def test_another_phones_file_isnt_there(phones):
    begun = _ok(phones.add().begin(b"data"))
    other = phones.add("Bo's iPhone")
    assert other.piece(begun["file_id"], b"data").status_code == 404
    assert other.known("A/L0/001") == []


# -- iOS by itself -----------------------------------------------------------------------------------------------------------

def _whole(phone: Phone, file_id: str, data: bytes, **headers):
    return phone.env.client.put(f"/v1/phone-backup/files/{file_id}", content=data,
                                headers={**phone.headers, "Content-Type": "image/heic", **headers})


def test_ios_sends_a_file_whole_and_again(phones):
    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    r = _whole(phone, begun["file_id"], b"data")
    kept = _ok(r, 201)
    assert (kept["state"], kept["sha"], kept["safe"]) == ("kept", _sha(b"data"), True)
    assert (r.headers["upload-offset"], r.headers["upload-complete"]) == ("4", "?1")
    assert _ok(_whole(phone, begun["file_id"], b"data"), 201) == kept
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": b"data"}


def test_ios_starts_a_half_sent_file_over(phones):
    """It always sends from the beginning: refused for what the open app had sent, it would be refused for good."""
    phone, data = phones.add(), os.urandom(9000)
    begun = _ok(phone.begin(data))
    _ok(phone.piece(begun["file_id"], data[:5000]))
    assert _ok(_whole(phone, begun["file_id"], data), 201)["safe"]
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": data}


def test_ios_is_told_how_far_a_file_is(phones):
    phone, data = phones.add(), os.urandom(9000)
    begun = _ok(phone.begin(data))
    _ok(phone.piece(begun["file_id"], data[:5000]))

    def far():
        r = phones.client.head(f"/v1/phone-backup/files/{begun['file_id']}", headers=phone.headers)
        assert r.status_code == 204
        return r.headers["upload-offset"], r.headers["upload-length"], r.headers["upload-complete"]

    assert far() == ("5000", "9000", "?0")
    _ok(phone.piece(begun["file_id"], data[5000:], 5000), 201)
    assert far() == ("9000", "9000", "?0")
    assert _ok(phone.piece(begun["file_id"], b"", 9000), 201)["safe"]  # the empty last piece it then sends


def test_what_ios_sends_of_another_size_isnt_this_file(phones):
    """The photo was edited after the phone said what it is: nothing that had arrived is lost for it."""
    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    _ok(phone.piece(begun["file_id"], b"da"))
    _error(_whole(phone, begun["file_id"], b"other data"), 422, "not_this_file")
    _error(_whole(phone, begun["file_id"], iter([b"data"])), 422, "not_this_file")  # of no size it says
    assert phone.known("A/L0/001")[0]["received"] == 2


def test_another_phones_file_isnt_there_for_ios_either(phones):
    begun = _ok(phones.add().begin(b"data"))
    other = phones.add("Bo's iPhone")
    assert _whole(other, begun["file_id"], b"data").status_code == 404
    assert phones.client.head(f"/v1/phone-backup/files/{begun['file_id']}", headers=other.headers).status_code == 404


def test_a_big_file_gets_an_address_only_where_ios_can_go_on_from_it(phones, monkeypatch):
    """On the phones' port (whose nginx says so), to a client that speaks the draft; and nothing is written yet."""
    from src.server.api.routers import phone_backup
    from src.server.lifecycle.network import GOES_ON

    monkeypatch.setattr(phone_backup, "WORTH_AN_ADDRESS", 4)
    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    speaks, port = {"Upload-Draft-Interop-Version": "6"}, {GOES_ON: "1"}
    r = _whole(phone, begun["file_id"], b"data", **speaks, **port)
    assert (r.status_code, r.headers["Location"]) == (104, f"/v1/phone-backup/files/{begun['file_id']}")
    assert phone.known("A/L0/001")[0]["received"] == 0
    assert _ok(_whole(phone, begun["file_id"], b"data", **speaks), 201)["safe"], "any other port: whole"


# -- The drive -------------------------------------------------------------------------------------------------------------

def test_a_drive_that_isnt_connected_takes_nothing_and_its_folder_isnt_made_again(phones):
    phone = phones.add()
    data = os.urandom(1000)
    begun = _ok(phone.begin(data))
    _ok(phone.piece(begun["file_id"], data[:10]))
    away = phones.folder.with_name("Unplugged")
    phones.folder.rename(away)
    phones.folder.mkdir()  # what a missing drive leaves behind
    r = phone.piece(begun["file_id"], data[10:], 10)
    _error(r, 503, "library_away")
    assert r.headers["retry-after"]
    _error(phone.begin(data, photo="B"), 503, "library_away")
    assert list(phones.folder.iterdir()) == []
    problem = _ok(phones.client.get("/v1/phone-backup/settings", headers=phones.boss))["problem"]
    assert "isn't connected" in problem
    phones.folder.rmdir()
    away.rename(phones.folder)
    assert _ok(phone.piece(begun["file_id"], data[10:], 10), 201)["safe"]


def test_it_leaves_room_on_the_drive(phones, monkeypatch):
    phone = phones.add()
    free = 10 * 1000**3 + 500
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=free))
    _error(phone.begin(b"x" * 501), 507, "drive_full")
    assert phone.send(b"x" * 500, photo="B")["safe"]


def test_less_on_the_disk_than_was_counted_is_sent_from_the_start(phones):
    phone = phones.add()
    data = os.urandom(5000)
    begun = _ok(phone.begin(data))
    _ok(phone.piece(begun["file_id"], data[:4000]))
    next((phones.folder / INCOMING).iterdir()).unlink()
    r = phone.piece(begun["file_id"], data[4000:], 4000)
    assert _error(r, 409, "upload_gap")["details"] == {"received": 0}
    assert _ok(phone.piece(begun["file_id"], data), 201)["safe"]


# -- Cut short while it's finished -----------------------------------------------------------------------------------------

def _state(phones, file_id: str, **values) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in values)
    with phones.db.begin() as conn:
        conn.execute(text(f"UPDATE phone_files SET {sets} WHERE file_id = :f"), {**values, "f": file_id})


def _finish(phones, file_id: str) -> None:
    with Session(phones.db) as session:
        finishing.finish(session, file_id)


@pytest.mark.parametrize("how", ["before its name", "its name claimed", "named, not written down", "someone else's there",
                                 "someone else's empty one there", "it's gone"])
def test_a_restart_while_a_file_gets_its_name(phones, how, monkeypatch):
    phone = phones.add()
    data = os.urandom(3000)
    begun = _ok(phone.begin(data))
    with monkeypatch.context() as m:
        m.setattr(finishing, "finish", lambda *_: None)  # stopped just before
        assert _ok(phone.piece(begun["file_id"], data), 201)["state"] == "checking"
    name = "2026/2026-12/IMG_0001.HEIC"
    path, part = phones.folder / name, phones.folder / INCOMING / f"{begun['file_id']}.part"
    path.parent.mkdir(parents=True)
    others = {}
    if how != "before its name":
        _state(phones, begun["file_id"], state="placing", rel_path=name)
    if how in ("its name claimed", "it's gone"):
        assert Landing(phones.folder).claim(name, begun["file_id"])
    if how == "named, not written down":
        part.rename(path)
    if how == "someone else's there":
        path.write_bytes(b"theirs")
        others = {name: b"theirs"}
    if how == "someone else's empty one there":
        path.touch()
        others = {name: b""}
    if how == "it's gone":
        part.unlink()
    _finish(phones, begun["file_id"])
    [now] = phone.known("A/L0/001")
    if how == "it's gone":
        assert (now["state"], now["received"]) == ("sending", 0)
        assert _there(phones) == {}, "its claim went with it"
        return
    assert now["state"] == "kept" and now["safe"]
    mine = "2026/2026-12/IMG_0001-2.HEIC" if others else name
    assert _there(phones) == {**others, mine: data} and _on_their_way(phones) == []


def test_one_check_at_a_time_and_a_dead_ones_is_taken_over(phones, monkeypatch):
    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    with monkeypatch.context() as m:
        m.setattr(finishing, "finish", lambda *_: None)
        phone.piece(begun["file_id"], b"data")
    now = utcnow()
    with Session(phones.db) as session:
        assert record.to_check(session, now) == [begun["file_id"]]
        assert record.check(session, begun["file_id"], now) is not None
        assert record.check(session, begun["file_id"], now) is None
        assert record.to_check(session, now) == []
        assert record.to_check(session, now + record.STALE + timedelta(seconds=1)) == [begun["file_id"]]


def test_a_check_thought_dead_doesnt_undo_the_one_that_kept_the_file(phones, monkeypatch):
    """The share hung for minutes, another check finished the file, and then the first went on."""
    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    with monkeypatch.context() as m:
        m.setattr(finishing, "finish", lambda *_: None)
        phone.piece(begun["file_id"], b"data")
    with Session(phones.db) as slow:
        row = record.check(slow, begun["file_id"], utcnow())
        _state(phones, begun["file_id"], checking_at=None)
        _finish(phones, begun["file_id"])
        finishing._name(slow, Landing(phones.folder), row, lambda: None)
    [now] = phone.known("A/L0/001")
    assert now["safe"] and _there(phones) == {"2026/2026-12/IMG_0001.HEIC": b"data"}


def test_a_drive_in_trouble_is_no_place_a_file_is_safe(tmp_path, monkeypatch):
    import errno

    from src.server.phone_backup.landing import flush_folder

    def fsync(code):
        def said(_fd):
            raise OSError(code, "said")
        return said

    monkeypatch.setattr(os, "fsync", fsync(errno.ENOTSUP))
    flush_folder(tmp_path)
    monkeypatch.setattr(os, "fsync", fsync(errno.EIO))
    with pytest.raises(OSError):
        flush_folder(tmp_path)


def test_a_drive_gone_while_its_checked_loses_nothing(phones, monkeypatch):
    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    real = Landing.hash_of

    def gone(self, path, *beat):
        phones.folder.rename(phones.folder.with_name("Unplugged"))
        return real(self, path, *beat)

    with monkeypatch.context() as m:
        m.setattr(Landing, "hash_of", gone)
        assert _ok(phone.piece(begun["file_id"], b"data"), 201)["state"] == "checking"
    phones.folder.with_name("Unplugged").rename(phones.folder)
    with Session(phones.db) as session:
        # After a moment, so that one that can't be read doesn't keep the others waiting.
        assert record.to_check(session, utcnow()) == []
        assert record.to_check(session, utcnow() + record.STALE) == [begun["file_id"]]
    _state(phones, begun["file_id"], checking_at=None)
    _finish(phones, begun["file_id"])
    assert phone.known("A/L0/001")[0]["safe"]


# -- Afterwards ---------------------------------------------------------------------------------------------------------------

def _upkeep(env) -> dict:
    return _ok(env.client.post("/v1/upkeep", headers=env.admin))["phone_backup"]


def test_a_half_sent_file_goes_a_month_after_its_last_byte_and_nothing_else_does(env, phones):
    phone = phones.add()
    old, new, whole = (_ok(phone.begin(b"data", photo=p)) for p in "ABC")
    for f in (old, new):
        _ok(phone.piece(f["file_id"], b"da"))
    kept = _ok(phone.piece(whole["file_id"], b"data"), 201)
    month_ago = utcnow() - timedelta(days=30, minutes=1)
    for f in (old, kept):
        _state(phones, f["file_id"], last_byte_at=month_ago)
    stray = phones.folder / INCOMING / "pfl_01ARZ3NDEKTSV4RRFFQ69G5FAV.part"
    stray.write_bytes(b"a crash's")
    os.utime(stray, (month_ago.timestamp(), month_ago.timestamp()))
    (phones.folder / INCOMING / "mine.txt").write_bytes(b"not ours")
    assert _upkeep(env)["deleted"] == 1
    assert _on_their_way(phones) == ["mine.txt", f"{new['file_id']}.part"]
    assert [f["photo"] for f in phone.known("A", "B", "C")] == ["B", "C"]
    assert len(_there(phones)) == 1


def test_a_drive_away_keeps_its_half_sent_files_for_later(env, phones):
    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    _state(phones, begun["file_id"], last_byte_at=utcnow() - timedelta(days=99))
    (phones.folder / INCOMING).rename(phones.folder / "elsewhere")
    assert _upkeep(env)["deleted"] == 0 and len(phone.known("A/L0/001")) == 1


def test_the_library_is_scanned_once_the_phone_is_quiet(env, phones):
    def asked() -> bool:
        with phones.db.begin() as conn:
            return conn.execute(text("UPDATE libraries SET scan_requested_at = NULL FROM (SELECT scan_requested_at AS was"
                                     " FROM libraries WHERE library_id = :l) b WHERE library_id = :l RETURNING b.was"),
                                {"l": phones.library}).scalar() is not None

    def check_in() -> bool:
        _ok(env.client.post("/v1/readers/check-in", headers=env.admin, json={
            "client": "this server", "version": "1", "protocol": 2, "libraries": []}))
        return asked()

    assert not check_in()
    phone = phones.add()
    first, second = phone.send(b"one", photo="A"), phone.send(b"two", photo="B")
    assert not check_in()  # it's still sending
    now = utcnow()
    _state(phones, first["file_id"], kept_at=now - timedelta(minutes=11))
    assert check_in() and not check_in()  # ten minutes of steady arriving; asked once
    third = phone.send(b"three", photo="C")
    assert not check_in()
    with phones.db.begin() as conn:
        conn.execute(text("UPDATE system_metadata SET value = :v WHERE key = 'phone_backup.scan_asked'"),
                     {"v": (now - timedelta(minutes=5)).isoformat()})
    for f in (second, third):
        _state(phones, f["file_id"], kept_at=now - timedelta(minutes=2))
    assert check_in() and not check_in()


def test_the_scan_doesnt_see_what_is_on_its_way(phones):
    from src.shared.file_extensions import SUPPORTED_EXTENSIONS

    phone = phones.add()
    begun = _ok(phone.begin(b"data"))
    _ok(phone.piece(begun["file_id"], b"da"))
    assert {Path(n).suffix for n in _on_their_way(phones)} == {".part"} and ".part" not in SUPPORTED_EXTENSIONS


def test_off_it_takes_nothing_and_deletes_nothing(env, phones):
    phone = phones.add()
    phone.send(b"data")
    _ok(env.client.put("/v1/phone-backup/settings", json={"library_id": None}, headers=phones.boss))
    me = _ok(env.client.get("/v1/phone-backup/me", headers=phone.headers))
    assert (me["on"], me["library_name"]) == (False, None)
    _error(phone.begin(b"more", photo="B"), 409, "phone_backup_off")
    assert _there(phones) == {"2026/2026-12/IMG_0001.HEIC": b"data"}


def test_another_library_takes_what_wasnt_finished_and_keeps_the_rest(env, phones, tmp_path):
    phone = phones.add()
    phone.send(b"kept", photo="A")
    begun = _ok(phone.begin(b"data", photo="B"))
    _ok(phone.piece(begun["file_id"], b"da"))
    (tmp_path / "Other").mkdir()
    other = _ok(env.client.post("/v1/libraries", headers=env.admin, json={
        "name": f"other-{uuid.uuid4().hex[:8]}", "root_path": str(tmp_path / "Other")}))["library_id"]
    _ok(env.client.put("/v1/phone-backup/settings", json={"library_id": other}, headers=phones.boss))
    assert _ok(phone.begin(b"kept", photo="A"))["safe"]
    assert _ok(phone.begin(b"data", photo="B"))["received"] == 0
    assert _on_their_way(phones) == []
    assert phone.send(b"data", photo="B")["safe"]
    assert (tmp_path / "Other/2026/2026-12/IMG_0001.HEIC").read_bytes() == b"data"


# -- iOS at the ordinary address ---------------------------------------------------------------------------------------


def test_without_a_port_of_its_own_ios_sends_what_goes_through_in_one_request(env, phones, monkeypatch):
    from src.server.config import Settings, get_settings
    from src.server.lifecycle.init import nginx_site

    phone = phones.add()

    def me() -> dict:
        return _ok(env.client.get("/v1/phone-backup/me", headers=phone.headers))

    assert (me()["background_port"], me()["background_limit"]) == (None, 100_000_000)
    monkeypatch.setattr(get_settings(), "lumiverb_phone_whole_mb", 0)
    assert me()["background_limit"] is None, "0: only the open app"

    site = nginx_site(listen=("listen 80;",), server_name="_", root=phones.folder, upstream="http://127.0.0.1:8000")
    lets_through = int(re.search(r"client_max_body_size (\d+)m;", site).group(1)) * 1024**2
    assert Settings.model_fields["lumiverb_phone_whole_mb"].default * 1000**2 <= lets_through


def test_ios_is_told_it_cannot_go_on_there_without_the_phones_key(env, phones):
    begun = _ok(phones.add().begin(b"data"))
    for file in (begun["file_id"], "no-such-file"):
        r = env.client.options(f"/v1/phone-backup/files/{file}")
        assert (r.status_code, r.content) == (501, b""), "the same for every address: nothing is given away"
    for path in ("/v1/phone-backup/me", "/v1/phone-backup/files", "/v1/libraries"):
        assert env.client.options(path).status_code == 401
    assert env.client.head(f"/v1/phone-backup/files/{begun['file_id']}").status_code == 401


# -- iOS's own port ----------------------------------------------------------------------------------------------------


def test_the_phones_port_opens_with_phone_backup_and_closes_after_the_last_account_s(env, phones, tmp_path, monkeypatch):
    """On a Mac, whose nginx is Lumiverb's own. Until then, or where it can't be, phones send big files
    only while the app is open."""
    from src.server.api.routers import upkeep
    from src.server.config import get_settings
    from src.server.lifecycle import network
    from src.server.lifecycle.init import nginx_conf, nginx_site
    from src.server.phone_backup import own_port

    phone, data = phones.add(), tmp_path / "data"
    url = "/v1/phone-backup"

    def me() -> int | None:
        return _ok(env.client.get(f"{url}/me", headers=phone.headers))["background_port"]

    assert me() is None, "another nginx's: not Lumiverb's to say"
    assert _ok(env.client.get(f"{url}/me", headers=phone.headers))["library_id"] == phones.library
    data.mkdir()
    conf = data / "nginx.conf"
    conf.write_text(nginx_conf(nginx_site(listen=(network.include_line(data),), server_name="_", root=tmp_path,
                                          upstream="http://127.0.0.1:6364"), data))
    settings = get_settings()
    for name, value in (("data_dir", str(data)), ("nginx_config", str(conf)), ("web_port", 6464)):
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(network, "free", lambda port: True)
    assert me() is None
    _ok(env.client.put(f"{url}/settings", json={"library_id": phones.library}, headers=phones.boss))
    assert network.phones_on(data) and me() is None, "wanted; it opens once other devices are served HTTPS"
    network.set_choice(data, network.Choice(other_devices=True, https=True))
    assert me() == 6466
    upkeep._phones_port()
    assert me() == 6466, "this account's phones still do"
    _ok(env.client.put(f"{url}/settings", json={"library_id": None}, headers=phones.boss))
    assert network.phones_on(data), "another account's may"
    monkeypatch.setattr("src.server.phone_backup.settings.read",
                        lambda session: SimpleNamespace(library_id=None, keep_days=30))
    upkeep._phones_port()
    assert not network.phones_on(data) and own_port.port() is None
