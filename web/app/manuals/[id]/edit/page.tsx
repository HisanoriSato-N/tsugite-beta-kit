"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { getManual, patchStep } from "@/lib/api";
import type { Manual, Step } from "@/lib/types";

interface EditableStep extends Step {
  _sectionId: string;
  _sectionTitle: string;
  _dirty: boolean;
}

export default function ManualEditPage({
  params,
}: {
  params: { id: string };
}) {
  const manualId = params.id;
  const [manual, setManual] = useState<Manual | null>(null);
  const [steps, setSteps] = useState<EditableStep[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const m = await getManual(manualId);
        if (cancelled) return;
        setManual(m);
        const flat: EditableStep[] = [];
        [...m.sections]
          .sort((a, b) => a.order_idx - b.order_idx)
          .forEach((s) => {
            [...s.steps]
              .sort((a, b) => a.order_idx - b.order_idx)
              .forEach((step) =>
                flat.push({
                  ...step,
                  _sectionId: s.id,
                  _sectionTitle: s.title,
                  _dirty: false,
                }),
              );
          });
        setSteps(flat);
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
  }, [manualId]);

  const dirtyCount = useMemo(
    () => steps.filter((s) => s._dirty).length,
    [steps],
  );

  const update = (id: string, patch: Partial<EditableStep>) => {
    setSteps((prev) =>
      prev.map((s) => (s.id === id ? { ...s, ...patch, _dirty: true } : s)),
    );
  };

  // ステップの並び替え（同一フラットリスト内で上下移動）。order_idx を入れ替える。
  const move = (id: string, dir: -1 | 1) => {
    setSteps((prev) => {
      const idx = prev.findIndex((s) => s.id === id);
      const target = idx + dir;
      if (idx < 0 || target < 0 || target >= prev.length) return prev;
      const next = [...prev];
      const a = next[idx];
      const b = next[target];
      // order_idx を交換し、両方を dirty に。
      const aOrder = a.order_idx;
      next[idx] = { ...b, order_idx: aOrder, _dirty: true };
      next[target] = { ...a, order_idx: b.order_idx, _dirty: true };
      // 配列上の表示順も入れ替える。
      [next[idx], next[target]] = [next[target], next[idx]];
      return next;
    });
  };

  const saveOne = async (step: EditableStep) => {
    setSavingId(step.id);
    setError(null);
    try {
      await patchStep(manualId, step.id, {
        title: step.title,
        description_md: step.description_md ?? null,
        is_critical: step.is_critical,
        order_idx: step.order_idx,
      });
      setSteps((prev) =>
        prev.map((s) => (s.id === step.id ? { ...s, _dirty: false } : s)),
      );
      setSavedNote(`「${step.title}」を保存しました`);
      setTimeout(() => setSavedNote(null), 2500);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存に失敗しました");
    } finally {
      setSavingId(null);
    }
  };

  const saveAll = async () => {
    const dirty = steps.filter((s) => s._dirty);
    for (const s of dirty) {
      // 直列保存（順序入れ替えの整合性を保つため）。
      // eslint-disable-next-line no-await-in-loop
      await saveOne(s);
    }
  };

  if (error && !manual) {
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
        読み込み中…
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl px-4 py-10">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-black text-heading">マニュアルを編集</h1>
          <p className="mt-1 text-sm text-slate-500">{manual.title}</p>
        </div>
        <div className="flex items-center gap-3">
          <Link
            href={`/manuals/${manualId}`}
            className="btn-secondary !py-2 no-underline"
          >
            プレビューに戻る
          </Link>
          <button
            type="button"
            className="btn-primary !py-2"
            disabled={dirtyCount === 0 || savingId !== null}
            onClick={saveAll}
          >
            すべて保存{dirtyCount > 0 ? `（${dirtyCount}件）` : ""}
          </button>
        </div>
      </div>

      {savedNote && (
        <div className="mb-4 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2 text-sm text-emerald-700">
          ✓ {savedNote}
        </div>
      )}
      {error && (
        <div className="danger-box mb-4">
          <p className="font-bold">エラー</p>
          <p className="mt-1">{error}</p>
        </div>
      )}

      <div className="space-y-4">
        {steps.map((step, i) => {
          const prevSectionId = i > 0 ? steps[i - 1]._sectionId : null;
          const showSection = step._sectionId !== prevSectionId;
          return (
            <div key={step.id}>
              {showSection && (
                <h2 className="mb-2 mt-6 text-sm font-bold text-opbox-bar">
                  ▾ {step._sectionTitle}
                </h2>
              )}
              <div
                className={`card p-4 ${
                  step._dirty ? "ring-2 ring-opbox-bar/40" : ""
                }`}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2">
                    <span className="flex h-7 min-w-7 items-center justify-center rounded bg-slate-100 px-1.5 text-xs font-bold text-slate-500">
                      {step.step_no ?? i + 1}
                    </span>
                    <label className="flex items-center gap-1.5 text-sm font-bold text-heading">
                      <input
                        type="checkbox"
                        checked={step.is_critical}
                        onChange={(e) =>
                          update(step.id, { is_critical: e.target.checked })
                        }
                      />
                      <span
                        className={
                          step.is_critical ? "text-safety" : "text-slate-500"
                        }
                      >
                        ★急所★
                      </span>
                    </label>
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      aria-label="上へ"
                      className="rounded border border-slate-200 px-2 py-1 text-xs hover:bg-slate-50 disabled:opacity-40"
                      disabled={i === 0}
                      onClick={() => move(step.id, -1)}
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      aria-label="下へ"
                      className="rounded border border-slate-200 px-2 py-1 text-xs hover:bg-slate-50 disabled:opacity-40"
                      disabled={i === steps.length - 1}
                      onClick={() => move(step.id, 1)}
                    >
                      ↓
                    </button>
                  </div>
                </div>

                <div className="mt-3 space-y-2">
                  <label className="block text-xs font-bold text-slate-500">
                    手順タイトル
                  </label>
                  <input
                    type="text"
                    value={step.title}
                    onChange={(e) => update(step.id, { title: e.target.value })}
                    className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-opbox-bar focus:outline-none focus:ring-1 focus:ring-opbox-bar"
                  />

                  <label className="block text-xs font-bold text-slate-500">
                    説明（Markdown）
                  </label>
                  <textarea
                    value={step.description_md ?? ""}
                    onChange={(e) =>
                      update(step.id, { description_md: e.target.value })
                    }
                    rows={4}
                    className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm leading-relaxed focus:border-opbox-bar focus:outline-none focus:ring-1 focus:ring-opbox-bar"
                  />
                </div>

                <div className="mt-3 flex items-center justify-end gap-3">
                  {step._dirty && (
                    <span className="text-xs text-amber-600">未保存の変更</span>
                  )}
                  <button
                    type="button"
                    className="btn-secondary !py-1.5 !text-xs"
                    disabled={!step._dirty || savingId !== null}
                    onClick={() => saveOne(step)}
                  >
                    {savingId === step.id ? "保存中…" : "この手順を保存"}
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
