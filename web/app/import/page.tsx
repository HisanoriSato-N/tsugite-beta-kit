"use client";

// 文書からマニュアルを作る。PDF・Word・Excel・PowerPoint を入れると、
// worker が 読み取り → 手順に分ける → 写真・図を手順に付ける → 仕上げ まで進める。
// できたら「元の文書と並べて確かめる」画面（/manuals/{id}/source）へ移る。

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { DOC_ACCEPT, cachedMe, importDocument, precheckDocument } from "@/lib/api";
import { OCR_MAX_PAGES } from "@/lib/docImport";
import type { Me } from "@/lib/types";
import { titleParam } from "@/lib/insightsText";
import { LOCAL_ME, LOCAL_MODE } from "@/lib/localMode";

const KINDS = [
  { ext: "PDF", icon: "📕", note: "文字のある PDF・スキャンした PDF（画像から文字を読み取ります）" },
  { ext: "Word", icon: "📘", note: ".docx（見出し・番号・表・写真）" },
  { ext: "Excel", icon: "📗", note: ".xlsx（表の行を手順に・貼った図）" },
  { ext: "PowerPoint", icon: "📙", note: ".pptx（スライドごと・写真・ノート）" },
];

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export default function ImportPage() {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [me, setMe] = useState<Me | null>(LOCAL_MODE ? (LOCAL_ME as Me) : null);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  // 「検索の記録」から来たときは、探された言葉を題名の初めの値にする
  useEffect(() => {
    const t = titleParam(window.location.search);
    if (t) setTitle(t);
  }, []);
  const [folderSite, setFolderSite] = useState("");
  const [folderProcess, setFolderProcess] = useState("");
  const [tags, setTags] = useState("");
  // 画像だけのページ（スキャン・写真）も文字を読み取る（費用0円の OCR。既定は読む）
  const [ocr, setOcr] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);

  useEffect(() => {
    setMe(cachedMe<Me>());
    const on = () => setMe(cachedMe<Me>());
    window.addEventListener("logimanual:auth", on);
    return () => window.removeEventListener("logimanual:auth", on);
  }, []);

  const pick = (f: File | null | undefined) => {
    if (!f) return;
    const problem = precheckDocument(f);
    setError(problem);
    setFile(problem ? null : f);
    if (!problem && !title) setTitle(f.name.replace(/\.[^.]+$/, ""));
  };

  const start = async () => {
    if (!file || busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await importDocument(file, {
        title,
        folder_site: folderSite,
        folder_process: folderProcess,
        tags,
      }, { ocr });
      router.push(`/jobs/${r.job_id}?doc=1`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "文書を送れませんでした");
      setBusy(false);
    }
  };

  const canMake = me && ["admin", "editor", "reviewer"].includes(me.role);

  return (
    <div className="mx-auto max-w-3xl px-4 py-8">
      <p className="text-xs font-bold tracking-wide text-brand-orange">文書から作成</p>
      <h1 className="mt-1 text-2xl font-black text-heading">今ある手順書から、図つきマニュアルを作る</h1>
      <p className="mt-2 text-sm leading-relaxed text-slate-600">
        紙や Excel で作ってきた手順書を入れると、AI が手順に分け、写真・図をその手順に付けます。
        できたら元のページと並べて確かめ、直してから公開します。動画はあとから撮って、手順に結び付けられます。
      </p>

      <ol className="mt-4 grid grid-cols-2 gap-2 text-center text-xs font-bold text-brand-ink sm:grid-cols-5" aria-label="流れ">
        {["① 入れる", "② 手順に分ける", "③ 図を付ける", "④ 並べて確かめる", "⑤ 公開"].map((s) => (
          <li key={s} className="rounded-lg bg-brand-orange-soft px-2 py-2">
            {s}
          </li>
        ))}
      </ol>

      {!me && (
        <div className="mt-6 rounded-xl border-2 border-brand-orange bg-brand-orange-soft p-4 text-sm">
          <p className="font-bold text-brand-ink">ログインすると使えます</p>
          <p className="mt-1 text-slate-600">作ったマニュアルは、あなたの会社の中だけに置かれます。</p>
          <Link href="/login" className="btn-primary mt-3 no-underline">
            ログインする
          </Link>
        </div>
      )}
      {me && !canMake && (
        <p className="mt-6 rounded-xl bg-slate-100 p-4 text-sm text-slate-600">
          文書から作れるのは「作る人」「確かめる人」「管理者」です。会社の管理者に役割を変えてもらってください。
        </p>
      )}

      {canMake && (
        <div className="mt-6 card p-5 sm:p-6">
          <div
            role="button"
            tabIndex={0}
            aria-label="文書を選ぶ"
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && inputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              pick(e.dataTransfer.files?.[0]);
            }}
            className={`flex min-h-[160px] cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed p-6 text-center ${
              dragOver ? "border-brand-orange bg-brand-orange-soft" : "border-slate-300 bg-slate-50 hover:border-brand-orange"
            }`}
            data-testid="doc-drop"
          >
            {file ? (
              <>
                <p className="text-3xl">📄</p>
                <p className="mt-2 font-bold text-heading">{file.name}</p>
                <p className="text-xs text-slate-500">{formatBytes(file.size)}・押すと選び直せます</p>
              </>
            ) : (
              <>
                <p className="text-3xl">📥</p>
                <p className="mt-2 font-bold text-heading">ここに文書を置く／押して選ぶ</p>
                <p className="mt-1 text-xs text-slate-500">PDF・Word・Excel・PowerPoint（30MB・100ページまで）</p>
              </>
            )}
            <input
              ref={inputRef}
              type="file"
              accept={DOC_ACCEPT}
              className="hidden"
              onChange={(e) => pick(e.target.files?.[0])}
            />
          </div>

          <ul className="mt-3 grid grid-cols-1 gap-1 text-xs text-slate-500 sm:grid-cols-2">
            {KINDS.map((k) => (
              <li key={k.ext}>
                {k.icon} <span className="font-bold text-heading">{k.ext}</span>：{k.note}
              </li>
            ))}
          </ul>

          {error && (
            <p className="mt-4 rounded-lg bg-red-50 p-3 text-sm font-bold text-safety" role="alert" data-testid="doc-error">
              {error}
            </p>
          )}

          <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block text-sm font-bold text-heading sm:col-span-2">
              題名
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                maxLength={200}
                placeholder="空なら文書の題名を使います"
                className="input-lg mt-1 w-full font-normal"
              />
            </label>
            <label className="block text-sm font-bold text-heading">
              📁 現場
              <input
                value={folderSite}
                onChange={(e) => setFolderSite(e.target.value)}
                maxLength={80}
                placeholder="例：第1倉庫"
                className="input-lg mt-1 w-full font-normal"
              />
            </label>
            <label className="block text-sm font-bold text-heading">
              └ 工程
              <input
                value={folderProcess}
                onChange={(e) => setFolderProcess(e.target.value)}
                maxLength={80}
                placeholder="例：出荷"
                className="input-lg mt-1 w-full font-normal"
              />
            </label>
            <label className="block text-sm font-bold text-heading sm:col-span-2">
              タグ（「、」で区切る）
              <input
                value={tags}
                onChange={(e) => setTags(e.target.value)}
                placeholder="例：点検、新人向け"
                className="input-lg mt-1 w-full font-normal"
              />
            </label>
          </div>

          <label className="mt-4 flex min-h-[48px] cursor-pointer items-start gap-2 rounded-lg bg-slate-50 p-3 text-sm" data-testid="ocr-option">
            <input
              type="checkbox"
              checked={ocr}
              onChange={(e) => setOcr(e.target.checked)}
              className="mt-1 h-5 w-5 accent-brand-orange"
            />
            <span>
              <span className="font-bold text-heading">スキャンした PDF（画像だけのページ）も文字を読み取る</span>
              <span className="block text-xs text-slate-500">
                画像から読み取った手順は、読み違いが無いか確かめられるよう、すべて「要確認」になります。
                画像だけのページは {OCR_MAX_PAGES} ページまでです。
              </span>
            </span>
          </label>

          <button
            type="button"
            className="btn-primary mt-6 w-full sm:w-auto"
            disabled={!file || busy}
            onClick={start}
            data-testid="doc-start"
          >
            {busy ? "送っています…" : "📄 この文書からマニュアルを作る"}
          </button>
          <p className="mt-2 text-xs text-slate-500">
            できたマニュアルは「下書き」から始まります。元のページと並べて確かめてから公開してください。
          </p>
        </div>
      )}

      <p className="mt-6 text-center text-sm">
        <Link href="/upload" className="text-link underline">
          🎥 動画から作る場合はこちら
        </Link>
      </p>
    </div>
  );
}
