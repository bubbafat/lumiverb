"""A raw that nothing here opens has its proxy made of the JPEG its camera
wrote into it (src/processing/proxy/camera_jpeg.py, proxy_gen).

rawpy hands over a raw's own JPEG, but only from a file LibRaw can open, and
a new camera's raw, or a new compression's, is one it can't for a while (a
camera of this year's, with its compressed raw: 12 photos, each "not in a
known format" at every scan, each with a full-size JPEG in it).
Such a raw is a TIFF: its directories say where the JPEGs are. They're read
as a stranger's file is: a bounded number of them and of their tags, and
nothing taken that doesn't lie within the file. The largest JPEG that can be
used makes the proxy; a raw with none fails as it did; and a raw rawpy or
libvips reads never has its directories read.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from src.processing.proxy import camera_jpeg
from tests.test_libvips_open import dng, encoded, proxy_size

pytestmark = pytest.mark.fast

SHORT, LONG, IFD = 3, 4, 13
SUBFILE, WIDTH, HEIGHT, COMPRESSION, STRIP_START, STRIP_BYTES = 254, 256, 257, 259, 273, 279
SUB_IFDS, JPEG_START, JPEG_BYTES, ORIENTATION = 330, 513, 514, 274
SENSOR = bytes(range(256)) * 16  # what stands for the sensor's data: 4 KB no reader makes a picture of

FULL, PREVIEW, THUMBNAIL = (3000, 2000), (1616, 1080), (160, 120)


class Raw:
    """A TIFF-shaped raw put together a piece at a time, in either byte order: pictures and directories go where it
    ends so far, and the header is pointed at the first directory last."""

    def __init__(self, order: str = "<") -> None:
        self.order = order
        self.out = bytearray((b"II*\0" if order == "<" else b"MM\0*") + bytes(4))

    def add(self, data: bytes) -> int:
        at = len(self.out)
        self.out += data + bytes(len(data) % 2)
        return at

    def directory(self, entries: list[tuple[int, int, list[int]]], then: int | None = 0, count: int | None = None,
                  ) -> int:
        """A directory of `entries` (tag, type, values), followed by the place of the next one, `then` (None: by
        nothing at all). `count`: the number of entries it says it has, when that's a lie."""
        at = len(self.out)
        extra_at = at + 2 + 12 * len(entries) + 4
        body, extra = struct.pack(self.order + "H", len(entries) if count is None else count), b""
        for tag, kind, values in sorted(entries):
            raw = struct.pack(self.order + {SHORT: "H", LONG: "I", IFD: "I"}[kind] * len(values), *values)
            if len(raw) <= 4:
                field = raw.ljust(4, b"\0")
            else:
                field = struct.pack(self.order + "I", extra_at + len(extra))
                extra += raw
            body += struct.pack(self.order + "HHI", tag, kind, len(values)) + field
        self.out += body + (b"" if then is None else struct.pack(self.order + "I", then) + extra)
        self.out += bytes(len(self.out) % 2)
        return at

    def starting_at(self, first: int) -> bytes:
        self.out[4:8] = struct.pack(self.order + "I", first)
        return bytes(self.out)


def camera_raw(order: str = "<", *, full: bytes | None = None, preview: bytes | None = None,
               turned: int | None = None) -> bytes:
    """A raw laid out as the camera's are: a preview in the first directory, whose SubIFD is the sensor's data in a
    compression no reader here knows; a thumbnail in the second; the full-size JPEG in the third. `turned`: which
    way up the camera was held, as the first directory says it for the whole file (an EXIF orientation)."""
    raw = Raw(order)
    sensor_at = raw.add(SENSOR)
    thumbnail = encoded("JPEG", THUMBNAIL)
    preview = encoded("JPEG", PREVIEW) if preview is None else preview
    full = encoded("JPEG", FULL) if full is None else full
    thumbnail_at, preview_at, full_at = raw.add(thumbnail), raw.add(preview), raw.add(full)
    sensor = raw.directory([(SUBFILE, LONG, [0]), (WIDTH, LONG, [FULL[0] + 32]), (HEIGHT, LONG, [FULL[1] + 16]),
                            (COMPRESSION, SHORT, [32766]), (STRIP_START, LONG, [sensor_at]),
                            (STRIP_BYTES, LONG, [len(SENSOR)])])
    third = raw.directory([(SUBFILE, LONG, [1]), (WIDTH, LONG, [FULL[0]]), (HEIGHT, LONG, [FULL[1]]),
                           (COMPRESSION, SHORT, [7]), (JPEG_START, LONG, [full_at]), (JPEG_BYTES, LONG, [len(full)])])
    second = raw.directory([(SUBFILE, LONG, [1]), (COMPRESSION, SHORT, [6]), (JPEG_START, LONG, [thumbnail_at]),
                            (JPEG_BYTES, LONG, [len(thumbnail)])], then=third)
    first = raw.directory([(SUBFILE, LONG, [1]), (COMPRESSION, SHORT, [6]), (JPEG_START, LONG, [preview_at]),
                           (JPEG_BYTES, LONG, [len(preview)]), (SUB_IFDS, IFD, [sensor]),
                           *([(ORIENTATION, SHORT, [turned])] if turned is not None else [])], then=second)
    return raw.starting_at(first)


def found(tmp_path: Path, content: bytes) -> list[tuple[int, int]]:
    source = tmp_path / "found.arw"
    source.write_bytes(content)
    with open(source, "rb") as file:
        return camera_jpeg.find(file)


# ---------------------------------------------------------------------------
# The proxy of a raw nothing here opens


@pytest.mark.parametrize("order", ["<", ">"])
def test_a_raw_nothing_here_opens_has_its_proxy_made_of_the_cameras_largest_jpeg(tmp_path, order):
    import rawpy

    from src.processing.libvips import open_file, pyvips
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00001.ARW"
    source.write_bytes(camera_raw(order))
    with pytest.raises(rawpy.LibRawError):
        rawpy.imread(str(source))
    with pytest.raises(pyvips.Error):
        open_file(source)

    proxy, w, h = proxy_gen.generate_proxy_bytes(source)

    assert (w, h) == FULL, "the full-size JPEG's: the picture there is of it"
    assert proxy_size(proxy) == (2048, 1365), "made the proxy's size"


def test_it_is_made_in_a_photos_own_process_as_every_proxy_is(tmp_path):
    from src.processing.proxy.photo_process import PhotoProcesses

    source = tmp_path / "DSC00002.ARW"
    source.write_bytes(camera_raw())

    with PhotoProcesses(1) as photos:
        proxy, w, h = photos.preview(source)

    assert (w, h) == FULL and proxy_size(proxy) == (2048, 1365)


def test_a_damaged_jpeg_is_passed_over_for_the_next_largest(tmp_path):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00003.ARW"
    source.write_bytes(camera_raw(full=b"\xff\xd8\xff\xe0" + SENSOR * 40))  # starts as a JPEG, and is none

    proxy, w, h = proxy_gen.generate_proxy_bytes(source)

    assert (w, h) == PREVIEW and proxy_size(proxy) == PREVIEW, "the preview, and no larger than it is"


def test_a_jpeg_longer_than_is_held_in_memory_is_passed_over_for_the_next_largest(tmp_path, monkeypatch):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00004.ARW"
    source.write_bytes(camera_raw())
    monkeypatch.setattr(proxy_gen, "CAMERA_JPEG_MAX_BYTES", len(encoded("JPEG", PREVIEW)))  # the preview's, just

    proxy, w, h = proxy_gen.generate_proxy_bytes(source)

    assert (w, h) == PREVIEW and proxy_size(proxy) == PREVIEW


def test_a_jpeg_over_max_pixels_is_passed_over_for_the_next_largest(tmp_path, monkeypatch):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00005.ARW"
    source.write_bytes(camera_raw())
    monkeypatch.setattr(proxy_gen, "MAX_PIXELS", 2_000_000)  # the preview's 1.7 MP fits; the full size's 6 MP doesn't

    proxy, w, h = proxy_gen.generate_proxy_bytes(source)

    assert (w, h) == PREVIEW and proxy_size(proxy) == PREVIEW


def test_a_raw_with_no_jpeg_in_it_fails_as_it_did(tmp_path):
    from src.processing.libvips import open_file, pyvips
    from src.processing.proxy import proxy_gen

    raw = Raw()
    sensor_at = raw.add(SENSOR)
    source = tmp_path / "DSC00006.ARW"
    source.write_bytes(raw.starting_at(raw.directory([
        (WIDTH, LONG, [64]), (HEIGHT, LONG, [32]), (COMPRESSION, SHORT, [32766]), (STRIP_START, LONG, [sensor_at]),
        (STRIP_BYTES, LONG, [len(SENSOR)])])))
    with pytest.raises(pyvips.Error) as as_libvips_says:
        open_file(source)

    with pytest.raises(pyvips.Error) as said:
        proxy_gen.generate_proxy_bytes(source)

    assert str(said.value) == str(as_libvips_says.value)


def test_a_raw_that_cant_be_read_for_its_jpeg_after_all_fails_as_its_readers_said(tmp_path, monkeypatch):
    from src.processing.libvips import pyvips
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00007.ARW"
    source.write_bytes(camera_raw())

    def gone(file):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(camera_jpeg, "find", gone)

    with pytest.raises(pyvips.Error):
        proxy_gen.generate_proxy_bytes(source)


def test_a_raw_rawpy_or_libvips_reads_never_has_its_directories_read(tmp_path, monkeypatch):
    from src.processing.proxy import proxy_gen

    monkeypatch.setattr(camera_jpeg, "find", lambda file: pytest.fail("its directories were read"))
    readable = {"demosaiced.dng": dng((640, 480)), "its_preview.dng": dng((640, 480), preview=(2100, 1400)),
                "a_tiff.dng": encoded("TIFF")}
    for name, content in readable.items():
        (tmp_path / name).write_bytes(content)

        proxy_gen.generate_proxy_bytes(tmp_path / name)


@pytest.mark.parametrize(("content", "size"), [
    (dng((640, 480), preview=(200, 100)), "640×480"),  # measured by rawpy
    (encoded("TIFF"), "1,200×900"),  # a DNG rawpy can't read, measured by libvips
], ids=["by rawpy", "by libvips"])
def test_a_raw_over_max_pixels_is_still_refused_not_shown_by_a_jpeg_in_it(tmp_path, monkeypatch, content, size):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "IMG_0006.dng"
    source.write_bytes(content)
    monkeypatch.setattr(proxy_gen, "MAX_PIXELS", 100_000)
    monkeypatch.setattr(camera_jpeg, "find", lambda file: pytest.fail("its directories were read"))

    with pytest.raises(proxy_gen.TooLarge, match=size):
        proxy_gen.generate_proxy_bytes(source)


# ---------------------------------------------------------------------------
# Where the JPEGs are, whichever way a raw names them


@pytest.mark.parametrize("order", ["<", ">"])
def test_jpegs_are_found_largest_first_named_by_tags_or_as_a_jpeg_directorys_strip(tmp_path, order):
    raw = Raw(order)
    small, middle, large = encoded("JPEG", (40, 30)), encoded("JPEG", (400, 300)), encoded("JPEG", (1200, 900))
    sensor_at, small_at, middle_at, large_at = raw.add(SENSOR), raw.add(small), raw.add(middle), raw.add(large)
    sensor = raw.directory([(COMPRESSION, SHORT, [1]), (STRIP_START, LONG, [sensor_at]),
                            (STRIP_BYTES, LONG, [len(SENSOR)])])
    in_a_sub_ifd = raw.directory([(JPEG_START, LONG, [large_at]), (JPEG_BYTES, LONG, [len(large)])])
    second = raw.directory([(COMPRESSION, SHORT, [6]), (JPEG_START, LONG, [small_at]),
                            (JPEG_BYTES, LONG, [len(small)])])
    first = raw.directory([(COMPRESSION, SHORT, [7]), (STRIP_START, LONG, [middle_at]),  # as Canon and DNG have it
                           (STRIP_BYTES, SHORT if len(middle) < 65536 else LONG, [len(middle)]),
                           (SUB_IFDS, LONG, [sensor, in_a_sub_ifd])], then=second)

    assert found(tmp_path, raw.starting_at(first)) == [
        (large_at, len(large)), (middle_at, len(middle)), (small_at, len(small))]


def test_the_three_largest_are_returned_and_each_once(tmp_path):
    raw = Raw()
    jpegs = [encoded("JPEG", (100 * n, 60 * n)) for n in (1, 2, 3, 4, 5)]
    places = [raw.add(jpeg) for jpeg in jpegs]
    then = 0
    for at, jpeg in zip(places, jpegs, strict=True):  # each named both ways, as one directory may
        then = raw.directory([(COMPRESSION, SHORT, [7]), (STRIP_START, LONG, [at]), (STRIP_BYTES, LONG, [len(jpeg)]),
                              (JPEG_START, LONG, [at]), (JPEG_BYTES, LONG, [len(jpeg)])], then=then)

    assert [len(jpeg) for jpeg in jpegs] == sorted(len(jpeg) for jpeg in jpegs), "the larger the picture, the longer"

    assert found(tmp_path, raw.starting_at(then)) == [(places[n], len(jpegs[n])) for n in (4, 3, 2)]


# ---------------------------------------------------------------------------
# A stranger's file


def test_a_chain_of_directories_that_comes_back_on_itself_ends(tmp_path):
    raw = Raw()
    jpeg = encoded("JPEG", (40, 30))
    jpeg_at = raw.add(jpeg)
    itself = len(raw.out)
    first = raw.directory([(JPEG_START, LONG, [jpeg_at]), (JPEG_BYTES, LONG, [len(jpeg)]),
                           (SUB_IFDS, LONG, [itself, itself])], then=itself)  # its next, and both its SubIFDs
    assert first == itself

    assert found(tmp_path, raw.starting_at(first)) == [(jpeg_at, len(jpeg))]


def test_a_place_outside_the_file_or_where_no_jpeg_starts_is_left_out(tmp_path):
    raw = Raw()
    jpeg = encoded("JPEG", (40, 30))
    jpeg_at, sensor_at = raw.add(jpeg), raw.add(SENSOR)
    then = 0
    for start, length in [(jpeg_at, len(jpeg)),  # the one that's there
                          (jpeg_at, 2**31), (jpeg_at, 2**32 - 1),  # longer than the file
                          (2**32 - 8, 64), (10**9, 64),  # starting past its end
                          (jpeg_at, 0),  # of no length
                          (sensor_at, len(SENSOR)), (0, 8)]:  # where no JPEG starts
        then = raw.directory([(JPEG_START, LONG, [start]), (JPEG_BYTES, LONG, [length])], then=then)

    assert found(tmp_path, raw.starting_at(then)) == [(jpeg_at, len(jpeg))]


def test_a_jpeg_running_to_the_files_last_byte_is_found_and_one_byte_further_isnt(tmp_path):
    raw = Raw()
    jpeg = encoded("JPEG", (40, 30))
    first = raw.directory([(JPEG_START, LONG, [0]), (JPEG_BYTES, LONG, [len(jpeg)])])
    content = bytearray(raw.starting_at(first))
    jpeg_at = len(content)
    content[first + 2 + 8:first + 2 + 12] = struct.pack("<I", jpeg_at)  # JPEG_START's value
    content += jpeg

    assert found(tmp_path, bytes(content)) == [(jpeg_at, len(jpeg))]
    assert found(tmp_path, bytes(content[:-1])) == []


def test_a_directory_that_doesnt_lie_within_the_file_is_read_as_none(tmp_path):
    raw = Raw()
    jpeg = encoded("JPEG", (40, 30))
    jpeg_at = raw.add(jpeg)
    cut_short = raw.directory([(JPEG_START, LONG, [jpeg_at]), (JPEG_BYTES, LONG, [len(jpeg)])], then=None, count=200)

    assert found(tmp_path, raw.starting_at(cut_short)) == [], "200 tags, it says, where the file has two"
    assert found(tmp_path, raw.starting_at(len(raw.out))) == [], "a first directory at the file's very end"
    assert found(tmp_path, raw.starting_at(2**32 - 1)) == [], "and one far past it"


def test_the_last_directory_need_not_be_followed_by_anything(tmp_path):
    raw = Raw()
    jpeg = encoded("JPEG", (40, 30))
    jpeg_at = raw.add(jpeg)
    last = raw.directory([(JPEG_START, LONG, [jpeg_at]), (JPEG_BYTES, LONG, [len(jpeg)])], then=None)

    assert found(tmp_path, raw.starting_at(last)) == [(jpeg_at, len(jpeg))]


def test_no_more_directories_are_read_than_ifds_nor_more_tags_of_one_than_entries(tmp_path, monkeypatch):
    raw = Raw()
    jpegs = [encoded("JPEG", (40 * n, 30 * n)) for n in (1, 2, 3)]
    places = [raw.add(jpeg) for jpeg in jpegs]
    padding = [(tag, SHORT, [0]) for tag in range(300, 308)]  # eight tags before the two that name the JPEG
    fifth = raw.directory([(JPEG_START, LONG, [places[2]]), (JPEG_BYTES, LONG, [len(jpegs[2])])])
    then = fifth
    for _ in range(2):
        then = raw.directory([(SUBFILE, LONG, [1])], then=then)
    second = raw.directory(padding + [(JPEG_START, LONG, [places[1]]), (JPEG_BYTES, LONG, [len(jpegs[1])])], then=then)
    first = raw.directory([(JPEG_START, LONG, [places[0]]), (JPEG_BYTES, LONG, [len(jpegs[0])])], then=second)
    content = raw.starting_at(first)
    assert found(tmp_path, content) == [(places[n], len(jpegs[n])) for n in (2, 1, 0)]

    monkeypatch.setattr(camera_jpeg, "IFDS", 4)
    assert found(tmp_path, content) == [(places[n], len(jpegs[n])) for n in (1, 0)], "the fifth directory isn't read"

    monkeypatch.setattr(camera_jpeg, "IFDS", 32)
    monkeypatch.setattr(camera_jpeg, "ENTRIES", 8)
    assert found(tmp_path, content) == [(places[n], len(jpegs[n])) for n in (2, 0)], (
        "the second's ninth and tenth tags aren't read, and the directory after it still is")


def test_little_is_read_of_a_file_that_says_it_is_all_directories(tmp_path):
    """40 directories of 65,535 tags, each followed by the next: read whole, 31 MB on a file's say-so."""
    directory = 2 + 12 * 0xFFFF + 4
    source = tmp_path / "all_directories.arw"
    with open(source, "wb") as out:  # the tags themselves: nothing (a hole in the file)
        out.write(b"II*\0" + struct.pack("<I", 8))
        for at in range(8, 8 + 40 * directory, directory):
            out.seek(at)
            out.write(struct.pack("<H", 0xFFFF))
            out.seek(at + directory - 4)
            out.write(struct.pack("<I", at + directory))

    class Counted:
        def __init__(self, file) -> None:
            self.file, self.asked_for = file, 0

        def fileno(self) -> int:
            return self.file.fileno()

        def seek(self, at: int) -> int:
            return self.file.seek(at)

        def read(self, count: int) -> bytes:
            self.asked_for += count
            return self.file.read(count)

    with open(source, "rb") as file:
        counted = Counted(file)
        assert camera_jpeg.find(counted) == []

    assert counted.asked_for == 8 + camera_jpeg.IFDS * (2 + 12 * camera_jpeg.ENTRIES + 4), "under 200 KB"


@pytest.mark.parametrize("content", [
    b"", b"II", b"II*\0", b"II*\0\x08\0\0", b"II*\0\x08\0\0\0", b"II*\0\x08\0\0\0\x01",
    b"II+\0\x08\0\0\0\0\0\0\0\x10\0\0\0\0\0\0\0",  # BigTIFF: no camera writes one
    b"IIU\0\x18\0\0\0", b"FUJIFILMCCD-RAW 0201",  # raws that aren't TIFFs
], ids=repr)
def test_a_file_that_is_no_tiff_or_ends_in_its_header_has_none(tmp_path, content):
    assert found(tmp_path, content) == []


def test_a_jpeg_named_raw_has_none_and_is_no_tiff(tmp_path):
    assert found(tmp_path, encoded("JPEG")) == []
