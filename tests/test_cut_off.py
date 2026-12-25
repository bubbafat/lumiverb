# ruff: noqa: F811 — pytest fixtures are named as parameters
"""Files cut off: a photo or video whose end is missing is taken in, and says so (src/processing/cut_off.py).
The check itself on files cut on purpose, then end to end: the real scan, the real API and its database, and the
producer for clips scanned before."""

from __future__ import annotations

import io
import random
import struct
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import text

from src.processing.cut_off import is_cut_off
from tests.made_keys import unasked
from tests.producer_fakes import FakeAccount, due, run_job, scheduler_client
from tests.test_analysis_proxy_api import env  # noqa: F401 — the shared server fixture
from tests.test_archive_by_hand import _db
from tests.test_live_photos import _by_path, _ingest, _put
from tests.test_scan_outcomes import (  # noqa: F401 — fixtures
    HOUR,
    Lib,
    _ago,
    _cache_here,
    _scan,
    _set_mtime,
    api,
    lib,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _picture(kind: str, **how) -> bytes:
    out = io.BytesIO()
    Image.effect_noise((320, 240), 60).convert("RGB").save(out, format=kind, **how)
    return out.getvalue()


def _box(kind: bytes, body: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(body), kind) + body


def _video(trailer: bytes = b"") -> bytes:
    return _box(b"ftyp", b"qt  \0\0\0\0") + _box(b"wide") + _box(b"mdat", bytes(5000)) + _box(
        b"moov", b"\1" * 900) + trailer


def _raf() -> bytes:
    head = bytearray(b"FUJIFILMCCD-RAW 0201FF000000".ljust(200, b"\0"))
    head[84:108] = struct.pack(">6I", 200, 1000, 1200, 300, 1500, 4000)
    return bytes(head) + b"\7" * 5300


def _raw(order: str = "<") -> bytes:
    """A RAW file as a camera's TIFF lays it out: a small picture first, the sensor's in a directory of its own,
    whose data is last."""
    def directory(entries: list[tuple[int, int, int, int]], after: int = 0) -> bytes:
        return struct.pack(order + "H", len(entries)) + b"".join(
            struct.pack(order + "HHII", *e) for e in entries) + struct.pack(order + "I", after)

    first = directory([(330, 4, 1, 100), (513, 4, 1, 200), (514, 4, 1, 300)])
    sensor = directory([(273, 4, 1, 500), (279, 4, 1, 6000)])
    mark = b"II*\0" if order == "<" else b"MM\0*"
    out = bytearray(6500)
    out[:8] = mark + struct.pack(order + "I", 8)
    out[8:8 + len(first)] = first
    out[100:100 + len(sensor)] = sensor
    return bytes(out)


WHOLE = {
    "jpeg": _picture("JPEG", quality=90),
    "progressive jpeg": _picture("JPEG", quality=90, progressive=True),
    "png": _picture("PNG"),
    "webp": _picture("WEBP"),
    "tiff": _picture("TIFF"),
    "compressed tiff": _picture("TIFF", compression="tiff_lzw"),
    "heic": (FIXTURES / "live.heic").read_bytes(),
    "mov": (FIXTURES / "live.mov").read_bytes(),
    "video": _video(),
    "raf": _raf(),
    "raw": _raw(),
    "big-endian raw": _raw(">"),
}


def _is(tmp_path: Path, data: bytes, name: str = "a file") -> bool | None:
    path = tmp_path / name
    path.write_bytes(data)
    return is_cut_off(path)


@pytest.mark.fast
@pytest.mark.parametrize("kind", WHOLE)
def test_a_whole_file_isnt_cut_off_and_half_of_one_is(tmp_path, kind):
    data = WHOLE[kind]
    assert _is(tmp_path, data) is False
    assert _is(tmp_path, data[: len(data) // 2]) is True
    assert _is(tmp_path, data[: len(data) * 95 // 100]) is True


@pytest.mark.fast
@pytest.mark.parametrize("kind", ["jpeg", "png", "video", "mov", "heic", "raf", "raw"])
def test_even_the_last_byte_missing_shows(tmp_path, kind):
    assert _is(tmp_path, WHOLE[kind][:-1]) is True


@pytest.mark.fast
@pytest.mark.parametrize("extra", [b"\0" * 9000, b"\0\0\0\7", b"8db42d694ccc418790edff439fe026bf" * 3,
                                   b"\0\0\x01\x90\x8a\x04\x8a\x04" + bytes(400)])
def test_what_a_camera_writes_after_its_video_is_no_cut(tmp_path, extra):
    """Insta360's and DJI's clips carry their own data after the last box."""
    assert _is(tmp_path, _video(extra)) is False


@pytest.mark.fast
def test_a_video_still_being_written_to_its_end_isnt_judged_short(tmp_path):
    """A last box of length 0 runs to the end of the file, wherever that is."""
    assert _is(tmp_path, _box(b"ftyp", b"isom") + struct.pack(">I4s", 0, b"mdat") + bytes(50)) is False


@pytest.mark.fast
@pytest.mark.parametrize("order", ["<", ">"])
@pytest.mark.parametrize("at", [8, 100])  # after the first directory, and after the one it points to
@pytest.mark.parametrize("after", [0xDEADBEEF, 6490, 700])  # past the end, just before it, in the picture's data
def test_what_follows_a_raw_files_directory_may_be_anything(tmp_path, order, at, after):
    """Some writers leave out where the next directory is, or write no address there: that's no cut."""
    data = bytearray(_raw(order))
    data[600:2000] = b"\xfe" * 1400
    count = struct.unpack(order + "H", data[at:at + 2])[0]
    data[at + 2 + 12 * count:at + 6 + 12 * count] = struct.pack(order + "I", after)
    assert _is(tmp_path, bytes(data)) is False
    assert _is(tmp_path, bytes(data[:-1])) is True


@pytest.mark.fast
def test_a_part_with_nothing_in_it_can_be_anywhere(tmp_path):
    data = bytearray(_raf())
    data[92:100] = struct.pack(">2I", 999_999, 0)
    assert _is(tmp_path, bytes(data)) is False


@pytest.mark.fast
def test_a_box_whose_long_length_is_missing_is_a_cut(tmp_path):
    long = struct.pack(">I4sQ", 1, b"mdat", 16 + 900) + bytes(900)
    assert _is(tmp_path, _box(b"ftyp", b"isom") + long) is False
    assert _is(tmp_path, _box(b"ftyp", b"isom") + long[:12]) is True


@pytest.mark.fast
def test_a_list_made_to_fill_the_memory_ends(tmp_path):
    """Every directory pointing to the same long list of others."""
    n, chain = 900_000, 150
    listed = 8 + chain * 18
    head = b"II*\0" + struct.pack("<I", 8) + b"".join(
        struct.pack("<HHHIII", 1, 330, 4, n, listed, 8 + 18 * (i + 1) if i < chain - 1 else 0) for i in range(chain))
    assert _is(tmp_path, head + bytes(4 * n)) is None


@pytest.mark.fast
def test_a_jpegs_thumbnail_end_mark_isnt_the_photos(tmp_path):
    exif = b"\xff\xe1" + struct.pack(">H", 2 + 40) + b"\xff\xd8thumbnail\xff\xd9".ljust(40, b"\0")
    photo = WHOLE["jpeg"][:2] + exif + WHOLE["jpeg"][2:]
    assert _is(tmp_path, photo) is False
    assert _is(tmp_path, photo[: len(photo) // 2]) is True


@pytest.mark.fast
def test_a_phones_second_small_picture_missing_isnt_the_photo_missing(tmp_path):
    second = WHOLE["jpeg"]
    assert _is(tmp_path, WHOLE["progressive jpeg"] + second[: len(second) // 2]) is False


@pytest.mark.fast
def test_the_file_says_what_it_is_not_its_name(tmp_path):
    jpeg = WHOLE["jpeg"]
    assert _is(tmp_path, jpeg, "IMG_1.PNG") is False
    assert _is(tmp_path, jpeg[:3000], "IMG_1.PNG") is True


@pytest.mark.fast
@pytest.mark.parametrize("data", [b"", b"hello", b"BM" + bytes(500), b"RIFF\0\0\0\0WAVE" + bytes(100),
                                  b"II+\0" + bytes(60), b"\xff\xd8 not a jpeg after all" + bytes(9000)])
def test_nothing_is_said_of_a_file_whose_kind_doesnt_say(tmp_path, data):
    assert _is(tmp_path, data) is None


@pytest.mark.fast
def test_a_directory_that_points_at_itself_ends(tmp_path):
    """Made to loop: the same directory again, and a long chain of them."""
    loop = b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", 0) + struct.pack("<I", 8) + bytes(20)
    assert _is(tmp_path, loop) is None
    chain = b"II*\0" + struct.pack("<I", 8) + b"".join(
        struct.pack("<HI", 0, 8 + 6 * (i + 1)) for i in range(5000)) + bytes(20)
    assert _is(tmp_path, chain) is None


@pytest.mark.fast
def test_no_damage_makes_it_fail(tmp_path):
    """Whatever the bytes, an answer: a scan never loses a file to this check."""
    rng = random.Random(4)
    for data in WHOLE.values():
        for _ in range(60):
            broken = bytearray(data)
            for _ in range(rng.randrange(1, 12)):
                broken[rng.randrange(min(len(broken), 400))] = rng.randrange(256)
            assert _is(tmp_path, bytes(broken)) in (True, False, None)


# ---------------------------------------------------------------------------
# A scan
# ---------------------------------------------------------------------------


def _write(lib: Lib, rel: str, data: bytes, hours: int = 2) -> None:
    path = lib.root / rel
    path.write_bytes(data)
    _set_mtime(path, _ago(HOUR * hours))


def _cut(env, lib: Lib) -> dict[str, bool | None]:
    with _db(env) as session:
        return dict(session.execute(text("SELECT rel_path, cut_off FROM assets WHERE library_id = :l"),
                                    {"l": lib.id}).all())


@pytest.mark.slow
def test_a_cut_photo_is_taken_in_and_says_so_until_its_copied_again(env, api, lib):
    whole = WHOLE["jpeg"]
    _write(lib, "whole.jpg", whole)
    _write(lib, "half.jpg", whole[: len(whole) // 2])
    stats = _scan(api, lib)
    assert stats.unreadable == []
    assert _cut(env, lib) == {"whole.jpg": False, "half.jpg": True}

    client, headers, *_ = env
    clips = {rel: c["asset_id"] for rel, c in _by_path(env, lib).items()}
    assert client.get(f"/v1/assets/{clips['half.jpg']}", headers=headers).json()["cut_off"] is True
    assert client.get(f"/v1/assets/{clips['whole.jpg']}", headers=headers).json()["cut_off"] is False

    def found(value: str) -> list[str]:
        r = client.get("/v1/query", params=[("f", f"library:{lib.id}"), ("f", f"cut_off:{value}")], headers=headers)
        assert r.status_code == 200, r.text
        return [i["rel_path"] for i in r.json()["items"]]

    assert (found("yes"), found("no")) == (["half.jpg"], ["whole.jpg"])
    facets = client.get("/v1/assets/facets", params={"f": f"library:{lib.id}"}, headers=headers).json()
    assert facets["cut_off_count"] == 1
    # Read with the scan: nothing for the producer.
    assert due(env[-1], "lumiverb.cut_off", [lib.id]) == []

    _write(lib, "half.jpg", whole, hours=1)
    _scan(api, lib)
    assert _cut(env, lib) == {"whole.jpg": False, "half.jpg": False}


@pytest.mark.slow
def test_a_public_librarys_visitor_is_told_nothing_of_it(env, api, lib):
    _write(lib, "half.jpg", WHOLE["jpeg"][: len(WHOLE["jpeg"]) // 2])
    _scan(api, lib)
    client, headers, *_ = env
    clip = _by_path(env, lib)["half.jpg"]["asset_id"]
    assert client.get(f"/v1/assets/{clip}", headers=headers).json()["cut_off"] is True
    r = client.patch(f"/v1/libraries/{lib.id}", json={"is_public": True}, headers=unasked(headers))
    assert r.status_code == 200, r.text
    r = client.get(f"/v1/assets/{clip}", params={"public_library_id": lib.id})
    assert r.status_code == 200 and r.json()["cut_off"] is False, r.text
    r = client.get("/v1/assets/facets", params={"f": f"library:{lib.id}"})
    assert r.status_code == 200 and r.json()["cut_off_count"] == 0, r.text
    for value in ("yes", "no"):
        r = client.get("/v1/query", params=[("f", f"library:{lib.id}"), ("f", f"cut_off:{value}")])
        assert r.status_code == 403, r.text


@pytest.mark.slow
def test_a_mistake_in_the_check_never_fails_a_file(env, api, lib, monkeypatch):
    def wrong(path):
        raise ZeroDivisionError("a mistake in the check")

    monkeypatch.setattr("src.processing.cut_off.is_cut_off", wrong)
    _write(lib, "photo.jpg", WHOLE["jpeg"])
    assert _scan(api, lib).unreadable == []
    assert _cut(env, lib) == {"photo.jpg": None}
    assert len(due(env[-1], "lumiverb.cut_off", [lib.id])) == 1  # the producer's to do


# ---------------------------------------------------------------------------
# Clips scanned before: the Incomplete files producer
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_producer_reads_the_clips_there_already_once(env, lib):
    from src.producers.cut_off.work import CutOff

    _put(lib, "live.heic", "old/whole.heic")
    _write(lib, "old/half.heic", WHOLE["heic"][: len(WHOLE["heic"]) // 2])
    _write(lib, "old/odd.bmp", b"BM" + bytes(500))
    for rel in ("old/whole.heic", "old/half.heic", "old/odd.bmp"):
        _ingest(env, lib, rel, "image")
    items = due(env[-1], "lumiverb.cut_off", [lib.id])
    assert len(items) == 3
    acct = FakeAccount(scheduler_client(env[4]), {lib.id: lib.root})
    assert run_job(CutOff, acct, env[4], "lumiverb.cut_off", items) is None  # every clip done
    assert acct.failures.charged == []
    assert _cut(env, lib) == {"old/whole.heic": False, "old/half.heic": True, "old/odd.bmp": None}
    assert due(env[-1], "lumiverb.cut_off", [lib.id]) == []  # the one that doesn't say isn't asked again


@pytest.mark.slow
def test_only_the_librarys_reader_says_a_file_is_cut_off(env, lib):
    _write(lib, "a.jpg", WHOLE["jpeg"])
    asset_id = _ingest(env, lib, "a.jpg", "image")
    client, headers, *_ = env
    r = client.put(f"/v1/assets/{asset_id}/cut-off", json={"cut_off": True}, headers=headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "lineage_required", r.text
    assert _cut(env, lib) == {"a.jpg": None}
