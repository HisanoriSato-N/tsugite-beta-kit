"""Storage backends (local filesystem + S3) sharing one key layout.

Key layout (docs/CONVENTIONS.md), produced/consumed jointly with the worker:
    videos/{video_id}/source.<ext>
    frames/{job_id}/raw/{step_id}.png
    frames/{job_id}/annotated/{step_id}.png
    outputs/{manual_id}/manual.md
    outputs/{manual_id}/manual.html
    outputs/{manual_id}/<name>_完全図解マニュアル_v1.0_<date>.pdf
    outputs/{manual_id}/verification_log.txt
    outputs/{manual_id}/annotated/

The API writes the uploaded source video and reads frames/outputs; the worker
writes frames/outputs. Both must agree on these keys, so they are built here
via helper functions rather than scattered string formatting.
"""
from __future__ import annotations

import os
import shutil
from abc import ABC, abstractmethod
from typing import BinaryIO, Iterable, Optional

from .config import Settings, settings


# --------------------------------------------------------------------------
# Key builders (shared contract with the worker)
# --------------------------------------------------------------------------
def video_source_key(video_id: str, ext: str) -> str:
    ext = ext.lstrip(".").lower() or "mp4"
    return f"videos/{video_id}/source.{ext}"


def frame_raw_key(job_id: str, step_id: str) -> str:
    return f"frames/{job_id}/raw/{step_id}.png"


def frame_annotated_key(job_id: str, step_id: str) -> str:
    return f"frames/{job_id}/annotated/{step_id}.png"


def output_key(manual_id: str, name: str) -> str:
    return f"outputs/{manual_id}/{name}"


def error_report_key(job_id: str) -> str:
    """Full failure report for a job (written by the worker on failure)."""
    return f"errors/{job_id}/report.txt"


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


def wms_source_key(import_id: str, ext: str = "csv") -> str:
    """Raw uploaded WMS export file (kept for audit/re-processing)."""
    ext = ext.lstrip(".").lower() or "csv"
    return f"wms/{import_id}/source.{ext}"


# --------------------------------------------------------------------------
# Backend interface
# --------------------------------------------------------------------------
class StorageBackend(ABC):
    @abstractmethod
    def save_stream(self, key: str, parts: Iterable[bytes]) -> int:
        """Write an ordered stream of byte chunks to `key`; return bytes written."""

    @abstractmethod
    def save_bytes(self, key: str, data: bytes) -> int: ...

    @abstractmethod
    def open(self, key: str) -> BinaryIO:
        """Return a binary file-like object positioned at the start of `key`."""

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def size(self, key: str) -> int: ...

    @abstractmethod
    def url(self, key: str) -> str:
        """A URL the web client can use to fetch the object (or an API proxy path)."""


# --------------------------------------------------------------------------
# Local filesystem backend
# --------------------------------------------------------------------------
class LocalStorage(StorageBackend):
    def __init__(self, root: str) -> None:
        self.root = root

    def _path(self, key: str) -> str:
        # Normalise and guard against traversal outside the root.
        full = os.path.normpath(os.path.join(self.root, key))
        if not full.startswith(os.path.normpath(self.root) + os.sep) and full != os.path.normpath(self.root):
            raise ValueError(f"Refusing to access key outside storage root: {key}")
        return full

    def save_stream(self, key: str, parts: Iterable[bytes]) -> int:
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        written = 0
        with open(path, "wb") as fh:
            for chunk in parts:
                fh.write(chunk)
                written += len(chunk)
        return written

    def save_bytes(self, key: str, data: bytes) -> int:
        return self.save_stream(key, [data])

    def open(self, key: str) -> BinaryIO:
        return open(self._path(key), "rb")

    def exists(self, key: str) -> bool:
        return os.path.exists(self._path(key))

    def size(self, key: str) -> int:
        return os.path.getsize(self._path(key))

    def url(self, key: str) -> str:
        # Local objects are served through the API media proxy route.
        return f"/api/media/{key}"


# --------------------------------------------------------------------------
# S3 backend
# --------------------------------------------------------------------------
class S3Storage(StorageBackend):
    def __init__(self, cfg: Settings) -> None:
        import boto3  # imported lazily so local-only deployments need no boto3 at import

        self.bucket = cfg.S3_BUCKET
        self.endpoint = cfg.S3_ENDPOINT_URL or None
        session_kwargs = {"region_name": cfg.S3_REGION}
        if cfg.S3_ACCESS_KEY_ID and cfg.S3_SECRET_ACCESS_KEY:
            session_kwargs["aws_access_key_id"] = cfg.S3_ACCESS_KEY_ID
            session_kwargs["aws_secret_access_key"] = cfg.S3_SECRET_ACCESS_KEY
        self._client = boto3.client("s3", endpoint_url=self.endpoint, **session_kwargs)

    def save_stream(self, key: str, parts: Iterable[bytes]) -> int:
        # Buffer to a temp file then upload; keeps the interface uniform and
        # supports multi-GB sources without holding everything in memory.
        import tempfile

        written = 0
        with tempfile.NamedTemporaryFile(delete=True) as tmp:
            for chunk in parts:
                tmp.write(chunk)
                written += len(chunk)
            tmp.flush()
            tmp.seek(0)
            self._client.upload_fileobj(tmp, self.bucket, key)
        return written

    def save_bytes(self, key: str, data: bytes) -> int:
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data)
        return len(data)

    def open(self, key: str) -> BinaryIO:
        obj = self._client.get_object(Bucket=self.bucket, Key=key)
        return obj["Body"]

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False

    def size(self, key: str) -> int:
        obj = self._client.head_object(Bucket=self.bucket, Key=key)
        return int(obj["ContentLength"])

    def url(self, key: str) -> str:
        return self._client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=3600
        )

    # --- Multipart (browser-direct presigned upload; S3/R2 only) -----------
    # These let the web client PUT parts straight to object storage so the API
    # never proxies multi-GB bodies. The server stays stateless: the client
    # holds the UploadId and the key is always re-derived server-side.
    def create_multipart(self, key: str) -> str:
        resp = self._client.create_multipart_upload(Bucket=self.bucket, Key=key)
        return resp["UploadId"]

    def presign_part(
        self, key: str, upload_id: str, part_number: int, expires: int = 3600
    ) -> str:
        return self._client.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "UploadId": upload_id,
                "PartNumber": part_number,
            },
            ExpiresIn=expires,
        )

    def complete_multipart(self, key: str, upload_id: str, parts: list[dict]) -> None:
        # Each part is {"PartNumber": int, "ETag": str}; S3 requires ascending order.
        ordered = sorted(parts, key=lambda p: p["PartNumber"])
        self._client.complete_multipart_upload(
            Bucket=self.bucket,
            Key=key,
            UploadId=upload_id,
            MultipartUpload={"Parts": ordered},
        )

    def abort_multipart(self, key: str, upload_id: str) -> None:
        self._client.abort_multipart_upload(
            Bucket=self.bucket, Key=key, UploadId=upload_id
        )


# --------------------------------------------------------------------------
# Factory
# --------------------------------------------------------------------------
_backend: Optional[StorageBackend] = None


def get_storage() -> StorageBackend:
    global _backend
    if _backend is None:
        if settings.STORAGE_BACKEND == "s3":
            _backend = S3Storage(settings)
        else:
            _backend = LocalStorage(settings.LOCAL_STORAGE_DIR)
    return _backend


# --------------------------------------------------------------------------
# Upload chunk staging (local temp area, keyed by upload_id)
# --------------------------------------------------------------------------
class ChunkStaging:
    """Stores in-progress upload chunk parts on the local filesystem.

    Even with the S3 backend, chunks are staged locally and assembled into the
    final object on `complete`. Parts live under UPLOAD_TMP_DIR/{upload_id}/.
    """

    def __init__(self, tmp_dir: str) -> None:
        self.tmp_dir = tmp_dir

    def _dir(self, upload_id: str) -> str:
        d = os.path.normpath(os.path.join(self.tmp_dir, upload_id))
        if not d.startswith(os.path.normpath(self.tmp_dir)):
            raise ValueError("Invalid upload_id")
        return d

    def write_chunk(self, upload_id: str, index: int, data: bytes) -> int:
        d = self._dir(upload_id)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{index:09d}.part"), "wb") as fh:
            fh.write(data)
        return len(data)

    def list_parts(self, upload_id: str) -> list[str]:
        d = self._dir(upload_id)
        if not os.path.isdir(d):
            return []
        return [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.endswith(".part")]

    def total_size(self, upload_id: str) -> int:
        return sum(os.path.getsize(p) for p in self.list_parts(upload_id))

    def iter_parts(self, upload_id: str) -> Iterable[bytes]:
        for part in self.list_parts(upload_id):
            with open(part, "rb") as fh:
                while True:
                    block = fh.read(1024 * 1024)
                    if not block:
                        break
                    yield block

    def cleanup(self, upload_id: str) -> None:
        d = self._dir(upload_id)
        shutil.rmtree(d, ignore_errors=True)


_staging: Optional[ChunkStaging] = None


def get_staging() -> ChunkStaging:
    global _staging
    if _staging is None:
        _staging = ChunkStaging(settings.UPLOAD_TMP_DIR)
    return _staging
