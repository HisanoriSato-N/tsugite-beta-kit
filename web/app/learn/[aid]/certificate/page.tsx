"use client";

// 修了証（W3・印刷用）。A4 横。中身は API（GET /api/learning/assignments/{id}/certificate）の値だけ。
// センター名は名簿がセンターに結び付いていないため、書き込み欄にしている（画面で入れると印刷に出る）。
// 画面上部の操作とサイトのヘッダーは印刷しない（.no-print）。

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ApiError, getCertificate } from "@/lib/api";
import type { LearningCertificate } from "@/lib/types";

const PRINT_CSS = `
@page { size: A4 landscape; margin: 12mm; }
@media print {
  body > div > header, body > div > footer { display: none !important; }
  body > div { min-height: 0 !important; }
  /* 印刷できる範囲は 273×186mm（A4 横 − 余白12mm）。外枠の余白を外し、枠をその中に収めて1枚にする（TP-BH2-04） */
  .cert-wrap { max-width: none !important; padding: 0 !important; margin: 0 !important; }
  .cert-sheet {
    box-shadow: none !important;
    box-sizing: border-box;
    width: 273mm !important; max-width: 273mm !important;
    height: 184mm !important; aspect-ratio: auto !important;
    margin: 0 !important; overflow: hidden;
    break-inside: avoid; page-break-inside: avoid;
  }
}
`;

function jpDate(d: string | null): string {
  if (!d) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d);
  return m ? `${m[1]}年${Number(m[2])}月${Number(m[3])}日` : d;
}

export default function CertificatePage() {
  const params = useParams<{ aid: string }>();
  const aid = typeof params?.aid === "string" ? params.aid : "";
  const [cert, setCert] = useState<LearningCertificate | null>(null);
  const [state, setState] = useState<"loading" | "ok" | "not_done" | "invalid" | "error">("loading");
  const [center, setCenter] = useState("");

  useEffect(() => {
    if (!aid) return;
    let cancelled = false;
    getCertificate(aid)
      .then((c) => {
        if (cancelled) return;
        setCert(c);
        setState("ok");
      })
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 400) setState("not_done");
        else if (e instanceof ApiError && (e.status === 404 || e.status === 422)) setState("invalid");
        else setState("error");
      });
    return () => {
      cancelled = true;
    };
  }, [aid]);

  if (state === "not_done" || state === "invalid" || state === "error") {
    return (
      <div className="mx-auto max-w-xl px-4 py-12 text-center">
        <h1 className="text-xl font-black text-heading">
          {state === "not_done"
            ? "まだ修了していません"
            : state === "invalid"
              ? "このリンクは使えません"
              : "修了証を読み込めませんでした"}
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          {state === "not_done"
            ? "受講ページでマニュアルを読み、確認テストがあれば合格すると修了証が出せます。"
            : state === "invalid"
              ? "担当の方に確認してください。"
              : "時間をおいて、もう一度開いてください。"}
        </p>
        {state !== "invalid" && (
          <Link href={`/learn/${aid}`} className="btn-secondary mt-4 inline-flex !py-2 no-underline">
            受講ページに戻る
          </Link>
        )}
      </div>
    );
  }

  return (
    <div className="cert-wrap mx-auto max-w-5xl px-4 py-6">
      {/* 文字列の子にすると SSR で「>」が &gt; になりハイドレーションがずれる */}
      <style dangerouslySetInnerHTML={{ __html: PRINT_CSS }} />
      <div className="no-print mb-4 flex flex-wrap items-end gap-3">
        <button
          type="button"
          onClick={() => window.print()}
          disabled={!cert}
          className="btn-primary !py-2 disabled:opacity-60"
        >
          印刷する
        </button>
        <Link href={`/learn/${aid}`} className="btn-secondary !py-2 no-underline">
          受講ページに戻る
        </Link>
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-slate-500">センター名（印刷に出ます・任意）</span>
          <input
            value={center}
            onChange={(e) => setCenter(e.target.value)}
            placeholder="例：新越谷DC"
            className="w-56 rounded-md border border-slate-300 px-3 py-2 text-sm"
          />
        </label>
      </div>

      {state === "loading" && <p className="text-sm text-slate-400">読み込み中…</p>}

      {cert && (
        <article className="cert-sheet mx-auto aspect-[297/210] w-full max-w-5xl border-[6px] border-double border-opbox-bar bg-white p-8 text-center shadow-sm sm:p-12">
          <p className="text-sm tracking-[0.4em] text-slate-500">CERTIFICATE OF COMPLETION</p>
          <h1 className="mt-2 text-4xl font-black tracking-[0.3em] text-heading sm:text-5xl">修了証</h1>

          <p className="mt-8 text-2xl font-bold text-heading sm:text-3xl">
            {cert.learner_name}
            <span className="ml-2 text-lg font-normal">様</span>
          </p>
          {cert.team && <p className="mt-1 text-sm text-slate-600">{cert.team}</p>}

          <p className="mx-auto mt-6 max-w-2xl text-base leading-relaxed text-slate-700">
            上記の方は、作業マニュアル
            <span className="mx-1 font-bold text-heading">『{cert.manual_title}』</span>
            の受講を修了したことを証します。
          </p>

          <dl className="mx-auto mt-8 grid max-w-xl grid-cols-[8rem_1fr] gap-y-2 text-left text-sm">
            <dt className="text-slate-500">修了日</dt>
            <dd className="font-bold text-heading">{jpDate(cert.completed_on)}</dd>
            <dt className="text-slate-500">確認テスト</dt>
            <dd className="font-bold text-heading">
              {cert.has_quiz && cert.total ? `${cert.score} / ${cert.total} 問 正解` : "なし（閲覧完了で修了）"}
            </dd>
            <dt className="text-slate-500">修了証番号</dt>
            <dd className="font-mono font-bold text-heading">{cert.certificate_no}</dd>
            <dt className="text-slate-500">センター名</dt>
            <dd className="border-b border-slate-400 font-bold text-heading">{center || " "}</dd>
          </dl>
        </article>
      )}
    </div>
  );
}
