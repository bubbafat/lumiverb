"""A raw's proxy has the colours its camera meant.

A raw holds what the sensor counted, which is green all over until it's
balanced for the light and turned into colours with the camera's matrix.
LibRaw develops with daylight's balance unless told otherwise, and for a
camera newer than its table it has no matrix and no daylight balance at all:
every photo of such a camera came out green. Here: a raw is developed with
the white balance its camera recorded; one that records none as it was
(daylight's), or by its own average when its camera isn't known; and a raw of
a camera that isn't known is shown by the JPEG the camera put in it, when
that's at least half the proxy's size, rather than developed without colours.
"""
from __future__ import annotations

import io
import struct

import numpy as np
import pytest
from PIL import Image

from tests.test_libvips_open import encoded, proxy_size

pytestmark = pytest.mark.fast

BYTE, SHORT, LONG, RATIONAL, SRATIONAL = 1, 3, 4, 5, 10
_CODE = {BYTE: "B", SHORT: "H", LONG: "I", RATIONAL: "I", SRATIONAL: "i"}

SENSOR = (640, 480)
# What the sensor counts of a grey card: green most, as every sensor does.
COUNTED = (8000, 20000, 12000)
# The same, as a DNG says it (AsShotNeutral): what grey looked like in this light.
NEUTRAL = (0.4, 1.0, 0.6)
# A camera whose colours are sRGB's (ColorMatrix1, XYZ to camera): the matrix LibRaw has for a camera it knows.
MATRIX = (3.2406, -1.5372, -0.4986, -0.9689, 1.8758, 0.0415, 0.0557, -0.2040, 1.0570)
THUMBNAIL = (320, 240)  # too small to show a photo by, whatever the camera


def _ifd(at: int, entries: list[tuple[int, int, list[int]]]) -> bytes:
    """A TIFF directory at offset `at`, the values that don't fit in an entry right after it."""
    extra_at = at + 2 + 12 * len(entries) + 4
    body, extra = struct.pack("<H", len(entries)), b""
    for tag, typ, values in sorted(entries):
        raw = struct.pack("<" + _CODE[typ] * len(values), *values)
        count = len(values) // 2 if typ in (RATIONAL, SRATIONAL) else len(values)
        if len(raw) <= 4:
            field = raw.ljust(4, b"\0")
        else:
            field = struct.pack("<I", extra_at + len(extra))
            extra += raw + b"\0" * (len(raw) % 2)
        body += struct.pack("<HHI", tag, typ, count) + field
    return body + struct.pack("<I", 0) + extra


def _ratios(values: tuple[float, ...]) -> list[int]:
    return [n for v in values for n in (round(v * 10000), 10000)]


def raw_of_a_grey_card(*, balance: bool, matrix: bool, jpeg: tuple[int, int] = THUMBNAIL,
                       picture: bytes | None = None, turned: int | None = None) -> bytes:
    """A DNG of a grey card, darker to lighter across it: an RGGB mosaic of what the sensor counted, the JPEG its
    camera put first (tests.test_libvips_open's picture, red and blue, or `picture`, a JPEG of size `jpeg`), and,
    as asked, the white balance of the shot, the camera's colour matrix, and which way up the camera was held
    (`turned`, an EXIF orientation)."""
    w, h = SENSOR
    r, g, b = COUNTED
    ramp = np.linspace(0.1, 1.0, w)
    mosaic = np.empty((h, w), dtype="<u2")
    mosaic[0::2, 0::2], mosaic[0::2, 1::2] = (r * ramp)[0::2], (g * ramp)[1::2]
    mosaic[1::2, 0::2], mosaic[1::2, 1::2] = (g * ramp)[0::2], (b * ramp)[1::2]

    out = bytearray(b"II*\0\0\0\0\0")
    jpeg_at, picture = len(out), picture or encoded("JPEG", jpeg)
    out += picture + b"\0" * (len(picture) % 2)
    cfa_at, cfa = len(out), mosaic.tobytes()
    out += cfa
    raw_at = len(out)
    out += _ifd(raw_at, [
        (254, LONG, [0]), (256, LONG, [w]), (257, LONG, [h]), (258, SHORT, [16]), (259, SHORT, [1]),
        (262, SHORT, [32803]), (273, LONG, [cfa_at]), (277, SHORT, [1]), (278, LONG, [h]),
        (279, LONG, [len(cfa)]), (33421, SHORT, [2, 2]), (33422, BYTE, [0, 1, 1, 2]), (50717, LONG, [65535]),
    ])
    out += b"\0" * (len(out) % 2)
    first = [(254, LONG, [1]), (256, LONG, [jpeg[0]]), (257, LONG, [jpeg[1]]), (258, SHORT, [8, 8, 8]),
             (259, SHORT, [7]), (262, SHORT, [6]), (273, LONG, [jpeg_at]), (277, SHORT, [3]),
             (278, LONG, [jpeg[1]]), (279, LONG, [len(picture)]),
             (330, LONG, [raw_at]), (50706, BYTE, [1, 4, 0, 0])]  # SubIFDs, DNGVersion
    if turned:
        first.append((274, SHORT, [turned]))  # Orientation
    if balance:
        first.append((50728, RATIONAL, _ratios(NEUTRAL)))  # AsShotNeutral
    if matrix:
        first += [(50721, SRATIONAL, _ratios(MATRIX)), (50778, SHORT, [21])]  # ColorMatrix1, under D65
    first_at = len(out)
    out += _ifd(first_at, first)
    out[4:8] = struct.pack("<I", first_at)
    return bytes(out)


def colours(proxy: bytes) -> tuple[float, float, float]:
    """A proxy's red, green and blue, averaged over it."""
    r, g, b = np.asarray(Image.open(io.BytesIO(proxy)).convert("RGB")).reshape(-1, 3).mean(axis=0)
    return float(r), float(g), float(b)


def is_grey(proxy: bytes) -> bool:
    r, g, b = colours(proxy)
    return abs(r - g) < 6 and abs(b - g) < 6


def is_green(proxy: bytes) -> bool:
    """As the sensor counted it: green well over red and blue."""
    r, g, b = colours(proxy)
    return g > 1.4 * r and g > 1.2 * b


def developed(proxy: bytes) -> bool:
    """Made from the sensor's picture, not the JPEG beside it."""
    return proxy_size(proxy) == SENSOR


def _proxy(tmp_path, content: bytes, name: str = "P1000001.dng") -> bytes:
    from src.processing.proxy import proxy_gen

    source = tmp_path / name
    source.write_bytes(content)
    proxy, w, h = proxy_gen.generate_proxy_bytes(source)
    assert (w, h) == SENSOR, "the sensor's size, however the proxy was made"
    return proxy


# ---------------------------------------------------------------------------
# What these tests stand on


@pytest.mark.parametrize("balance", [True, False])
@pytest.mark.parametrize("matrix", [True, False])
def test_libraw_develops_every_one_of_these_green_when_left_to_itself(tmp_path, balance, matrix):
    """Daylight's balance, LibRaw's own choice, takes no notice of the shot's: a grey card comes out green. And a
    camera's colours are known to it by a matrix, which a raw of a camera newer than its table doesn't have."""
    import rawpy

    source = tmp_path / "P1000000.dng"
    source.write_bytes(raw_of_a_grey_card(balance=balance, matrix=matrix))

    with rawpy.imread(str(source)) as raw:
        known = bool(np.any(raw.rgb_xyz_matrix) or np.any(raw.color_matrix))
        recorded = raw.camera_whitebalance[0] > 0 and raw.camera_whitebalance[2] > 0
        r, g, b = raw.postprocess().reshape(-1, 3).mean(axis=0)

    assert (known, recorded) == (matrix, balance)
    assert g > 1.4 * r and g > 1.2 * b


# ---------------------------------------------------------------------------
# Developed with the white balance of the shot


@pytest.mark.parametrize("matrix", [True, False], ids=["a camera LibRaw knows", "a camera it doesn't"])
def test_a_raw_is_developed_with_the_white_balance_its_camera_recorded(tmp_path, matrix):
    proxy = _proxy(tmp_path, raw_of_a_grey_card(balance=True, matrix=matrix))

    assert developed(proxy)
    assert is_grey(proxy), colours(proxy)


def test_a_raw_recording_no_white_balance_is_developed_with_daylights_as_it_was(tmp_path):
    """Nothing in it says what grey looked like, and its camera's daylight is known: LibRaw's choice stands, not
    a guess from the picture (LibRaw's own fallback where it is asked for a camera's balance and finds none)."""
    proxy = _proxy(tmp_path, raw_of_a_grey_card(balance=False, matrix=True))

    assert developed(proxy)
    assert is_green(proxy), colours(proxy)


def test_a_raw_with_no_white_balance_from_a_camera_not_known_takes_its_own_average_for_grey(tmp_path):
    """There's no daylight balance for it either (1, 1, 1: the sensor's green), so the picture's average is grey."""
    proxy = _proxy(tmp_path, raw_of_a_grey_card(balance=False, matrix=False))

    assert developed(proxy)
    assert is_grey(proxy), colours(proxy)


def test_it_is_developed_so_in_a_photos_own_process_as_every_proxy_is(tmp_path):
    from src.processing.proxy.photo_process import PhotoProcesses

    source = tmp_path / "P1000002.dng"
    source.write_bytes(raw_of_a_grey_card(balance=True, matrix=True))

    with PhotoProcesses(1) as photos:
        proxy, w, h = photos.preview(source)

    assert (w, h) == SENSOR and developed(proxy)
    assert is_grey(proxy), colours(proxy)


# ---------------------------------------------------------------------------
# The camera's own JPEG, for a camera whose colours aren't known


def test_a_camera_not_known_is_shown_by_its_own_jpeg_though_smaller_than_the_proxy(tmp_path):
    """A new camera's 1920-pixel JPEG has its colours; what's developed here without its matrix is flat at best."""
    proxy = _proxy(tmp_path, raw_of_a_grey_card(balance=True, matrix=False, jpeg=(1920, 1080)))

    assert proxy_size(proxy) == (1920, 1080), "the camera's JPEG, at its own size"
    r, _, b = colours(proxy)
    assert r > b + 20, "its picture (red, mostly), not the grey card"


def test_a_camera_libraw_knows_is_developed_when_its_jpeg_is_smaller_than_the_proxy(tmp_path):
    """As before: its colours are right developed, and the proxy is as large as its sensor allows."""
    proxy = _proxy(tmp_path, raw_of_a_grey_card(balance=True, matrix=True, jpeg=(1920, 1080)))

    assert developed(proxy)
    assert is_grey(proxy), colours(proxy)


@pytest.mark.parametrize("jpeg, from_the_jpeg", [((1024, 768), True), ((1022, 766), False)],
                         ids=["half the proxy's size", "under half"])
def test_a_camera_not_known_is_shown_by_its_jpeg_from_half_the_proxys_size(tmp_path, jpeg, from_the_jpeg):
    """Under that it's a thumbnail: the raw developed with its white balance shows more."""
    proxy = _proxy(tmp_path, raw_of_a_grey_card(balance=True, matrix=False, jpeg=jpeg))

    assert proxy_size(proxy) == (jpeg if from_the_jpeg else SENSOR)


def test_half_the_proxys_size_is_of_the_size_asked_for(tmp_path):
    from src.processing.proxy import proxy_gen

    source = tmp_path / "P1000003.dng"
    source.write_bytes(raw_of_a_grey_card(balance=True, matrix=False, jpeg=(600, 400)))

    small, _, _ = proxy_gen.generate_proxy_bytes(source, max_long_edge=1000)
    usual, _, _ = proxy_gen.generate_proxy_bytes(source)

    assert proxy_size(small) == (600, 400), "600 is over half of 1,000"
    assert proxy_size(usual) == SENSOR, "and under half of 2,048"


def test_a_jpeg_as_large_as_the_proxy_is_used_whatever_the_camera(tmp_path):
    for matrix in (True, False):
        proxy = _proxy(tmp_path, raw_of_a_grey_card(balance=True, matrix=matrix, jpeg=(2100, 1400)))

        assert proxy_size(proxy) == (2048, 1365)
