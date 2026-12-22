"""バグ報告 第19回（TP-BH19）の再現テスト。docs/TEST_PLAN.md §41。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目・氏名はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・02・03）は web/tests/bughunt_r19.test.mjs。
"""
from __future__ import annotations

from app.engines import dashboard as dash

from tests.helpers import _make_center


# --------------------------------------------------------------------------
# TP-BH19-04: 原価0円の日（原価を出せなかった日）を原価率0%として平均・σに入れ、本当に高い日が消える
# --------------------------------------------------------------------------
def _bh19_04_rows():
    daily = [{"date": f"2026-10-{d:02d}", "qty": 1000, "sec": 36000, "cost": 60000} for d in range(1, 10)]
    daily.append({"date": "2026-10-10", "qty": 1000, "sec": 36000, "cost": 85000})
    daily.append({"date": "2026-10-11", "qty": 500, "sec": 0, "cost": 0})   # 標準時間が未登録の作業だけ
    rev = {f"2026-10-{d:02d}": 100000 for d in range(1, 11)}
    rev["2026-10-11"] = 50000
    return daily, rev


def test_tp_bh19_04_zero_cost_day_not_in_cost_ratio_stats():
    daily, rev = _bh19_04_rows()
    out = dash.build_dashboard(daily, revenue_by_date=rev, today=dash._date(2026, 10, 26))
    days = {d["date"]: d for d in out["days"]}
    st = out["stats"]["cost_ratio"]
    assert st["n"] == 10
    assert st["mean"] == 0.625
    hi = [a for a in days["2026-10-10"]["anomalies"] if a["metric"] == "cost_ratio"]
    assert hi and hi[0]["direction"] == "high" and hi[0]["bad"], days["2026-10-10"]["anomalies"]
    assert "原価率が高い" in (days["2026-10-10"]["anomaly_reason"] or "")
    # 0円の日は原価率の判定の対象外（「原価率が低い」と記録しない）
    assert not [a for a in days["2026-10-11"]["anomalies"] if a["metric"] == "cost_ratio"]
    # 期間の原価率も、原価を出せた日だけで出す
    assert out["avg_cost_ratio"] == 0.625


def test_tp_bh19_04b_all_zero_cost_has_no_avg_ratio():
    out = dash.build_dashboard([{"date": "2026-10-01", "qty": 10, "sec": 0, "cost": 0}],
                               revenue_by_date={"2026-10-01": 1000}, today=dash._date(2026, 10, 26))
    assert out["avg_cost_ratio"] is None
    assert out["stats"]["cost_ratio"]["n"] == 0


# --------------------------------------------------------------------------
# TP-BH19-05: 品目マスタ一覧の「出荷回数」が返品・訂正の行（数量0以下）も数え、ABC と合わない
# --------------------------------------------------------------------------
def test_tp_bh19_05_item_list_lines_skip_returns(client):
    cid = _make_center(client)
    csv = ("伝票番号,出荷日,商品コード,商品名,数量,荷姿\n"
           "D1,20261001,A,品A,10,バラ\nD2,20261002,A,品A,10,バラ\nD3,20261003,A,品A,10,バラ\n"
           "D4,20261004,A,品A,-5,バラ\nD5,20261005,A,品A,-5,バラ\n").encode("utf-8")
    r = client.post(f"/api/ops/centers/{cid}/wms-imports", files={"file": ("s.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text
    items = {x["item_code"]: x for x in client.get(f"/api/ops/centers/{cid}/items").json()}
    abc = client.get(f"/api/ops/centers/{cid}/abc", params={"basis": "lines"}).json()
    abc_lines = {x["item_code"]: x["lines"] for x in abc["rows"]}
    assert abc_lines["A"] == 3
    assert items["A"]["lines"] == 3


# --------------------------------------------------------------------------
# TP-BH19-06・07: 名簿 CSV の取り込み
# --------------------------------------------------------------------------
def _up(client, text):
    r = client.post("/api/learning/learners/import",
                    files={"file": ("r.csv", text.encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


def _roster(client):
    return sorted((x["name"], x["team"], x["code"], x["email"])
                  for x in client.get("/api/learning/learners").json())


def test_tp_bh19_06_same_name_twice_in_file_not_overwritten(client):
    r = _up(client, "氏名,メール\n田中 太郎,a@example.com\n田中 太郎,b@example.com\n")
    # 1人目のメールを2行目で黙って書き換えない。2行目は理由つきで飛ばす
    assert (r["created"], r["updated"]) == (1, 0), r
    assert [s["row"] for s in r["skipped"]] == [3]
    assert "ファイルの中で同じ氏名" in r["skipped"][0]["reason"]
    assert _roster(client) == [("田中 太郎", None, None, "a@example.com")]


def test_tp_bh19_06b_existing_person_matched_twice_in_file(client):
    _up(client, "氏名,班\n田中 太郎,A班\n")
    r = _up(client, "氏名,メール\n田中 太郎,a@example.com\n田中 太郎,b@example.com\n")
    assert (r["created"], r["updated"]) == (0, 1), r
    assert [s["row"] for s in r["skipped"]] == [3]
    assert _roster(client) == [("田中 太郎", "A班", None, "a@example.com")]


def test_tp_bh19_07_team_column_adds_email_to_unique_person(client):
    _up(client, "氏名,班\n佐藤 一郎,A班\n佐藤 一郎,B班\n")
    r = _up(client, "氏名,メール\n佐藤 一郎,sato@example.com\n")
    assert r["updated"] == 0 and "班の列" in r["skipped"][0]["reason"]
    # 案内どおり班の列を入れると、A班の佐藤さんにメールが入る
    r = _up(client, "氏名,班,メール\n佐藤 一郎,A班,sato@example.com\n")
    assert (r["created"], r["updated"], r["skipped"]) == (0, 1, []), r
    assert _roster(client) == [("佐藤 一郎", "A班", None, "sato@example.com"),
                               ("佐藤 一郎", "B班", None, None)]


def test_tp_bh19_07b_team_column_same_values_still_skipped(client):
    _up(client, "氏名,班,メール\n田中 太郎,A班,t@example.com\n")
    r = _up(client, "氏名,班,メール\n田中 太郎,A班,t@example.com\n田中 太郎,A班,\n")
    # 変わるものがなければ従来どおり飛ばす（二重に足さない）
    assert (r["created"], r["updated"]) == (0, 0) and len(r["skipped"]) == 2, r
    assert len(_roster(client)) == 1
