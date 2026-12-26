#!/usr/bin/env bash
# TSUGITE β — 準備と起動の確認（何度実行しても安全。何も壊さない・鍵の中身は表示しない）
#   bash scripts/check.sh          … 起動前の確認（前提ソフト・.env・パソコンの性能）
#   bash scripts/check.sh --after  … 起動後の確認（api・worker・画面が動いているか）
set -u
cd "$(dirname "$0")/.."
OK=0; NG=0
ok(){ echo "  ✅ $1"; OK=$((OK+1)); }
ng(){ echo "  ❌ $1"; echo "     → $2"; NG=$((NG+1)); }
warn(){ echo "  ⚠️  $1"; }

echo "== TSUGITE β 確認 =="
if [ "${1:-}" != "--after" ]; then
  echo "[1] 前提のソフト"
  if command -v docker >/dev/null 2>&1; then ok "Docker が入っています"; else
    ng "Docker が見つかりません" "Docker Desktop を入れてください: https://www.docker.com/products/docker-desktop/"; fi
  if command -v docker >/dev/null 2>&1; then
    if docker info >/dev/null 2>&1; then ok "Docker が起動しています"; else
      ng "Docker が起動していません" "Docker Desktop を開いて、画面左下が「Engine running」（緑）になるまで待ってください"; fi
    if docker compose version >/dev/null 2>&1; then ok "docker compose が使えます"; else
      ng "docker compose が使えません" "Docker Desktop を新しい版に更新してください"; fi
  fi
  echo "[2] 設定ファイル（.env）"
  if [ -f .env ]; then ok ".env があります"
    if grep -Eq '^ANTHROPIC_API_KEY=sk-ant-[A-Za-z0-9_-]{20,}' .env; then ok "Anthropic の API キーが入っています（中身は表示しません）"; else
      ng "Anthropic の API キーが入っていません" "bash scripts/setup_env.sh を実行し、表示に従ってキーを貼ってください"; fi
    if grep -Eq '^GEMINI_API_KEY=.{20,}' .env; then ok "Gemini の API キーが入っています（下書きは Gemini、点検は Opus が行います）"; fi
  else ng ".env がありません" "bash scripts/setup_env.sh を実行してください"; fi
  if [ -f .env ]; then
    if grep -Eq '^TSUGITE_LOCAL_MODE=(1|true|yes|on)' .env; then ok "手元モード（ログインなし）の設定です"; else
      warn ".env に TSUGITE_LOCAL_MODE=1 がありません（既定でオンになりますが、v0.2 から上げた .env なら1行足してください）"; fi
    if grep -Eq '^ALLOW_SIGNUP=' .env; then warn ".env の ALLOW_SIGNUP は v0.3 では使いません（残っていても動きます）"; fi
  fi
  echo "[3] パソコンの性能の目安"
  if [ "$(uname)" = "Darwin" ]; then MEM=$(( $(sysctl -n hw.memsize) / 1073741824 )); else MEM=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1048576 )); fi
  FREE=$(df -Pk . | awk 'NR==2{print int($4/1048576)}')
  if [ "$MEM" -ge 16 ]; then ok "メモリ ${MEM}GB（16GB 以上でおすすめ）"; elif [ "$MEM" -ge 8 ]; then warn "メモリ ${MEM}GB（動きますが遅くなることがあります。ほかのアプリを閉じてください）"; else ng "メモリ ${MEM}GB" "8GB 以上のパソコンで使ってください"; fi
  if [ "$FREE" -ge 20 ]; then ok "ディスクの空き ${FREE}GB（20GB 以上）"; else ng "ディスクの空き ${FREE}GB" "20GB 以上あけてください（初回に部品を約10GB 取り込みます）"; fi
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    DMEM=$(( $(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0) / 1073741824 ))
    if [ "$DMEM" -ge 6 ]; then ok "Docker に割り当てたメモリ ${DMEM}GB"; else warn "Docker に割り当てたメモリが ${DMEM}GB です。Docker Desktop の Settings → Resources で 6GB 以上にすると安定します"; fi
  fi
  echo "[4] ポート（3000・8000）"
  for p in 3000 8000; do
    who=$(lsof -nP -iTCP:$p -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $1}' | sort -u | tr '\n' ' ')
    if [ -z "$who" ]; then ok "ポート $p は使えます"
    elif echo "$who" | grep -qi docker; then ok "ポート $p は Docker（TSUGITE）が使っています"
    else warn "ポート $p をほかのソフト（$who）が使っています。.env の WEB_PORT / API_PORT で番号を変えられます"; fi
  done
else
  API_PORT=$(grep -E '^API_PORT=' .env 2>/dev/null | cut -d= -f2); API_PORT=${API_PORT:-8000}
  WEB_PORT=$(grep -E '^WEB_PORT=' .env 2>/dev/null | cut -d= -f2); WEB_PORT=${WEB_PORT:-3000}
  echo "[起動後] 各部品"
  for s in db redis api worker web; do
    st=$(docker compose ps --format '{{.Service}} {{.State}}' 2>/dev/null | awk -v s=$s '$1==s{print $2}')
    if [ "$st" = "running" ]; then ok "$s が動いています"; else ng "$s が動いていません（状態: ${st:-なし}）" "docker compose logs $s で原因を確認してください"; fi
  done
  if curl -fsS "http://localhost:${API_PORT}/healthz" >/dev/null 2>&1; then ok "API が応答します（http://localhost:${API_PORT}/healthz）"; else ng "API が応答しません" "1〜2分待って、もう一度 bash scripts/check.sh --after"; fi
  if curl -fsS "http://localhost:${API_PORT}/api/auth/me" 2>/dev/null | grep -q '"local_mode":true'; then ok "手元モード（ログインなし）で動いています"; else ng "手元モードになっていません" ".env の TSUGITE_LOCAL_MODE=1 を確かめて、docker compose up -d --build で作り直してください"; fi
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://localhost:${WEB_PORT}/" || true)
  if [ "$code" = "200" ]; then ok "画面が開けます（http://localhost:${WEB_PORT}）"; else ng "画面が開けません（HTTP ${code}）" "docker compose logs web で原因を確認してください"; fi
fi
echo "== 結果: OK ${OK} 件 ／ 要対応 ${NG} 件 =="
[ "$NG" -eq 0 ]
