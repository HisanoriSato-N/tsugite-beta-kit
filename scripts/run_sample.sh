#!/usr/bin/env bash
# 見本動画（sample/sample_packing.mp4）からマニュアルを1本作る。起動（docker compose up）の後に実行。
set -eu
cd "$(dirname "$0")/.."
docker compose cp sample/sample_packing.mp4 api:/tmp/sample_packing.mp4 >/dev/null
docker compose cp scripts/run_sample.py api:/tmp/run_sample.py >/dev/null
docker compose exec -T api python -u /tmp/run_sample.py /tmp/sample_packing.mp4
