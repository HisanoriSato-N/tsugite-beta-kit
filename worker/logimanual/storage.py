"""Storage backends (local filesystem + S3) using the documented key layout.

Key layout (docs/CONVENTIONS.md):
    videos/{video_id}/source.<ext>
    frames/{job_id}/raw/{step_id}.png
    frames/{job_id}/annotated/{step_id}.png
    outputs/{manual_id}/manual.md
    outputs/{manual_id}/manual.html
    outputs/{manual_id}/<name>_完全図解マニュアル_v1.0_<date>.pdf
    outputs/{manual_id}/verification_log.txt
    outputs/{manual_id}/annotated/

A backend exposes: save_bytes / get_bytes / save_file / url.
"""
from __future__ import annotations

import os
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from .config import Settings, settings as _default_settings


# --------------------------------------------------------------------------- #
# Key-layout helpers (single source of truth so every stage agrees)
# --------------------------------------------------------------------------- #
def video_source_key(video_id: str, ext: str) -> str:
    ext = ext.lstrip(".") or "mp4"
    return f"videos/{video_id}/source.{ext}"


def frame_raw_key(job_id: str, step_id: str) -> str:
    return f"frames/{job_id}/raw/{step_id}.png"


def frame_annotated_key(job_id: str, step_id: str) -> str:
    return f"frames/{job_id}/annotated/{step_id}.png"


def output_md_key(manual_id: str) -> str:
    return f"outputs/{manual_id}/manual.md"


def output_html_key(manual_id: str) -> str:
    return f"outputs/{manual_id}/manual.html"


def output_pdf_key(manual_id: str) -> str:
    # Stable key (mirrors manual.md / manual.html) so the API can locate the PDF
    # on S3/R2 without a list operation. The friendly dated download name is
    # applied by the API via Content-Disposition, not by the storage key.
    return f"outputs/{manual_id}/manual.pdf"


def output_verification_log_key(manual_id: str) -> str:
    return f"outputs/{manual_id}/verification_log.txt"


def output_captions_key(manual_id: str) -> str:
    """Persisted transcription captions (segments) for the web video player."""
    return f"outputs/{manual_id}/captions.json"


def output_quiz_key(manual_id: str) -> str:
    """Auto-generated comprehension quiz for the manual."""
    return f"outputs/{manual_id}/quiz.json"


def output_analysis_key(manual_id: str) -> str:
    """Work time/cost analysis + AI kaizen suggestions for the manual."""
    return f"outputs/{manual_id}/work_analysis.json"


def output_gaps_key(manual_id: str) -> str:
    """抜けていそうな工程の知らせ。"""
    return f"outputs/{manual_id}/gaps.json"


def output_translation_key(manual_id: str, lang: str) -> str:
    """On-demand translation artifact for a target language code."""
    return f"outputs/{manual_id}/translations/{lang}.json"


def output_translated_render_key(manual_id: str, lang: str, ext: str) -> str:
    """Rendered translated export (md/html/pdf) for a target language."""
    return f"outputs/{manual_id}/translations/{lang}/manual.{ext}"


def error_report_key(job_id: str) -> str:
    """Full failure report for a job (keyed by job_id, not manual_id, because a
    job can fail before any manual exists)."""
    return f"errors/{job_id}/report.txt"


def output_annotated_copy_key(manual_id: str, step_id: str) -> str:
    return f"outputs/{manual_id}/annotated/{step_id}.png"


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #
class StorageBackend(ABC):
    @abstractmethod
    def save_bytes(self, key: str, data: bytes, content_type: Optional[str] = None) -> str: ...

    @abstractmethod
    def get_bytes(self, key: str) -> bytes: ...

    @abstractmethod
    def save_file(self, key: str, local_path: str, content_type: Optional[str] = None) -> str: ...

    @abstractmethod
    def url(self, key: str) -> str: ...

    def download_file(self, key: str, local_path: str) -> str:
        """Stream an object to a local file (default: buffer via get_bytes).

        S3/R2 overrides this with a true streaming download so multi-GB source
        videos never load fully into memory.
        """
        with open(local_path, "wb") as fh:
            fh.write(self.get_bytes(key))
        return local_path


class LocalStorage(StorageBackend):
    """Stores objects under ``LOCAL_STORAGE_DIR`` preserving the key as path."""

    def __init__(self, root: str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = self.root / key
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def save_bytes(self, key: str, data: bytes, content_type: Optional[str] = None) -> str:
        self._path(key).write_bytes(data)
        return key

    def get_bytes(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def save_file(self, key: str, local_path: str, content_type: Optional[str] = None) -> str:
        dst = self._path(key)
        if os.path.abspath(local_path) != os.path.abspath(dst):
            shutil.copyfile(local_path, dst)
        return key

    def url(self, key: str) -> str:
        # Served by the API as a static/proxied path.
        return f"/storage/{key}"

    def local_path(self, key: str) -> str:
        """Absolute filesystem path (handy for ffmpeg/whisper that want a file)."""
        return str(self.root / key)


class S3Storage(StorageBackend):
    """boto3-backed object store (S3 / MinIO / R2 via S3_ENDPOINT_URL)."""

    def __init__(self, cfg: Settings):
        import boto3  # lazy: only needed for s3 backend

        self._bucket = cfg.s3_bucket
        client_kwargs = {"region_name": cfg.s3_region}
        if cfg.s3_endpoint_url:
            client_kwargs["endpoint_url"] = cfg.s3_endpoint_url
        if cfg.s3_access_key_id:
            client_kwargs["aws_access_key_id"] = cfg.s3_access_key_id
            client_kwargs["aws_secret_access_key"] = cfg.s3_secret_access_key
        self._client = boto3.client("s3", **client_kwargs)
        self._endpoint = cfg.s3_endpoint_url
        self._region = cfg.s3_region

    def save_bytes(self, key: str, data: bytes, content_type: Optional[str] = None) -> str:
        extra = {"ContentType": content_type} if content_type else {}
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, **extra)
        return key

    def get_bytes(self, key: str) -> bytes:
        obj = self._client.get_object(Bucket=self._bucket, Key=key)
        return obj["Body"].read()

    def download_file(self, key: str, local_path: str) -> str:
        # Streams to disk in chunks (no full-object buffering) — safe for
        # multi-GB source videos on a memory-constrained worker.
        self._client.download_file(self._bucket, key, local_path)
        return local_path

    def save_file(self, key: str, local_path: str, content_type: Optional[str] = None) -> str:
        extra = {"ContentType": content_type} if content_type else {}
        self._client.upload_file(local_path, self._bucket, key, ExtraArgs=extra or None)
        return key

    def url(self, key: str) -> str:
        if self._endpoint:
            return f"{self._endpoint.rstrip('/')}/{self._bucket}/{key}"
        return f"https://{self._bucket}.s3.{self._region}.amazonaws.com/{key}"


def get_storage(cfg: Optional[Settings] = None) -> StorageBackend:
    cfg = cfg or _default_settings
    if cfg.use_s3:
        return S3Storage(cfg)
    return LocalStorage(cfg.local_storage_dir)
