"use client";

// 品目の容積・危険物区分（W9 品目マスタ）。表で直して保存、または CSV で取り込む。
// 容積は「出入口の近くに置く順番」にだけ使う（棚に何品目置けるかは棚の「置ける品目数」）。

import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  deleteItemMaster,
  listItemMasters,
  putItemMasters,
  uploadItemMasters,
} from "@/lib/api";
import type { ItemMaster, ItemMasterUpload } from "@/lib/types";
import { num } from "@/lib/format";
import { readItemVolume } from "@/lib/inputs";

const TABLE_LIMIT = 50;

type Draft = { volume: string; hazard: string };

function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e);
}

function toDraft(i: ItemMaster): Draft {
  return { volume: i.unit_volume != null ? String(i.unit_volume) : "", hazard: i.hazard_flags ?? "" };
}

export default function ItemVolumePanel({
  centerId,
  onChanged,
}: {
  centerId: string;
  onChanged: () => void;
}) {
  const [items, setItems] = useState<ItemMaster[]>([]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [upload, setUpload] = useState<ItemMasterUpload | null>(null);

  const apply = useCallback((list: ItemMaster[]) => {
    setItems(list);
    setDrafts(Object.fromEntries(list.map((i) => [i.item_code, toDraft(i)])));
  }, []);

  const load = useCallback(async () => {
    apply(await listItemMasters(centerId));
  }, [centerId, apply]);

  useEffect(() => {
    setItems([]);
    setDrafts({});
    setUpload(null);
    setNotice(null);
    load().catch((e) => setError(errText(e)));
  }, [load]);

  const changed = items.filter((i) => {
    const d = drafts[i.item_code];
    if (!d) return false;
    const base = toDraft(i);
    return d.volume.trim() !== base.volume || d.hazard.trim() !== base.hazard;
  });

  async function save() {
    setError(null);
    setNotice(null);
    const rows = [];
    for (const i of changed) {
      const d = drafts[i.item_code];
      // 読めない値は保存しない。消すのは欄を本当に空にしたときだけ（TP-BH17-07）
      const vol = readItemVolume(i.item_code, d.volume);
      if (!vol.ok) {
        setError(vol.error);
        return;
      }
      rows.push({ item_code: i.item_code, unit_volume: vol.value, hazard_flags: d.hazard.trim() || null });
    }
    setBusy(true);
    try {
      apply(await putItemMasters(centerId, rows));
      setNotice(`${rows.length} 品目を保存しました。もう一度「計算する」を押すと反映されます。`);
      onChanged();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  async function onFile(file: File | undefined) {
    if (!file) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const res = await uploadItemMasters(centerId, file);
      setUpload(res);
      await load();
      onChanged();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove(code: string) {
    setError(null);
    try {
      await deleteItemMaster(centerId, code);
      await load();
      onChanged();
    } catch (e) {
      setError(errText(e));
    }
  }

  const registered = items.filter((i) => i.registered).length;
  const shown = showAll ? items : items.slice(0, TABLE_LIMIT);

  return (
    <section id="items" className="card mt-6 scroll-mt-4 p-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-heading">品目の大きさ（容積）</h2>
          <p className="mt-1 text-xs text-slate-500">
            大きい品目は、よく出ても近くの棚を取りすぎないよう少し後回しにします。
            容積は置く順番の優先度にだけ使います（棚に何品目置けるかは、棚の「置ける品目数」で決まります）。
            空欄の品目は全部同じ大きさとして計算します。
          </p>
        </div>
        <span className="text-xs text-slate-500">
          登録 {num(registered)} / {num(items.length)} 品目
        </span>
      </div>

      {error && (
        <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}
      {notice && <p className="mt-3 text-xs text-emerald-700">{notice}</p>}

      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
        <label className="btn-secondary cursor-pointer !py-1.5">
          CSV を取り込む
          <input
            type="file"
            accept=".csv,.tsv,.txt,text/csv"
            className="hidden"
            disabled={busy}
            onChange={(e) => {
              onFile(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>
        <span className="text-slate-500">見出し：商品コード,商品名,容積,危険物区分（容積は ㎥ でも、比べられる数字なら何でも可）</span>
      </div>
      {upload && (
        <div className="mt-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
          {num(upload.rows_read)} 行を読み、{num(upload.upserted)} 品目を登録しました
          {upload.skipped > 0 ? `（${num(upload.skipped)} 行は飛ばしました）` : ""}。
          {upload.skipped_rows.length > 0 && (
            <ul className="mt-1 list-disc pl-5">
              {upload.skipped_rows.slice(0, 10).map((s) => (
                <li key={s.line}>
                  {s.line} 行目：{s.reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[560px] border-collapse text-sm">
          <thead>
            <tr className="bg-slate-100 text-heading">
              <th className="px-2 py-1.5 text-left">商品</th>
              <th className="px-2 py-1.5 text-right">出荷回数</th>
              <th className="px-2 py-1.5 text-right">容積</th>
              <th className="px-2 py-1.5 text-left">危険物区分</th>
              <th className="px-2 py-1.5"></th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && (
              <tr>
                <td colSpan={5} className="px-2 py-3 text-slate-400">
                  出荷データを取り込むと、ここに品目が並びます。
                </td>
              </tr>
            )}
            {shown.map((i) => {
              const d = drafts[i.item_code] ?? toDraft(i);
              return (
                <tr key={i.item_code} className="border-b border-slate-100">
                  <td className="px-2 py-1.5">
                    <span className="font-mono text-xs text-slate-500">{i.item_code}</span>{" "}
                    {i.item_name ?? ""}
                  </td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{num(i.lines)}</td>
                  <td className="px-2 py-1.5 text-right">
                    <input
                      inputMode="decimal"
                      value={d.volume}
                      placeholder="—"
                      aria-label={`${i.item_code} の容積`}
                      onChange={(e) =>
                        setDrafts((m) => ({ ...m, [i.item_code]: { ...d, volume: e.target.value } }))
                      }
                      className="w-24 rounded-md border border-slate-300 px-2 py-1 text-right text-sm tabular-nums"
                    />
                  </td>
                  <td className="px-2 py-1.5">
                    <input
                      value={d.hazard}
                      placeholder="なし"
                      aria-label={`${i.item_code} の危険物区分`}
                      onChange={(e) =>
                        setDrafts((m) => ({ ...m, [i.item_code]: { ...d, hazard: e.target.value } }))
                      }
                      className="w-32 rounded-md border border-slate-300 px-2 py-1 text-sm"
                    />
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    {i.registered && (
                      <button
                        type="button"
                        onClick={() => remove(i.item_code)}
                        className="text-xs text-slate-400 hover:text-safety"
                        aria-label={`${i.item_code} の登録を消す`}
                      >
                        ✕
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {items.length > TABLE_LIMIT && (
        <button type="button" onClick={() => setShowAll((v) => !v)} className="mt-2 text-xs text-link underline">
          {showAll ? `先頭 ${TABLE_LIMIT} 品目だけ表示` : `全 ${num(items.length)} 品目を表示`}
        </button>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={save}
          disabled={busy || changed.length === 0}
          className="btn-primary !py-2 disabled:opacity-60"
        >
          {busy ? "保存中…" : `変更を保存（${changed.length} 品目）`}
        </button>
        <span className="text-xs text-slate-500">
          危険物区分は棚の区分と同じ言葉で入れます（例 flammable）。区分のある品目は、同じ区分の棚にだけ置きます。
        </span>
      </div>
    </section>
  );
}
