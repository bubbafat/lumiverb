"""A raw shown by its camera's JPEG is the way up it was taken.

The JPEG a camera puts in its raw is stored as the sensor was held, and the
raw says which way up that was. A proxy made of that JPEG was made as stored:
every photo taken upright was shown on its side, where a developed raw, and
every JPEG and HEIC, was shown as taken. Here: the proxy is turned by what
rawpy says of the raw (it writes that into the JPEG it hands over), and, for
a raw nothing opens, by the JPEG's own orientation or else the raw's first
directory's; and the width and height returned stay the stored ones, as for
every other photo.
"""
from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image, ImageOps

from src.processing.proxy import camera_jpeg
from tests.test_libvips_open import proxy_size
from tests.test_raw_camera_jpeg import FULL, Raw, camera_raw
from tests.test_raw_colours import SENSOR, raw_of_a_grey_card

pytestmark = pytest.mark.fast

LARGE = (2100, 1400)  # a camera's JPEG over the proxy's size
EVERY_WAY = range(1, 9)  # the EXIF orientations: 1 as stored, 3 upside down, 6 and 8 on a side, the rest mirrored


def marked(size: tuple[int, int], says: int | None = None) -> bytes:
    """A JPEG no turn or mirror of which looks like another: a colour to each quarter (green and red on top, blue
    and yellow below). `says`: its own EXIF orientation."""
    w, h = size
    img = Image.new("RGB", size, (220, 200, 40))
    img.paste((30, 180, 60), (0, 0, w // 2, h // 2))
    img.paste((200, 60, 40), (w // 2, 0, w, h // 2))
    img.paste((20, 120, 220), (0, h // 2, w // 2, h))
    buf = io.BytesIO()
    if says is None:
        img.save(buf, "JPEG")
    else:
        exif = Image.Exif()
        exif[0x0112] = says
        img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def _small(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("RGB").resize((12, 12)), dtype=float)


def as_taken(size: tuple[int, int], way: int) -> Image.Image:
    """The marked picture of this size the way up `way` says: what the proxy is to show."""
    return ImageOps.exif_transpose(Image.open(io.BytesIO(marked(size, way))))


def shows(proxy: bytes, want: Image.Image) -> bool:
    img = Image.open(io.BytesIO(proxy))
    upright = (img.width > img.height) == (want.width > want.height)
    return upright and float(np.abs(_small(img) - _small(want)).mean()) < 12


def test_no_way_up_looks_like_another():
    """What every test below stands on: a proxy turned wrongly, or not at all, isn't taken for the right one."""
    stored = marked(LARGE)
    for way in EVERY_WAY:
        for other in EVERY_WAY:
            assert shows(_jpeg(as_taken(LARGE, way)), as_taken(LARGE, other)) == (way == other)
    assert shows(stored, as_taken(LARGE, 1))


def _jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# The JPEG rawpy hands over


@pytest.mark.parametrize("way", EVERY_WAY)
def test_a_raws_own_jpeg_makes_its_proxy_the_way_up_the_raw_says(tmp_path, way):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00001.dng"
    source.write_bytes(raw_of_a_grey_card(balance=True, matrix=True, jpeg=LARGE, picture=marked(LARGE), turned=way))

    proxy, w, h = proxy_gen.generate_proxy_bytes(source)

    assert shows(proxy, as_taken(LARGE, way))
    assert max(proxy_size(proxy)) == 2048, "the proxy's size, whichever edge is the long one"
    assert (w, h) == SENSOR, "as stored, like every photo's"


def test_a_new_cameras_smaller_jpeg_is_turned_too(tmp_path):
    """A camera LibRaw has no colours for, held upright: its 1920-pixel JPEG, 1,080 wide as shown."""
    from src.processing.proxy import proxy_gen

    size = (1920, 1080)
    source = tmp_path / "P1000001.dng"
    source.write_bytes(raw_of_a_grey_card(balance=True, matrix=False, jpeg=size, picture=marked(size), turned=8))

    proxy, _, _ = proxy_gen.generate_proxy_bytes(source)

    assert proxy_size(proxy) == (1080, 1920) and shows(proxy, as_taken(size, 8))


def test_it_is_turned_in_a_photos_own_process_as_every_proxy_is_made(tmp_path):
    from src.processing.proxy.photo_process import PhotoProcesses

    source = tmp_path / "DSC00002.dng"
    source.write_bytes(raw_of_a_grey_card(balance=True, matrix=True, jpeg=LARGE, picture=marked(LARGE), turned=6))

    with PhotoProcesses(1) as photos:
        proxy, w, h = photos.preview(source)

    assert shows(proxy, as_taken(LARGE, 6)) and (w, h) == SENSOR


def test_a_developed_raw_is_the_way_up_it_was_taken_as_it_always_was(tmp_path):
    """LibRaw turns what it develops: the two ways a raw's proxy is made now agree."""
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00003.dng"
    source.write_bytes(raw_of_a_grey_card(balance=True, matrix=True, turned=8))

    proxy, w, h = proxy_gen.generate_proxy_bytes(source)

    assert proxy_size(proxy) == (SENSOR[1], SENSOR[0]) and (w, h) == SENSOR


# ---------------------------------------------------------------------------
# The JPEG of a raw nothing opens (camera_jpeg)


@pytest.mark.parametrize("way", EVERY_WAY)
def test_a_raw_nothing_opens_is_turned_by_what_its_first_directory_says(tmp_path, way):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00004.ARW"
    source.write_bytes(camera_raw(full=marked(FULL), turned=way))

    proxy, w, h = proxy_gen.generate_proxy_bytes(source)

    assert shows(proxy, as_taken(FULL, way))
    assert (w, h) == FULL, "the JPEG's, as stored"


@pytest.mark.parametrize("raw_says", [None, 1, 8], ids=["its raw says nothing", "its raw says as stored", "its raw says otherwise"])
def test_a_jpeg_that_says_which_way_up_it_is_is_believed(tmp_path, raw_says):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00005.ARW"
    source.write_bytes(camera_raw(full=marked(FULL, 6), turned=raw_says))

    proxy, _, _ = proxy_gen.generate_proxy_bytes(source)

    assert shows(proxy, as_taken(FULL, 6))


def test_a_raw_that_says_nothing_of_it_is_shown_as_stored(tmp_path):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "DSC00006.ARW"
    source.write_bytes(camera_raw(full=marked(FULL)))

    proxy, _, _ = proxy_gen.generate_proxy_bytes(source)

    assert shows(proxy, as_taken(FULL, 1))


# ---------------------------------------------------------------------------
# What a raw's first directory says


def says(tmp_path, content: bytes) -> int:
    source = tmp_path / "says.arw"
    source.write_bytes(content)
    with open(source, "rb") as file:
        return camera_jpeg.orientation(file)


@pytest.mark.parametrize("order", ["<", ">"])
@pytest.mark.parametrize("way", EVERY_WAY)
def test_the_first_directorys_orientation_is_read_in_either_byte_order(tmp_path, order, way):
    assert says(tmp_path, camera_raw(order, turned=way)) == way


@pytest.mark.parametrize("content", [
    camera_raw(),  # no orientation
    camera_raw(turned=0), camera_raw(turned=9), camera_raw(turned=65535),  # none that EXIF has
    b"", b"II*\0", b"\xff\xd8\xff\xe0" + bytes(64),  # no TIFF
    Raw().starting_at(10_000),  # its first directory outside the file
], ids=["none", "0", "9", "65535", "empty", "a header cut short", "a JPEG", "a directory outside the file"])
def test_a_file_that_says_no_way_up_is_as_stored(tmp_path, content):
    assert says(tmp_path, content) == 1


def test_only_the_first_directory_is_asked(tmp_path):
    """Its orientation is the whole file's: a later directory's isn't read for it."""
    raw = Raw()
    second = raw.directory([(274, 3, [6])])
    first = raw.directory([(254, 4, [1])], then=second)

    assert says(tmp_path, raw.starting_at(first)) == 1
