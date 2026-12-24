"use client";

// 文書から作ったマニュアルを、元のページと並べて確かめる・直す画面。
// 左：元の文書のページ（PDF はページの画像、Word・Excel・PowerPoint は元の文）
// 右：切り出した手順（要確認の印・題名・説明・注意・急所・図・あとで撮った動画の URL と秒）
// 直した内容は今の手順と同じ仕組み（版の記録・元に戻す）に乗る。公開は「状態」から。

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { cachedMe, getManual, getManualSource, markSourceStep, mediaUrl, patchStep } from "@/lib/api";
import type { Manual, ManualSource, Me, Step, StepPatch } from "@/lib/types";
import ManualAdminPanel from "@/components/ManualAdminPanel";

const FORMAT_JA: Record<string, string> = { pdf: "PDF", docx: "Word", xlsx: "Excel", pptx: "PowerPoint" };

function StepEditor({
  manualId,
  step,
  index,
  pages,
  review,
  note,
  reviewedBy,
  active,
  onFocus,
  onSaved,
  onMarked,
}: {
  manualId: string;
  step: Step;
  index: number;
  pages: number[];
  review: boolean;
  note?: string | null;
  reviewedBy?: string | null;
  active: boolean;
  onFocus: () => void;
  onSaved: (s: Step) => void;
  onMarked: () => void;
}) {
  const [marking, setMarking] = useState(false);
  const [markErr, setMarkErr] = useState<string | null>(null);
  const mark = async (needsReview: boolean) => {
    setMarking(true);
    setMarkErr(null);
    try {
      await markSourceStep(manualId, step.id, needsReview);
      onMarked();
    } catch (e) {
      setMarkErr(e instanceof Error ? e.message : "印を変えられませんでした");
    } finally {
      setMarking(false);
    }
  };
  const [title, setTitle] = useState(step.title);
  const [desc, setDesc] = useState(step.description_md ?? "");
  const [safety, setSafety] = useState(step.safety_warning ?? "");
  const [critical, setCritical] = useState(step.is_critical);
  const [video, setVideo] = useState(step.youtube_url ?? "");
  const [sec, setSec] = useState(step.timestamp_sec != null ? String(step.timestamp_sec) : "");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const dirty =
    title !== step.title ||
    desc !== (step.description_md ?? "") ||
    safety !== (step.safety_warning ?? "") ||
    critical !== step.is_critical ||
    video !== (step.youtube_url ?? "") ||
    sec !== (step.timestamp_sec != null ? String(step.timestamp_sec) : "");

  const save = async () => {
    setBusy(true);
    setMsg(null);
    const patch: StepPatch = {};
    if (title !== step.title) patch.title = title;
    if (desc !== (step.description_md ?? "")) patch.description_md = desc || null;
    if (safety !== (step.safety_warning ?? "")) patch.safety_warning = safety || null;
    if (critical !== step.is_critical) patch.is_critical = critical;
    if (video !== (step.youtube_url ?? "")) patch.youtube_url = video.trim() || null;
    if (sec !== (step.timestamp_sec != null ? String(step.timestamp_sec) : "")) {
      const n = Number(sec);
      patch.timestamp_sec = sec.trim() === "" || !Number.isFinite(n) ? null : Math.max(0, Math.floor(n));
    }
    try {
      const s = await patchStep(manualId, step.id, patch);
      onSaved(s);
      setMsg("保存しました（版の記録に残ります）");
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "保存できませんでした");
    } finally {
      setBusy(false);
    }
  };

  return (
    <li
      id={`step-${step.id}`}
      onFocusCapture={onFocus}
      onMouseEnter={onFocus}
      className={`rounded-xl border-2 bg-white p-4 ${active ? "border-brand-orange" : review ? "border-amber-300" : "border-slate-200"}`}
      data-testid="source-step"
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded bg-brand-ink px-2 py-0.5 font-bold text-white">手順 {step.step_no ?? index + 1}</span>
        {pages.length > 0 && <span className="text-slate-500">元の {pages.join("・")} ページ</span>}
        {review ? (
          <span className="rounded bg-amber-100 px-2 py-0.5 font-bold text-amber-800" data-testid="needs-review">
            ⚠ 要確認
          </span>
        ) : reviewedBy ? (
          <span className="rounded bg-emerald-50 px-2 py-0.5 font-bold text-emerald-700" data-testid="reviewed">
            ✓ 確認済み（{reviewedBy}）
          </span>
        ) : (
          <span className="rounded bg-emerald-50 px-2 py-0.5 font-bold text-emerald-700">✓ AI の確度が高い</span>
        )}
        {review ? (
          <button
            type="button"
            disabled={marking}
            onClick={() => mark(false)}
            className="ml-auto inline-flex min-h-[44px] items-center rounded-lg border-2 border-emerald-600 bg-white px-3 text-sm font-bold text-emerald-700 hover:bg-emerald-50 disabled:opacity-50"
            data-testid="mark-reviewed"
          >
            ✓ 確かめた（要確認を外す）
          </button>
        ) : reviewedBy ? (
          <button
            type="button"
            disabled={marking}
            onClick={() => mark(true)}
            className="ml-auto inline-flex min-h-[44px] items-center px-2 text-xs font-bold text-slate-500 underline disabled:opacity-50"
          >
            要確認に戻す
          </button>
        ) : null}
      </div>
      {markErr && <p className="mt-1 text-xs font-bold text-safety">{markErr}</p>}
      {note && review && <p className="mt-1 text-xs text-amber-800">{note}</p>}

      <label className="mt-3 block text-xs font-bold text-slate-500">
        題名
        <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} className="input-lg mt-1 w-full text-base font-bold text-heading" />
      </label>
      <label className="mt-2 block text-xs font-bold text-slate-500">
        説明
        <textarea value={desc} onChange={(e) => setDesc(e.target.value)} rows={3} className="mt-1 w-full rounded-lg border border-slate-300 p-2 text-sm font-normal text-heading" />
      </label>
      <label className="mt-2 block text-xs font-bold text-slate-500">
        ⚠ 注意書き
        <input value={safety} onChange={(e) => setSafety(e.target.value)} className="input-lg mt-1 w-full text-sm font-normal" />
      </label>
      <label className="mt-2 flex min-h-[44px] items-center gap-2 text-sm font-bold text-heading">
        <input type="checkbox" checked={critical} onChange={(e) => setCritical(e.target.checked)} className="h-5 w-5" />
        ★ 急所（必ず守る手順）
      </label>

      {step.frames.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-2" data-testid="step-figures">
          {step.frames.map((f) => (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              key={f.id}
              src={mediaUrl(f.annotated_url || f.raw_url)}
              alt={`手順${step.step_no ?? index + 1} の図`}
              className="h-28 w-auto rounded-lg border border-slate-200 bg-white object-contain"
            />
          ))}
        </div>
      )}

      <details className="mt-3 rounded-lg bg-slate-50 p-2">
        <summary className="flex min-h-[44px] cursor-pointer items-center text-xs font-bold text-slate-600">
          🎥 あとで撮った動画を結び付ける（任意）
        </summary>
        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-[1fr_120px]">
          <label className="block text-xs font-bold text-slate-500">
            動画の URL（YouTube など）
            <input value={video} onChange={(e) => setVideo(e.target.value)} placeholder="https://..." className="input-lg mt-1 w-full text-sm font-normal" />
          </label>
          <label className="block text-xs font-bold text-slate-500">
            何秒から
            <input value={sec} onChange={(e) => setSec(e.target.value.replace(/[^0-9]/g, ""))} inputMode="numeric" placeholder="例：42" className="input-lg mt-1 w-full text-sm font-normal" />
          </label>
        </div>
      </details>

      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button type="button" className="btn-primary" disabled={!dirty || busy} onClick={save}>
          {busy ? "保存しています…" : "この手順を保存"}
        </button>
        {msg && <span className="text-xs text-slate-600">{msg}</span>}
      </div>
    </li>
  );
}

export default function SourceReviewPage({ params }: { params: { id: string } }) {
  const manualId = params.id;
  const [me, setMe] = useState<Me | null>(null);
  const [manual, setManual] = useState<Manual | null>(null);
  const [src, setSrc] = useState<ManualSource | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activePage, setActivePage] = useState<number | null>(null);
  const [activeStep, setActiveStep] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [m, s] = await Promise.all([getManual(manualId), getManualSource(manualId)]);
      setManual(m);
      setSrc(s);
    } catch (e) {
      setError(e instanceof Error ? e.message : "読み込めませんでした");
    }
  }, [manualId]);

  useEffect(() => {
    setMe(cachedMe<Me>());
    load();
  }, [load]);

  const marks = useMemo(() => new Map((src?.steps ?? []).map((s) => [s.step_id, s])), [src]);
  const steps = useMemo(() => (manual?.sections ?? []).flatMap((sec) => sec.steps.map((st) => ({ sec, st }))), [manual]);
  const reviewCount = steps.filter(({ st }) => marks.get(st.id)?.needs_review).length;

  const focusStep = (stepId: string) => {
    setActiveStep(stepId);
    const p = marks.get(stepId)?.pages?.[0];
    if (p != null && p !== activePage) {
      setActivePage(p);
      document.getElementById(`page-${p}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  if (error) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10">
        <div className="danger-box">
          <p className="font-bold">元の文書を開けませんでした</p>
          <p className="mt-1 text-sm">{error}</p>
        </div>
        <Link href={`/manuals/${manualId}`} className="mt-4 inline-block text-link underline">
          マニュアルを開く
        </Link>
      </div>
    );
  }
  if (!manual || !src) {
    return <div className="mx-auto max-w-6xl px-4 py-20 text-center text-slate-400">読み込んでいます…</div>;
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-bold text-brand-orange">
            📄 文書から作成・{FORMAT_JA[src.format ?? ""] ?? src.format}「{src.filename}」
          </p>
          <h1 className="mt-1 text-2xl font-black text-heading">{manual.title}</h1>
          <p className="mt-1 text-sm text-slate-600" data-testid="source-summary">
            手順 {steps.length} 個
            {reviewCount > 0 ? (
              <span className="font-bold text-amber-800">（⚠ 要確認 {reviewCount}）</span>
            ) : (
              "（要確認なし）"
            )}
            ・{src.structured_by === "ai" ? "AI で手順に分けました" : "AI を使わない決まりで手順に分けました"}
            ・元のページと見比べて、違う所を直してください。
          </p>
        </div>
        <Link href={`/manuals/${manualId}`} className="btn-secondary no-underline">
          でき上がりを見る →
        </Link>
      </div>

      {src.warnings.length > 0 && (
        <ul className="mt-3 space-y-1 rounded-lg bg-amber-50 p-3 text-xs text-amber-900">
          {src.warnings.map((w, i) => (
            <li key={i}>⚠ {w}</li>
          ))}
        </ul>
      )}

      <div className="mt-4">
        <ManualAdminPanel manual={manual} me={me} onChanged={load} />
      </div>

      <div className="mt-4 grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section aria-label="元の文書" className="lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)] lg:overflow-y-auto">
          <h2 className="mb-2 text-sm font-bold text-slate-500">元の文書</h2>
          <ol className="space-y-3">
            {src.pages.map((p) => (
              <li
                key={p.no}
                id={`page-${p.no}`}
                className={`rounded-xl border-2 bg-white p-3 ${activePage === p.no ? "border-brand-orange" : "border-slate-200"}`}
                data-testid="source-page"
              >
                <p className="mb-2 text-xs font-bold text-slate-500">
                  {p.no}. {p.label}
                </p>
                {p.image_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={mediaUrl(p.image_url)} alt={`元の ${p.label}`} className="w-full rounded border border-slate-100" />
                ) : (
                  <pre className="max-h-80 overflow-y-auto whitespace-pre-wrap break-words font-sans text-xs leading-relaxed text-slate-700">
                    {p.text || "（文字がありません）"}
                  </pre>
                )}
              </li>
            ))}
          </ol>
        </section>

        <section aria-label="切り出した手順">
          <h2 className="mb-2 text-sm font-bold text-slate-500">切り出した手順（直して保存）</h2>
          {manual.sections.map((sec) => (
            <div key={sec.id} className="mb-5">
              <h3 className="mb-2 border-l-4 border-brand-orange pl-2 text-base font-black text-heading">{sec.title}</h3>
              {sec.body_md && <p className="mb-2 whitespace-pre-wrap text-xs text-slate-600">{sec.body_md}</p>}
              <ol className="space-y-3">
                {sec.steps.map((st) => {
                  const mk = marks.get(st.id);
                  const idx = steps.findIndex((x) => x.st.id === st.id);
                  return (
                    <StepEditor
                      key={st.id}
                      manualId={manualId}
                      step={st}
                      index={idx}
                      pages={mk?.pages ?? []}
                      review={!!mk?.needs_review}
                      note={mk?.note}
                      reviewedBy={mk?.reviewed_by}
                      active={activeStep === st.id}
                      onFocus={() => focusStep(st.id)}
                      onSaved={() => load()}
                      onMarked={() => load()}
                    />
                  );
                })}
              </ol>
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}
