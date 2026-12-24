"""見本動画からマニュアルを1本作る（api コンテナの中で動かす。外の Python は不要）。

使い方（キットのフォルダで）: bash scripts/run_sample.sh
画面から操作したときと同じ API（アップロード → ジョブ作成）を順に呼び、
できあがるまで進み具合を表示する。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "http://localhost:8000"
VIDEO = sys.argv[1] if len(sys.argv) > 1 else "/tmp/sample_packing.mp4"
WEB = os.environ.get("WEB_BASE_URL", "http://localhost:3000").rstrip("/")
CHUNK = 8 * 1024 * 1024
TIMEOUT_MIN = int(os.environ.get("SAMPLE_TIMEOUT_MIN", "60"))


def call(method, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(API + path, data=data, method=method)
    if raw is None and body is not None:
        req.add_header("Content-Type", "application/json")
    if raw is not None:
        req.add_header("Content-Type", "application/octet-stream")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"null")


def main():
    t0 = time.time()
    size = os.path.getsize(VIDEO)
    print(f"[1/3] 見本動画をアップロードします（{size/1e6:.1f}MB）")
    init = call("POST", "/api/uploads/init", {"filename": "sample_packing.mp4", "size_bytes": size})
    with open(VIDEO, "rb") as f:
        i = 0
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            call("PUT", f"/api/uploads/{init['upload_id']}/chunk?index={i}", raw=b)
            i += 1
    call("POST", f"/api/uploads/{init['upload_id']}/complete", {})
    print("[2/3] マニュアル作りを始めます（初回は文字起こしモデルの取り込みで数分よけいにかかります）")
    job = call("POST", "/api/jobs", {"video_id": init["video_id"], "manual_type": "fieldwork"})
    jid = job["job_id"]
    last = None
    while True:
        j = call("GET", f"/api/jobs/{jid}")
        line = f"      {j['status']:<13} {j['progress_pct']:>3}%  {j.get('stage_detail') or ''}"
        if line != last:
            print(f"{time.strftime('%H:%M:%S')}{line}", flush=True)
            last = line
        if j["status"] == "done" and j.get("manual_id"):
            mins = (time.time() - t0) / 60
            print(f"[3/3] ✅ できました（{mins:.1f} 分）")
            print(f"      マニュアル: {WEB}/manuals/{j['manual_id']}")
            print(f"      ジョブ    : {WEB}/jobs/{jid}")
            print(f"RESULT manual_id={j['manual_id']} job_id={jid} minutes={mins:.1f}")
            return 0
        if j["status"] == "failed":
            err = call("GET", f"/api/jobs/{jid}/error")
            print("❌ 失敗しました:", err.get("error"))
            print((err.get("report") or "")[-3000:])
            print(f"RESULT failed job_id={jid}")
            return 1
        if time.time() - t0 > TIMEOUT_MIN * 60:
            print(f"❌ {TIMEOUT_MIN} 分たっても終わりません。docker compose logs worker を確認してください")
            return 2
        time.sleep(5)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:500]
        print(f"❌ API がエラーを返しました（{e.code}）: {body}")
        if e.code == 401:
            print("   手元モードになっていません。.env に TSUGITE_LOCAL_MODE=1 を入れて docker compose up -d --build してください")
        if e.code == 503:
            print("   作業の順番待ち（redis）か worker につながっていません。docker compose ps で動いているか確かめてください")
        sys.exit(1)
    except urllib.error.URLError as e:
        print(f"❌ API につながりません: {e.reason}。docker compose ps で api が動いているか確かめてください")
        sys.exit(1)
