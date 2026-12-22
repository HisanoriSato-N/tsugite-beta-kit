"use client";

import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";

interface MarkdownTextProps {
  /** Markdownテキスト（body_md / description_md / op_box_md 等）。 */
  text: string;
  className?: string;
}

/**
 * *_md フィールド用のMarkdownレンダラ。
 * - GFM対応（テーブル・チェックボックス）+ 単一改行を<br>扱い（remark-breaks）
 * - 生HTMLはreact-markdownの既定どおり描画しない（インジェクション安全）
 * - LLMが本文中に入れる ###見出し は本文内の小見出しとして控えめに描画
 */
export default function MarkdownText({ text, className }: MarkdownTextProps) {
  return (
    <div className={className}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkBreaks]}
        components={{
          p: ({ children }: { children?: ReactNode }) => (
            <p className="my-1.5 leading-relaxed">{children}</p>
          ),
          strong: ({ children }: { children?: ReactNode }) => (
            <strong className="font-bold text-heading">{children}</strong>
          ),
          ul: ({ children }: { children?: ReactNode }) => (
            <ul className="my-1.5 list-disc space-y-1 pl-5">{children}</ul>
          ),
          ol: ({ children }: { children?: ReactNode }) => (
            <ol className="my-1.5 list-decimal space-y-1 pl-5">{children}</ol>
          ),
          li: ({ children }: { children?: ReactNode }) => (
            <li className="leading-relaxed">{children}</li>
          ),
          h1: ({ children }: { children?: ReactNode }) => (
            <p className="mt-3 mb-1 font-bold text-heading">{children}</p>
          ),
          h2: ({ children }: { children?: ReactNode }) => (
            <p className="mt-3 mb-1 font-bold text-heading">{children}</p>
          ),
          h3: ({ children }: { children?: ReactNode }) => (
            <p className="mt-3 mb-1 font-bold text-heading">{children}</p>
          ),
          h4: ({ children }: { children?: ReactNode }) => (
            <p className="mt-2 mb-1 font-bold text-heading">{children}</p>
          ),
          table: ({ children }: { children?: ReactNode }) => (
            <div className="my-2 overflow-x-auto">
              <table className="w-full border-collapse text-sm">{children}</table>
            </div>
          ),
          th: ({ children }: { children?: ReactNode }) => (
            <th className="border border-slate-200 bg-slate-100 px-3 py-2 text-left font-bold text-heading">
              {children}
            </th>
          ),
          td: ({ children }: { children?: ReactNode }) => (
            <td className="border border-slate-200 px-3 py-2 align-top">
              {children}
            </td>
          ),
          blockquote: ({ children }: { children?: ReactNode }) => (
            <blockquote className="my-2 border-l-4 border-slate-300 pl-3 text-slate-600">
              {children}
            </blockquote>
          ),
          a: ({ children, href }: { children?: ReactNode; href?: string }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-blue-700 underline"
            >
              {children}
            </a>
          ),
          input: (props: { checked?: boolean; type?: string }) =>
            props.type === "checkbox" ? (
              <input
                type="checkbox"
                checked={!!props.checked}
                readOnly
                className="mr-1.5 align-middle"
              />
            ) : null,
          code: ({ children }: { children?: ReactNode }) => (
            <code className="rounded bg-slate-100 px-1 py-0.5 text-[0.9em]">
              {children}
            </code>
          ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
