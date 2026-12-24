"use client";

import type { JobStatus } from "@/lib/types";

/** 表示する処理ステージ（queued / done / failed は内部状態として扱う）。 */
const VIDEO_STAGES: { key: JobStatus; label: string }[] = [
  { key: "extracting", label: "抽出" },
  { key: "transcribing", label: "文字起こし" },
  { key: "structuring", label: "構成" },
  { key: "annotating", label: "注釈" },
  { key: "verifying", label: "検証" },
  { key: "rendering", label: "生成" },
];

/** 文書（PDF・Word・Excel・PowerPoint）から作るときの段。文字起こし・検証は無い。 */
const DOC_STAGES: { key: JobStatus; label: string }[] = [
  { key: "extracting", label: "読み取り" },
  { key: "structuring", label: "手順に分ける" },
  { key: "annotating", label: "図を付ける" },
  { key: "rendering", label: "仕上げ" },
];

const ORDER: JobStatus[] = [
  "queued",
  "extracting",
  "transcribing",
  "structuring",
  "annotating",
  "verifying",
  "rendering",
  "done",
];

function rank(status: JobStatus): number {
  const i = ORDER.indexOf(status);
  return i < 0 ? 0 : i;
}

/** 失敗時の停止ステージを progress_pct から推定する（worker は各ステージ開始時に
 *  pct をコミットするので、失敗時の pct は停止ステージを一意に示す）。 */
function stageFromPct(pct: number, kind: "video" | "document" = "video"): JobStatus {
  if (kind === "document") {
    if (pct >= 90) return "rendering";
    if (pct >= 65) return "annotating";
    if (pct >= 45) return "structuring";
    return "extracting";
  }
  if (pct >= 90) return "rendering";
  if (pct >= 80) return "verifying";
  if (pct >= 60) return "annotating";
  if (pct >= 45) return "structuring";
  if (pct >= 30) return "transcribing";
  return "extracting";
}

interface StageStepperProps {
  status: JobStatus;
  /** 失敗時の進捗（%）。停止ステージの赤マーク表示に使う。 */
  progressPct?: number;
  /** 文書から作るときは段の名前と数が変わる */
  kind?: "video" | "document";
}

export default function StageStepper({ status, progressPct = 0, kind = "video" }: StageStepperProps) {
  const STAGES = kind === "document" ? DOC_STAGES : VIDEO_STAGES;
  const failed = status === "failed";
  // 失敗時は status が "failed" で停止ステージ情報を持たないため pct から推定。
  const failedRank = failed ? rank(stageFromPct(progressPct, kind)) : -1;
  const current = failed ? failedRank : rank(status);

  return (
    <ol className="flex flex-col gap-2 sm:flex-row sm:items-start sm:gap-0">
      {STAGES.map((stage, idx) => {
        const stageRank = rank(stage.key);
        const isFailedHere = failed && failedRank === stageRank;
        const isDone =
          status === "done" ||
          (!failed && current > stageRank) ||
          (failed && stageRank < failedRank);
        const isActive = !failed && status === stage.key;

        let circle = "bg-slate-200 text-slate-500";
        let mark: string = String(idx + 1);
        if (isDone) {
          circle = "bg-opbox-bar text-white";
          mark = "✓";
        } else if (isActive) {
          circle = "bg-opbox-bar text-white animate-pulse";
        } else if (isFailedHere) {
          circle = "bg-safety text-white";
          mark = "!";
        }

        return (
          <li
            key={stage.key}
            className="flex flex-1 items-center gap-3 sm:flex-col sm:items-center sm:gap-2 sm:text-center"
          >
            <div className="flex w-full items-center sm:flex-col">
              <span
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-bold ${circle}`}
              >
                {mark}
              </span>
              {idx < STAGES.length - 1 && (
                <span
                  className={`mx-2 h-0.5 flex-1 sm:mx-0 sm:mt-2 sm:h-0.5 sm:w-full ${
                    isDone ? "bg-opbox-bar" : "bg-slate-200"
                  }`}
                />
              )}
            </div>
            <span
              className={`text-sm font-bold ${
                isActive
                  ? "text-opbox-bar"
                  : isDone
                    ? "text-heading"
                    : "text-slate-400"
              }`}
            >
              {stage.label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
