"""QR code generation + render-context plumbing.

Covers:
  - manual_url builds {base}/manuals/{id}, strips trailing slash, None on empty
  - qr_png_bytes returns valid PNG bytes
  - qr_data_uri wraps as a data: URI (None on empty url)
  - render_all builds the QR from web_base_url and embeds it in HTML; MD shows
    the URL as a link
  - structure._downscale_png shrinks a large PNG and passes small ones through
"""
import base64
import io

import pytest

from logimanual.render import render as render_stage


# --------------------------------------------------------------------------- #
# URL + QR helpers
# --------------------------------------------------------------------------- #
def test_manual_url_strips_trailing_slash():
    assert render_stage.manual_url("https://x.app/", "abc") == "https://x.app/manuals/abc"
    assert render_stage.manual_url("https://x.app", "abc") == "https://x.app/manuals/abc"


def test_manual_url_empty_base_returns_none():
    assert render_stage.manual_url("", "abc") is None
    assert render_stage.manual_url(None, "abc") is None


def test_qr_png_bytes_is_valid_png():
    raw = render_stage.qr_png_bytes("https://x.app/manuals/abc")
    assert isinstance(raw, bytes) and len(raw) > 0
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"  # PNG magic


def test_qr_data_uri_wraps_png():
    uri = render_stage.qr_data_uri("https://x.app/manuals/abc")
    assert uri and uri.startswith("data:image/png;base64,")
    # The payload decodes back to a PNG.
    payload = uri.split(",", 1)[1]
    assert base64.b64decode(payload)[:8] == b"\x89PNG\r\n\x1a\n"


def test_qr_data_uri_none_on_empty():
    assert render_stage.qr_data_uri(None) is None
    assert render_stage.qr_data_uri("") is None


# --------------------------------------------------------------------------- #
# render_all QR plumbing
# --------------------------------------------------------------------------- #
class _MemStorage:
    def __init__(self):
        self.objects = {}

    def save_bytes(self, key, data, content_type=None):
        self.objects[key] = data
        return key

    def get_bytes(self, key):
        return self.objects[key]

    def save_file(self, key, local_path, content_type=None):
        return key

    def url(self, key):
        return f"/storage/{key}"


def _inputs():
    return render_stage.RenderInputs(
        manual={
            "title": "テスト手順", "doc_number": None, "manual_type": "fieldwork",
            "language": "ja", "version": "v1.0",
        },
        sections=[{
            "kind": "steps", "title": "手順", "body_md": None,
            "steps": [{
                "step_no": "1", "title": "作業", "description_md": "説明",
                "timestamp_sec": None, "youtube_url": None, "is_critical": False,
                "safety_warning": None, "op_box_md": None, "frame_url": None,
            }],
        }],
        glossary=[],
    )


def test_render_all_embeds_qr_when_web_base_url(monkeypatch):
    storage = _MemStorage()
    monkeypatch.setattr(render_stage, "render_pdf", lambda html, base_url=None: b"%PDF-")

    out = render_stage.render_all(
        "manual-xyz", _inputs(), storage=storage, web_base_url="https://x.app"
    )

    html = storage.objects[out["html"]].decode("utf-8")
    assert "data:image/png;base64," in html  # QR embedded inline (self-contained)
    assert "https://x.app/manuals/manual-xyz" in html
    assert "スマホでウェブ版を開く" in html

    md = storage.objects[out["md"]].decode("utf-8")
    assert "https://x.app/manuals/manual-xyz" in md  # MD links the URL


def test_render_all_no_qr_when_base_empty(monkeypatch):
    storage = _MemStorage()
    monkeypatch.setattr(render_stage, "render_pdf", lambda html, base_url=None: b"%PDF-")
    out = render_stage.render_all("manual-xyz", _inputs(), storage=storage, web_base_url="")
    html = storage.objects[out["html"]].decode("utf-8")
    assert "data:image/png;base64," not in html
    assert "スマホでウェブ版を開く" not in html


# --------------------------------------------------------------------------- #
# structure._downscale_png
# --------------------------------------------------------------------------- #
from logimanual.stages.structure import _downscale_png


def _png(w, h):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), (123, 50, 200)).save(buf, format="PNG")
    return buf.getvalue()


def test_downscale_shrinks_large_png():
    from PIL import Image

    out = _downscale_png(_png(4000, 2000), max_edge=1024)
    img = Image.open(io.BytesIO(out))
    assert max(img.size) == 1024


def test_downscale_passthrough_small_png():
    src = _png(200, 100)
    assert _downscale_png(src, max_edge=1024) == src


def test_downscale_graceful_on_garbage():
    # Non-image bytes must not crash; original bytes are returned.
    assert _downscale_png(b"not a png", max_edge=1024) == b"not a png"
