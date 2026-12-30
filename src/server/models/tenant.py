"""Tenant database models: libraries, assets, scenes, metadata, workers, Phase 2 stubs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Identity, Index, Integer, JSON, SmallInteger, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel

from src.shared.content_hash import GRAMMAR as _GRAMMAR
from src.shared.utils import utcnow

# Every stored content hash is one (src/shared/content_hash.py), whatever its scheme.
CONTENT_HASH_GRAMMAR = _GRAMMAR


# ---------------------------------------------------------------------------
# Core tables
# ---------------------------------------------------------------------------


class Library(SQLModel, table=True):
    __tablename__ = "libraries"

    library_id: str = Field(primary_key=True)
    name: str = Field(nullable=False)
    root_path: str = Field(nullable=False)
    status: str = Field(default="active", nullable=False)
    last_scan_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    is_public: bool = Field(default=False, nullable=False)
    revision: int = Field(default=0, nullable=False)
    cover_asset_id: str | None = Field(
        default=None, foreign_key="assets.asset_id", nullable=True
    )
    # When it went in the trash (status "trashed"); its trash days count from here.
    trashed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # Who reads its files (src/shared/readers.py): "server", this server, or a device's id.
    reader: str = Field(default="server", sa_column_kwargs={"server_default": "server"}, nullable=False)
    # Moves when something its reader acts on changes (src/server/check_ins.py; the database's triggers move it).
    reader_mark: int = Field(default=0, sa_column_kwargs={"server_default": "0"}, nullable=False)
    # A whole-library scan asked for (Scan now), until one started after it finishes.
    scan_requested_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # Its Scans pause (ADR-018 phase 1): no new or changed files found in it
    # while set; other work goes on. Pause all pauses every library's too.
    scans_paused_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    scans_paused_by: str | None = Field(default=None, nullable=True)
    # When its Scans pause ends (None: when someone resumes it), and whether
    # it's part of Pause all's (repository/lineage.py _end_pause_all).
    scans_paused_until: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    scans_paused_of_all: bool = Field(default=False, sa_column_kwargs={"server_default": "false"}, nullable=False)
    # Only the account's admins and the people given a role on it (library_roles) see it.
    private: bool = Field(default=False, sa_column_kwargs={"server_default": "false"}, nullable=False)
    # Its clips without a location are placed from those taken around the same
    # time (ADR-017, the location producer); off, its guesses go.
    infer_location: bool = Field(default=False, sa_column_kwargs={"server_default": "false"}, nullable=False)
    # Faces are looked for in its photos and videos (the faces producers); off, the ones found in it go
    # (repository/faces.py stop_finding). The account's levels (Settings, Processing) are for the libraries it's on in.
    find_faces: bool = Field(default=True, sa_column_kwargs={"server_default": "true"}, nullable=False)


class LibraryRole(SQLModel, table=True):
    """A person's role on one library, where it isn't the one their account
    role gives them (ADR-018 decision 8): "admin" (the library's admin),
    "editor", "viewer", or "none" (they don't see it). The rule is
    src/server/repository/library_roles.py's."""

    __tablename__ = "library_roles"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'editor', 'viewer', 'none')", name="library_roles_role"),
    )

    library_id: str = Field(
        sa_column=Column(Text, ForeignKey("libraries.library_id", ondelete="CASCADE"), primary_key=True))
    # The control database's users.user_id.
    user_id: str = Field(primary_key=True, index=True)
    role: str = Field(nullable=False)
    set_by: str | None = Field(default=None, nullable=True)
    set_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )


class Plugin(SQLModel, table=True):
    """A plug-in's switch in this account (ADR-021; no row: off). On when
    enabled and, for one that asks an acknowledgment, the version accepted is
    the one now (src/server/repository/plugins.py)."""

    __tablename__ = "plugins"

    plugin_id: str = Field(primary_key=True)
    enabled: bool = Field(default=False, sa_column_kwargs={"server_default": "false"}, nullable=False)
    acknowledged_version: str | None = Field(default=None, nullable=True)
    changed_by: str | None = Field(default=None, nullable=True)
    changed_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )


class PluginAcknowledgment(SQLModel, table=True):
    """Someone accepted a version of a plug-in's acknowledgment (ADR-021):
    kept for good, never updated."""

    __tablename__ = "plugin_acknowledgments"

    id: int | None = Field(default=None, sa_column=Column(BigInteger, Identity(), primary_key=True))
    plugin_id: str = Field(nullable=False, index=True)
    version: str = Field(nullable=False)
    user_id: str | None = Field(default=None, nullable=True)
    acknowledged_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )


class LibraryChange(SQLModel, table=True):
    """A path the storage's own machine saw change, waiting to be scanned."""

    __tablename__ = "library_changes"
    __table_args__ = (UniqueConstraint("library_id", "rel_path", name="uq_library_changes_library_path"),)

    change_id: str = Field(primary_key=True)
    library_id: str = Field(foreign_key="libraries.library_id", nullable=False, index=True)
    rel_path: str = Field(nullable=False)
    reported_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    version: int = Field(sa_column=Column(BigInteger, nullable=False))


class ScanSession(SQLModel, table=True):
    """A scan of a library, or a folder of it, while it runs (ADR-018 decision
    12): the client says what it found, the server decides (src/server/scans.py).
    Deleted when it expires; a finished one is kept until then, so a finish
    sent again gets the answer the first one got."""

    __tablename__ = "scan_sessions"
    __table_args__ = (
        CheckConstraint("media_type IN ('all', 'image', 'video')", name="ck_scan_sessions_media_type"),
        CheckConstraint("moves IN ('apply', 'skip', 'ask')", name="ck_scan_sessions_moves"),
    )

    scan_id: str = Field(primary_key=True)
    library_id: str = Field(foreign_key="libraries.library_id", nullable=False, index=True)
    scope: str = Field(default="", nullable=False)  # a folder's rel_path; "" is the whole library
    media_type: str = Field(default="all", nullable=False)
    thorough: bool = Field(default=False, nullable=False)
    force: bool = Field(default=False, nullable=False)
    moves: str = Field(default="ask", nullable=False)
    dry_run: bool = Field(default=False, nullable=False)
    # Add the files a person removed as if they never had (lumiverb scan --force-add).
    force_add: bool = Field(default=False, nullable=False)
    # A clip made or changed since then is never taken for gone by this scan.
    started_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False, index=True))
    planned_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # Folders the walk couldn't list: nothing under them is gone.
    unlisted: list[str] | None = Field(default=None, sa_column=Column(ARRAY(Text()), nullable=True))
    finished_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # What it answered, by call ("plan": its counts; "moves", "finish"): a
    # call sent again, its answer lost, gets the same answer.
    answers: dict | None = Field(default=None, sa_column=Column(JSONB, nullable=True))


class ScanFound(SQLModel, table=True):
    """A file a scan found on disk, with what the server planned for it
    (action, reason) and decided once it had its content (decision)."""

    __tablename__ = "scan_found"
    __table_args__ = (
        Index("ix_scan_found_moving", "scan_id", "asset_id",
              postgresql_where=text("decision IN ('moved', 'move_candidate', 'move_skipped')")),
        CheckConstraint(f"content_hash ~ '{CONTENT_HASH_GRAMMAR}'", name="ck_scan_found_content_hash"),
        CheckConstraint(f"previous_hash ~ '{CONTENT_HASH_GRAMMAR}'", name="ck_scan_found_previous_hash"),
    )

    scan_id: str = Field(foreign_key="scan_sessions.scan_id", primary_key=True)
    rel_path: str = Field(primary_key=True)
    file_size: int = Field(sa_column=Column(BigInteger, nullable=False))
    file_mtime: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    media_type: str = Field(nullable=False)  # from its extension
    settling: bool = Field(default=False, nullable=False)  # written moments ago: present, nothing planned
    action: str | None = Field(default=None, nullable=True)  # upload | hash | unchanged | skipped
    reason: str | None = Field(default=None, nullable=True)
    # The clip at this path when planned; for a move, the clip moving here.
    asset_id: str | None = Field(default=None, nullable=True)
    content_hash: str | None = Field(default=None, nullable=True)  # src/shared/content_hash.py
    # The plan asks for the whole file's "sha256" too (a hash made before fp1
    # of a file its size is in the library), and what was sent.
    legacy: bool = Field(default=False, nullable=False)
    previous_hash: str | None = Field(default=None, nullable=True)
    decision: str | None = Field(default=None, nullable=True)
    moved_from: str | None = Field(default=None, nullable=True)


class LibraryPathFilter(SQLModel, table=True):
    __tablename__ = "library_path_filters"

    filter_id: str = Field(primary_key=True)
    library_id: str = Field(foreign_key="libraries.library_id", nullable=False)
    type: str = Field(nullable=False)  # "include" | "exclude"
    pattern: str = Field(nullable=False)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class TenantPathFilterDefault(SQLModel, table=True):
    __tablename__ = "tenant_path_filter_defaults"

    default_id: str = Field(primary_key=True)
    tenant_id: str = Field(nullable=False)
    type: str = Field(nullable=False)  # "include" | "exclude"
    pattern: str = Field(nullable=False)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Asset(SQLModel, table=True):
    __tablename__ = "assets"
    __table_args__ = (
        # One clip in sight per path; archived ones keep theirs (a changed file is a new clip).
        Index("uq_assets_library_rel_path_in_sight", "library_id", "rel_path", unique=True,
              postgresql_where=text("deleted_at IS NULL")),
        Index("ix_assets_library_rel_path", "library_id", "rel_path"),
        CheckConstraint("media_type IN ('image', 'video')", name="ck_assets_media_type"),
        CheckConstraint(f"content_hash ~ '{CONTENT_HASH_GRAMMAR}'", name="ck_assets_content_hash"),
    )

    asset_id: str = Field(primary_key=True)
    library_id: str = Field(foreign_key="libraries.library_id", nullable=False)
    rel_path: str = Field(nullable=False)
    content_hash: str | None = Field(default=None, nullable=True)  # src/shared/content_hash.py
    file_size: int = Field(sa_column=Column(BigInteger, nullable=False))
    file_mtime: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    media_type: str = Field(nullable=False)
    width: int | None = Field(default=None, nullable=True)
    height: int | None = Field(default=None, nullable=True)
    duration_sec: float | None = Field(default=None, nullable=True)
    proxy_key: str | None = Field(default=None, nullable=True)
    proxy_sha256: str | None = Field(default=None, nullable=True)
    thumbnail_key: str | None = Field(default=None, nullable=True)
    thumbnail_sha256: str | None = Field(default=None, nullable=True)
    exif: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    exif_extracted_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    camera_make: str | None = Field(default=None, nullable=True)
    camera_model: str | None = Field(default=None, nullable=True)
    taken_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # What the file says (only the scan writes them). (0, 0) is no fix.
    gps_lat: float | None = Field(default=None, nullable=True)
    gps_lon: float | None = Field(default=None, nullable=True)
    gps_accuracy_m: float | None = Field(default=None, nullable=True)  # GPSHPositioningError
    # OffsetTimeOriginal (or OffsetTime) in minutes; None when the file doesn't say.
    taken_at_offset_min: int | None = Field(default=None, nullable=True)
    iso: int | None = Field(default=None, nullable=True)
    exposure_time_us: int | None = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    aperture: float | None = Field(default=None, nullable=True)
    focal_length: float | None = Field(default=None, nullable=True)
    focal_length_35mm: float | None = Field(default=None, nullable=True)
    lens_model: str | None = Field(default=None, nullable=True)
    flash_fired: bool | None = Field(default=None, nullable=True)
    orientation: int | None = Field(default=None, nullable=True)
    # live_photo_id (tenant migration b5d1f7a3c9e2), as changed_at, isn't on the model, so a clip made at an older
    # migration never names it: read and written by src/server/repository/live_photos.py.
    availability: str = Field(default="online", nullable=False)
    status: str = Field(default="pending", nullable=False)
    video_indexed: bool = Field(default=False, nullable=False)
    video_preview_key: str | None = Field(default=None, nullable=True)
    video_preview_last_accessed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    video_preview_generated_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # Full-length low-resolution copy with audio, for analysis only.
    analysis_proxy_key: str | None = Field(default=None, nullable=True)
    analysis_proxy_sha256: str | None = Field(default=None, nullable=True)
    analysis_proxy_generated_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    error_message: str | None = Field(default=None, nullable=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    deleted_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # Why the clip is out of sight (deleted_at is when it got there).
    # Archived, kept forever:
    #   "archived" = a person archived it; scans leave it archived.
    #   "missing"  = a scan no longer finds the file; restored when it reappears.
    # In the trash, deleted for good after the account's trash days:
    #   "user"     = a person trashed it; scans leave it trashed.
    #   "library"  = it went with its library, and comes back with it.
    # "handed_over" lives only inside a copy-then-delete handover.
    deleted_reason: str | None = Field(default=None, nullable=True)
    # In a person's trash ("user"): what it was before, "archived" or
    # "missing", so restoring puts it back in the archive; None = in sight.
    trashed_from: str | None = Field(default=None, nullable=True)
    search_synced_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    face_count: int | None = Field(default=None, nullable=True)
    has_transcript: bool | None = Field(default=None, nullable=True)
    transcript_srt: str | None = Field(default=None, nullable=True)
    transcript_text: str | None = Field(default=None, nullable=True)
    transcript_language: str | None = Field(default=None, nullable=True)
    # "manual" or a provider id (e.g. "whisper"). Machine output never
    # replaces a manual transcript.
    transcript_source: str | None = Field(default=None, nullable=True)
    transcribed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # When its transcript segments last went into search; the sweep indexes them while null or older.
    transcript_synced_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    note: str | None = Field(default=None, nullable=True)
    note_author: str | None = Field(default=None, nullable=True)
    note_updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class VideoScene(SQLModel, table=True):
    __tablename__ = "video_scenes"
    # The server numbers a clip's scenes as its chunks complete (complete_chunk),
    # each set (shown, or staged) on its own.
    __table_args__ = (UniqueConstraint("asset_id", "staged", "scene_index", name="uq_video_scenes_asset_scene_index",
                                       postgresql_nulls_not_distinct=True),)

    scene_id: str = Field(primary_key=True)
    asset_id: str = Field(foreign_key="assets.asset_id", nullable=False)
    scene_index: int = Field(nullable=False)
    start_ms: int = Field(nullable=False)
    end_ms: int = Field(nullable=False)
    rep_frame_ms: int = Field(nullable=False)
    rep_frame_sha256: str | None = Field(default=None, nullable=True)
    proxy_key: str | None = Field(default=None, nullable=True)
    thumbnail_key: str | None = Field(default=None, nullable=True)
    description: str | None = Field(default=None, nullable=True)
    tags: list[str] | None = Field(default=None, sa_column=Column(JSONB, nullable=True))
    sharpness_score: float | None = Field(default=None, nullable=True)
    keep_reason: str | None = Field(default=None, nullable=True)
    phash: str | None = Field(default=None, nullable=True)
    # How its description was made: {producer, version, settings_hash}.
    lineage: dict | None = Field(default=None, sa_column=Column(JSONB, nullable=True))
    # Its picture's CLIP vector (src/producers/scene_likeness), dimensionless as asset_embeddings', and the
    # model it's from ("ViT-B-32-openai"). Never loaded with a scenes list (get_scenes_for_asset defers it).
    likeness: Any = Field(default=None, sa_column=Column(Vector(), nullable=True))
    likeness_model: str | None = Field(default=None, nullable=True)
    # None: one of the scenes the video shows. A redo finds new scenes beside
    # them ("finding"; "found" once its run is merged, while they're
    # described), and the last one described swaps them in: the video keeps
    # its scenes, described, until the new ones are (ADR-016, principle 11).
    staged: str | None = Field(default=None, nullable=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class VideoIndexChunk(SQLModel, table=True):
    __tablename__ = "video_index_chunks"
    __table_args__ = (
        UniqueConstraint("asset_id", "chunk_index", name="uq_video_index_chunks_asset_index"),
    )

    chunk_id: str = Field(primary_key=True)
    asset_id: str = Field(foreign_key="assets.asset_id", nullable=False)
    chunk_index: int = Field(nullable=False)
    start_ms: int = Field(nullable=False)
    end_ms: int = Field(nullable=False)
    status: str = Field(default="pending", nullable=False)
    worker_id: str | None = Field(default=None, nullable=True)
    claimed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    lease_expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    completed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    error_message: str | None = Field(default=None, nullable=True)
    # How this run finds its scenes (the lineage recorded when it's found):
    # a redo sent again resumes its own run. None: before runs said so.
    run: dict | None = Field(default=None, sa_column=Column(JSONB, nullable=True))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class AssetMetadata(SQLModel, table=True):
    __tablename__ = "asset_metadata"
    __table_args__ = (
        UniqueConstraint(
            "asset_id",
            "model_id",
            "model_version",
            name="uq_asset_metadata_asset_model_version",
        ),
    )

    metadata_id: str = Field(primary_key=True)
    asset_id: str = Field(foreign_key="assets.asset_id", index=True)
    model_id: str = Field(nullable=False)
    model_version: str = Field(nullable=False)
    generated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    data: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )



class AssetOcr(SQLModel, table=True):
    """The text read in a clip's image (ADR-016 phase 3): one row per clip,
    apart from its description so describing it again leaves this alone.
    has_text false with text "" means the model found none."""

    __tablename__ = "asset_ocr"

    asset_id: str = Field(foreign_key="assets.asset_id", primary_key=True)
    text: str = Field(default="", nullable=False)
    has_text: bool = Field(nullable=False)
    model_id: str = Field(default="", nullable=False)
    generated_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class AssetEmbedding(SQLModel, table=True):
    __tablename__ = "asset_embeddings"
    __table_args__ = (
        UniqueConstraint(
            "asset_id",
            "model_id",
            "model_version",
            name="uq_asset_embeddings_asset_model_version",
        ),
    )

    embedding_id: str = Field(primary_key=True)
    asset_id: str = Field(foreign_key="assets.asset_id", nullable=False)
    model_id: str = Field(nullable=False)
    model_version: str = Field(nullable=False)
    embedding_vector: Any = Field(
        sa_column=Column(Vector(), nullable=False),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


# ---------------------------------------------------------------------------
# Projects (ADR-006)
# ---------------------------------------------------------------------------


class Project(SQLModel, table=True):
    __tablename__ = "projects"

    project_id: str = Field(primary_key=True)
    name: str = Field(nullable=False)
    description: str | None = Field(default=None, nullable=True)
    cover_asset_id: str | None = Field(
        default=None, foreign_key="assets.asset_id", nullable=True
    )
    owner_user_id: str | None = Field(default=None, nullable=True)
    visibility: str = Field(default="private", nullable=False)  # private | shared | public
    sort_order: str = Field(default="manual", nullable=False)
    status: str = Field(default="active", nullable=False)  # active | archived
    archived_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # In the trash when set; separate from status, so restore puts it back
    # active or archived as it was.
    deleted_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class ProjectAsset(SQLModel, table=True):
    __tablename__ = "project_assets"

    project_id: str = Field(
        foreign_key="projects.project_id", primary_key=True, nullable=False
    )
    asset_id: str = Field(
        foreign_key="assets.asset_id", primary_key=True, nullable=False
    )
    position: int = Field(nullable=False)
    added_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


# ---------------------------------------------------------------------------
# Ratings (ADR-007)
# ---------------------------------------------------------------------------


VALID_COLORS = {"red", "orange", "yellow", "green", "blue", "purple"}


class AssetRating(SQLModel, table=True):
    __tablename__ = "asset_ratings"
    __table_args__ = (
        CheckConstraint("stars >= 0 AND stars <= 5", name="ck_asset_ratings_stars"),
        CheckConstraint(
            "color IS NULL OR color IN ('red', 'orange', 'yellow', 'green', 'blue', 'purple')",
            name="ck_asset_ratings_color",
        ),
    )

    user_id: str = Field(primary_key=True, nullable=False)
    asset_id: str = Field(
        foreign_key="assets.asset_id", primary_key=True, nullable=False
    )
    favorite: bool = Field(default=False, nullable=False)
    stars: int = Field(default=0, nullable=False)
    color: str | None = Field(default=None, nullable=True)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class SavedView(SQLModel, table=True):
    __tablename__ = "saved_views"

    view_id: str = Field(primary_key=True)
    name: str = Field(nullable=False)
    query_params: str = Field(nullable=False)
    icon: str | None = Field(default=None, nullable=True)
    owner_user_id: str = Field(nullable=False, index=True)
    position: int = Field(default=0, nullable=False)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class SystemMetadata(SQLModel, table=True):
    __tablename__ = "system_metadata"

    key: str = Field(primary_key=True)
    value: str = Field(nullable=False)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


# ---------------------------------------------------------------------------
# Phase 2: Face detection & person recognition (ADR-009)
# ---------------------------------------------------------------------------


class Face(SQLModel, table=True):
    __tablename__ = "faces"

    face_id: str = Field(primary_key=True)
    asset_id: str = Field(foreign_key="assets.asset_id", nullable=False)
    bounding_box_json: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    embedding_vector: Any = Field(
        default=None,
        sa_column=Column(Vector(512), nullable=True),
    )
    detection_confidence: float | None = Field(default=None, nullable=True)
    detection_model: str = Field(default="insightface", nullable=False)
    detection_model_version: str = Field(default="buffalo_l", nullable=False)
    # Which model embedded it: embeddings are compared only within one model.
    embedding_model: str = Field(default="buffalo_l", nullable=False)
    person_id: str | None = Field(
        default=None,
        foreign_key="people.person_id",
        nullable=True,
    )
    crop_key: str | None = Field(default=None, nullable=True)
    # A face found in a video (src/producers/video_faces): the time of the
    # frame its box and crop are from, and every time it was seen at, in
    # order. None for a photo's.
    frame_ms: int | None = Field(default=None, nullable=True)
    seen_ms: list[int] | None = Field(
        default=None,
        sa_column=Column(ARRAY(Integer), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class Person(SQLModel, table=True):
    __tablename__ = "people"

    person_id: str = Field(primary_key=True)
    display_name: str = Field(nullable=False)
    created_by_user: bool = Field(default=True, nullable=False)
    centroid_vector: Any = Field(
        default=None,
        sa_column=Column(Vector(512), nullable=True),
    )
    # The face model whose embeddings the centroid averages.
    centroid_model: str = Field(default="buffalo_l", nullable=False)
    confirmation_count: int = Field(default=0, nullable=False)
    dismissed: bool = Field(default=False, nullable=False)
    representative_face_id: str | None = Field(
        default=None, foreign_key="faces.face_id", nullable=True
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class VideoFacetRow(SQLModel, table=True):
    """One ffprobe pass per video: what an editor export needs (ADR-016).

    Derived data; re-probing replaces the row.
    """

    __tablename__ = "video_facets"

    asset_id: str = Field(foreign_key="assets.asset_id", primary_key=True)
    duration_sec: float | None = Field(default=None, nullable=True)
    container: str | None = Field(default=None, nullable=True)
    video_codec: str | None = Field(default=None, nullable=True)
    width: int | None = Field(default=None, nullable=True)  # display width, rotation applied
    height: int | None = Field(default=None, nullable=True)
    rotation: int = Field(default=0, nullable=False)
    frame_rate_num: int | None = Field(default=None, nullable=True)
    frame_rate_den: int | None = Field(default=None, nullable=True)
    start_timecode: str | None = Field(default=None, nullable=True)
    drop_frame: bool | None = Field(default=None, nullable=True)
    audio_codec: str | None = Field(default=None, nullable=True)
    audio_channels: int | None = Field(default=None, nullable=True)
    audio_sample_rate: int | None = Field(default=None, nullable=True)
    probed_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class ArtifactLineage(SQLModel, table=True):
    """How one clip's artifact of one kind was made (ADR-016 phase 3): the
    producer, its version, the hash of the settings that change its output,
    and the content hash of the source file it was made from (source_hash). When any of them differs
    from what's registered now (src/shared/producers.py), the artifact is
    stale. Faces and scenes count as one set per clip.

    outcome: "ok"; "empty" (made, and there was nothing: no audio, no faces,
    no text); "failed" (tried and failed: error, attempts, retry_at; and
    when an AI machine answered with nothing usable, what it was asked with
    and how many times in a row for the same reason: asked_with, failed_alike).

    level: for a producer with a level setting (scenes' Detail), the level
    it was made at (its index, lowest 0), kept apart from the settings hash:
    made below the level now is out of date ("below"), at or above it current."""

    __tablename__ = "artifact_lineage"
    __table_args__ = (
        CheckConstraint(f"source_hash ~ '{CONTENT_HASH_GRAMMAR}'", name="ck_artifact_lineage_source_hash"),
    )

    asset_id: str = Field(foreign_key="assets.asset_id", primary_key=True)
    artifact: str = Field(primary_key=True)
    producer: str = Field(nullable=False)
    producer_version: str = Field(nullable=False)
    settings_hash: str = Field(nullable=False)
    source_hash: str | None = Field(default=None, nullable=True)  # the content hash it was made from
    produced_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    outcome: str = Field(default="ok", nullable=False)
    error: str | None = Field(default=None, nullable=True)
    attempts: int = Field(default=0, nullable=False)
    retry_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    level: int | None = Field(default=None, sa_column=Column(SmallInteger, nullable=True))
    asked_with: str | None = Field(default=None, nullable=True)
    failed_alike: int = Field(default=0, sa_column=Column(SmallInteger, nullable=False, server_default="0"))


class AssetLocation(SQLModel, table=True):
    """A clip's location that the file doesn't say (ADR-017): a person's
    (source "person", radius 0 for an exact point), a guess ("time") or a
    suggestion ("suggestion", status "suggested" until a person takes it).
    The file's GPS stays on assets. Which one shows: a person's, then the
    file's, then an applied guess when guesses are included; a suggestion
    never counts as a location. None of it is shown on a public request."""

    __tablename__ = "asset_location"
    __table_args__ = (
        CheckConstraint("source IN ('person', 'time', 'suggestion')", name="ck_asset_location_source"),
        CheckConstraint("status IN ('applied', 'suggested')", name="ck_asset_location_status"),
        CheckConstraint("recheck IS NULL OR recheck IN ('new_fix', 'window_changed', 'outside_window',"
                        " 'basis_gone', 'basis_changed')", name="ck_asset_location_recheck"),
    )

    asset_id: str = Field(foreign_key="assets.asset_id", primary_key=True)  # ON DELETE CASCADE
    lat: float = Field(nullable=False)
    lon: float = Field(nullable=False)
    radius_m: int = Field(nullable=False)
    source: str = Field(nullable=False)  # person | time | suggestion
    status: str = Field(nullable=False)  # applied | suggested
    # Why: fix clips and times, clock offset, OCR snippet, gazetteer id; for a person, same_as and who.
    basis: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    set_by: str | None = Field(default=None, nullable=True)  # user id, for source = person
    set_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    # A guess due to be checked again, and why (repository/locations.py): NULL when it isn't.
    recheck: str | None = Field(default=None, nullable=True)


class IgnoredFile(SQLModel, table=True):
    """A file whose trash the user emptied. Its asset row is gone, but scans
    and ingest keep skipping that file at that path while it's still on disk.
    A path can have several (versions deleted over time); one without a
    content hash names whatever is at the path. Unique by (library, path, content)."""

    __tablename__ = "ignored_files"

    __table_args__ = (
        Index("uq_ignored_files_file", "library_id", "rel_path", text("COALESCE(content_hash, '')"), unique=True),
        CheckConstraint(f"content_hash ~ '{CONTENT_HASH_GRAMMAR}'", name="ck_ignored_files_content_hash"),
    )

    ignored_id: int | None = Field(default=None, primary_key=True)
    library_id: str = Field(foreign_key="libraries.library_id")
    rel_path: str
    content_hash: str | None = Field(default=None, nullable=True)
    # When it was deleted: a scan hashes the file at the path only when these differ.
    file_size: int | None = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    file_mtime: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class FacePersonRejection(SQLModel, table=True):
    """"This face is not this person" — recorded when a user un-assigns a
    face, so auto-assignment never puts it back."""

    __tablename__ = "face_person_rejections"

    face_id: str = Field(foreign_key="faces.face_id", primary_key=True)
    person_id: str = Field(foreign_key="people.person_id", primary_key=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class FacePersonMatch(SQLModel, table=True):
    __tablename__ = "face_person_matches"

    match_id: str = Field(primary_key=True)
    face_id: str = Field(foreign_key="faces.face_id", nullable=False)
    person_id: str = Field(foreign_key="people.person_id", nullable=False)
    confidence: float | None = Field(default=None, nullable=True)
    confirmed: bool = Field(default=False, nullable=False)
    confirmed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
