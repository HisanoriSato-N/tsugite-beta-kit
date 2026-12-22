FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# System deps for psycopg2 runtime are bundled in psycopg2-binary; keep image lean.
COPY requirements.txt constraints.txt /app/
# 版は constraints.txt で固定（β配布キット）
RUN pip install --no-cache-dir -r /app/requirements.txt -c /app/constraints.txt

COPY app /app/app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
