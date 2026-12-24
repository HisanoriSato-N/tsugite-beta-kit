"use client";

import type { TranslationLang } from "@/lib/types";
import { LANGS, langOptionLabel } from "@/lib/languages";

// 日本語＋20言語（lib/languages.ts）。選んだときだけ、その言語を1回だけ訳して保存する。
export const LANG_OPTIONS: { code: TranslationLang; label: string }[] = LANGS.map((l) => ({
  code: l.code,
  label: langOptionLabel(l),
}));

interface LanguageSwitcherProps {
  value: TranslationLang;
  onChange: (lang: TranslationLang) => void;
  /** 翻訳取得中はセレクトを無効化。 */
  loading?: boolean;
  /** 翻訳が利用できなかった旨のインライン通知。 */
  notice?: string | null;
}

/**
 * コンパクトな多言語セレクタ。
 * ja は原文表示。それ以外を選ぶと翻訳テキストへ差し替える（呼び出し側で取得）。
 * 画面専用（no-print）。タップ領域 44px 以上。
 */
export default function LanguageSwitcher({
  value,
  onChange,
  loading = false,
  notice,
}: LanguageSwitcherProps) {
  return (
    <div className="no-print flex flex-wrap items-center gap-2">
      <label
        htmlFor="lang-select"
        className="inline-flex items-center gap-1 text-sm font-bold text-heading"
      >
        🌐 言語
      </label>
      <select
        id="lang-select"
        value={value}
        disabled={loading}
        onChange={(e) => onChange(e.target.value as TranslationLang)}
        className="min-h-[56px] rounded-xl border-2 border-brand-ink bg-white px-3 py-2 text-base font-bold text-heading shadow-sm transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
      >
        {LANG_OPTIONS.map((o) => (
          <option key={o.code} value={o.code}>
            {o.label}
          </option>
        ))}
      </select>
      {loading && (
        <span className="text-xs text-slate-400">翻訳を取得しています…</span>
      )}
      {notice && (
        <span className="text-xs font-bold text-safety">{notice}</span>
      )}
    </div>
  );
}
