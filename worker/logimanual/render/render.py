"""Stage 8: render Markdown + standalone HTML + WeasyPrint PDF.

Outputs are written to ``outputs/{manual_id}/`` per the documented key layout.
PDF filename: ``<name>_完全図解マニュアル_v1.0_<date>.pdf``.
"""
from __future__ import annotations

import base64
import datetime
import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..claude_call import model_label
from ..config import settings
from .. import storage as storagemod
from .i18n import LABELS_JA, labels_for

log = logging.getLogger("logimanual.render")

try:  # markdown is a light pure-python dep; guard for import-time safety
    import markdown as _markdown_lib

    _HAVE_MARKDOWN = True
except Exception:  # pragma: no cover
    _markdown_lib = None  # type: ignore
    _HAVE_MARKDOWN = False

_TEMPLATE_DIR = Path(__file__).parent
_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATE_DIR)),
    # NOTE: templates are named ``*.html.j2`` — plain ["html"] does NOT match
    # that double extension, silently disabling autoescape.
    autoescape=select_autoescape(enabled_extensions=("html", "htm", "html.j2")),
    trim_blocks=True,
    lstrip_blocks=True,
)


def md_to_html(text: Optional[str]) -> str:
    """Markdown -> HTML for the ``*_md`` fields (tables, bold, lists, breaks).

    The LLM writes Markdown into body_md/description_md/op_box_md; without this
    filter the PDF/HTML exports print pipes and asterisks literally. Raw HTML
    tags in the source are escaped BEFORE conversion so ``|safe`` output can
    never inject markup, and ``- [ ]`` checkboxes (unsupported by the python
    markdown core) become printable ☐/☑ glyphs. Degrades to escaped text with
    line breaks when the markdown package is unavailable.
    """
    if not text:
        return ""
    src = str(text)
    src = (
        src.replace("- [x] ", "- ☑ ")
        .replace("- [X] ", "- ☑ ")
        .replace("- [ ] ", "- ☐ ")
    )
    if _HAVE_MARKDOWN:
        # Neutralize anything that parses as a raw HTML tag ("<" followed by a
        # letter, "/", "!" or "?") while leaving prose like "3 < 5" intact.
        safe_src = re.sub(r"<(?=[A-Za-z/!?])", "&lt;", src)
        try:
            return _markdown_lib.markdown(
                safe_src, extensions=["tables", "sane_lists", "nl2br"]
            )
        except Exception:  # pragma: no cover - fall through to plain text
            log.warning("markdown conversion failed; falling back to text", exc_info=True)
    import html as _html

    return "<p>" + _html.escape(src).replace("\n", "<br>") + "</p>"


_env.filters["md"] = md_to_html


@dataclass
class RenderInputs:
    manual: Dict          # {title, doc_number, manual_type, language, version}
    sections: List[Dict]  # each: {kind, title, body_md, steps:[...]}
    glossary: List[Dict]  # [{term, definition}]
    manual_url: Optional[str] = None    # hosted web-manual URL (QR target)
    qr_data_uri: Optional[str] = None   # inline QR PNG data URI (None -> hidden)
    analysis: Optional[Dict] = None     # work_analysis.json dict (None -> section hidden)
    gaps: Optional[List[Dict]] = None   # まだ確認していない、抜けていそうな工程
    ai_label: Optional[str] = None      # 作った AI の名前（None -> 設定の Claude）
    labels: Optional[Dict] = None       # translated UI labels (None -> ja defaults)


def _today() -> str:
    return datetime.date.today().isoformat()


def _safe_name(title: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|\s]+", "_", (title or "manual")).strip("_")
    return name or "manual"


def pdf_filename(title: str, version: str = "v1.0", date: Optional[str] = None) -> str:
    return f"{_safe_name(title)}_完全図解マニュアル_{version}_{date or _today()}.pdf"


# --------------------------------------------------------------------------- #
# QR code (web manual)
# --------------------------------------------------------------------------- #
def manual_url(web_base_url: Optional[str], manual_id: str) -> Optional[str]:
    """Hosted web-manual URL ``{base}/manuals/{id}`` (None when base is empty)."""
    base = (web_base_url or "").rstrip("/")
    if not base:
        return None
    return f"{base}/manuals/{manual_id}"


def qr_png_bytes(url: str) -> bytes:
    """Generate a QR code PNG (bytes) for ``url`` using the qrcode lib."""
    import qrcode  # type: ignore

    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def qr_data_uri(url: Optional[str]) -> Optional[str]:
    """``data:`` URI for the QR of ``url`` (None on empty url or any failure).

    Kept self-contained so the exported PDF/HTML embeds the QR inline (no
    network dependency), exactly like the frame images.
    """
    if not url:
        return None
    try:
        b64 = base64.standard_b64encode(qr_png_bytes(url)).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except Exception as exc:  # noqa: BLE001 - QR is non-critical; never crash render
        log.warning("QR generation failed for %s (%s)", url, exc)
        return None


def _context(inputs: RenderInputs) -> Dict:
    labels = inputs.labels if isinstance(inputs.labels, dict) else LABELS_JA
    return {
        "manual": inputs.manual,
        "sections": inputs.sections,
        "glossary": inputs.glossary,
        "date": _today(),
        "model_id": inputs.ai_label or model_label(settings.anthropic_model),
        "manual_url": inputs.manual_url,
        "qr_data_uri": inputs.qr_data_uri,
        "analysis": inputs.analysis,
        "gaps": inputs.gaps or [],
        "L": labels,
    }


def render_markdown(inputs: RenderInputs) -> str:
    return _env.get_template("manual.md.j2").render(**_context(inputs))


def render_html(inputs: RenderInputs) -> str:
    return _env.get_template("manual.html.j2").render(**_context(inputs))


def render_pdf(html: str, base_url: Optional[str] = None) -> bytes:
    """Render HTML to PDF via WeasyPrint. ``base_url`` resolves relative image src."""
    from weasyprint import HTML  # lazy import (heavy native deps)

    return HTML(string=html, base_url=base_url or str(_TEMPLATE_DIR)).write_pdf()


def render_all(
    manual_id: str,
    inputs: RenderInputs,
    storage: Optional[storagemod.StorageBackend] = None,
    pdf_base_url: Optional[str] = None,
    web_base_url: Optional[str] = None,
) -> Dict[str, str]:
    """Render md/html/pdf and persist them under outputs/{manual_id}/.

    Returns a dict of storage keys: {"md", "html"} plus "pdf" when PDF
    generation succeeds. Markdown and HTML are the critical deliverables and
    are persisted first; if WeasyPrint fails (missing native libs/fonts), the
    PDF step is logged and skipped rather than failing the whole render — the
    job still ends with usable MD + HTML artifacts.

    When ``web_base_url`` is set, a QR code for ``{base}/manuals/{manual_id}``
    is generated here and threaded into the render context (data URI) so the
    caller need not build it. Empty/None -> QR skipped gracefully.
    """
    storage = storage or storagemod.get_storage()

    # Build the web-manual URL + inline QR here so the caller only passes a base.
    url = manual_url(web_base_url, manual_id)
    if url and inputs.manual_url is None:
        inputs.manual_url = url
    if inputs.qr_data_uri is None:
        inputs.qr_data_uri = qr_data_uri(inputs.manual_url)

    md = render_markdown(inputs)
    html = render_html(inputs)

    md_key = storagemod.output_md_key(manual_id)
    html_key = storagemod.output_html_key(manual_id)

    # Persist the critical fallbacks first so they survive a later PDF failure.
    storage.save_bytes(md_key, md.encode("utf-8"), content_type="text/markdown")
    storage.save_bytes(html_key, html.encode("utf-8"), content_type="text/html")

    out: Dict[str, str] = {"md": md_key, "html": html_key}

    try:
        pdf = render_pdf(html, base_url=pdf_base_url)
        # Store at a STABLE key (like manual.md / manual.html) so the API can
        # locate it on S3/R2 without listing — the user-facing dated filename
        # (pdf_filename) is applied by the API via Content-Disposition on export.
        pdf_key = storagemod.output_pdf_key(manual_id)
        storage.save_bytes(pdf_key, pdf, content_type="application/pdf")
        out["pdf"] = pdf_key
    except Exception as exc:  # noqa: BLE001 - PDF is non-critical; MD/HTML suffice
        log.warning("PDF render failed for manual %s; MD/HTML persisted (%s)", manual_id, exc)

    return out
