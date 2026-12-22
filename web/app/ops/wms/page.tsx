"use client";

// ④ WMS連携（AI柔軟マッピング）。任意のWMS書き出し（CSV/TSV/テキスト）を
// アップロードすると、AIが列を正準フィールドに対応付けて正規化し、
// ②の標準時間に紐付けた延べ工数・原価と、出荷ABC分析を表示する。
// W7: 同じファイルの二重取込を止める（409）・過去の取込一覧と削除。

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ApiError, deleteWmsImport, importWms, listWmsImports } from "@/lib/api";
import type { WmsImport } from "@/lib/types";
import AbcTable from "@/components/ops/AbcTable";
import Stat from "@/components/ops/Stat";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import { yen } from "@/lib/format";
import { jstDateTime } from "@/lib/datetime";

const FIELD_LABEL: Record<string, string> = {
  order_no: "伝票番号",
  ship_date: "出荷日",
  store_code: "店舗",
  item_code: "商品コード",
  item_name: "商品名",
  qty: "数量",
  uom: "荷姿",
  location_code: "ロケーション",
  carrier_code: "運送",
  lot: "ロット",
  expiry: "期限",
  worker_code: "作業者",
  remarks: "備考",
};


export default function WmsPage() {
  const { centerId, reloadReadiness } = useOpsCenter();
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<WmsImport | null>(null);
  const [isLatest, setIsLatest] = useState(false);
  const [history, setHistory] = useState<WmsImport[]>([]);
  const [duplicate, setDuplicate] = useState(false);

  const loadHistory = useCallback(async (cid: string) => {
    const rows = await listWmsImports(cid);
    setHistory(rows);
    return rows;
  }, []);

  // センターを選んだら、前回の取込結果（あれば最新1件）と取込の一覧を表示する。
  useEffect(() => {
    setResult(null);
    setIsLatest(false);
    setHistory([]);
    setDuplicate(false);
    if (!centerId) return;
    let cancelled = false;
    loadHistory(centerId)
      .then((rows) => {
        if (cancelled || rows.length === 0) return;
        setResult(rows[0]);
        setIsLatest(true);
      })
      .catch((e) => !cancelled && setError(String(e?.message ?? e)));
    return () => {
      cancelled = true;
    };
  }, [centerId, loadHistory]);

  async function upload(allowDuplicate = false) {
    if (!centerId || !file) return;
    setBusy(true);
    setError(null);
    setDuplicate(false);
    try {
      setResult(await importWms(centerId, file, allowDuplicate));
      setIsLatest(false);
      await loadHistory(centerId);
      await reloadReadiness();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setDuplicate(true);
      setError(e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove(imp: WmsImport) {
    const label = `${imp.filename ?? "名前なし"}（${imp.row_count.toLocaleString("ja-JP")}行）`;
    if (!window.confirm(`${label} の取込を消します。出荷の明細も消え、元に戻せません。よろしいですか？`)) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await deleteWmsImport(imp.id);
      const rows = await loadHistory(centerId);
      if (result?.id === imp.id) {
        setResult(rows[0] ?? null);
        setIsLatest(rows.length > 0);
      }
      await reloadReadiness();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">
            ④ WMS連携（AI柔軟マッピング）
          </p>
          <h1 className="mt-1 text-3xl font-black text-heading">WMSデータ取込</h1>
          <p className="mt-1 text-sm text-slate-500">
            どんなWMSの書き出しでも、AIが列を自動で対応付けて正規化します。標準時間に紐付けて
            延べ工数・原価と出荷ABCを算出します。
          </p>
        </div>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      <div className="card p-5">
        <div className="flex flex-wrap items-end gap-4">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-bold text-heading">WMSファイル（CSV / TSV / テキスト）</span>
            <input
              type="file"
              accept=".csv,.tsv,.txt,text/csv,text/plain"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="text-sm"
            />
          </label>
          <button
            type="button"
            onClick={() => upload(false)}
            disabled={busy || !centerId || !file}
            className="btn-primary !py-2 disabled:opacity-60"
          >
            {busy ? "取込・解析中…" : "取り込む"}
          </button>
        </div>
        {duplicate && (
          <div className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
            同じファイルです。二重に数えないよう止めました。
            <button
              type="button"
              onClick={() => upload(true)}
              disabled={busy}
              className="ml-2 rounded-md border border-amber-300 bg-white px-2 py-1 text-xs font-bold disabled:opacity-60"
            >
              それでも取り込む（集計には入れません）
            </button>
          </div>
        )}
        <p className="mt-2 text-xs text-slate-500">
          ※ AI接続が未設定でも、既知の列名パターンで自動対応します（精度はAI接続時に向上）。
          文字コード（UTF-8 / Shift-JIS）と区切り（カンマ / タブ）は自動判定します。
        </p>
      </div>

      {history.length > 0 && (
        <section className="card mt-6 p-5">
          <h2 className="mb-2 text-lg font-bold text-heading">これまでの取込</h2>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="bg-slate-100 text-heading">
                  <th className="px-2 py-1.5 text-left">日時</th>
                  <th className="px-2 py-1.5 text-left">ファイル名</th>
                  <th className="px-2 py-1.5 text-right">行数</th>
                  <th className="px-2 py-1.5 text-left">集計</th>
                  <th className="px-2 py-1.5" />
                </tr>
              </thead>
              <tbody>
                {history.map((h) => (
                  <tr
                    key={h.id}
                    className={`border-b border-slate-100 ${result?.id === h.id ? "bg-slate-50" : ""}`}
                  >
                    <td className="px-2 py-1.5 tabular-nums">
                      {jstDateTime(h.created_at)}
                    </td>
                    <td className="px-2 py-1.5">{h.filename ?? "—"}</td>
                    <td className="px-2 py-1.5 text-right tabular-nums">
                      {h.row_count.toLocaleString("ja-JP")}
                    </td>
                    <td className="px-2 py-1.5">
                      {h.is_duplicate ? (
                        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs font-bold text-amber-800">
                          重複（集計に入れない）
                        </span>
                      ) : (
                        <span className="text-xs text-slate-500">入れる</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-2 py-1.5 text-right">
                      <button
                        type="button"
                        onClick={() => {
                          setResult(h);
                          setIsLatest(true);
                        }}
                        className="mr-3 text-xs text-opbox-bar underline"
                      >
                        表示
                      </button>
                      <button
                        type="button"
                        onClick={() => remove(h)}
                        disabled={busy}
                        className="text-xs text-safety underline disabled:opacity-40"
                      >
                        削除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {result && isLatest && (
        <p className="mt-6 text-xs text-slate-500">過去の取込結果を表示しています。</p>
      )}
      {result && <WmsResult r={result} />}
    </div>
  );
}

function WmsResult({ r }: { r: WmsImport }) {
  const mapped = Object.entries(r.mapping).filter(([, v]) => v);
  return (
    <div className="mt-6 flex flex-col gap-6">
      {/* マッピング */}
      <section className="card border-l-4 border-l-opbox-bar p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-bold text-heading">AI列マッピング</h2>
          <span
            className={`chip rounded px-2 py-0.5 text-xs font-bold ${
              r.mapped_by === "llm"
                ? "bg-opbox-bar text-white"
                : "bg-slate-200 text-slate-600"
            }`}
          >
            {r.mapped_by === "llm"
              ? "AI（Claude）で対応付け"
              : r.mapped_by === "sample"
                ? "サンプル（架空）"
                : "パターン照合で対応付け"}
          </span>
        </div>
        <p className="mt-1 text-xs text-slate-500">
          {r.filename}／{r.row_count.toLocaleString("ja-JP")}行／文字コード {r.encoding}／区切り{" "}
          {r.delimiter === "\t" ? "タブ" : r.delimiter}
        </p>
        {r.warnings && r.warnings.length > 0 && (
          <div className="mt-2 space-y-1 rounded-md bg-red-50 px-3 py-2 text-xs font-bold text-red-800">
            {r.warnings.map((w) => (
              <p key={w}>{w}</p>
            ))}
          </div>
        )}
        {r.skipped && r.skipped.length > 0 && (() => {
          // 総数は skipped_count（skipped は先頭50件だけ。TP-BH10-08）
          const total = r.skipped_count ?? r.skipped.length;
          const shown = r.skipped.slice(0, 10);
          return (
            <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900">
              <p className="font-bold">
                取り込まなかった行が {total.toLocaleString("ja-JP")} 行あります（数量を直して取り込み直してください）
              </p>
              <ul className="mt-1">
                {shown.map((s) => (
                  <li key={s.line}>
                    {s.line}行目：{s.reason}
                  </li>
                ))}
                {total > shown.length && <li>ほか {(total - shown.length).toLocaleString("ja-JP")} 行</li>}
              </ul>
            </div>
          );
        })()}
        <div className="mt-3 flex flex-wrap gap-2">
          {mapped.map(([field, src]) => (
            <span key={field} className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs">
              <span className="font-bold text-heading">{FIELD_LABEL[field] ?? field}</span>
              <span className="mx-1 text-slate-400">←</span>
              <span className="font-mono text-opbox-bar">{src}</span>
            </span>
          ))}
        </div>
      </section>

      {/* 集計 */}
      {r.summary && (
        <section className="card p-5">
          <h2 className="mb-3 text-lg font-bold text-heading">延べ工数・原価</h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="総出荷数" value={r.summary.total_qty.toLocaleString("ja-JP")} />
            <Stat label="延べ作業時間" value={`${r.summary.total_hours.toLocaleString("ja-JP")} 時間`} />
            <Stat label="総原価" value={yen(r.summary.total_cost_jpy)} strong />
            <Stat label="対象日数" value={`${r.summary.by_date.length} 日`} />
          </div>

          {r.summary.missing_codes.length > 0 && (
            <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
              標準時間が未登録のため原価に未算入：{r.summary.missing_codes.join(", ")}
              （見積もり画面②で登録すると、日次ダッシュボードの原価に反映されます。この表は取り込んだ時の単価のままです）
            </p>
          )}

          {r.summary.by_activity.length > 0 && (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full border-collapse text-sm">
                <thead>
                  <tr className="bg-slate-100 text-heading">
                    <th className="px-2 py-1.5 text-left">作業</th>
                    <th className="px-2 py-1.5 text-right">回数</th>
                    <th className="px-2 py-1.5 text-right">延べ時間</th>
                    <th className="px-2 py-1.5 text-right">原価</th>
                  </tr>
                </thead>
                <tbody>
                  {r.summary.by_activity.map((a) => (
                    <tr key={a.code} className="border-b border-slate-100">
                      <td className="px-2 py-1.5">{a.label}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">
                        {a.occurrences.toLocaleString("ja-JP")}
                      </td>
                      <td className="px-2 py-1.5 text-right tabular-nums">
                        {(a.sec / 3600).toFixed(1)}h
                      </td>
                      <td className="px-2 py-1.5 text-right font-bold tabular-nums">{yen(a.cost)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* ABC分析 */}
      {r.abc.length > 0 && (
        <section className="card border-l-4 border-l-opbox-bar p-5">
          <h2 className="mb-1 text-lg font-bold text-heading">出荷ABC分析</h2>
          <p className="mb-3 text-xs text-slate-500">
            この取込だけの集計です（累積 A≤70% / B≤90% / C）。A の商品を出荷口の近くに置くと、歩く距離が減ります。
          </p>
          <AbcTable rows={r.abc} />
          <p className="mt-3 text-sm">
            <Link href="/ops/abc" className="text-link underline">
              センター全体の ABC はこちら（期間・出荷回数でも見られます）
            </Link>
          </p>
        </section>
      )}
    </div>
  );
}
