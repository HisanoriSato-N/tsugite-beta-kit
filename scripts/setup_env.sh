#!/usr/bin/env bash
# LogiManual β — 設定ファイル（.env）を作り、Anthropic の API キーを入れる
#   bash scripts/setup_env.sh            … .env が無ければ作る。キーが空なら入力を求める（画面に表示しない）
#   bash scripts/setup_env.sh --no-input … .env を作るだけ（キーはテキストエディタで貼る）
# キーは画面にもログにも出しません。チャット（Claude）にキーを貼らないでください。
set -eu
cd "$(dirname "$0")/.."
if [ ! -f .env ]; then cp .env.example .env; chmod 600 .env; echo "✅ .env を作りました"; else echo "ℹ️  .env はすでにあります（上書きしません）"; fi
if grep -Eq '^ANTHROPIC_API_KEY=sk-ant-[A-Za-z0-9_-]{20,}' .env; then echo "✅ API キーはすでに入っています"; exit 0; fi
if [ "${1:-}" = "--no-input" ] || [ ! -t 0 ]; then
  echo "👉 .env を開き、ANTHROPIC_API_KEY= の右にキーを貼って保存してください（Mac: open -e .env ／ Windows: notepad .env）"
  exit 0
fi
printf "Anthropic の API キーを貼って Enter（画面には表示されません）: "
read -rs KEY; echo
KEY=$(printf '%s' "$KEY" | tr -d '[:space:]')
case "$KEY" in sk-ant-*) ;; *) echo "❌ sk-ant- で始まるキーではありません。もう一度実行してください"; exit 1;; esac
python3 - "$KEY" <<'PY' 2>/dev/null || { tmp=$(mktemp); awk -v k="$KEY" 'BEGIN{d=0} /^ANTHROPIC_API_KEY=/{print "ANTHROPIC_API_KEY=" k; d=1; next} {print} END{if(!d) print "ANTHROPIC_API_KEY=" k}' .env > "$tmp" && mv "$tmp" .env; }
import sys, re
k = sys.argv[1]; s = open(".env", encoding="utf-8").read()
s = re.sub(r"(?m)^ANTHROPIC_API_KEY=.*$", lambda m: "ANTHROPIC_API_KEY=" + k, s) if re.search(r"(?m)^ANTHROPIC_API_KEY=", s) else s + "\nANTHROPIC_API_KEY=" + k + "\n"
open(".env", "w", encoding="utf-8").write(s)
PY
chmod 600 .env
echo "✅ API キーを .env に保存しました（中身は表示しません）"
