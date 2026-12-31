"""Tests for the atomic ingest endpoint POST /v1/assets/{asset_id}/ingest.

All tests are slow (testcontainers Postgres). Reuses the same two-container
setup as test_artifacts.py.
"""

from __future__ import annotations

import hashlib
import io
import json
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from testcontainers.postgres import PostgresContainer

from src.server.api.main import app
from src.server.config import get_settings
from src.server.database import _engines
from src.server.storage.local import LocalStorage
from tests.clips import make_clip
from tests.conftest import PG_IMAGE, _AuthClient, _ensure_psycopg2, _provision_tenant_db, _run_control_migrations
from tests.machine_lineage import ingest_made
from tests.stored_in import stored_in


def _make_test_image(width: int = 300, height: int = 200, fmt: str = "JPEG") -> bytes:
    """Generate a small test image as bytes."""
    img = Image.new("RGB", (width, height), color=(100, 150, 200))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Module-scoped fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def ingest_env(tmp_path_factory):
    """Two Postgres containers, one tenant, one library, one asset, temp storage."""
    storage_root = tmp_path_factory.mktemp("ingest_storage")
    storage = LocalStorage(str(storage_root))
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    with PostgresContainer(PG_IMAGE) as control_pg:
        control_url = _ensure_psycopg2(control_pg.get_connection_url())
        engine = create_engine(control_url)
        with engine.connect() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.commit()
        engine.dispose()
        _run_control_migrations(control_url)

        u = make_url(control_url)
        tenant_tpl = str(u.set(database="{tenant_id}"))
        os.environ["CONTROL_PLANE_DATABASE_URL"] = control_url
        os.environ["TENANT_DATABASE_URL_TEMPLATE"] = tenant_tpl
        os.environ["ADMIN_KEY"] = "test-admin-secret"
        get_settings.cache_clear()
        _engines.clear()

        from unittest.mock import patch

        with patch("src.server.accounts.provision_tenant_database"):
            with TestClient(app) as bootstrap_client:
                r = bootstrap_client.post(
                    "/v1/admin/tenants",
                    json={"name": "IngestTenant", "plan": "free"},
                    headers={"Authorization": "Bearer test-admin-secret"},
                )
                assert r.status_code == 200, r.text
                tenant_id = r.json()["tenant_id"]
                api_key = r.json()["api_key"]

        with PostgresContainer(PG_IMAGE) as tenant_pg:
            tenant_url = _ensure_psycopg2(tenant_pg.get_connection_url())
            _provision_tenant_db(tenant_url, project_root)

            from src.server.database import get_control_session
            from src.server.repository.control_plane import TenantDbRoutingRepository

            with get_control_session() as session:
                routing_repo = TenantDbRoutingRepository(session)
                row = routing_repo.get_by_tenant_id(tenant_id)
                assert row is not None
                row.connection_string = tenant_url
                session.add(row)
                session.commit()

            with (
                stored_in(storage),
            ):
                with TestClient(app) as raw_client:
                    auth_headers = {"Authorization": f"Bearer {api_key}"}

                    r_lib = raw_client.post(
                        "/v1/libraries",
                        json={"name": "IngestLib", "root_path": "/media"},
                        headers=auth_headers,
                    )
                    assert r_lib.status_code == 200
                    library_id = r_lib.json()["library_id"]

                    # Helper to create assets
                    def create_asset(rel_path: str) -> str:
                        return make_clip(tenant_url, library_id, rel_path)

                    asset_id = create_asset("photo.jpg")
                    yield raw_client, auth_headers, library_id, asset_id, storage, create_asset

    _engines.clear()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_ingest_proxy_only(ingest_env) -> None:
    """Ingest with just a proxy — should normalize to WebP and generate thumbnail."""
    client, auth, library_id, asset_id, storage, _ = ingest_env

    proxy_bytes = _make_test_image(400, 300)
    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("proxy.jpg", io.BytesIO(proxy_bytes), "image/jpeg")},
        data={"lineage": ingest_made()},
    )
    assert r.status_code == 200, r.text
    data = r.json()

    assert data["asset_id"] == asset_id
    assert data["status"] == "proxy_ready"
    assert data["proxy_key"].endswith(".webp")  # key naming convention
    assert data["thumbnail_key"]
    assert data["proxy_sha256"]
    assert data["thumbnail_sha256"]

    # Verify files on disk are WebP
    proxy_path = storage.abs_path(data["proxy_key"])
    assert proxy_path.exists()
    proxy_img = Image.open(proxy_path)
    assert proxy_img.format == "WEBP"

    thumb_path = storage.abs_path(data["thumbnail_key"])
    assert thumb_path.exists()
    thumb_img = Image.open(thumb_path)
    assert thumb_img.format == "WEBP"
    assert max(thumb_img.size) <= 512


@pytest.mark.slow
def test_ingest_large_proxy_is_resized(ingest_env) -> None:
    """A proxy larger than 2048px is resized down."""
    client, auth, library_id, asset_id, storage, _ = ingest_env

    proxy_bytes = _make_test_image(4000, 3000)
    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("big.jpg", io.BytesIO(proxy_bytes), "image/jpeg")},
        data={"lineage": ingest_made()},
    )
    assert r.status_code == 200
    data = r.json()

    proxy_path = storage.abs_path(data["proxy_key"])
    proxy_img = Image.open(proxy_path)
    assert max(proxy_img.size) <= 2048


@pytest.mark.slow
def test_ingest_small_proxy_not_upscaled(ingest_env) -> None:
    """A proxy smaller than 2048px is not upscaled."""
    client, auth, library_id, _, storage, create_asset = ingest_env
    asset_id = create_asset("small.jpg")

    proxy_bytes = _make_test_image(800, 600)
    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("small.jpg", io.BytesIO(proxy_bytes), "image/jpeg")},
        data={"lineage": ingest_made()},
    )
    assert r.status_code == 200
    data = r.json()

    proxy_path = storage.abs_path(data["proxy_key"])
    proxy_img = Image.open(proxy_path)
    # Should be close to original (Pillow may adjust slightly for WebP)
    assert max(proxy_img.size) <= 800


@pytest.mark.slow
def test_ingest_with_exif(ingest_env) -> None:
    """Ingest with proxy + EXIF metadata."""
    client, auth, library_id, _, storage, create_asset = ingest_env
    asset_id = create_asset("exif_test.jpg")

    exif_data = {
        "content_hash": "sha256:" + "abc123" * 10 + "abcd",
        "camera_make": "Sony",
        "camera_model": "A7R IV",
        "taken_at": "2025-06-15T14:30:00Z",
        "gps_lat": 47.6062,
        "gps_lon": -122.3321,
    }

    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={"exif": json.dumps(exif_data), "lineage": ingest_made()},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "proxy_ready"

    # Verify EXIF was stored by reading the asset detail
    r_detail = client.get(f"/v1/assets/{asset_id}", headers=auth)
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert detail["camera_make"] == "Sony"
    assert detail["camera_model"] == "A7R IV"


@pytest.mark.slow
def test_ingest_with_vision(ingest_env) -> None:
    """Ingest with proxy + vision — status should be 'described'."""
    client, auth, library_id, _, storage, create_asset = ingest_env
    asset_id = create_asset("vision_test.jpg")

    vision_data = {
        "model_id": "gpt-4o",
        "model_version": "1",
        "description": "A sunset over the ocean",
        "tags": ["sunset", "ocean", "landscape"],
    }

    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={"vision": json.dumps(vision_data), "lineage": ingest_made()},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "described"


@pytest.mark.slow
def test_ingest_with_all_fields(ingest_env) -> None:
    """Ingest with proxy + EXIF + vision + embeddings — full atomic create."""
    client, auth, library_id, _, storage, create_asset = ingest_env
    asset_id = create_asset("full_test.jpg")

    exif_data = {"camera_make": "Canon", "camera_model": "R5"}
    vision_data = {
        "model_id": "gpt-4o",
        "model_version": "1",
        "description": "Mountain landscape",
        "tags": ["mountain", "nature"],
    }
    embeddings_data = [
        {"model_id": "openclip", "model_version": "1", "vector": [0.1] * 512},
    ]

    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={
            "lineage": ingest_made(),
            "width": "4000",
            "height": "3000",
            "exif": json.dumps(exif_data),
            "vision": json.dumps(vision_data),
            "embeddings": json.dumps(embeddings_data),
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "described"
    assert data["width"] == 4000
    assert data["height"] == 3000


@pytest.mark.slow
def test_ingest_missing_asset_returns_404(ingest_env) -> None:
    """Ingest for a nonexistent asset returns 404."""
    client, auth, *_ = ingest_env

    r = client.post(
        "/v1/assets/ast_nonexistent/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={"lineage": ingest_made()},
    )
    assert r.status_code == 404


@pytest.mark.slow
def test_ingest_empty_proxy_returns_400(ingest_env) -> None:
    """Empty proxy file should return 400."""
    client, auth, _, asset_id, *_ = ingest_env

    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("empty.jpg", io.BytesIO(b""), "image/jpeg")},
        data={"lineage": ingest_made()},
    )
    assert r.status_code == 400


@pytest.mark.slow
def test_ingest_invalid_exif_json_returns_400(ingest_env) -> None:
    """Invalid EXIF JSON should return 400."""
    client, auth, _, asset_id, *_ = ingest_env

    r = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={"exif": "not valid json{{{", "lineage": ingest_made()},
    )
    assert r.status_code == 400


@pytest.mark.slow
def test_ingest_is_idempotent(ingest_env) -> None:
    """Calling ingest twice on the same asset should overwrite cleanly."""
    client, auth, library_id, _, storage, create_asset = ingest_env
    asset_id = create_asset("idempotent_test.jpg")

    proxy1 = _make_test_image(400, 300)
    r1 = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("v1.jpg", io.BytesIO(proxy1), "image/jpeg")},
        data={"lineage": ingest_made()},
    )
    assert r1.status_code == 200

    proxy2 = _make_test_image(500, 400)
    r2 = client.post(
        f"/v1/assets/{asset_id}/ingest",
        headers=auth,
        files={"lumiverb.preview": ("v2.jpg", io.BytesIO(proxy2), "image/jpeg")},
        data={"lineage": ingest_made()},
    )
    assert r2.status_code == 200

    # Second ingest should have different content_hash (different image)
    assert r1.json()["proxy_sha256"] != r2.json()["proxy_sha256"]


# ---------------------------------------------------------------------------
# POST /v1/ingest — create-on-ingest tests
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_create_on_ingest_creates_asset(ingest_env) -> None:
    """POST /v1/ingest creates the asset record and ingests atomically."""
    client, auth, library_id, _, storage, _ = ingest_env

    r = client.post(
        "/v1/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={
            "lineage": ingest_made(),
            "library_id": library_id,
            "rel_path": "new_photo.jpg",
            "file_size": "5000",
            "media_type": "image",
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["created"] is True
    assert data["status"] == "proxy_ready"
    assert data["asset_id"].startswith("ast_")

    # Verify the asset exists on the server
    r_detail = client.get(f"/v1/assets/{data['asset_id']}", headers=auth)
    assert r_detail.status_code == 200
    assert r_detail.json()["rel_path"] == "new_photo.jpg"


@pytest.mark.slow
def test_create_on_ingest_with_vision(ingest_env) -> None:
    """Create-on-ingest with vision data sets status to described."""
    client, auth, library_id, _, storage, _ = ingest_env

    vision_data = {
        "model_id": "gpt-4o",
        "model_version": "1",
        "description": "A beautiful photo",
        "tags": ["beautiful"],
    }

    r = client.post(
        "/v1/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={
            "lineage": ingest_made(),
            "library_id": library_id,
            "rel_path": "new_vision.jpg",
            "file_size": "5000",
            "vision": json.dumps(vision_data),
        },
    )
    assert r.status_code == 200
    assert r.json()["status"] == "described"
    assert r.json()["created"] is True


@pytest.mark.slow
def test_create_on_ingest_idempotent(ingest_env) -> None:
    """Calling create-on-ingest twice with the same rel_path updates instead of duplicating."""
    client, auth, library_id, _, storage, _ = ingest_env

    rel_path = "idempotent_create.jpg"

    r1 = client.post(
        "/v1/ingest",
        headers=auth,
        files={"lumiverb.preview": ("v1.jpg", io.BytesIO(_make_test_image(400, 300)), "image/jpeg")},
        data={
            "lineage": ingest_made(),
            "library_id": library_id,
            "rel_path": rel_path,
            "file_size": "5000",
        },
    )
    assert r1.status_code == 200
    assert r1.json()["created"] is True

    r2 = client.post(
        "/v1/ingest",
        headers=auth,
        files={"lumiverb.preview": ("v2.jpg", io.BytesIO(_make_test_image(500, 400)), "image/jpeg")},
        data={
            "lineage": ingest_made(),
            "library_id": library_id,
            "rel_path": rel_path,
            "file_size": "6000",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["created"] is False
    assert r1.json()["asset_id"] == r2.json()["asset_id"]


@pytest.mark.slow
def test_create_on_ingest_invalid_library(ingest_env) -> None:
    """Create-on-ingest with nonexistent library returns 404."""
    client, auth, *_ = ingest_env

    r = client.post(
        "/v1/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={
            "lineage": ingest_made(),
            "library_id": "lib_nonexistent",
            "rel_path": "photo.jpg",
            "file_size": "5000",
        },
    )
    assert r.status_code == 404


@pytest.mark.slow
def test_create_on_ingest_blocked_by_library_exclude_filter(ingest_env) -> None:
    """POST /v1/ingest returns 422 when rel_path matches a library exclude filter."""
    client, auth, library_id, _, storage, _ = ingest_env

    # Add an exclude filter to the library
    r_filter = client.post(
        f"/v1/libraries/{library_id}/filters",
        json={"type": "exclude", "pattern": "**/blocked/**"},
        headers=auth,
    )
    assert r_filter.status_code == 201
    filter_id = r_filter.json()["filter_id"]

    # Attempt ingest with a path matching the exclude filter
    r = client.post(
        "/v1/ingest",
        headers=auth,
        files={"lumiverb.preview": ("photo.jpg", io.BytesIO(_make_test_image()), "image/jpeg")},
        data={
            "lineage": ingest_made(),
            "library_id": library_id,
            "rel_path": "some/blocked/photo.jpg",
            "file_size": "5000",
        },
    )
    assert r.status_code == 422

    # Clean up: remove the filter so other tests are unaffected
    client.delete(
        f"/v1/libraries/{library_id}/filters/{filter_id}",
        headers=auth,
    )


# ---------------------------------------------------------------------------
# _normalize_proxy unit tests
# ---------------------------------------------------------------------------


@pytest.mark.fast
def test_normalize_proxy_keeps_a_webp_as_webp() -> None:
    """A WebP within size limits stays WebP at its size. It's re-encoded, not
    kept as sent (without the original's metadata: tests/test_preview_metadata.py)."""
    from src.server.api.routers.ingest import _normalize_proxy

    webp_bytes = _make_test_image(800, 600, fmt="WEBP")
    result_bytes, w, h = _normalize_proxy(webp_bytes)
    assert Image.open(io.BytesIO(result_bytes)).format == "WEBP"
    assert (w, h) == (800, 600)


@pytest.mark.fast
def test_normalize_proxy_jpeg_reencoded_to_webp() -> None:
    """_normalize_proxy re-encodes JPEG input to WebP."""
    from src.server.api.routers.ingest import _normalize_proxy

    jpeg_bytes = _make_test_image(400, 300, fmt="JPEG")
    result_bytes, w, h = _normalize_proxy(jpeg_bytes)
    assert result_bytes is not jpeg_bytes  # different object
    # Verify the output is WebP
    img = Image.open(io.BytesIO(result_bytes))
    assert img.format == "WEBP"
    assert w == 400
    assert h == 300


# ---------------------------------------------------------------------------
# A clip's size is the way up it's shown (preview_image.size_as_shown)
# ---------------------------------------------------------------------------


@pytest.mark.fast
@pytest.mark.parametrize(("size", "shown", "kept"), [
    ((6000, 4000), (1365, 2048), (4000, 6000)),  # read as stored, shown upright
    ((4000, 6000), (2048, 1365), (6000, 4000)),
    ((6000, 4000), (2048, 1365), (6000, 4000)),
    ((4000, 6000), (1365, 2048), (4000, 6000)),  # read once turned
    ((4000, 4000), (2048, 2047), (4000, 4000)),
    ((6000, 4000), (512, 512), (6000, 4000)),  # a square preview says nothing
    ((None, None), (1365, 2048), (None, None)),
    ((6000, None), (1365, 2048), (6000, None)),
])
def test_a_size_is_kept_the_way_up_its_preview_is(size, shown, kept) -> None:
    from src.server.preview_image import size_as_shown

    assert size_as_shown(*size, shown) == kept


def _sent_by_a_scan(ingest_env, rel_path: str, media_type: str, made: tuple[bytes, int, int]) -> dict:
    """The clip as the API shows it, after a scan sends its preview with the size it read."""
    client, auth, library_id, *_ = ingest_env
    preview, width, height = made
    r = client.post(
        "/v1/ingest",
        headers=auth,
        files={"lumiverb.preview": ("proxy.jpg", io.BytesIO(preview), "image/jpeg")},
        data={"lineage": ingest_made(), "library_id": library_id, "rel_path": rel_path, "file_size": "5000",
              "media_type": media_type, "width": str(width), "height": str(height)},
    )
    assert r.status_code == 200, r.text
    clip = client.get(f"/v1/assets/{r.json()['asset_id']}", headers=auth)
    assert clip.status_code == 200, clip.text
    assert (r.json()["width"], r.json()["height"]) == (clip.json()["width"], clip.json()["height"])
    return clip.json()


@pytest.mark.slow
@pytest.mark.parametrize(("way", "kept"), [(1, (900, 600)), (3, (900, 600)), (6, (600, 900)), (8, (600, 900))])
def test_a_photo_taken_upright_is_kept_upright(ingest_env, tmp_path, way, kept) -> None:
    """A camera stores it lying down with a tag that says how it was held."""
    from src.processing.proxy.proxy_gen import generate_proxy_bytes

    exif = Image.Exif()
    exif[0x0112] = way
    photo = tmp_path / "photo.jpg"
    Image.new("RGB", (900, 600), (90, 120, 150)).save(photo, "JPEG", exif=exif)
    clip = _sent_by_a_scan(ingest_env, f"held/{way}.jpg", "image", generate_proxy_bytes(photo))
    assert (clip["width"], clip["height"]) == kept


@pytest.mark.slow
def test_a_video_filmed_upright_is_kept_upright(ingest_env, tmp_path) -> None:
    """A phone stores it lying down with a rotation."""
    import subprocess

    from src.processing.ingest import _extract_video_poster

    flat, upright = tmp_path / "flat.mp4", tmp_path / "upright.mov"
    run = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    subprocess.run([*run, "-f", "lavfi", "-i", "testsrc2=size=640x360:duration=1", "-c:v", "libx264",
                    "-preset", "ultrafast", str(flat)], check=True)
    subprocess.run([*run, "-display_rotation", "90", "-i", str(flat), "-c", "copy", str(upright)], check=True)
    clip = _sent_by_a_scan(ingest_env, "held/upright.mov", "video", _extract_video_poster(upright))
    assert (clip["width"], clip["height"]) == (360, 640)
    clip = _sent_by_a_scan(ingest_env, "held/flat.mp4", "video", _extract_video_poster(flat))
    assert (clip["width"], clip["height"]) == (640, 360)
