"""Environment-driven settings for the LogiManual API.

All names mirror docs/CONVENTIONS.md and .env.example exactly.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import List


def _split_csv(value: str) -> List[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings:
    """Plain settings object read from the process environment.

    Kept dependency-free (no pydantic-settings) so the small surface stays
    obvious and testable.
    """

    def __init__(self) -> None:
        # --- Database ---
        self.DATABASE_URL: str = os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg2://logimanual:logimanual@db:5432/logimanual",
        )

        # --- Queue ---
        self.REDIS_URL: str = os.getenv("REDIS_URL", "redis://redis:6379/0")
        self.RQ_QUEUE_NAME: str = os.getenv("RQ_QUEUE_NAME", "logimanual")

        # --- Storage ---
        self.STORAGE_BACKEND: str = os.getenv("STORAGE_BACKEND", "local").lower()
        self.LOCAL_STORAGE_DIR: str = os.getenv("LOCAL_STORAGE_DIR", "/storage")
        self.S3_ENDPOINT_URL: str = os.getenv("S3_ENDPOINT_URL", "") or ""
        self.S3_BUCKET: str = os.getenv("S3_BUCKET", "logimanual")
        self.S3_REGION: str = os.getenv("S3_REGION", "ap-northeast-1")
        self.S3_ACCESS_KEY_ID: str = os.getenv("S3_ACCESS_KEY_ID", "") or ""
        self.S3_SECRET_ACCESS_KEY: str = os.getenv("S3_SECRET_ACCESS_KEY", "") or ""

        # --- Upload limits (multi-GB support) ---
        self.MAX_UPLOAD_BYTES: int = int(os.getenv("MAX_UPLOAD_BYTES", str(8 * 1024**3)))
        self.UPLOAD_CHUNK_BYTES: int = int(os.getenv("UPLOAD_CHUNK_BYTES", str(8 * 1024**2)))
        # S3/R2 multipart part size for browser-direct presigned uploads.
        # Must be >= 5 MiB (the S3 multipart minimum part size); clamp up if smaller.
        self.UPLOAD_PART_BYTES: int = max(
            int(os.getenv("UPLOAD_PART_BYTES", str(16 * 1024**2))), 5 * 1024**2
        )

        # --- LLM (Anthropic) — used for on-demand translation ---
        self.ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "") or ""
        self.ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL", "claude-opus-4-8")

        # --- Google Maps (optional) — ⑧配送ルートの実道路距離・所要時間 ---
        # 未設定なら route エンジンは直線距離（ハバサイン）にフォールバックする。
        self.GOOGLE_MAPS_API_KEY: str = os.getenv("GOOGLE_MAPS_API_KEY", "") or ""

        # --- Work analysis ---
        # Default hourly labor rate (JPY) for the time/cost analysis figures.
        # The web viewer lets users override the rate client-side.
        try:
            self.WORK_HOURLY_RATE_JPY: int = int(os.getenv("WORK_HOURLY_RATE_JPY", "1200"))
        except ValueError:
            self.WORK_HOURLY_RATE_JPY = 1200

        # --- Service URLs / CORS ---
        self.API_BASE_URL: str = os.getenv("API_BASE_URL", "http://api:8000")
        self.CORS_ALLOW_ORIGINS: List[str] = _split_csv(
            os.getenv("CORS_ALLOW_ORIGINS", "http://localhost:3000")
        )
        # Public web origin (no trailing slash expected); used to build the
        # hosted manual URL encoded into QR codes.
        self.WEB_BASE_URL: str = os.getenv("WEB_BASE_URL", "")

        # Where to stash in-progress upload chunk parts before assembly.
        # Defaults beneath the storage dir so it shares the volume/mount.
        self.UPLOAD_TMP_DIR: str = os.getenv(
            "UPLOAD_TMP_DIR", os.path.join(self.LOCAL_STORAGE_DIR, "_uploads")
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
