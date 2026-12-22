"use client";

// ⑩ 時間指定QR：ラミネート用の手順別QRシート。各手順のQRを読むと、
// 動画のその時刻（?t=秒）へ直行できる。印刷してラミネートし現場に掲示する用途。

import { useEffect, useState } from "react";
import Link from "next/link";
import { getManual, qrPngUrl } from "@/lib/api";
import type { Manual, Step } from "@/lib/types";

interface FlatStep {
  step: Step;
  sectionTitle: string;
}

export default function ManualQrSheet({ params }: { params: { id: string } }) {
  const manualId = params.id;
  const [manual, setManual] = useState<Manual | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getManual(manualId)
      .then((m) => !cancelled && setManual(m))
      .catch((e) => !cancelled && setError(String(e?.message ?? e)));
    return () => {
      cancelled = true;
    };
  }, [manualId]);

  if (error) {
    return <div className="mx-auto max-w-4xl px-4 py-10 text-sm text-safety">{error}</div>;
  }
  if (!manual) {
    return <div className="mx-auto max-w-4xl px-4 py-10 text-sm text-slate-500">読み込み中…</div>;
  }

  const steps: FlatStep[] = [];
  for (const section of manual.sections) {
    for (const step of section.steps) {
      if (typeof step.timestamp_sec === "number") {
        steps.push({ step, sectionTitle: section.title });
      }
    }
  }

  return (
    <div className="mx-auto max-w-4xl px-4 py-10">
      <div className="no-print mb-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-black text-heading">手順別QRシート</h1>
          <p className="text-sm text-slate-500">
            各QRを読むと動画の該当時刻へジャンプします。印刷してラミネートし現場に掲示してください。
          </p>
        </div>
        <div className="flex gap-2">
          <button type="button" onClick={() => window.print()} className="btn-primary !py-2">
            🖨 印刷
          </button>
          <Link href={`/manuals/${manualId}`} className="btn-secondary !py-2 no-underline">
            ← マニュアルへ
          </Link>
        </div>
      </div>

      <h2 className="mb-4 text-lg font-bold text-heading">{manual.title}</h2>

      {steps.length === 0 ? (
        <p className="text-sm text-slate-500">タイムスタンプ付きの手順がありません。</p>
      ) : (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
          {steps.map(({ step }) => (
            <div
              key={step.id}
              className="flex flex-col items-center rounded-lg border border-slate-300 p-3 text-center"
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={qrPngUrl(manualId, step.timestamp_sec ?? 0)}
                alt={`手順${step.step_no ?? ""}のQR`}
                width={120}
                height={120}
                className="h-28 w-28"
              />
              <p className="mt-1 text-xs font-bold text-heading">
                {step.step_no ? `${step.step_no}. ` : ""}
                {step.title}
              </p>
              <p className="text-[10px] text-slate-400">
                {Math.floor((step.timestamp_sec ?? 0) / 60)}:
                {String(Math.floor((step.timestamp_sec ?? 0) % 60)).padStart(2, "0")}
              </p>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
