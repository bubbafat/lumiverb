"""Proxy image generation from source files.

The one place an original photo is decoded, for a scan and only in a process
of its own (photo_process.py: a file that crashes these libraries takes its
process with it). Supports RAW (via rawpy + embedded thumbnail optimisation;
a raw LibRaw can't open yet, by the JPEG its camera wrote into it,
camera_jpeg.py), TIFF, BMP (via Pillow) and standard image formats via pyvips,
which opens a file by its exact name with its trusted loaders only
(src/processing/libvips.py).
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PIL import Image as PILImage

from src.processing.libvips import open_file, pyvips, thumbnail_file
from src.processing.proxy import camera_jpeg

logger = logging.getLogger(__name__)

PROXY_LONG_EDGE = 2048
PROXY_JPEG_QUALITY = 75


def _keep() -> str:
    """What a saved preview keeps of the original's metadata: its colour
    profile only, so no EXIF (where, when, which camera), XMP or IPTC.
    libvips before 8.15 has no keep option: strip, the profile too."""
    return "keep=icc" if (pyvips.version(0), pyvips.version(1)) >= (8, 15) else "strip"


KEEP = _keep()


def jpeg_format(quality: int = PROXY_JPEG_QUALITY) -> str:
    """libvips's JPEG at this quality, keeping only the colour profile."""
    return f".jpg[Q={quality},{KEEP}]"


# TIFFs may exceed libvips/libtiff's 50MB cumulative allocation cap, forcing a
# Pillow fallback. Pillow decodes the full pixel array before resizing, so a
# guard prevents OOM on very large TIFFs. Applied only on the Pillow fallback
# path — pyvips streams sequentially and does not need the cap.
TIFF_MAX_PIXELS = 25_000_000  # ~25 MP

# The largest original a preview is made of: a gigapixel, about twice what
# Lightroom opens. A file is measured from its header before anything is
# decoded, so a size it merely declares can't hold a scan's memory or time.
MAX_PIXELS = 1_000_000_000

# The largest JPEG read out of a raw that nothing else here opens (camera_jpeg): it's held in memory while its
# proxy is made, and the raw says how long it is. A 150-megapixel camera's is under 100 MB. A longer one is passed
# over for the next largest the camera wrote.
CAMERA_JPEG_MAX_BYTES = 256 * 1024**2


class TooLarge(ValueError):
    """An original bigger than MAX_PIXELS: no preview is made of it."""


def _checked(width: int, height: int) -> None:
    """TooLarge for a picture over MAX_PIXELS, before it's decoded."""
    if width * height > MAX_PIXELS:
        raise TooLarge(f"Too large to make a preview of: {width:,}×{height:,} pixels "
                       f"(at most {MAX_PIXELS // 1_000_000:,} megapixels).")


def _pil_to_vips(pil_image: PILImage.Image) -> pyvips.Image:
    """Convert a PIL image to a pyvips image via numpy buffer."""
    rgb = pil_image.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    height, width, bands = arr.shape
    return pyvips.Image.new_from_memory(arr.tobytes(), width, height, bands, "uchar")


def _load_tiff_proxy_image(
    source_path: Path,
    *,
    width_orig: int,
    height_orig: int,
    max_long_edge: int = PROXY_LONG_EDGE,
) -> pyvips.Image:
    """Best-effort TIFF proxy generation.

    Primary path: pyvips with sequential access hint.
    Fallback: Pillow → numpy → pyvips when pyvips fails.

    The Pillow fallback is guarded by :data:`TIFF_MAX_PIXELS` to avoid OOM on
    very large TIFFs — Pillow may decode the full pixel array before resizing.
    """
    pixel_count = width_orig * height_orig
    max_dim = max(width_orig, height_orig)

    # 1) Try pyvips first for best-effort behaviour on typical TIFFs.
    try:
        vips_img = open_file(
            source_path,
            access=pyvips.enums.Access.SEQUENTIAL,
            fail_on=pyvips.enums.FailOn.NONE,
        )
        if max_dim > max_long_edge:
            proxy_img = vips_img.thumbnail_image(
                max_long_edge,
                height=max_long_edge,
                size=pyvips.enums.Size.DOWN,
            )
        else:
            proxy_img = vips_img  # already smaller than proxy size — use as-is

        # Materialize so downstream writes don't re-trigger a second source pass.
        return proxy_img.copy_memory()
    except Exception as e:
        logger.debug(
            "pyvips TIFF proxy failed; falling back to Pillow: %s (%dx%d, %d px)",
            e,
            width_orig,
            height_orig,
            pixel_count,
            exc_info=True,
        )

    # 2) Guard before Pillow decodes/resizes the full image into memory.
    if pixel_count > TIFF_MAX_PIXELS:
        raise RuntimeError(
            "TIFF too large to proxy safely: "
            f"{width_orig}x{height_orig} = {pixel_count} pixels "
            f"(limit={TIFF_MAX_PIXELS})."
        )

    pil_img = PILImage.open(source_path, formats=["TIFF"])
    try:
        if max_dim > max_long_edge:
            pil_img.thumbnail((max_long_edge, max_long_edge), PILImage.LANCZOS)
        return _pil_to_vips(pil_img)
    finally:
        pil_img.close()


def _camera_jpeg_proxy(source_path: Path, max_long_edge: int, jpeg_quality: int) -> tuple[bytes, int, int] | None:
    """A raw's proxy made of the largest JPEG its camera wrote into it that can be used (camera_jpeg), with that
    JPEG's width and height: the picture there is of a raw nothing here opens. None when the file has none, or can't
    be read after all: this never fails a raw itself. Shrunk as it's decoded and not turned, as a raw's preview is
    when rawpy hands it over."""
    try:
        with open(source_path, "rb") as file:
            for start, length in camera_jpeg.find(file):
                try:
                    if length > CAMERA_JPEG_MAX_BYTES:
                        raise TooLarge(f"over {CAMERA_JPEG_MAX_BYTES // 1024**2} MB")
                    file.seek(start)
                    data = file.read(length)
                    img = pyvips.Image.jpegload_buffer(data)  # its header: nothing decoded yet
                    width, height = img.width, img.height
                    del img
                    _checked(width, height)
                    proxy_img = pyvips.Image.thumbnail_buffer(
                        data, max_long_edge, height=max_long_edge,
                        size=pyvips.enums.Size.DOWN, no_rotate=True,
                    )
                    proxy_bytes = proxy_img.write_to_buffer(jpeg_format(jpeg_quality))
                except (pyvips.Error, TooLarge) as e:  # damaged, or too large: the next largest
                    logger.info("proxy: %s — the camera's JPEG of %d bytes isn't used: %s",
                                source_path.name, length, e)
                    continue
                logger.info("proxy: %s — the camera's own JPEG %dx%d → %dpx (%d bytes)",
                            source_path.name, width, height, max_long_edge, len(proxy_bytes))
                return proxy_bytes, width, height
    except OSError as e:  # the file went away, or its storage did
        logger.info("proxy: %s — not read for its camera's JPEG: %s", source_path.name, e)
    return None


def generate_proxy_bytes(source_path: Path, max_long_edge: int = PROXY_LONG_EDGE,
                         jpeg_quality: int = PROXY_JPEG_QUALITY) -> tuple[bytes, int, int]:
    """Generate a resized JPEG proxy from a source image, at jpeg_quality
    (a scan's: its preview's quality notch, ADR-018 decision 6).

    Returns (jpeg_bytes, width_orig, height_orig).

    Handles RAW files (via rawpy — prefers embedded JPEG thumbnail when
    large enough; a raw neither rawpy nor pyvips reads, by the JPEG its
    camera wrote into it, whose width and height are then the ones
    returned), TIFF, and standard image formats.  Uses pyvips for
    speed; falls back to PIL for TIFF when vips fails, and reads BMP with PIL.
    """
    from src.shared.file_extensions import RAW_EXTENSIONS

    ext = source_path.suffix.lower()
    TIFF_EXTENSIONS = {".tif", ".tiff"}

    if ext in RAW_EXTENSIONS:
        import rawpy

        try:
            with rawpy.imread(str(source_path)) as raw:
                thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                data = bytes(thumb.data)
                img = pyvips.Image.new_from_buffer(data, "")  # its header: nothing decoded yet
                long_edge = max(img.width, img.height)
                if long_edge >= max_long_edge:
                    _checked(img.width, img.height)  # too large: demosaiced instead, checked there
                    with rawpy.imread(str(source_path)) as _raw:
                        _s = _raw.sizes
                        width_orig = _s.iwidth
                        height_orig = _s.iheight
                    # Shrunk as it's decoded, never whole in memory; turned as the old way did (not at all).
                    proxy_img = pyvips.Image.thumbnail_buffer(
                        data, max_long_edge, height=max_long_edge,
                        size=pyvips.enums.Size.DOWN, no_rotate=True,
                    )
                    proxy_bytes = proxy_img.write_to_buffer(jpeg_format(jpeg_quality))
                    logger.info("proxy: %s — embedded JPEG %dx%d → %dpx (%d bytes)",
                                source_path.name, img.width, img.height, max_long_edge, len(proxy_bytes))
                    return proxy_bytes, width_orig, height_orig
                else:
                    logger.info("proxy: %s — embedded JPEG too small (%dx%d < %dpx), demosaicing",
                                source_path.name, img.width, img.height, max_long_edge)
        except Exception:
            pass

        try:
            logger.info("proxy: %s — RAW demosaic", source_path.name)
            with rawpy.imread(str(source_path)) as raw:
                _s = raw.sizes
                width_orig = _s.iwidth
                height_orig = _s.iheight
                _checked(width_orig, height_orig)
                rgb = raw.postprocess()
            h, w, bands = rgb.shape
            img = pyvips.Image.new_from_memory(rgb.tobytes(), w, h, bands, "uchar")
            proxy_img = img.thumbnail_image(
                max_long_edge, height=max_long_edge,
                size=pyvips.enums.Size.DOWN,
            )
            proxy_bytes = proxy_img.write_to_buffer(jpeg_format(jpeg_quality))
            return proxy_bytes, width_orig, height_orig
        except TooLarge:
            raise
        except Exception:
            # rawpy can't handle this file (e.g. Adobe-generated DNG) —
            # try pyvips directly, which reads a DNG as the TIFF it is (its
            # RAW loaders, libraw's and ImageMagick's, are untrusted and blocked)
            logger.info("proxy: %s — rawpy failed, trying pyvips direct", source_path.name)
            try:
                header = open_file(source_path, fail_on=pyvips.enums.FailOn.NONE)
                width_orig = header.width
                height_orig = header.height
                del header
                _checked(width_orig, height_orig)
                proxy_img = thumbnail_file(
                    source_path, max_long_edge,
                    height=max_long_edge,
                    size=pyvips.enums.Size.DOWN,
                ).copy_memory()
                proxy_bytes = proxy_img.write_to_buffer(jpeg_format(jpeg_quality))
                return proxy_bytes, width_orig, height_orig
            except TooLarge:
                raise
            except Exception:
                # A raw LibRaw doesn't know yet (a new camera's, a new compression's), which is no TIFF libvips
                # reads either: the JPEG its camera wrote into it. Without one, what pyvips said stands.
                made = _camera_jpeg_proxy(source_path, max_long_edge, jpeg_quality)
                if made is None:
                    raise
                return made

    elif ext in TIFF_EXTENSIONS:
        # As a TIFF only: Pillow otherwise goes by what the file holds, whatever its name.
        pil_img = PILImage.open(source_path, formats=["TIFF"])
        width_orig, height_orig = pil_img.size
        pil_img.close()
        _checked(width_orig, height_orig)
        proxy_img = _load_tiff_proxy_image(
            source_path,
            width_orig=width_orig,
            height_orig=height_orig,
            max_long_edge=max_long_edge,
        )
        proxy_bytes = proxy_img.write_to_buffer(jpeg_format(jpeg_quality))
        return proxy_bytes, width_orig, height_orig

    elif ext == ".bmp":
        # libvips reads BMP only with ImageMagick, a loader it doesn't trust:
        # Pillow's BMP reader reads it.
        with PILImage.open(source_path, formats=["BMP"]) as pil_img:
            width_orig, height_orig = pil_img.size
            _checked(width_orig, height_orig)
            pil_img.thumbnail((max_long_edge, max_long_edge), PILImage.LANCZOS)
            proxy_img = _pil_to_vips(pil_img)
        proxy_bytes = proxy_img.write_to_buffer(jpeg_format(jpeg_quality))
        return proxy_bytes, width_orig, height_orig

    else:
        header = open_file(source_path, fail_on=pyvips.enums.FailOn.NONE)
        width_orig = header.width
        height_orig = header.height
        del header
        _checked(width_orig, height_orig)

        proxy_img = thumbnail_file(
            source_path, max_long_edge,
            height=max_long_edge,
            size=pyvips.enums.Size.DOWN,
        ).copy_memory()
        proxy_bytes = proxy_img.write_to_buffer(jpeg_format(jpeg_quality))
        return proxy_bytes, width_orig, height_orig
