"""End-to-end demo of the deterministic LogiManual pipeline on a generated video.

This exercises the REAL pipeline modules — keyframes (ffmpeg scene-detect + ±0.5s
sharpest-frame via OpenCV), annotate (Pillow numbered markers + danger overlay),
and render (Jinja2 Markdown/HTML + WeasyPrint PDF) — on a synthetic "forklift
pallet transport" video.

What is REAL here:
  * ffmpeg frame extraction + scene detection
  * Laplacian-variance sharpest-frame selection (keyframes.extract_keyframes)
  * number-marker / danger-overlay drawing (annotate.annotate_image)
  * Markdown / HTML / PDF rendering (render.render_all-style calls)

What is SUBSTITUTED (needs services not available in this sandbox):
  * transcribe (faster-whisper) and structure (Anthropic LLM) are replaced by a
    hand-authored StructuredManual fixture standing in for the LLM output. It is
    clearly a fixture — NOT a real transcription/LLM result.

Usage:
    python worker/examples/demo_e2e.py [output_dir] [--video PATH]

If no --video is given, a synthetic warehouse video is generated with ffmpeg.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

# Make the package importable when run from the repo root or worker/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from logimanual.stages import keyframes as kf_stage  # noqa: E402
from logimanual.stages import annotate as annotate_stage  # noqa: E402
from logimanual.render import render as render_stage  # noqa: E402


# --------------------------------------------------------------------------- #
# 1. Synthetic video generation (stand-in for an uploaded forklift video)
# --------------------------------------------------------------------------- #
SCENES = [
    # (title, body, [ (label, x, y) ... markers ], danger_box_or_None)
    ("安全確認", "ヘルメット・安全靴を着用し周囲を確認",
     [("ヘルメット", 120, 180), ("周囲確認", 520, 360)], None),
    ("フォーク差し込み", "パレット差込口へ爪を水平に挿入",
     [("フォーク爪", 160, 420), ("パレット差込口", 540, 300)], None),
    ("リフト上昇", "リフトレバーをゆっくり手前へ",
     [("リフトレバー", 130, 250)], None),
    ("走行・運搬", "後方・歩行者動線に注意して低速走行",
     [("進行方向", 520, 200)], (60, 360, 420, 520)),  # danger overlay = 動線
    ("荷下ろし・完了確認", "水平に下ろし爪を引き抜く",
     [("荷崩れ確認", 480, 360)], None),
]

W, H = 960, 540


def _font(pt: int):
    for p in [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
        "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    ]:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, pt)
            except Exception:
                pass
    return ImageFont.load_default()


def _scene_image(idx: int) -> Image.Image:
    title, body, markers, _ = SCENES[idx]
    # Distinct background tint per scene so ffmpeg scene-detection fires.
    tints = [(40, 60, 90), (60, 80, 50), (90, 70, 40), (80, 50, 60), (50, 80, 80)]
    img = Image.new("RGB", (W, H), tints[idx % len(tints)])
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 70], fill=(33, 33, 33))
    d.text((24, 18), f"シーン{idx + 1}: {title}", font=_font(34), fill=(255, 255, 255))
    d.text((24, H - 50), body, font=_font(24), fill=(230, 230, 230))
    # Draw labelled "equipment" rectangles at the marker anchor positions.
    for label, x, y in markers:
        d.rectangle([x, y, x + 220, y + 56], outline=(255, 255, 255), width=3)
        d.text((x + 10, y + 14), label, font=_font(22), fill=(255, 255, 0))
    return img


def generate_video(path: str) -> float:
    """Render scene frames and encode an mp4 with ffmpeg. Returns duration sec."""
    fps = 10
    secs_per_scene = 3
    with tempfile.TemporaryDirectory() as tmp:
        n = 0
        for i in range(len(SCENES)):
            frame = _scene_image(i)
            for _ in range(fps * secs_per_scene):
                frame.save(os.path.join(tmp, f"f{n:05d}.png"))
                n += 1
        cmd = [
            "ffmpeg", "-y", "-framerate", str(fps),
            "-i", os.path.join(tmp, "f%05d.png"),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), path,
        ]
        subprocess.run(cmd, capture_output=True, check=True)
    return len(SCENES) * secs_per_scene


def video_duration(path: str) -> float:
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    cap.release()
    return (frames / fps) if fps else 0.0


# --------------------------------------------------------------------------- #
# 2. LLM-output FIXTURE (stands in for the structure stage)
# --------------------------------------------------------------------------- #
def build_manual_fixture(keyframe_ts):
    """Return (manual, sections, glossary) dicts for render, plus per-step markers.

    keyframe_ts: list of timestamps of the extracted keyframes (one per scene-ish).
    NOTE: in production this is produced by the Anthropic LLM from the transcript
    + frames. Here it is a fixture so the demo can run without an API key.
    """
    steps = []
    per_step_markers = []  # list of (markers, dangers) aligned with steps
    for i, (title, body, markers, danger) in enumerate(SCENES):
        ts = keyframe_ts[i] if i < len(keyframe_ts) else None
        marker_specs = []
        for n, (label, x, y) in enumerate(markers, start=1):
            marker_specs.append(annotate_stage.MarkerSpec(number=n, bbox=(x, y, x + 220, y + 56)))
        danger_specs = [annotate_stage.DangerSpec(bbox=danger)] if danger else []
        op = " → ".join(f"❶{m[0]}" if j == 0 else f"❷{m[0]}" for j, m in enumerate(markers))
        steps.append({
            "step_no": str(i + 1),
            "title": title,
            "description_md": "　".join(
                f"❶ 『{markers[0][0]}』を確認します。" if markers else body
                for _ in [0]
            ) + f"（{body}）",
            "timestamp_sec": ts,
            "youtube_url": None,
            "is_critical": (i == 2),  # リフト上昇を急所に
            "safety_warning": ("後方および歩行者の動線を必ず目視確認すること。"
                               if danger else None),
            "op_box_md": op,
            "frame_url": None,  # filled with a data URI after annotation
        })
        per_step_markers.append((marker_specs, danger_specs))

    sections = [
        {"kind": "safety", "title": "安全上の注意", "body_md":
            "フォークリフト荷役では挟まれ・接触・荷崩れの危険がある。"
            "有資格者のみ操作し、ヘルメット・安全靴・反射ベストを着用すること。", "steps": []},
        {"kind": "steps", "title": "詳細手順", "body_md": None, "steps": steps},
    ]
    glossary = [
        {"term": "パレット", "definition": "荷物を載せる荷役台。フォークの差込口を持つ。"},
        {"term": "動線", "definition": "人や車両が移動する経路。交差部は接触危険が高い。"},
        {"term": "荷崩れ", "definition": "積荷の崩落。走行・荷下ろし時に発生しやすい。"},
    ]
    manual = {
        "title": "フォークリフトによるパレット運搬作業",
        "doc_number": "MAN-FL-001",
        "manual_type": "fieldwork",
        "language": "ja",
        "version": "v1.0",
    }
    return manual, sections, glossary, per_step_markers


# --------------------------------------------------------------------------- #
# 3. Driver
# --------------------------------------------------------------------------- #
def main():
    args = [a for a in sys.argv[1:] if a != "--video"]
    out_dir = Path(args[0]) if args else Path("./sample_run")
    out_dir.mkdir(parents=True, exist_ok=True)
    video_arg = None
    if "--video" in sys.argv:
        video_arg = sys.argv[sys.argv.index("--video") + 1]

    video_path = video_arg or str(out_dir / "synthetic_forklift.mp4")
    if not video_arg:
        print("[1/5] generating synthetic forklift video ...")
        dur = generate_video(video_path)
    else:
        dur = video_duration(video_path)
    print(f"      video={video_path} duration={dur:.1f}s")

    print("[2/5] extracting keyframes (REAL ffmpeg scene-detect + ±0.5s sharpest) ...")
    detected = kf_stage.detect_scene_timestamps(video_path)
    print(f"      ffmpeg scene cuts @ {[round(t, 1) for t in detected]}")
    # One sharpest frame per scene center, via the real ±0.5s sharpest selector.
    secs_per_scene = dur / len(SCENES)
    centers = [round(secs_per_scene * (i + 0.5), 2) for i in range(len(SCENES))]
    kfs = []
    for c in centers:
        kf = kf_stage.extract_sharpest_at(video_path, c)
        if kf is not None:
            kfs.append(kf)
    print(f"      {len(kfs)} keyframes @ {[round(k.timestamp_sec, 1) for k in kfs]} "
          f"sharpness={[round(k.sharpness_score) for k in kfs]}")

    kf_ts = [k.timestamp_sec for k in kfs]
    manual, sections, glossary, per_step_markers = build_manual_fixture(kf_ts)

    print("[3/5] annotating frames (REAL Pillow numbered markers + danger overlay) ...")
    ann_dir = out_dir / "annotated"
    ann_dir.mkdir(exist_ok=True)
    steps = sections[1]["steps"]
    for i, step in enumerate(steps):
        if i >= len(kfs):
            break
        ok, buf = cv2.imencode(".png", kfs[i].image)
        raw_png = buf.tobytes()
        markers, dangers = per_step_markers[i]
        annotated = annotate_stage.annotate_image(raw_png, markers, dangers=dangers)
        ann_path = ann_dir / f"step{i + 1}.png"
        ann_path.write_bytes(annotated)
        # Embed as data URI exactly like pipeline._data_uri does.
        import base64
        b64 = base64.standard_b64encode(annotated).decode("ascii")
        step["frame_url"] = f"data:image/png;base64,{b64}"
        print(f"      step{i + 1}: {len(markers)} marker(s)"
              f"{' + danger' if dangers else ''} -> {ann_path.name}")

    print("[4/5] rendering Markdown + HTML (REAL Jinja2) ...")
    inputs = render_stage.RenderInputs(manual=manual, sections=sections, glossary=glossary)
    md = render_stage.render_markdown(inputs)
    html = render_stage.render_html(inputs)
    (out_dir / "manual.md").write_text(md, encoding="utf-8")
    (out_dir / "manual.html").write_text(html, encoding="utf-8")

    print("[5/5] rendering PDF (REAL WeasyPrint) ...")
    fname = render_stage.pdf_filename(manual["title"], manual["version"])
    try:
        pdf = render_stage.render_pdf(html)
        (out_dir / fname).write_bytes(pdf)
        print(f"      PDF -> {fname} ({len(pdf)} bytes)")
    except Exception as e:  # pragma: no cover
        print(f"      PDF SKIPPED ({e.__class__.__name__}: {e})")

    print(f"\nDONE. Artifacts in {out_dir}/")


if __name__ == "__main__":
    main()
