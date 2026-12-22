"""Structured error capture for pipeline failures.

When a job fails we want the *cause* to be obvious — both on the web screen and
to whoever debugs it. So on failure the pipeline:

  1. writes a full, human-readable report (stage, exception type, message,
     traceback, context) to storage at ``errors/{job_id}/report.txt``, and
  2. stores a concise one-line summary plus a Japanese hint in ``jobs.error``.

The API serves the full report at ``GET /jobs/{job_id}/error`` and the web
failure screen shows the summary + hint and offers the full log (copyable).

Everything here is best-effort and must never raise — error reporting must not
mask the original failure.
"""
from __future__ import annotations

import datetime
import traceback
from typing import Dict, Optional


# Map a substring found in the stage/exception text to a Japanese, actionable
# hint. First match wins. Keep these specific and few — a wrong hint is worse
# than none.
_HINTS = [
    ("max_tokens", "動画が長い、または手順が多すぎて生成が途中で打ち切られた可能性があります。"
                   "短い動画で試すか、作業を分割して撮影してください。"),
    ("anthropic", "AI（Anthropic）への接続に失敗しました。ANTHROPIC_API_KEY とネットワークを確認してください。"),
    ("api_key", "ANTHROPIC_API_KEY が未設定か無効です。worker の環境変数を確認してください。"),
    ("authentication", "AI APIキーの認証に失敗しました。ANTHROPIC_API_KEY を確認してください。"),
    ("rate_limit", "AI APIのレート制限に達しました。少し待ってから再実行してください。"),
    ("overloaded", "AI APIが混雑しています。少し待ってから再実行してください。"),
    ("transform", "PDF生成ライブラリ（WeasyPrint/pydyf）のバージョン不整合です。"
                  "worker を最新の依存関係で再ビルドしてください。"),
    ("weasyprint", "PDF生成に失敗しました。MD/HTMLは生成されている可能性があります。"),
    ("ffprobe", "動画の解析（ffprobe）に失敗しました。動画ファイルの形式が壊れていないか確認してください。"),
    ("ffmpeg", "フレーム抽出（ffmpeg）に失敗しました。動画ファイルの形式を確認してください。"),
    ("nosuchkey", "元動画がストレージに見つかりません。アップロードが完了しているか確認してください。"),
    ("download", "元動画の取得に失敗しました。アップロード完了とストレージ設定（S3/R2）を確認してください。"),
    ("connection", "外部サービスへの接続に失敗しました。DB/Redis/ストレージの接続情報を確認してください。"),
    ("out of memory", "メモリ不足です。動画の解像度や長さを下げるか、worker のメモリを増やしてください。"),
    ("killed", "処理が強制終了されました（メモリ不足の可能性）。worker のメモリ増強を検討してください。"),
]

# Per-stage fallback hint when no exception-text match is found.
_STAGE_HINTS = {
    "extracting": "動画の解析・フレーム抽出中に失敗しました。動画ファイルが正常か確認してください。",
    "transcribing": "音声の文字起こし中に失敗しました（通常はスキップされます）。",
    "structuring": "AIによる手順構造化中に失敗しました。AI接続と動画内容を確認してください。",
    "annotating": "注釈描画中に失敗しました。",
    "verifying": "視覚検証中に失敗しました。",
    "rendering": "マニュアル生成（MD/HTML/PDF）中に失敗しました。",
}


def friendly_hint(stage: Optional[str], exc: BaseException) -> Optional[str]:
    """Return a short Japanese hint for a known failure shape, or None."""
    haystack = f"{stage or ''} {type(exc).__name__} {exc}".lower()
    for needle, hint in _HINTS:
        if needle in haystack:
            return hint
    if stage and stage in _STAGE_HINTS:
        return _STAGE_HINTS[stage]
    return None


def concise_error(stage: Optional[str], exc: BaseException, hint: Optional[str] = None) -> str:
    """One-line summary stored in ``jobs.error`` and shown prominently."""
    head = f"[{stage}] " if stage else ""
    msg = str(exc).strip() or "(メッセージなし)"
    line = f"{head}{type(exc).__name__}: {msg}"
    if hint:
        line = f"{line}\nヒント: {hint}"
    return line[:2000]


def build_report(
    job_id: str,
    stage: Optional[str],
    exc: BaseException,
    *,
    video_id: Optional[str] = None,
    context: Optional[Dict[str, object]] = None,
) -> str:
    """Build the full, copyable failure report written to storage."""
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    hint = friendly_hint(stage, exc)
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))

    lines = [
        "================ LogiManual 失敗レポート ================",
        f"発生時刻 (UTC): {now}",
        f"ジョブID       : {job_id}",
        f"動画ID         : {video_id or '-'}",
        f"失敗ステージ   : {stage or '-'}",
        f"例外           : {type(exc).__name__}: {exc}",
    ]
    if hint:
        lines.append(f"対処ヒント     : {hint}")
    if context:
        lines.append("--- 文脈 ---")
        for k, v in context.items():
            lines.append(f"{k}: {v}")
    lines.append("--- トレースバック ---")
    lines.append(tb.rstrip())
    lines.append("=========================================================")
    return "\n".join(lines)
