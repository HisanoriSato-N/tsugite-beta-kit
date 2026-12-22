import AnnotatedImage from "./AnnotatedImage";
import MarkdownText from "./MarkdownText";
import type { Step } from "@/lib/types";

interface StepCardProps {
  step: Step;
  /** セクション内通番（表示補助）。 */
  index: number;
}

/** YouTube URL に再生開始秒(t)を付与する。 */
function withTimestamp(url: string, sec?: number | null): string {
  if (sec == null || sec <= 0) return url;
  const t = Math.floor(sec);
  try {
    const u = new URL(url);
    u.searchParams.set("t", `${t}s`);
    return u.toString();
  } catch {
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}t=${t}s`;
  }
}

export default function StepCard({ step, index }: StepCardProps) {
  const frame = step.frames[0];
  const stepLabel = step.step_no ?? String(index + 1);

  return (
    <article className="card p-4 sm:p-5">
      <header className="mb-3 flex items-start gap-3">
        <span className="flex h-8 min-w-8 shrink-0 items-center justify-center rounded-md bg-opbox-bar px-2 text-sm font-black text-white">
          {stepLabel}
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-base font-bold text-heading sm:text-lg">
            {step.title}
          </h3>
          {step.is_critical && (
            <span className="critical-badge">★急所★</span>
          )}
        </div>
      </header>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {frame && (
          <div>
            <AnnotatedImage frame={frame} alt={step.title} />
          </div>
        )}

        <div className="space-y-3">
          {step.description_md && (
            <MarkdownText
              className="text-sm text-slate-700"
              text={step.description_md}
            />
          )}

          {step.op_box_md && (
            <div className="op-box">
              <p className="mb-1 font-bold text-opbox-bar">操作</p>
              <MarkdownText className="text-slate-700" text={step.op_box_md} />
            </div>
          )}

          {step.safety_warning && (
            <div className="danger-box">
              <p className="mb-1 font-bold">⚠ 安全上の注意</p>
              <p className="whitespace-pre-wrap">{step.safety_warning}</p>
            </div>
          )}

          {step.youtube_url && (
            <a
              href={withTimestamp(step.youtube_url, step.timestamp_sec)}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-sm font-bold no-underline hover:underline"
            >
              🎬 動画で確認する
              {step.timestamp_sec != null && step.timestamp_sec > 0 && (
                <span className="text-xs text-slate-400">
                  （{Math.floor(step.timestamp_sec / 60)}:
                  {String(Math.floor(step.timestamp_sec % 60)).padStart(2, "0")}）
                </span>
              )}
            </a>
          )}
        </div>
      </div>
    </article>
  );
}
