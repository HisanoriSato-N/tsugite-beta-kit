"""LogiManual API application factory.

Mounts all routers under /api, configures CORS from CORS_ALLOW_ORIGINS, and
exposes /healthz plus a local media proxy used by LocalStorage URLs.
"""
from __future__ import annotations

import math

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import local_mode
from .auth import require_manager
from .config import settings
from .routers import (
    auth_routes,
    chat_edit,
    forecast,
    jobs,
    learning,
    library,
    manuals,
    ops,
    ops_analytics,
    ops_costing,
    ops_demo,
    ops_quotes,
    projects,
    uploads,
    documents,
    qa_routes,
    insights_routes,
)
from .storage import LocalStorage, get_storage

app = FastAPI(title="LogiManual API", version="1.0.0")


def _finite_json(v):
    """JSON にできない数（Infinity・NaN）を文字列にする（入れ子もたどる）。"""
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    if isinstance(v, dict):
        return {k: _finite_json(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_finite_json(x) for x in v]
    return v


@app.exception_handler(RequestValidationError)
async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """入力チェックの 422（形は FastAPI の既定と同じ {"detail": [...]}）。

    既定の処理は入力値（input）をそのまま返すので、Infinity・NaN を送られると応答を JSON に
    できず 500 になる（TP-BH2-15）。その値だけ文字列に直して 422 を返す。
    """
    return JSONResponse(status_code=422, content={"detail": _finite_json(jsonable_encoder(exc.errors()))})


@app.on_event("startup")
def _startup_migrations() -> None:
    # 手元モード（TSUGITE_LOCAL_MODE=1）で公開用の設定があれば、DB に触る前に起動を止める
    if local_mode.enabled():
        local_mode.check_safe_or_raise()
    # 新機能テーブル（物流ABC見積もり・WMS・スロッティング）を冪等作成。
    # Postgres 稼働時のみ実行し、失敗しても起動は止めない（bootstrap 内で保証）。
    from .bootstrap import run_startup_migrations

    run_startup_migrations()
    # 手元モード：このパソコンの会社と管理者を用意し、このパソコンのデータをまとめる
    local_mode.on_startup()


@app.middleware("http")
async def _local_mode_guard(request: Request, call_next):
    """手元モードのときだけ：Host は localhost・127.0.0.1・compose の中の名前だけ、変更は同じパソコンの画面からだけ。"""
    if local_mode.enabled():
        why = local_mode.request_refusal(request.method, request.headers)
        if why:
            status = 400 if "接続" in why else 403
            return JSONResponse(status_code=status, content={"detail": why})
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOW_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers mounted under /api (each router carries its own sub-prefix).
# ログイン必須化：管理の画面（projects・ops・forecast）は、読むのはログインした人、
# 変えるのは管理者・作る人だけ（auth.require_manager）。learning は受講者リンクの入口だけ公開（learning.py）。
_MANAGER = [Depends(require_manager)]
app.include_router(uploads.router, prefix="/api")
app.include_router(jobs.router, prefix="/api")
# 一覧・検索（/manuals, /manuals/facets）は /{manual_id} より先に登録する
app.include_router(library.router, prefix="/api")
app.include_router(manuals.router, prefix="/api")
app.include_router(chat_edit.router, prefix="/api")
app.include_router(qa_routes.router, prefix="/api")
app.include_router(insights_routes.router, prefix="/api")
app.include_router(documents.router, prefix="/api")
app.include_router(auth_routes.router, prefix="/api")
app.include_router(auth_routes.admin_router, prefix="/api")
app.include_router(projects.router, prefix="/api", dependencies=_MANAGER)
app.include_router(ops.router, prefix="/api", dependencies=_MANAGER)
app.include_router(ops_demo.router, prefix="/api", dependencies=_MANAGER)
app.include_router(ops_quotes.router, prefix="/api", dependencies=_MANAGER)
app.include_router(ops_costing.router, prefix="/api", dependencies=_MANAGER)
app.include_router(ops_analytics.router, prefix="/api", dependencies=_MANAGER)
app.include_router(forecast.router, prefix="/api", dependencies=_MANAGER)
app.include_router(learning.router, prefix="/api")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "service": "logimanual-api"}


_MEDIA_BLOCK = 1024 * 1024  # 1 MiB streaming block


def _parse_range(header: str, size: int):
    """Parse a ``Range: bytes=start-end`` header against a known object size.

    Returns ``(start, end)`` inclusive byte offsets, or ``None`` if the header
    is absent/unparseable/unsatisfiable (caller falls back to a full response).
    Only a single byte range is supported.
    """
    if not header:
        return None
    header = header.strip()
    if not header.startswith("bytes="):
        return None
    spec = header[len("bytes="):].split(",")[0].strip()
    if "-" not in spec:
        return None
    start_s, _, end_s = spec.partition("-")
    try:
        if start_s == "":
            # Suffix range: last N bytes.
            if end_s == "":
                return None
            length = int(end_s)
            if length <= 0:
                return None
            start = max(0, size - length)
            end = size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s != "" else size - 1
    except ValueError:
        return None
    if start < 0 or start >= size:
        return None
    end = min(end, size - 1)
    if end < start:
        return None
    return start, end


def _range_unsatisfiable(header: str, size: int) -> bool:
    """True if ``header`` is a well-formed explicit byte range whose first byte
    position is at/after EOF (start >= size) — which RFC 7233 says must be 416.

    Returns False for absent/unparseable headers and suffix ranges (those fall
    back to a normal full response rather than an error).
    """
    if not header:
        return False
    header = header.strip()
    if not header.startswith("bytes="):
        return False
    spec = header[len("bytes="):].split(",")[0].strip()
    start_s, sep, _ = spec.partition("-")
    if not sep or not start_s.isdigit():
        return False
    return int(start_s) >= size


@app.get("/api/media/{key:path}")
def serve_media(key: str, request: Request):
    """Serve a stored object for the local backend.

    LocalStorage.url() points here so the web client can fetch annotated frame
    images and other artifacts directly. For S3 this route is unused (presigned
    URLs are returned instead).

    Supports HTTP Range so <video> seeking works on the local backend: a valid
    ``Range`` header yields 206 Partial Content with the requested byte range;
    otherwise the full object is streamed with ``Accept-Ranges: bytes``.
    """
    storage = get_storage()
    if not isinstance(storage, LocalStorage):
        raise HTTPException(status_code=404, detail="media proxy only serves local storage")
    if not storage.exists(key):
        raise HTTPException(status_code=404, detail="object not found")

    # Best-effort content type from extension.
    import mimetypes

    media_type = mimetypes.guess_type(key)[0] or "application/octet-stream"
    size = storage.size(key)

    range_header = request.headers.get("range", "")
    rng = _parse_range(range_header, size)

    # A well-formed but unsatisfiable range (first-byte-pos past EOF) must yield
    # 416 per RFC 7233, not a silent full 200 response.
    if rng is None and _range_unsatisfiable(range_header, size):
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )

    if rng is not None:
        start, end = rng
        length = end - start + 1

        def _iter_range():
            fh = storage.open(key)
            try:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    block = fh.read(min(_MEDIA_BLOCK, remaining))
                    if not block:
                        break
                    remaining -= len(block)
                    yield block
            finally:
                fh.close()

        headers = {
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
            "Accept-Ranges": "bytes",
        }
        return StreamingResponse(
            _iter_range(), status_code=206, media_type=media_type, headers=headers
        )

    def _iter():
        fh = storage.open(key)
        try:
            while True:
                block = fh.read(_MEDIA_BLOCK)
                if not block:
                    break
                yield block
        finally:
            fh.close()

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(size),
    }
    return StreamingResponse(_iter(), media_type=media_type, headers=headers)
