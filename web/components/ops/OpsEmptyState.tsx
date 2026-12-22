"use client";

// センターが1件もないときの最初の画面。サンプル投入を主ボタンにする。

import { useState } from "react";
import { createCenter } from "@/lib/api";
import { useOpsCenter } from "./OpsCenterContext";

export default function OpsEmptyState() {
  const { seed, seeding, reload, setError } = useOpsCenter();
  const [name, setName] = useState("");
  const [rate, setRate] = useState(1200);
  const [busy, setBusy] = useState(false);

  async function create() {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const c = await createCenter(name.trim(), rate);
      await reload(c.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card mx-auto mt-6 max-w-xl p-6 text-center">
      <h2 className="text-xl font-black text-heading">はじめに、物流センターを1つ用意します</h2>
      <button
        type="button"
        onClick={() => seed(false)}
        disabled={seeding}
        className="btn-primary mt-4 w-full disabled:opacity-60"
      >
        {seeding ? "サンプルを入れています（10秒ほど）…" : "サンプルデータを入れて試す"}
      </button>
      <p className="mt-2 text-xs text-slate-500">
        架空のセンター・2年分の出荷・棚・売上が入ります。あとで削除できます。
      </p>
      <hr className="my-5 border-slate-200" />
      <p className="text-sm font-bold text-heading">自分のセンターを作る</p>
      <div className="mt-2 flex flex-wrap items-end justify-center gap-2">
        <label className="flex flex-col gap-1 text-left text-sm">
          <span className="text-slate-500">センター名</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="新越谷DC"
            className="w-44 rounded-md border border-slate-300 px-3 py-2 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-left text-sm">
          <span className="text-slate-500">平均時給（円）</span>
          <input
            type="number"
            min={0}
            value={rate}
            onChange={(e) => setRate(Number(e.target.value) || 0)}
            className="w-28 rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
          />
        </label>
        <button
          type="button"
          onClick={create}
          disabled={busy || !name.trim()}
          className="btn-secondary !py-2 disabled:opacity-60"
        >
          作成
        </button>
      </div>
    </div>
  );
}
