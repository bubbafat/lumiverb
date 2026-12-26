"""The scheduler's own settings: this machine's way of processing
(src/processing/machine.py) and where the API is, from the environment
(on Linux, /etc/lumiverb/env through its systemd unit; in development
.env and .env.local). Never the CLI's config.

    LUMIVERB_ROOT_MAP              library roots as the server stores them -> here, JSON:
                                   '{"/Volumes/media-01": "/mnt/media-01"}'; a library
                                   whose root isn't under it isn't read. A Mac with the
                                   files: '{"/": "/"}' (init --local-roots writes it)
    LUMIVERB_REFUSED_ROOTS         folders never read besides DATA_DIR, JSON: '["/opt/homebrew/etc/lumiverb"]'
                                   (lumiverb-server run sets the install's settings folder)
    LUMIVERB_ANALYSIS_PROXY_ENCODER  libx264 | h264_nvenc: H.264 only, which every browser plays
                                   (ADR-018 decision 11; the web player streams the proxy)
    LUMIVERB_ANALYSIS_PROXY_DECODER  auto (Vulkan, else a Mac's VideoToolbox) | cpu | an ffmpeg hwaccel (cuda)
    LUMIVERB_GPU_DECODES           renders decoding on the GPU at once (1; a Mac's VideoToolbox takes every render; 0: none);
                                   AI machines sharing the GPU give up requests only for those (Machine.gpu_decodes_here)
    LUMIVERB_RENDER_CONCURRENCY    analysis proxies rendered at once (0: one per six cores, at most three)
    LUMIVERB_ANALYSIS_CACHE_GB     the analysis proxies kept here (50): only those the API doesn't
                                   keep on this disk (they're read where it stores them)
    LUMIVERB_PREVIEW_CACHE_GB      the previews kept here (2), the same way: past it the least
                                   recently used go, made again or downloaded when next needed
    LUMIVERB_FACE_BATCHES_PER_PROCESS  face batches before a fresh detection process (20)
    LUMIVERB_FULL_SCAN_EVERY_MIN   each library scanned in full this often, in minutes (15): where nothing
                                   reports changes (a Mac running the server), how new files are found;
                                   a big library on a network share can raise it
    LUMIVERB_PHOTOS_AT_ONCE        original photos opened at once, each in a process of its own (0: one per 2 GB
                                   of memory, at most four)
    LUMIVERB_FILE_COMPUTING_MIN    opening a photo, or reading a file's details, is given up on, until its retry,
                                   after this much computing (15 minutes)
    LUMIVERB_FILE_STUCK_MIN        or once nothing at all was computed for this long (5 minutes); so is hearing a
                                   video's speech, however long it takes otherwise
    LUMIVERB_FILE_TRIES            a file is skipped after failing this many times in a row through its own doing
                                   (3; 0: never): not tried again until it changes, Lumiverb does, or someone asks
    LUMIVERB_FILE_RETRY_MIN        a file that failed is tried again after this long (5 minutes), then twice as long
    LUMIVERB_FILE_RETRY_MAX_MIN    each time, up to this (1440, a day)
    LUMIVERB_AI_SILENT_MIN         an AI machine describing a photo or reading its text is given up on, until it's checked
                                   again, once it has sent nothing for this long (5 minutes), never for taking its time
    LUMIVERB_AI_REPEATS_CHARS      its answer is stopped, and what came before kept, once this many characters of it say
                                   the same again and again (600, at least 100; 0: never stopped)
    LUMIVERB_NICE                  how far the processing lets other programs go first (0: not at all, to 19: the most;
                                   10 on a Mac, 0 on Linux)
    LUMIVERB_FILE_SANDBOX          false: the programs that open photos and videos aren't kept off the network
                                   (read where they're started, the API too: src/processing/sandbox.py)
    LUMIVERB_API_URL               the API (else the API's API_PORT on API_LISTEN_HOST)

Caches go under XDG_CACHE_HOME (the unit sets it to the data disk). A
setting the scheduler can't run with stops it at its start, saying which
(read_settings).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic_settings import SettingsError as UnparsedSetting

from src.processing.machine import (
    AI_REPEATS_CHARS,
    AI_SILENT_MIN,
    FILE_COMPUTING_MIN,
    FILE_RETRY_MAX_MIN,
    FILE_RETRY_MIN,
    FILE_STUCK_MIN,
    FILE_TRIES,
    FULL_SCAN_EVERY_MIN,
    NICE,
    Machine,
)


class SchedulerSettings(BaseSettings):
    root_map: dict[str, str] = Field(default_factory=dict)
    refused_roots: list[str] = Field(default_factory=list)
    analysis_proxy_encoder: Literal["libx264", "h264_nvenc"] = "libx264"
    analysis_proxy_decoder: str = "auto"
    gpu_decodes: int = Field(default=1, ge=0)
    render_concurrency: int = Field(default=0, ge=0)
    analysis_cache_gb: float = Field(default=50.0, gt=0)
    preview_cache_gb: float = Field(default=2.0, gt=0)
    face_batches_per_process: int = Field(default=20, ge=1)
    # Minutes; never infinite ("inf" would mean no full scan after the first).
    full_scan_every_min: float = Field(default=FULL_SCAN_EVERY_MIN, gt=0, allow_inf_nan=False)
    photos_at_once: int = Field(default=0, ge=0, le=64)
    # Minutes, from half a one (less would give up on a photo whose disk is only slow to answer) to a day.
    file_computing_min: float = Field(default=FILE_COMPUTING_MIN, ge=0.5, le=1440)
    file_stuck_min: float = Field(default=FILE_STUCK_MIN, ge=0.5, le=1440)
    ai_silent_min: float = Field(default=AI_SILENT_MIN, ge=0.5, le=1440)
    ai_repeats_chars: int = Field(default=AI_REPEATS_CHARS, ge=0)
    file_tries: int = Field(default=FILE_TRIES, ge=0)
    # Minutes, up to a month (the first, when it's the longer of the two, is every wait).
    file_retry_min: float = Field(default=FILE_RETRY_MIN, ge=0.5, le=43200)
    file_retry_max_min: float = Field(default=FILE_RETRY_MAX_MIN, ge=0.5, le=43200)
    nice: int = Field(default=NICE, ge=0, le=19)
    api_url: str = ""

    @field_validator("ai_repeats_chars")
    @classmethod
    def _more_than_a_row_of_dots(cls, chars: int) -> int:
        """Fewer would stop good answers: a row of dots, a word said a few times."""
        if 0 < chars < 100:
            raise ValueError("it's 0 (never stopped), or 100 or more")
        return chars

    model_config = SettingsConfigDict(env_prefix="LUMIVERB_", env_file=(".env", ".env.local"),
                                      env_file_encoding="utf-8", extra="ignore")

    def machine(self) -> Machine:
        """Every account's libraries are read here: only through the root map,
        never the server's data (DATA_DIR), its previews, or another refused
        folder."""
        from src.server.config import get_settings

        return Machine(root_map=dict(self.root_map), mapped_roots_only=True,
                       refused_roots=(get_settings().data_dir, *self.refused_roots), data_dir=get_settings().data_dir,
                       analysis_proxy_encoder=self.analysis_proxy_encoder,
                       analysis_proxy_decoder=self.analysis_proxy_decoder, gpu_decodes=self.gpu_decodes,
                       render_concurrency=self.render_concurrency, analysis_cache_gb=self.analysis_cache_gb,
                       preview_cache_gb=self.preview_cache_gb,
                       face_batches_per_process=self.face_batches_per_process,
                       full_scan_every_min=self.full_scan_every_min, photos_at_once=self.photos_at_once,
                       file_computing_min=self.file_computing_min, file_stuck_min=self.file_stuck_min,
                       ai_silent_min=self.ai_silent_min, ai_repeats_chars=self.ai_repeats_chars,
                       file_tries=self.file_tries, file_retry_min=self.file_retry_min,
                       file_retry_max_min=self.file_retry_max_min)


class SettingError(ValueError):
    """A setting in the scheduler's environment it can't run with."""


def read_settings() -> SchedulerSettings:
    """The scheduler's settings from its environment. SettingError names
    each one it can't run with: the variable, what's wrong and what it says."""
    try:
        return SchedulerSettings()
    except ValidationError as exc:
        raise SettingError("; ".join(
            f"LUMIVERB_{str(e['loc'][0]).upper() if e['loc'] else ''}: {e['msg']} (it says {e['input']!r})"
            for e in exc.errors())) from None
    except UnparsedSetting as exc:  # names the field: "root_map" is LUMIVERB_ROOT_MAP
        raise SettingError(f"{exc}: it isn't JSON") from None


def api_url(settings: SchedulerSettings | None = None) -> str:
    """Where the scheduler reaches the API: LUMIVERB_API_URL, else the API's
    own port on this machine (API_PORT and API_LISTEN_HOST, as it listens)."""
    from src.server.config import get_settings

    settings = settings or SchedulerSettings()
    if settings.api_url:
        return settings.api_url.rstrip("/")
    server = get_settings()
    host = server.api_listen_host
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    return f"http://{host}:{server.api_port}"
