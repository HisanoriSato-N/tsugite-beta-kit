// 受講管理（段1）の共通シェル。ops と同じサブナビ（センター選択なし）＋名簿方式の注意帯。

import OpsNav from "@/components/ops/OpsNav";
import RequireLogin from "@/components/RequireLogin";
import { LOCAL_MODE } from "@/lib/localMode";

export default function LearningLayout({ children }: { children: React.ReactNode }) {
  return (
    // ログイン必須化：受講管理は会社のメンバーだけ。受講者リンク /learn/… はログインなしのまま
    <RequireLogin>
      <div className="mx-auto max-w-6xl px-4 pt-6">
        <OpsNav />
        <p
          role="note"
          className="mt-4 rounded-md border border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-900"
        >
          {LOCAL_MODE
            ? "受講管理は、このパソコンを使う人なら誰でも使えます（ログインはありません）。受講者に配る受講リンクも、このパソコンの中でだけ開けます。"
            : "受講管理はログインした人だけが使えます。受講者に配る受講リンクは、リンクを知っている人ならログインなしで回答できます。"}
        </p>
        <div className="pb-10 pt-4">{children}</div>
      </div>
    </RequireLogin>
  );
}
