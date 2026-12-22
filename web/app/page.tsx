import Link from "next/link";

const features: { icon: string; title: string; body: string }[] = [
  {
    icon: "🎞️",
    title: "動画をアップロードするだけ",
    body: "数GBの作業動画もチャンク分割で安定アップロード。画面録画・現場作業のどちらにも対応します。",
  },
  {
    icon: "🖍️",
    title: "注釈付きスクリーンショット",
    body: "重要な操作対象を赤マーカー（❶❷❸…）で自動指示。OCR と AI で対象物を特定します。",
  },
  {
    icon: "⚠️",
    title: "安全・急所を見逃さない",
    body: "物流現場の危険ポイント（フォークリフト・段積み・台車等）を安全ボックスで強調表示。",
  },
  {
    icon: "📑",
    title: "Web・PDF・Markdown 出力",
    body: "完成したマニュアルはそのまま閲覧・配布。標準作業手順書（SOP）形式でエクスポートできます。",
  },
];

const flow: { step: string; title: string; body: string }[] = [
  { step: "01", title: "動画をアップロード", body: "作業を撮影した動画と、任意で YouTube URL を登録。" },
  { step: "02", title: "AI が自動解析", body: "抽出→文字起こし→構成→注釈→検証→生成 の6工程を自動実行。" },
  { step: "03", title: "確認・編集して配布", body: "急所や手順を微修正し、PDF / Markdown で現場へ展開。" },
];

export default function HomePage() {
  return (
    <div>
      {/* Hero */}
      <section className="bg-gradient-to-b from-white to-slate-50">
        <div className="mx-auto max-w-6xl px-4 py-16 sm:py-24">
          <div className="max-w-3xl">
            <p className="mb-3 inline-block rounded-full bg-opbox-bg px-3 py-1 text-xs font-bold text-opbox-bar">
              物流現場向け 作業マニュアル自動生成
            </p>
            <h1 className="text-3xl font-black leading-tight text-heading sm:text-5xl">
              作業動画から、
              <br />
              図解マニュアルを自動でつくる。
            </h1>
            <p className="mt-5 text-base leading-relaxed text-slate-600 sm:text-lg">
              ピッキング、検品、梱包、フォークリフト操作——
              現場の作業を撮影した動画をアップロードするだけで、
              注釈付きスクリーンショット入りの図解作業マニュアルを自動生成。
              属人化した「手順」と「急所」を、誰でも読める形に変換します。
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link href="/upload" className="btn-primary no-underline">
                新規マニュアル作成
              </Link>
              <a href="#flow" className="btn-secondary no-underline">
                使い方を見る
              </a>
            </div>
          </div>
        </div>
      </section>

      {/* Features */}
      <section className="mx-auto max-w-6xl px-4 py-12">
        <h2 className="text-xl font-black text-heading">
          現場で本当に使える、図解マニュアルへ
        </h2>
        <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {features.map((f) => (
            <div key={f.title} className="card p-5">
              <div className="text-3xl">{f.icon}</div>
              <h3 className="mt-3 text-base font-bold text-heading">{f.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">
                {f.body}
              </p>
            </div>
          ))}
        </div>
      </section>

      {/* Flow */}
      <section id="flow" className="bg-white py-12">
        <div className="mx-auto max-w-6xl px-4">
          <h2 className="text-xl font-black text-heading">3ステップで完成</h2>
          <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
            {flow.map((s) => (
              <div key={s.step} className="card p-6">
                <span className="text-3xl font-black text-opbox-bar">
                  {s.step}
                </span>
                <h3 className="mt-2 text-base font-bold text-heading">
                  {s.title}
                </h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">
                  {s.body}
                </p>
              </div>
            ))}
          </div>
          <div className="mt-8">
            <Link href="/upload" className="btn-primary no-underline">
              さっそく作ってみる
            </Link>
          </div>
        </div>
      </section>
    </div>
  );
}
