// 受講管理（段1）の共通シェル。ops と同じサブナビ（センター選択なし）＋名簿方式の注意帯。

import OpsNav from "@/components/ops/OpsNav";

export default function LearningLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="mx-auto max-w-6xl px-4 pt-6">
      <OpsNav />
      <p
        role="note"
        className="mt-4 rounded-md border border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-900"
      >
        この受講管理はログインなしの名簿方式です。受講リンクを知っている人は誰でも回答できます。
        社外に配る前に、ログインの仕組みが必要です。
      </p>
      <div className="pb-10 pt-4">{children}</div>
    </div>
  );
}
