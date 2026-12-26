"""Environment-driven settings for the LogiManual worker.

All names mirror `.env.example` / `docs/CONVENTIONS.md` exactly. Import the
module-level singleton `settings`, or call `get_settings()`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _env(name: str, default: str = "") -> str:
    val = os.environ.get(name)
    return val if val is not None and val != "" else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except (TypeError, ValueError):
        return default


@dataclass
class Settings:
    # --- Database ---
    database_url: str = field(
        default_factory=lambda: _env(
            "DATABASE_URL",
            "postgresql+psycopg2://logimanual:logimanual@db:5432/logimanual",
        )
    )

    # --- Queue ---
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", "redis://redis:6379/0"))
    rq_queue_name: str = field(default_factory=lambda: _env("RQ_QUEUE_NAME", "logimanual"))

    # --- Storage ---
    storage_backend: str = field(default_factory=lambda: _env("STORAGE_BACKEND", "local"))
    local_storage_dir: str = field(default_factory=lambda: _env("LOCAL_STORAGE_DIR", "/storage"))
    s3_endpoint_url: str = field(default_factory=lambda: _env("S3_ENDPOINT_URL", ""))
    s3_bucket: str = field(default_factory=lambda: _env("S3_BUCKET", "logimanual"))
    s3_region: str = field(default_factory=lambda: _env("S3_REGION", "ap-northeast-1"))
    s3_access_key_id: str = field(default_factory=lambda: _env("S3_ACCESS_KEY_ID", ""))
    s3_secret_access_key: str = field(default_factory=lambda: _env("S3_SECRET_ACCESS_KEY", ""))

    # --- LLM (Anthropic) ---
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "latest"))

    # --- 下書き用の Gemini（空なら使わず、全部 Claude が作る） ---
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY", "").strip())
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-3.8-flash"))
    gemini_base_url: str = field(
        default_factory=lambda: _env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com")
    )

    # --- ASR / OCR ---
    # Default to a CPU-safe model: the worker runs on CPU (Railway, no GPU), and
    # large-v3 there loads a ~3GB model that can OOM-kill the worker process
    # (an OS-level kill the pipeline cannot catch -> stuck/failed job) or run for
    # an extremely long time. "small" is a solid CPU/quality balance for ja.
    # Set WHISPER_MODEL=large-v3 explicitly when running on a GPU worker.
    whisper_model: str = field(default_factory=lambda: _env("WHISPER_MODEL", "small"))
    # auto = 話している言語を見分ける。ja などのコードを書くとその言語に固定する。
    whisper_language: str = field(default_factory=lambda: _env("WHISPER_LANGUAGE", "auto"))
    ocr_engine: str = field(default_factory=lambda: _env("OCR_ENGINE", "paddle"))

    # --- Misc ---
    max_upload_bytes: int = field(default_factory=lambda: _env_int("MAX_UPLOAD_BYTES", 8589934592))
    api_base_url: str = field(default_factory=lambda: _env("API_BASE_URL", "http://api:8000"))
    # Public base URL of the hosted web viewer. The QR code in the PDF/HTML
    # points at ``{web_base_url}/manuals/{manual_id}``. Empty -> QR skipped.
    web_base_url: str = field(default_factory=lambda: _env("WEB_BASE_URL", ""))
    # Default hourly labor rate (JPY) for the work-analysis cost figures baked
    # into PDF/MD exports. The web viewer lets users override the rate live.
    hourly_rate_jpy: int = field(default_factory=lambda: _env_int("WORK_HOURLY_RATE_JPY", 1200))

    # Verification loop tuning
    verify_min_rounds: int = 2
    verify_max_rounds: int = 3
    marker_tolerance_px: int = 30

    @property
    def use_s3(self) -> bool:
        return self.storage_backend.lower() == "s3"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
