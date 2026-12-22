"use client";

// W5: 費目1件の行内編集（名前・金額・期間・配賦の基準）。保存は PATCH /api/ops/cost-pools/{id}。

import { useState } from "react";
import { patchCostPool } from "@/lib/api";
import { readPoolAmount } from "@/lib/inputs";
import { inputText } from "@/lib/nonFinite";
import type { AllocBasis, CostPeriod, CostPool } from "@/lib/types";
import { BASIS_LABEL, normalizePeriod, PERIOD_LABEL } from "./costLabels";

export default function CostPoolEditor({
  pool,
  onSaved,
  onCancel,
  onError,
}: {
  pool: CostPool;
  onSaved: () => void;
  onCancel: () => void;
  onError: (msg: string) => void;
}) {
  const [name, setName] = useState(pool.name);
  // 壊れた値（null）の金額は空欄から入れ直してもらう（TP-BH9-07）
  const [amount, setAmount] = useState(inputText(pool.amount_jpy));
  // 「年額」「年」「週」・空文字なども API は読めるので、対応する選択肢で出す（TP-BH13-02）
  const normalized = normalizePeriod(pool.period);
  const known = normalized != null;
  const [period, setPeriod] = useState<string>(normalized ?? pool.period ?? "monthly");
  const [basis, setBasis] = useState<AllocBasis>(pool.alloc_basis as AllocBasis);
  const [busy, setBusy] = useState(false);
  const isLabor = pool.kind === "labor";

  async function save() {
    if (!name.trim()) {
      onError("費目名を入れてください");
      return;
    }
    // 空欄・読めない値は保存しない（黙って0円にしない。TP-BH16-06）
    const read = readPoolAmount(amount);
    if (!read.ok) {
      onError(read.error);
      return;
    }
    const amt = read.value;
    setBusy(true);
    try {
      await patchCostPool(pool.id, {
        name: name.trim(),
        amount_jpy: amt,
        period: period === "monthly" ? null : period,
        alloc_basis: basis,
      });
      onSaved();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-wrap items-end gap-2 rounded-md bg-opbox-bg p-2">
      <label className="flex flex-col gap-1 text-xs text-slate-500">
        名前
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="w-28 rounded-md border border-slate-300 px-2 py-1.5 text-sm"
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-slate-500">
        金額（円）
        <input
          type="number"
          min={0}
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
          className="w-28 rounded-md border border-slate-300 px-2 py-1.5 text-right text-sm tabular-nums"
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-slate-500">
        期間
        <select
          value={period}
          onChange={(e) => setPeriod(e.target.value)}
          className="rounded-md border border-slate-300 px-2 py-1.5 text-sm text-heading"
        >
          {(Object.keys(PERIOD_LABEL) as CostPeriod[]).map((p) => (
            <option key={p} value={p}>
              {PERIOD_LABEL[p]}
            </option>
          ))}
          {!known && <option value={pool.period ?? ""}>{pool.period}（読めない値）</option>}
        </select>
      </label>
      {!isLabor && (
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          振り分けの基準
          <select
            value={basis}
            onChange={(e) => setBasis(e.target.value as AllocBasis)}
            className="rounded-md border border-slate-300 px-2 py-1.5 text-sm text-heading"
          >
            {(Object.keys(BASIS_LABEL) as AllocBasis[]).map((b) => (
              <option key={b} value={b}>
                {BASIS_LABEL[b]}
              </option>
            ))}
          </select>
        </label>
      )}
      <button type="button" onClick={onCancel} className="px-1 py-1.5 text-xs text-slate-500 hover:underline">
        やめる
      </button>
      <button
        type="button"
        onClick={save}
        disabled={busy}
        className="btn-secondary !py-1.5 text-xs disabled:opacity-60"
      >
        保存
      </button>
    </div>
  );
}
