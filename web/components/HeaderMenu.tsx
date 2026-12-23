"use client";

// ヘッダーの「物流改善」メニュー。<details> なので JS なしでも開閉できる。
// ルートレイアウトは画面を移っても作り直されないため、項目を押したとき・ページが変わったとき・
// メニューの外を押したときに閉じる（TP-BH16-01。開いたまま新しいページに重ならないように）。

import { useEffect, useRef } from "react";
import { usePathname } from "next/navigation";

export default function HeaderMenu({
  label,
  children,
}: {
  label: React.ReactNode;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDetailsElement>(null);
  const pathname = usePathname();

  // ページが変わったら閉じる
  useEffect(() => {
    if (ref.current) ref.current.open = false;
  }, [pathname]);

  // メニューの外を押したら閉じる
  useEffect(() => {
    function onDown(e: MouseEvent) {
      const el = ref.current;
      if (el?.open && e.target instanceof Node && !el.contains(e.target)) el.open = false;
    }
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  // 中のリンクを押したら閉じる（同じページのリンクでも閉じる）
  function onClick(e: React.MouseEvent<HTMLDivElement>) {
    if (e.target instanceof Element && e.target.closest("a") && ref.current) ref.current.open = false;
  }

  return (
    <details ref={ref} className="group relative">
      <summary className="inline-flex min-h-[56px] cursor-pointer list-none items-center text-heading hover:text-link [&::-webkit-details-marker]:hidden">
        {label}
      </summary>
      <div
        onClick={onClick}
        className="absolute right-0 z-20 mt-2 w-72 rounded-md border border-slate-200 bg-white p-2 shadow-lg"
      >
        {children}
      </div>
    </details>
  );
}
