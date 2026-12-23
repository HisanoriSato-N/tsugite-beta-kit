"use client";

// トップの検索欄（案5）。JavaScript が無くても /manuals?q= へ送れる普通のフォーム。
// 電波の弱い現場でも、送るのは検索語だけ。声で入れたら、そのまま一覧へ進む。
import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import VoiceSearchButton from "@/components/VoiceSearchButton";

export default function TopSearch() {
  const router = useRouter();
  const [q, setQ] = useState("");
  const formRef = useRef<HTMLFormElement>(null);
  return (
    <form ref={formRef} action="/manuals" method="get" role="search" className="mt-6 flex gap-2">
      <label htmlFor="top-search" className="sr-only">
        マニュアルを探す
      </label>
      <div className="flex min-w-0 flex-1 overflow-hidden rounded-xl border-[3px] border-brand-ink bg-white">
        <input
          id="top-search"
          name="q"
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="例：テープの貼り方"
          className="min-h-[56px] min-w-0 flex-1 border-0 px-4 text-base text-brand-ink focus:outline-none"
        />
        <button type="submit" aria-label="探す" className="min-h-[56px] w-16 shrink-0 bg-brand-ink text-xl text-white">
          🔍
        </button>
      </div>
      <VoiceSearchButton
        onText={(text) => {
          setQ(text);
          router.push(`/manuals?q=${encodeURIComponent(text)}`);
        }}
      />
    </form>
  );
}
