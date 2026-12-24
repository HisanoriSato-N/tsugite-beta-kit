"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import CaptionOverlay from "@/components/CaptionOverlay";
import ComprehensionQuiz from "@/components/ComprehensionQuiz";
import WorkAnalysis from "@/components/WorkAnalysis";
import MarkdownText from "@/components/MarkdownText";
import GapNotice from "@/components/GapNotice";
import DisclaimerBox from "@/components/DisclaimerBox";
import ExportBar from "@/components/ExportBar";
import LanguageSwitcher from "@/components/LanguageSwitcher";
import { ReadAloudBar, useReadAloud } from "@/components/ReadAloud";
import OfflineSaveButton from "@/components/OfflineSaveButton";
import { stepSpeechText } from "@/lib/languages";
import SharePanel from "@/components/SharePanel";
import ChatEditPanel from "@/components/ChatEditPanel";
import ManualAdminPanel from "@/components/ManualAdminPanel";
import VoiceSearchButton from "@/components/VoiceSearchButton";
import { normalize, tokens } from "@/lib/textNorm";
import StepPlayCard, {
  formatMmSs,
  type StepTextOverride,
} from "@/components/StepPlayCard";
import {
  ApiError,
  cachedMe,
  getCaptions,
  getManual,
  getMe,
  getMyChecks,
  putCheck,
  getManualVideo,
  getQuiz,
  getTranslation,
  getManualGaps,
  getWorkAnalysis,
  mediaUrl,
} from "@/lib/api";
import type {
  ManualGap,
  Caption,
  Manual,
  ManualTranslation,
  ManualVideo,
  Me,
  QuizQuestion,
  WorkAnalysis as WorkAnalysisData,
  Step,
  TranslationLang,
} from "@/lib/types";
import { jstDate } from "@/lib/datetime";

/** 作成日（日本時間 '2026/10/26'）。M2 */
function formatDate(iso: string): string {
  return jstDate(iso);
}

/** localStorage キー（確認済み状態）。 */
function doneKey(manualId: string, stepId: string): string {
  return `logimanual:done:${manualId}:${stepId}`;
}

export default function ManualViewerPage({
  params,
}: {
  params: { id: string };
}) {
  const manualId = params.id;
  const [manual, setManual] = useState<Manual | null>(null);
  const [video, setVideo] = useState<ManualVideo | null>(null);
  const [videoUnavailable, setVideoUnavailable] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeStepId, setActiveStepId] = useState<string | null>(null);

  // 字幕・クイズ。
  const [captions, setCaptions] = useState<Caption[]>([]);
  const [quiz, setQuiz] = useState<QuizQuestion[]>([]);
  const [gaps, setGaps] = useState<ManualGap[]>([]);
  const [analysis, setAnalysis] = useState<WorkAnalysisData | null>(null);

  // 多言語。
  const [lang, setLang] = useState<TranslationLang>("ja");
  const [translations, setTranslations] = useState<
    Record<string, ManualTranslation>
  >({});
  const [translating, setTranslating] = useState(false);
  const [translateNotice, setTranslateNotice] = useState<string | null>(null);
  // 読み上げ（端末の声。選んだ言語の声が無ければボタンを出さずに伝える）
  const ra = useReadAloud(lang);

  // 現場 UX：検索・確認済み。一覧の検索から来たら ?q= を引き継ぐ。
  const [query, setQuery] = useState("");
  const [doneSteps, setDoneSteps] = useState<Record<string, boolean>>({});
  // ログイン・対話で直す・再読み込み
  const [me, setMe] = useState<Me | null>(null);
  const [editingStepId, setEditingStepId] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const reload = useCallback(() => setReloadKey((k) => k + 1), []);

  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("q");
    if (q) setQuery(q);
    setMe(cachedMe<Me>());
    getMe().then(setMe);
  }, []);

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const playerRef = useRef<HTMLDivElement | null>(null);

  // マニュアル本体の取得。
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const m = await getManual(manualId);
        if (!cancelled) {
          setManual(m);
          // 一覧の検索結果から来たときは、その手順へ移る
          const hash = window.location.hash;
          if (hash.startsWith("#step-")) {
            setTimeout(() => document.getElementById(hash.slice(1))?.scrollIntoView({ block: "center" }), 300);
          }
        }
      } catch (err) {
        if (!cancelled)
          setError(
            err instanceof Error ? err.message : "マニュアルの取得に失敗しました",
          );
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [manualId, reloadKey]);

  // 元動画のストリーミング情報の取得（失敗しても本文は表示する）。
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const v = await getManualVideo(manualId);
        if (!cancelled) setVideo(v);
      } catch {
        if (!cancelled) setVideoUnavailable(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [manualId]);

  // 字幕の取得（失敗・空なら静かに非表示）。
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await getCaptions(manualId);
        if (!cancelled) setCaptions(res.segments ?? []);
      } catch {
        /* 字幕なしで続行 */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [manualId]);

  // 理解度チェックの取得（失敗・空なら非表示）。
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await getQuiz(manualId);
        if (!cancelled) setQuiz(res.questions ?? []);
      } catch {
        /* クイズなしで続行 */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [manualId]);

  // 抜けていそうな工程の知らせ（前の版で作ったマニュアルには無い）。
  useEffect(() => {
    let cancelled = false;
    getManualGaps(manualId)
      .then((g) => {
        if (!cancelled) setGaps(g);
      })
      .catch(() => {
        /* 知らせなしで続行 */
      });
    return () => {
      cancelled = true;
    };
  }, [manualId]);

  // 作業時間・コスト分析の取得（未生成ならサーバ側でオンデマンド計算。失敗なら非表示）。
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await getWorkAnalysis(manualId);
        if (!cancelled) setAnalysis(res);
      } catch {
        /* 分析なしで続行 */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [manualId]);

  // 確認済み状態を localStorage から復元。
  useEffect(() => {
    if (!manual) return;
    const next: Record<string, boolean> = {};
    for (const section of manual.sections) {
      for (const step of section.steps) {
        try {
          if (localStorage.getItem(doneKey(manualId, step.id)) === "1") {
            next[step.id] = true;
          }
        } catch {
          /* localStorage 不可環境は無視 */
        }
      }
    }
    setDoneSteps(next);
    // ログイン中で会社のマニュアルなら、サーバーに保存した確認（習熟度）を使う
    if (me && manual.has_tenant) {
      getMyChecks(manualId)
        .then((ids) => setDoneSteps(Object.fromEntries(ids.map((id) => [id, true]))))
        .catch(() => {
          /* 端末の記録のまま */
        });
    }
  }, [manual, manualId, me]);

  const toggleDone = useCallback(
    (stepId: string, next: boolean) => {
      setDoneSteps((prev) => ({ ...prev, [stepId]: next }));
      try {
        if (next) localStorage.setItem(doneKey(manualId, stepId), "1");
        else localStorage.removeItem(doneKey(manualId, stepId));
      } catch {
        /* noop */
      }
      if (me && manual?.has_tenant) {
        putCheck(manualId, stepId, next).catch(() => {
          /* 端末には残っている */
        });
      }
    },
    [manualId, me, manual?.has_tenant],
  );

  // 言語切り替え。ja は原文。それ以外はキャッシュ優先で取得し、503/失敗時は ja へ復帰。
  const handleLangChange = useCallback(
    async (next: TranslationLang) => {
      setTranslateNotice(null);
      if (next === "ja") {
        setLang("ja");
        return;
      }
      if (translations[next]) {
        setLang(next);
        return;
      }
      setTranslating(true);
      try {
        const t = await getTranslation(manualId, next);
        setTranslations((prev) => ({ ...prev, [next]: t }));
        setLang(next);
      } catch (err) {
        setLang("ja");
        if (err instanceof ApiError && err.status === 503) {
          setTranslateNotice("この言語の翻訳は現在利用できません（原文を表示）");
        } else if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
          // まだ訳していない言語：ログインなし・他社では AI を呼ばない。サーバーの日本語の案内をそのまま出す
          setTranslateNotice(`${err.message}（原文を表示しています）`);
        } else {
          setTranslateNotice("翻訳の取得に失敗しました（原文を表示）");
        }
      } finally {
        setTranslating(false);
      }
    },
    [manualId, translations],
  );

  // 現在表示中の翻訳（ja または未取得なら null）。
  const activeTranslation =
    lang !== "ja" ? (translations[lang] ?? null) : null;

  // タイムスタンプ付きステップ（昇順）。timeupdate 連動と再生に使う。
  const timedSteps = useMemo(() => {
    if (!manual) return [] as { step: Step; t: number }[];
    const out: { step: Step; t: number }[] = [];
    for (const section of manual.sections) {
      for (const step of section.steps) {
        if (step.timestamp_sec != null && step.timestamp_sec >= 0) {
          out.push({ step, t: step.timestamp_sec });
        }
      }
    }
    return out.sort((a, b) => a.t - b.t);
  }, [manual]);

  const canPlay = !!video && !videoUnavailable;

  // 「この手順を動画で見る」: シーク → 再生 → 動画へスクロール → アクティブ化。
  const handlePlayStep = useCallback((sec: number, stepId: string) => {
    const el = videoRef.current;
    if (el) {
      try {
        el.currentTime = sec;
        void el.play().catch(() => {
          /* ユーザー操作が必要な場合は無視（コントロールから再生可能） */
        });
      } catch {
        /* noop */
      }
    }
    setActiveStepId(stepId);
    playerRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  // ⑩ 時間指定QR: URL の ?t=<秒> があれば、動画をその位置へシークする
  // （ラミネートした手順QRからスキャンして該当箇所へ直行できる）。
  useEffect(() => {
    if (!canPlay) return;
    const raw = new URLSearchParams(window.location.search).get("t");
    const sec = raw != null ? Number(raw) : NaN;
    if (!Number.isFinite(sec) || sec < 0) return;
    const el = videoRef.current;
    if (!el) return;
    const seek = () => {
      try {
        el.currentTime = sec;
      } catch {
        /* noop */
      }
    };
    if (el.readyState >= 1) seek();
    else el.addEventListener("loadedmetadata", seek, { once: true });
    playerRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [canPlay]);

  // 再生位置に応じてアクティブな手順を自動ハイライト（throttle）。
  useEffect(() => {
    const el = videoRef.current;
    if (!el || timedSteps.length === 0) return;
    let raf = 0;
    let last = 0;
    const onTimeUpdate = () => {
      const now = el.currentTime;
      if (Math.abs(now - last) < 0.4) return; // 軽いスロットル
      last = now;
      if (raf) cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        let current: string | null = null;
        for (const { step, t } of timedSteps) {
          if (t <= now + 0.001) current = step.id;
          else break;
        }
        if (current) {
          setActiveStepId((prev) => (prev === current ? prev : current));
        }
      });
    };
    el.addEventListener("timeupdate", onTimeUpdate);
    return () => {
      el.removeEventListener("timeupdate", onTimeUpdate);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [timedSteps, canPlay]);

  // 現在アクティブな手順のタイトル（「現在の手順」表示用）。
  const activeStep = useMemo(() => {
    if (!manual || !activeStepId) return null;
    for (const section of manual.sections) {
      for (const step of section.steps) {
        if (step.id === activeStepId) return step;
      }
    }
    return null;
  }, [manual, activeStepId]);

  // 全手順数と確認済み数（進捗バー用）。
  const allStepIds = useMemo(() => {
    if (!manual) return [] as string[];
    const ids: string[] = [];
    for (const section of manual.sections) {
      for (const step of section.steps) ids.push(step.id);
    }
    return ids;
  }, [manual]);
  const totalSteps = allStepIds.length;
  const doneCount = allStepIds.filter((id) => doneSteps[id]).length;
  const progressPct =
    totalSteps > 0 ? Math.round((doneCount / totalSteps) * 100) : 0;

  // 検索でヒットした手順 ID。題名・説明・注意書き・操作を、表記ゆれをそろえて AND で探す。
  const trimmedQuery = query.trim();
  const matchedStepIds = useMemo(() => {
    const toks = tokens(trimmedQuery);
    if (!manual || toks.length === 0) return null; // null = 絞り込みなし
    const set = new Set<string>();
    for (const section of manual.sections) {
      for (const step of section.steps) {
        const hay = normalize(
          `${step.title} ${step.description_md ?? ""} ${step.safety_warning ?? ""} ${step.op_box_md ?? ""}`,
        );
        if (toks.every((t) => hay.includes(t))) set.add(step.id);
      }
    }
    return set;
  }, [manual, trimmedQuery]);
  const matchCount = matchedStepIds ? matchedStepIds.size : null;

  if (error) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10">
        <div className="danger-box">
          <p className="font-bold">読み込みエラー</p>
          <p className="mt-1">{error}</p>
        </div>
      </div>
    );
  }

  if (!manual) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-20 text-center text-slate-400">
        マニュアルを読み込んでいます…
      </div>
    );
  }

  const sortedSections = [...manual.sections]
    .map((s, i) => ({ section: s, sectionIdx: i }))
    .sort((a, b) => a.section.order_idx - b.section.order_idx);

  // 表示用タイトル（翻訳優先）。
  const displayTitle = activeTranslation?.title ?? manual.title;
  // 表示用用語集（翻訳優先。順序は原文に対応）。
  const displayGlossary = manual.glossary.map((g, i) => ({
    id: g.id,
    term: activeTranslation?.glossary?.[i]?.term ?? g.term,
    definition: activeTranslation?.glossary?.[i]?.definition ?? g.definition,
  }));

  // 読み上げる文（手順の順。翻訳を選んでいればその言語の文）。
  const speechList = sortedSections.flatMap(({ section, sectionIdx }) => {
    const ordered = [...section.steps].sort((a, b) => a.order_idx - b.order_idx);
    const tSec = activeTranslation?.sections?.[sectionIdx];
    return ordered.map((st, i) => {
      const t = tSec?.steps?.[i];
      return {
        id: st.id,
        text: stepSpeechText({
          no: st.step_no ?? String(i + 1),
          title: t?.title ?? st.title,
          description: t?.description_md ?? st.description_md,
          opBox: t?.op_box_md ?? st.op_box_md,
          safety: t?.safety_warning ?? st.safety_warning,
        }),
      };
    });
  });
  const speechTexts = speechList.map((x) => x.text);
  const speakingStepId = ra.speakingIndex != null ? speechList[ra.speakingIndex]?.id : null;

  // 動画プレーヤー領域（デスクトップは左カラムに sticky）。
  const PlayerRegion = (
    <div ref={playerRef} className="manual-player no-print">
      {canPlay ? (
        <div className="card overflow-hidden">
          <div className="bg-black">
            {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
            <video
              ref={videoRef}
              src={mediaUrl(video?.url)}
              controls
              preload="metadata"
              playsInline
              className="block max-h-[50vh] w-full bg-black lg:max-h-[60vh]"
            />
          </div>

          {/* 同期字幕（segments が空なら描画されない） */}
          <CaptionOverlay
            videoRef={videoRef}
            segments={captions}
            canPlay={canPlay}
          />

          <div className="border-t border-slate-200 px-4 py-3">
            <p className="text-xs font-bold uppercase tracking-wide text-opbox-bar">
              現在の手順
            </p>
            {activeStep ? (
              <p className="mt-1 text-sm font-bold text-heading">
                {activeStep.is_critical && (
                  <span className="text-safety">★急所★ </span>
                )}
                {activeStep.title}
                {activeStep.timestamp_sec != null && (
                  <span className="ml-2 text-xs font-normal text-slate-400">
                    {formatMmSs(activeStep.timestamp_sec)}
                  </span>
                )}
              </p>
            ) : (
              <p className="mt-1 text-sm text-slate-500">
                各手順の「▶ この手順を動画で見る」を押すと、その場面へ移動します。
              </p>
            )}
          </div>
        </div>
      ) : manual?.source_kind === "document" ? (
        <div className="card p-4 text-sm text-slate-500" data-testid="doc-no-video">
          <p className="font-bold text-heading">📄 文書から作ったマニュアルです</p>
          <p className="mt-1">
            動画はまだありません。あとで撮った動画は、各手順に URL と秒で結び付けられます。
          </p>
          {manual.can_edit && (
            <Link href={`/manuals/${manual.id}/source`} className="mt-2 inline-flex min-h-[48px] items-center font-bold text-link underline">
              元の文書と並べて確かめる・直す
            </Link>
          )}
        </div>
      ) : videoUnavailable ? (
        <div className="card p-4 text-sm text-slate-500">
          <p className="font-bold text-heading">元動画は利用できません</p>
          <p className="mt-1">
            動画が削除されたか、再生できない状態です。各手順の図解と説明はそのままご覧いただけます。
          </p>
        </div>
      ) : (
        <div className="card p-4 text-sm text-slate-400">
          動画を読み込んでいます…
        </div>
      )}
    </div>
  );

  return (
    <div className="mx-auto max-w-6xl px-4 py-10">
      {/* スマホ（〜lg）：検索欄と「今の手順」を画面の上に固定 */}
      <div
        data-testid="mobile-sticky-bar"
        className="no-print sticky top-0 z-30 -mx-4 mb-4 border-b border-slate-200 bg-white/95 px-4 py-2 shadow-sm backdrop-blur lg:hidden"
      >
        <div className="flex items-center gap-2">
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="🔍 手順を探す（ﾃｰﾌﾟ／てーぷ でも可）"
            aria-label="手順を検索"
            className="min-h-[56px] min-w-0 flex-1 rounded-xl border-2 border-brand-ink bg-white px-3 text-base focus:border-brand-orange focus:outline-none"
          />
          {trimmedQuery ? (
            <button
              type="button"
              onClick={() => setQuery("")}
              className="min-h-[56px] shrink-0 rounded-xl bg-slate-100 px-4 text-sm font-bold text-brand-ink"
            >
              クリア
            </button>
          ) : (
            <VoiceSearchButton onText={setQuery} className="shrink-0" />
          )}
        </div>
        <p className="mt-1 truncate text-xs text-slate-600">
          <span className="font-bold text-brand-orange-ink">今の手順：</span>
          {activeStep ? (
            <>
              {activeStep.is_critical && <span className="text-safety">★</span>}
              {activeStep.step_no ? `${activeStep.step_no}. ` : ""}
              {activeStep.title}
              {activeStep.timestamp_sec != null && ` (${formatMmSs(activeStep.timestamp_sec)})`}
            </>
          ) : matchCount != null ? (
            `${matchCount} 件の手順が一致`
          ) : (
            "動画を再生すると、ここに今の手順が出ます"
          )}
        </p>
      </div>

      {/* エクスポートバー + 言語スイッチャ（上部）。スマホでは書き出しを折りたたむ */}
      <div className="no-print mb-6 flex flex-wrap items-center justify-between gap-3">
        <div className="hidden lg:block">
          <ExportBar manualId={manual.id} lang={lang} title={displayTitle} showEdit={!!manual.can_edit} />
        </div>
        <details data-testid="export-collapse" className="w-full rounded-md border border-slate-200 bg-white px-3 py-2 lg:hidden">
          <summary className="flex min-h-[48px] cursor-pointer items-center text-sm font-bold text-heading">
            📥 {manual.can_edit ? "書き出し・編集" : "書き出し"}（PDF・Markdown・HTML）
          </summary>
          <div className="mt-2">
            <ExportBar manualId={manual.id} lang={lang} title={displayTitle} showEdit={!!manual.can_edit} />
          </div>
        </details>
        <LanguageSwitcher
          value={lang}
          onChange={handleLangChange}
          loading={translating}
          notice={translateNotice}
        />
      </div>
      <div className="no-print -mt-3 mb-6 space-y-3">
        <ReadAloudBar lang={lang} ra={ra} texts={speechTexts} />
        <OfflineSaveButton manual={manual} />
      </div>
      {activeTranslation?.stale && (
        <div className="no-print mb-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800">
          ⚠ 日本語が変わったので、この言語は翻訳し直しが必要です（翻訳は第{activeTranslation.source_revision}版、今は第
          {activeTranslation.current_revision}版）。
          {manual.can_edit && (
            <button
              type="button"
              className="ml-2 inline-flex min-h-[48px] items-center font-bold underline"
              onClick={async () => {
                setTranslating(true);
                try {
                  const t = await getTranslation(manualId, lang, true);
                  setTranslations((prev) => ({ ...prev, [lang]: t }));
                } catch {
                  setTranslateNotice("翻訳し直しに失敗しました");
                } finally {
                  setTranslating(false);
                }
              }}
            >
              翻訳し直す
            </button>
          )}
        </div>
      )}

      {/* 表紙 */}
      <section className="card mb-6 p-6 sm:p-8">
        <p className="text-xs font-bold tracking-wide text-opbox-bar">
          完全図解作業マニュアル
        </p>
        <h1 className="mt-2 text-2xl font-black leading-tight text-heading sm:text-3xl">
          {displayTitle}
        </h1>
        {(manual.folder_site || manual.folder_process || (manual.tags ?? []).length > 0 || manual.worker_name || manual.status) && (
          <div className="mt-2 flex flex-wrap items-center gap-1 text-xs">
            {manual.status && (
              <span className="rounded bg-slate-100 px-2 py-0.5 font-bold text-slate-600">{manual.status_label}</span>
            )}
            {manual.source_kind === "document" && (
              <span className="rounded bg-brand-orange-soft px-2 py-0.5 font-bold text-brand-ink" data-testid="doc-badge">
                📄 文書から作成
              </span>
            )}
            {(manual.folder_site || manual.folder_process) && (
              <span className="text-slate-500">
                📁 {manual.folder_site || "未分類"}
                {manual.folder_process ? ` ／ ${manual.folder_process}` : ""}
              </span>
            )}
            {manual.worker_name && (
              <span className="rounded-full bg-amber-50 px-2 py-0.5 font-bold text-amber-700">👷 {manual.worker_name}</span>
            )}
            {(manual.tags ?? []).map((t) => (
              <span key={t} className="rounded-full bg-slate-100 px-2 py-0.5 text-slate-600">#{t}</span>
            ))}
          </div>
        )}
        <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-1 text-sm text-slate-600 sm:grid-cols-4">
          {manual.doc_number && (
            <div>
              <dt className="text-xs text-slate-400">文書番号</dt>
              <dd className="font-bold text-heading">{manual.doc_number}</dd>
            </div>
          )}
          <div>
            <dt className="text-xs text-slate-400">版</dt>
            <dd className="font-bold text-heading">{manual.version}</dd>
          </div>
          <div>
            <dt className="text-xs text-slate-400">作成日</dt>
            <dd className="font-bold text-heading">
              {formatDate(manual.created_at)}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-400">種別</dt>
            <dd className="font-bold text-heading">
              {manual.source_kind === "document" ? "文書から作成" : manual.manual_type === "screen" ? "画面録画" : "現場作業"}
            </dd>
          </div>
        </dl>
      </section>

      {/* 状態・フォルダ・版の記録（。旧版のサーバーでは出ない） */}
      {/* 共有ページ（ログインなし）では、状態・版の記録・フォルダの枠を出さない */}
      {me && (
        <ManualAdminPanel
          manual={manual}
          me={me}
          onChanged={reload}
          openGaps={gaps.filter((g) => !g.resolved).length}
        />
      )}

      <GapNotice manualId={manual.id} gaps={gaps} canEdit={!!me && !!manual.can_edit} onChange={setGaps} />

      {/* AI 免責 */}
      <div className="mb-6">
        <DisclaimerBox source={manual.source_kind === "document" ? "document" : "video"} />
      </div>

      {/* 共有 / QR */}
      <div className="mb-6">
        <SharePanel manualId={manual.id} />
        <a
          href={`/manuals/${manual.id}/qr`}
          target="_blank"
          rel="noopener noreferrer"
          className="no-print mt-2 inline-block text-sm text-opbox-bar underline"
        >
          🔖 手順別QRシート（ラミネート用・各QRが動画の該当時刻へジャンプ）
        </a>
      </div>

      {/* 現場 UX：検索 + 確認進捗（画面専用） */}
      <div className="no-print mb-8 space-y-4">
        {/* 検索（スマホは上の固定バーを使う） */}
        <div className="card hidden p-4 lg:block">
          <label
            htmlFor="step-search"
            className="text-sm font-bold text-heading"
          >
            🔍 手順を検索
          </label>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <input
              id="step-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="手順名・説明で絞り込み"
              className="input-lg min-w-0 flex-1"
            />
            <VoiceSearchButton onText={setQuery} className="shrink-0" />
            {trimmedQuery && (
              <button
                type="button"
                onClick={() => setQuery("")}
                className="btn-secondary"
              >
                クリア
              </button>
            )}
          </div>
          {matchCount != null && (
            <p className="mt-2 text-xs font-bold text-slate-500">
              {matchCount} 件の手順が一致しました
            </p>
          )}
        </div>

        {/* 確認進捗バー */}
        {totalSteps > 0 && (
          <div className="card p-4">
            <div className="flex items-center justify-between">
              <span className="text-sm font-bold text-heading">
                確認 {doneCount} / {totalSteps} 手順
              </span>
              <span className="text-sm font-bold text-emerald-600">
                {progressPct}%
              </span>
            </div>
            <div className="mt-2 h-3 w-full overflow-hidden rounded-full bg-slate-200">
              <div
                className="h-full rounded-full bg-emerald-500 transition-all"
                style={{ width: `${progressPct}%` }}
                role="progressbar"
                aria-valuenow={doneCount}
                aria-valuemin={0}
                aria-valuemax={totalSteps}
              />
            </div>
          </div>
        )}
      </div>

      {/* 二カラム：左 = sticky 動画 / 右 = 手順リスト（モバイルは縦積み） */}
      <div className="lg:grid lg:grid-cols-[minmax(0,420px)_minmax(0,1fr)] lg:gap-8">
        {/* 左：動画（モバイルは上部 sticky、デスクトップは sticky 列） */}
        <div className="no-print mb-6 lg:sticky lg:top-6 lg:z-10 lg:mb-0 lg:self-start">
          {PlayerRegion}
        </div>

        {/* 右：手順 */}
        <div className="space-y-10">
          {sortedSections.map(({ section, sectionIdx }) => {
            const isSafety =
              section.kind === "safety" || section.kind === "ng";
            const orderedSteps = [...section.steps].sort(
              (a, b) => a.order_idx - b.order_idx,
            );
            // 検索フィルタ適用後の手順。
            const visibleSteps = matchedStepIds
              ? orderedSteps.filter((s) => matchedStepIds.has(s.id))
              : orderedSteps;
            // 検索中でこのセクションにヒットが無ければセクションごと隠す
            // （ただし手順を持つセクションのみ。本文だけのセクションは常に表示）。
            if (
              matchedStepIds &&
              orderedSteps.length > 0 &&
              visibleSteps.length === 0
            ) {
              return null;
            }

            const tSection = activeTranslation?.sections?.[sectionIdx];
            const sectionTitle = tSection?.title ?? section.title;
            const sectionBody = tSection?.body_md ?? section.body_md;

            return (
              <section key={section.id}>
                <h2
                  className={`border-b-2 pb-2 text-xl font-black ${
                    isSafety
                      ? "border-safety text-safety"
                      : "border-slate-200 text-heading"
                  }`}
                >
                  {isSafety && "⚠ "}
                  {sectionTitle}
                </h2>

                {sectionBody && (
                  <MarkdownText
                    className="mt-3 text-sm text-slate-700"
                    text={sectionBody}
                  />
                )}

                {visibleSteps.length > 0 && (
                  <div className="mt-4 space-y-4">
                    {visibleSteps.map((step) => {
                      // 原文順での index（番号ラベルの安定性のため）。
                      const origIdx = orderedSteps.findIndex(
                        (s) => s.id === step.id,
                      );
                      const tStep = tSection?.steps?.[origIdx];
                      const override: StepTextOverride | undefined = tStep
                        ? {
                            title: tStep.title,
                            description_md: tStep.description_md,
                            op_box_md: tStep.op_box_md,
                            safety_warning: tStep.safety_warning,
                          }
                        : undefined;
                      return (
                        <div key={step.id} id={`step-${step.id}`} className="scroll-mt-28">
                          <StepPlayCard
                            step={step}
                            index={origIdx}
                            canPlay={canPlay}
                            active={activeStepId === step.id}
                            onPlay={(sec) => handlePlayStep(sec, step.id)}
                            done={!!doneSteps[step.id]}
                            onToggleDone={(next) => toggleDone(step.id, next)}
                            override={override}
                            canSpeak={!!ra.voice}
                            speaking={speakingStepId === step.id}
                            onSpeak={() => {
                              if (speakingStepId === step.id) ra.stop();
                              else {
                                const at = speechList.findIndex((x) => x.id === step.id);
                                ra.speak(speechTexts, Math.max(0, at));
                              }
                            }}
                          />
                          {manual.can_edit !== false && lang === "ja" && (
                            editingStepId === step.id ? (
                              <ChatEditPanel
                                manualId={manual.id}
                                step={step}
                                onApplied={reload}
                                onClose={() => setEditingStepId(null)}
                              />
                            ) : (
                              <div className="no-print mt-1 text-right">
                                <button
                                  type="button"
                                  onClick={() => setEditingStepId(step.id)}
                                  className="inline-flex min-h-[48px] items-center text-sm text-slate-600 underline hover:text-brand-orange-ink"
                                >
                                  ✏️ ここを直す（AI に頼む・手で直す）
                                </button>
                              </div>
                            )
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}

          {/* 作業時間・コスト分析 + AI時短提案（手順の後。データなしなら非表示） */}
          {analysis && !trimmedQuery && <WorkAnalysis analysis={analysis} />}

          {/* 理解度チェック（手順の後、用語集の前。questions が空なら描画されない） */}
          {quiz.length > 0 && !trimmedQuery && (
            <ComprehensionQuiz questions={quiz} />
          )}

          {/* 用語集 */}
          {displayGlossary.length > 0 && !trimmedQuery && (
            <section>
              <h2 className="border-b-2 border-slate-200 pb-2 text-xl font-black text-heading">
                用語集
              </h2>
              <table className="mt-4 w-full border-collapse text-sm">
                <thead>
                  <tr className="bg-slate-100 text-left">
                    <th className="w-1/3 border border-slate-200 px-3 py-2 font-bold text-heading">
                      用語
                    </th>
                    <th className="border border-slate-200 px-3 py-2 font-bold text-heading">
                      説明
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {displayGlossary.map((g) => (
                    <tr key={g.id} className="align-top">
                      <td className="border border-slate-200 px-3 py-2 font-bold text-heading">
                        {g.term}
                      </td>
                      <td className="border border-slate-200 px-3 py-2 text-slate-700">
                        {g.definition}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
        </div>
      </div>

      {/* フッターアクション */}
      <div className="no-print mt-10 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-6">
        <ExportBar manualId={manual.id} lang={lang} title={displayTitle} showEdit={!!manual.can_edit} />
        {me && (
          <Link href="/upload" className="text-sm text-link underline">
            別の動画でマニュアルを作る
          </Link>
        )}
      </div>
    </div>
  );
}
