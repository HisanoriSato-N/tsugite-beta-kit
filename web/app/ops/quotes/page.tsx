"use client";

// 見積もり履歴（W4）。選んでいるセンターの見積もりを新しい順に出す。
// 内訳書（印刷）と削除はここから。新しい見積もりは「① 見積もり」で作る。

import Link from "next/link";
import { useState } from "react";
import QuoteHistory from "@/components/ops/QuoteHistory";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";

export default function QuotesPage() {
  const { centerId, center } = useOpsCenter();
  const [error, setError] = useState<string | null>(null);

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">見積もり</p>
          <h1 className="mt-1 text-3xl font-black text-heading">見積もり履歴</h1>
          <p className="mt-1 text-sm text-slate-500">
            {center ? `${center.name} の見積もりです。` : ""}「印刷」で荷主に渡す内訳書を開けます。
          </p>
        </div>
        <Link href="/ops" className="btn-secondary !py-2 no-underline">
          新しい見積もりを作る
        </Link>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      <div className="card p-5">
        {centerId ? (
          <QuoteHistory centerId={centerId} onError={setError} />
        ) : (
          <p className="text-sm text-slate-500">センターを選んでください。</p>
        )}
      </div>
    </div>
  );
}
