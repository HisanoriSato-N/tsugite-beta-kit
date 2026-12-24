"use client";

// マニュアルの管理パネル：状態（下書き → 確認済み → 公開）・フォルダとタグ・版の記録と元に戻す。
// 旧版のサーバー（status が無い）では出さない。

import { useCallback, useEffect, useState } from "react";
import {
  changeManualStatus,
  listRevisions,
  patchManualMeta,
  restoreRevision,
} from "@/lib/api";
import type { Manual, ManualStatus, Me, Revision } from "@/lib/types";
import { jstDateTime } from "@/lib/datetime";

const NEXT: Record<ManualStatus, { to: ManualStatus; label: string; roles: Me["role"][] }[]> = {
  draft: [{ to: "reviewed", label: "✅ 確認済みにする", roles: ["admin", "reviewer"] }],
  reviewed: [
    { to: "published", label: "🌐 公開する（共有URLで誰でも見られる）", roles: ["admin", "reviewer"] },
    { to: "draft", label: "下書きに戻す", roles: ["admin", "reviewer", "editor"] },
  ],
  published: [{ to: "draft", label: "公開をやめて下書きに戻す", roles: ["admin", "reviewer", "editor"] }],
};

export default function ManualAdminPanel({
  manual,
  me,
  onChanged,
  openGaps = 0,
}: {
  manual: Manual;
  me: Me | null;
  onChanged: () => void;
  /** まだ確認していない「抜けているかもしれない工程」の数 */
  openGaps?: number;
}) {
  const [revs, setRevs] = useState<Revision[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [site, setSite] = useState(manual.folder_site ?? "");
  const [proc, setProc] = useState(manual.folder_process ?? "");
  const [worker, setWorker] = useState(manual.worker_name ?? "");
  const [tags, setTags] = useState((manual.tags ?? []).join("、"));

  useEffect(() => {
    setSite(manual.folder_site ?? "");
    setProc(manual.folder_process ?? "");
    setWorker(manual.worker_name ?? "");
    setTags((manual.tags ?? []).join("、"));
  }, [manual.folder_site, manual.folder_process, manual.worker_name, manual.tags]);

  const loadRevs = useCallback(() => {
    listRevisions(manual.id).then(setRevs).catch(() => setRevs([]));
  }, [manual.id]);

  useEffect(() => {
    loadRevs();
  }, [loadRevs, manual.revision]);

  async function run(fn: () => Promise<unknown>, done: string) {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
      setMsg(done);
      onChanged();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "うまくいきませんでした");
    } finally {
      setBusy(false);
    }
  }

  if (manual.status === undefined) return null; // 旧版のサーバー
  const status = manual.status;
  const canStatus = !!me && manual.has_tenant;
  const actions = (NEXT[status] ?? []).filter((a) => me && a.roles.includes(me.role));

  return (
    <details className="no-print card mb-6 p-4 text-sm" data-testid="manual-admin">
      <summary className="cursor-pointer font-bold text-heading">
        🗂 状態・フォルダ・版の記録
        <span className="ml-2 text-xs font-normal text-slate-500">
          {manual.status_label}・{manual.version}
          {manual.reviewed_revision && manual.revision && manual.reviewed_revision < manual.revision
            ? "・確認後に変更あり"
            : ""}
        </span>
      </summary>

      <div className="mt-4 grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section>
          <h3 className="text-xs font-bold text-slate-400">状態（下書き → 確認済み → 公開）</h3>
          <ol className="mt-2 flex items-center gap-2 text-xs">
            {(["draft", "reviewed", "published"] as ManualStatus[]).map((s, i) => (
              <li key={s} className="flex items-center gap-2">
                {i > 0 && <span className="text-slate-300">→</span>}
                <span
                  className={`rounded-full px-2 py-0.5 font-bold ${s === status ? "bg-opbox-bar text-white" : "bg-slate-100 text-slate-500"}`}
                >
                  {{ draft: "下書き", reviewed: "確認済み", published: "公開" }[s]}
                </span>
              </li>
            ))}
          </ol>
          {canStatus ? (
            <div className="mt-3 flex flex-wrap gap-2">
              {actions.map((a) => (
                <button
                  key={a.to}
                  type="button"
                  disabled={busy}
                  className={a.to === "draft" ? "btn-secondary" : "btn-primary"}
                  onClick={() => {
                    if (
                      a.to !== "draft" &&
                      openGaps > 0 &&
                      !window.confirm(
                        `抜けているかもしれない工程が${openGaps}件、まだ確認されていません。このまま「${a.to === "published" ? "公開" : "確認済み"}」にしますか？`,
                      )
                    ) {
                      return;
                    }
                    run(() => changeManualStatus(manual.id, a.to), "状態を変えました");
                  }}
                >
                  {a.label}
                </button>
              ))}
              {actions.length === 0 && <p className="text-xs text-slate-500">この役割では状態を変えられません。</p>}
            </div>
          ) : (
            <p className="mt-2 text-xs text-slate-500">
              {manual.has_tenant
                ? "状態を変えるにはログインしてください。"
                : "導入前からある共有中のマニュアルです（公開のまま。会社に引き取ると状態を管理できます）。"}
            </p>
          )}

          {manual.can_edit && (
            <form
              className="mt-5 grid grid-cols-2 gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                run(
                  () =>
                    patchManualMeta(manual.id, {
                      folder_site: site.trim() || null,
                      folder_process: proc.trim() || null,
                      worker_name: worker.trim() || null,
                      tags: tags.split(/[,、，\n]/).map((t) => t.trim()).filter(Boolean),
                    }),
                  "フォルダ・タグを保存しました",
                );
              }}
            >
              <h3 className="col-span-2 text-xs font-bold text-slate-400">フォルダ・タグ・作業者</h3>
              <input value={site} onChange={(e) => setSite(e.target.value)} placeholder="現場（拠点・ライン）"
                className="rounded border border-slate-300 px-2 py-1.5" />
              <input value={proc} onChange={(e) => setProc(e.target.value)} placeholder="工程"
                className="rounded border border-slate-300 px-2 py-1.5" />
              <input value={worker} onChange={(e) => setWorker(e.target.value)} placeholder="作業者（ベテラン名）"
                className="rounded border border-slate-300 px-2 py-1.5" />
              <input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="タグ（読点区切り）"
                className="rounded border border-slate-300 px-2 py-1.5" />
              <button type="submit" disabled={busy} className="btn-secondary col-span-2">
                保存（版が1つ上がります）
              </button>
            </form>
          )}
        </section>

        <section>
          <h3 className="text-xs font-bold text-slate-400">版の記録（誰が・いつ・何を直したか）</h3>
          {revs === null ? (
            <p className="mt-2 text-xs text-slate-400">読み込んでいます…</p>
          ) : revs.length === 0 ? (
            <p className="mt-2 text-xs text-slate-500">まだ直した記録はありません（第{manual.revision ?? 1}版）。</p>
          ) : (
            <ul className="mt-2 max-h-64 space-y-1 overflow-y-auto">
              <li className="text-xs font-bold text-heading">第{manual.revision}版（今）</li>
              {revs.map((r, i) => (
                <li key={`${r.revision}-${i}`} className="flex items-start justify-between gap-2 border-t border-slate-100 pt-1 text-xs">
                  <span>
                    <b>第{r.revision}版</b>
                    <span className="text-slate-400"> {jstDateTime(r.created_at)} {r.author_name ?? ""}</span>
                    <br />
                    <span className="text-slate-600">→ {r.note}</span>
                  </span>
                  {manual.can_edit && (
                    <button
                      type="button"
                      disabled={busy}
                      className="shrink-0 text-link underline"
                      onClick={() => {
                        if (window.confirm(`第${r.revision}版の中身に戻しますか？（戻したことも記録に残ります）`)) {
                          run(() => restoreRevision(manual.id, r.revision), `第${r.revision}版の中身に戻しました`);
                        }
                      }}
                    >
                      この版に戻す
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      {msg && <p className="mt-3 text-xs font-bold text-opbox-bar">{msg}</p>}
    </details>
  );
}
