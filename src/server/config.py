"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Control plane
    control_plane_database_url: str
    tenant_database_url_template: str  # contains {tenant_id}

    # Storage: the Store's provider (src/server/storage/store.py); an install naming one there isn't refuses to start
    storage_provider: str = "local"
    data_dir: str = "./data"
    # Each account's playback cuts (src/server/storage/cache.py playback_cuts): at most this many GB.
    lumiverb_playback_cache_gb: float = 2.0

    # API
    api_host: str = "0.0.0.0"
    api_listen_host: str = "127.0.0.1"  # uvicorn bind address (set via env/systemd)
    api_port: int = 8000
    api_secret_key: str = ""
    admin_key: str = ""

    # Metadata
    exiftool_path: str = "exiftool"
    sharpness_max_variance: float = 1000.0

    # Auth (JWT + password reset)
    jwt_secret: str = ""  # Required for JWT auth; generate with: openssl rand -hex 32
    # What seals the secrets Lumiverb keeps for other services (src/server/sealing.py): init makes it.
    lumiverb_secrets_key: str = ""
    # How email was set up before Settings › Email: taken into it once (src/server/mail.py take_from_env).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    # An email that isn't sent within this many seconds is given up on (src/server/mail.py). 0: no limit.
    lumiverb_email_timeout_sec: float = Field(default=30.0, ge=0, le=86400)
    app_host: str = ""  # Public URL, e.g. https://app.example.com
    # Forgot password on this machine itself gives the reset link at once: the
    # person at it owns the install (a Mac's: init --reset-on-this-machine).
    # Never on a server, where "on this machine" isn't "the operator".
    lumiverb_reset_on_this_machine: bool = False
    # A demo server's: anyone may try it as this viewer (an email), with no password (src/server/demo.py).
    lumiverb_demo_viewer: str = ""
    # What it answers from anywhere but this machine (src/server/api/exposure.py): unset, everything.
    lumiverb_exposure: str = ""
    # Visitors to a public page can report a photo to the account's admins (src/server/api/routers/reports.py).
    lumiverb_reports: bool = False
    # AI work (a photo's text, say) is skipped once the model has failed at it this many times in a row for the same
    # reason (src/server/repository/lineage.py record_failure). 0: only after ten tries, like any other work.
    lumiverb_ai_tries: int = Field(default=3, ge=0, le=10)
    # When the backup and the cleanup run each night, "04:00 America/New_York" (src/server/nightly.py)
    lumiverb_nightly_at: str = ""
    # Phones back up (src/server/phone_backup/) until this much space is left on the library's drive, in GB.
    lumiverb_phone_reserve_gb: float = Field(default=10.0, ge=0)
    # The biggest file iPhones send by themselves, with the app closed, to this server's ordinary address, in MB (a
    # Mac's port for them takes any). Under what the web server lets through in one request: nginx's
    # client_max_body_size, 100m, and the same for a proxy in front of it. 0: only the open app sends there.
    lumiverb_phone_whole_mb: float = Field(default=100.0, ge=0)
    # A visitor's search (a public page's, a demo session's) is stopped once its statements have run this many
    # seconds in the database (src/server/search/time_limit.py; 400 search_took_too_long). 0: no limit. A day
    # at most: PostgreSQL takes the limit in milliseconds, as a 32-bit number.
    lumiverb_visitor_search_sec: float = Field(default=10.0, ge=0, le=86400)
    # Visitors' searches running at once in one API process (src/server/search/at_once.py; one more is 503
    # search_busy). 5: a third of the 15 connections a process keeps to an account's database (SQLAlchemy's
    # pool as src/server/database.py makes it: 5, and 10 more on demand), so that searches that take long
    # can't hold most of them. Searches, not visitors: a page asks for two, its photos and its filters'
    # counts. 0: no cap.
    lumiverb_visitor_searches_at_once: int = Field(default=5, ge=0)

    # App
    app_env: str = "development"
    log_level: str = "DEBUG"

    # Embedding
    clip_model_name: str = "ViT-B-32"
    clip_pretrained: str = "openai"

    # A Mac's own nginx, which lumiverb-server run starts: where it listens is
    # Settings › Network's (src/server/lifecycle/network.py)
    nginx_config: str = ""
    web_port: int = 0
    # Where other devices reach it over HTTPS, by default (lifecycle/network.py:
    # Settings › Network changes it); 0: 6465.
    web_tls_port: int = 0
    # Where iPhones backing up by themselves send, once other devices are served HTTPS (ADR-027); 0: 6466.
    web_phones_port: int = 0

    @field_validator("storage_provider")
    @classmethod
    def _a_provider_there_is(cls, value: str) -> str:
        from src.server.storage.store import PROVIDERS

        if value not in PROVIDERS:
            raise ValueError(f"STORAGE_PROVIDER={value!r} isn't a storage provider: the providers are "
                             f"{', '.join(PROVIDERS)} (ADR-020 decision 8)")
        return value

    @field_validator("lumiverb_exposure")
    @classmethod
    def _an_exposure_there_is(cls, value: str) -> str:
        from src.server.api.exposure import EXPOSURES

        if value and value not in EXPOSURES:
            raise ValueError(f"LUMIVERB_EXPOSURE={value!r} isn't one: leave it out for everything, "
                             f"or {', '.join(EXPOSURES)} (src/server/api/exposure.py)")
        return value

    @field_validator("lumiverb_nightly_at")
    @classmethod
    def _a_time_there_is(cls, value: str) -> str:
        from src.server.nightly import parse

        parse(value)
        return value

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
