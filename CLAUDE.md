# CLAUDE.md — LogiManual β版を「実装して」と言われたときの手順書（Claude Code 向け）

このフォルダは **LogiManual β版**（作業動画を入れるだけで、図解つきの作業マニュアル・手順ごとの動画・字幕・9言語・QR、作業時間と作業単価の計算、改善のヒントまで作るツール）の配布キットです。
利用者は AI やパソコンに慣れていない現場の方かもしれません。**やさしい日本語で、1回に1つずつ**案内してください。専門用語には一言の説明をつけます（例：「Docker（ツールを箱ごと動かすソフト）」）。

## 合言葉
次のように言われたら、下の「実装の手順」を上から順に進めます。
- 「この LogiManual（β版）を実装して」「LogiManual を動かして」「セットアップして」「起動して」

## 守ること（いちばん大事）
1. **API キーをチャットに貼ってもらわない。** キーは利用者自身が `.env` ファイルに貼ります（手順3）。`.env` の中身を表示・読み上げしない（`cat .env` などをしない。確認は `bash scripts/check.sh` で行う。中身は出さない作り）。
   - もし利用者がチャットにキーを貼ってしまったら：その値をくり返さず、「念のため Anthropic の画面でそのキーを削除し、新しいキーを作り直してください」と伝える。
2. **自分の判断でお金がかかる操作をしない。** 見本動画を1本作るのは、利用者が手順6で「はい」と言ってから。
3. **外に公開しない。** ポートを外に開く・トンネル（ngrok など）を張る・GitHub に push する、はしない。このツールにはログイン機能がないため、パソコンの中だけで使う。
4. **コードは直さない**のが基本。つまずいたら下の「困ったとき」の表で解決し、それでも直らないときだけ、原因と直し方を説明して利用者の了解を得てから直す。
5. `WHISPER_MODEL` を `large-v3` にしない（パソコンのメモリが足りず止まる）。`docker-compose.yml` の worker の `volumes`（`./domain` の差し込み）は崩さない。
6. 管理者の権限（`sudo`）が要る操作は、自分で実行せず、利用者にやり方を案内する。

## 実装の手順
> 補足：`.claude/settings.json` で確認用のコマンド（`bash scripts/check.sh` など）を事前に許可している。ただし利用者がこのフォルダを「信頼する（Yes）」と答えるまで効かない。許可を求める画面が出たら、何をするコマンドかを一言で説明してから進める。

最初に、これから何をするかを3行で伝える：
> ① 必要なソフトがそろっているか確かめます ② 設定ファイルを作り、API キーを貼ってもらいます ③ 起動して、見本動画でマニュアルを1本作ってみます。初回は 20〜40 分ほどかかります。

### 手順1　前提の確認
```bash
bash scripts/check.sh
```
- ❌ の行があれば、その行の「→」の案内どおりに、利用者に1つずつ頼む。
- **Docker が無いとき**：次の「操作カード」の形で案内し、「入れた」「起動した」と言われたら、もう一度 `bash scripts/check.sh`。
  - 開くURL：https://www.docker.com/products/docker-desktop/
  - Mac：「Download for Mac – Apple Silicon」（M1〜M4 のMac）か「Intel Chip」を選ぶ → ダウンロードした `Docker.dmg` を開き、Docker のアイコンを Applications へ → Applications の Docker を開く → 利用規約の「Accept」→ アカウント作成は「Skip」でよい → 画面左下が緑の「Engine running」になれば完了
  - Windows：「Download for Windows」→ インストーラーを実行（「Use WSL 2」にチェック）→ 再起動 → Docker Desktop を開き、「Engine running」になれば完了
  - 触らないもの：Docker の有料プランの案内（無料のままで使える。※会社の規模によっては Docker 社の有料契約が必要な場合があるので、会社で使う場合は Docker 社の利用条件を確認してもらう）
- メモリやディスクの ⚠️・❌ は、そのまま利用者に伝える（目安：メモリ 8GB 以上、16GB 以上推奨。空き 20GB 以上）。

### 手順2　設定ファイル（.env）を作る
```bash
bash scripts/setup_env.sh --no-input
```
`.env.example`（空欄の見本）から `.env` が作られる。既にあれば上書きしない。

### 手順3　API キーを貼ってもらう（利用者の操作）
次の操作カードを出し、「貼った」と言われるまで待つ。
- 🙋 **Anthropic の API キーを作って、設定ファイルに貼る**
  1. https://console.anthropic.com/ を開き、ログイン（無ければ「Sign up」で作成）
  2. 左のメニューの「API Keys」→「Create Key」→ 名前に `LogiManual` と入れて作成
  3. 表示されたキー（`sk-ant-` で始まる文字）をコピー（この画面を閉じると二度と見られない）
  4. 「Billing」（請求）でクレジットを入れておく（使った分だけかかる。目安は START_HERE.md）
  5. 設定ファイルを開く：Claude が `open -e .env`（Mac）／ `notepad .env`（Windows）で開く
  6. `ANTHROPIC_API_KEY=` の右に、コピーしたキーを貼って保存（`=` の後ろに空白を入れない）
  7. 終わったら、チャットに「貼った」とだけ書く（**キーそのものはチャットに貼らない**）
- 利用者が自分でターミナルを使える場合は、`bash scripts/setup_env.sh` を自分のターミナルで実行し、画面に出ない入力欄に貼る方法でもよい。

「貼った」と言われたら `bash scripts/check.sh` を実行し、「API キーが入っています」が ✅ になるのを確かめる。

### 手順4　起動する
```bash
docker compose up -d --build
```
- 初回は部品のダウンロードと組み立てで **10〜20 分**（回線とパソコンによる）。時間がかかる処理なので、バックグラウンドで実行し、数分おきに `docker compose ps` で様子を伝える。
- 終わったら：
```bash
bash scripts/check.sh --after
```
全部 ✅ になるまで（最大 3 分ほど）待って、もう一度実行する。

### 手順5　画面を開いてもらう
- http://localhost:3000 を開いてもらう（Mac なら `open http://localhost:3000` で開いてよい）。
- 「これが LogiManual の画面です。右上の『新規マニュアル作成』から動画を入れられます」と伝える。

### 手順6　見本動画で1本作る（確かめのため）
利用者に「見本動画（80秒）でマニュアルを1本作ってみます。Anthropic の利用料が少しかかります（目安 100〜300 円・見込み）。進めてよいですか？」と聞き、「はい」なら：
```bash
bash scripts/run_sample.sh
```
- 初回は文字起こしモデル（約 500MB）を取り込むため、**5〜15 分**かかる。進み具合（extracting → transcribing → structuring → … → done）をそのまま伝える。
- 最後に出る「マニュアル:」の URL を開いてもらう。
- 失敗したら、表示されたエラーを読み、下の「困ったとき」で対処する。

### 手順7　使い方を伝えて終わる
- 自分の動画で作る：画面右上「新規マニュアル作成」→ 動画を入れる → 「マニュアル生成を開始」
- できたマニュアルは PDF・Markdown・HTML でダウンロードでき、手順ごとの QR も出る（QR は**このパソコンの中でだけ**開ける。β版の制限）
- 止める：`docker compose stop` ／ また使う：Docker Desktop を開いてから `docker compose start`（作ったマニュアルは消えない）
- 全部消す（作ったマニュアルも消える）：`docker compose down -v` … **利用者の了解なしに実行しない**
- 物流改善メニュー（見積・需要予測・配送ルートなど）を隠したいとき：`.env` の `SHOW_OPS_MENU=0` にして `docker compose up -d --build web`
- 最後に START_HERE.md の「β版の注意」を一言添える（AI が作る下書きなので、現場で使う前に有識者が確認する）。

## 困ったとき
| 症状 | 原因と対処 |
|---|---|
| `check.sh` で「Docker が起動していません」 | Docker Desktop を開き、「Engine running」になるまで待つ |
| `docker compose up` でダウンロードが失敗する | 回線の問題が多い。もう一度同じコマンドを実行する（続きから進む） |
| worker がすぐ止まる・`docker compose ps` で worker が Exited（137） | メモリ不足。Docker Desktop の Settings → Resources → Memory を 6GB 以上にし、`docker compose up -d` |
| ジョブが structuring で失敗、エラーに 401 / authentication | API キーの間違い。手順3をやり直し、`docker compose up -d --force-recreate api worker` |
| エラーに 400 / credit / billing | Anthropic のクレジット不足。Console の Billing で入金してもらう |
| エラーに 429 / rate limit | 数分待ってから、もう一度動画を入れる（β版にはジョブの「やり直し」ボタンはまだ無い） |
| 画面は開くが「API に接続できません」 | `bash scripts/check.sh --after` で api を確認。`docker compose logs api --tail 50` を読む |
| ポート 3000・8000 が使用中 | `.env` の `WEB_PORT=3001` などに変え、`CORS_ALLOW_ORIGINS` と `WEB_BASE_URL` の番号も同じに直して `docker compose up -d --build` |
| 翻訳（9言語）が「準備中」のまま | 翻訳は言語を選んだときに AI で作る。1〜3 分待つ。`docker compose logs worker --tail 50` で確認 |
| 長い動画で時間がかかる | パソコンの CPU で文字起こしするため、動画の長さの 1〜3 倍ほどかかることがある。まず 1〜3 分の動画で試す |

ログの見方：`docker compose logs worker --tail 100`（マニュアル作り）、`docker compose logs api --tail 100`（画面との受け渡し）。

## 中身の地図（直すときだけ読む）
- `README.md`：全体の説明／`docs/ARCHITECTURE.md`・`docs/PIPELINE.md`・`docs/CONVENTIONS.md`：仕組み
- `api/`（FastAPI）・`worker/`（動画→マニュアルの処理）・`web/`（画面。Next.js）・`domain/`（作業の型とプロンプト）・`db/schema.sql`（データベースの形）
- 試験：`cd api && pytest`、`cd worker && pytest`、`cd web && npm test`
