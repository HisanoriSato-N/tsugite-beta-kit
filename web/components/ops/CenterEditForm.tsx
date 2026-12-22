"use client";

// W6: センターの名前・時給を変える行内フォーム（PATCH /api/ops/centers/{cid}）。
// 時給を変えると時間単価が変わる。保存済みの見積は作った時の単価のまま。

import { useState } from "react";
import { patchCenter } from "@/lib/api";
import { parseNonNegInt } from "@/lib/inputs";
import type { Center } from "@/lib/types";

export default function CenterEditForm({
  center,
  onSaved,
  onCancel,
  onError,
}: {
  center: Center;
  onSaved: (c: Center) => void;
  onCancel: () => void;
  onError: (msg: string) => void;
}) {
  const [name, setName] = useState(center.name);
  const [rate, setRate] = useState(String(center.hourly_rate_jpy));
  const [busy, setBusy] = useState(false);

  async function save() {
    if (!name.trim()) {
      onError("センター名を入れてください");
      return;
    }
    // 空欄を 0円にしない（Number("") は 0）。0円は「0」と入れたときだけ
    if (!rate.trim()) {
      onError("時給を入れてください");
      return;
    }
    const n = parseNonNegInt(rate);
    if (n === null) {
      onError("時給は0以上の整数（円）で入力してください");
      return;
    }
    setBusy(true);
    try {
      const c = await patchCenter(center.id, { name: name.trim(), hourly_rate_jpy: n });
      onSaved(c);
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
      <label className="flex flex-col gap-1 text-sm">
        <span className="text-slate-500">センター名</span>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="w-44 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
        />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        <span className="text-slate-500">平均時給（円）</span>
        <input
          type="number"
          min={0}
          step={1}
          value={rate}
          onChange={(e) => setRate(e.target.value)}
          className="w-28 rounded-md border border-slate-300 px-3 py-1.5 text-right text-sm tabular-nums"
        />
      </label>
      <button
        type="button"
        onClick={save}
        disabled={busy}
        className="btn-secondary !px-3 !py-1.5 text-xs disabled:opacity-60"
      >
        保存
      </button>
      <button type="button" onClick={onCancel} className="text-xs text-slate-500 hover:underline">
        やめる
      </button>
      <p className="w-full text-xs text-slate-400">
        時給を変えると時間単価が変わります。保存済みの見積は変わりません。
      </p>
    </div>
  );
}
