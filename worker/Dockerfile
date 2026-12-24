# LogiManual worker image
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive

# System deps:
#  - ffmpeg/ffprobe : keyframe extraction & probing
#  - tesseract + jpn : OCR fallback
#  - libGL/glib       : opencv-python-headless runtime
#  - pango/cairo/gdk-pixbuf + fonts : WeasyPrint PDF (CJK via Noto Sans CJK JP)
#    fonts-noto-core : 翻訳 PDF のタイ・ミャンマー・クメール・シンハラ・ヒンディー・ネパール・ベンガル文字
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        tesseract-ocr tesseract-ocr-jpn tesseract-ocr-jpn-vert \
        libgl1 libglib2.0-0 \
        libpango-1.0-0 libpangocairo-1.0-0 libcairo2 libgdk-pixbuf-2.0-0 \
        libffi-dev shared-mime-info \
        fonts-noto-cjk fonts-noto-cjk-extra fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt constraints.txt /app/
# 版は constraints.txt で固定（β配布キット：だれが作っても同じ中身になるように）
RUN pip install --upgrade pip && pip install -r requirements.txt -c constraints.txt

# Domain pack is importable as `domain.*` (shared prompts/templates/glossary).
COPY . /app/worker
ENV PYTHONPATH=/app/worker:/app

WORKDIR /app/worker

# Default: run the RQ worker against the configured queue.
CMD ["sh", "-c", "rq worker --url \"$REDIS_URL\" \"${RQ_QUEUE_NAME:-logimanual}\""]
