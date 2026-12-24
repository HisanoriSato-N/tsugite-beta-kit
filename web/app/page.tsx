import Image from "next/image";
import Link from "next/link";
import CreateManualButton from "@/components/CreateManualButton";
import TopSearch from "@/components/TopSearch";
import { INDUSTRIES } from "@/lib/industries";

// トップ。業種を問わない「現場のための動画マニュアルプラットフォーム」。
// 前に出す強みは3つ：①撮るだけでマニュアル ②作業時間・作業単価の計算 ③ボトルネックと改善案。
// 料金・お客様の名前は載せない。

const strengths: { no: string; icon: string; title: string; lead: string; points: string[]; href: string; cta: string }[] = [
  {
    no: "01",
    icon: "🎥",
    title: "撮るだけでマニュアル",
    lead: "スマホで作業を撮って入れるだけ。ベテランの手の動きが、そのまま図解マニュアルになります。",
    points: [
      "手順ごとの写真と動画（その場面へすぐ飛べる）",
      "★急所・⚠注意を自動で目立たせる",
      "字幕と日本語＋20言語（技能実習生・外国人スタッフにも）",
      "手順ごとのQRを印刷してラミネート、現場に貼れる",
    ],
    href: "/upload",
    cta: "動画からつくる",
  },
  {
    no: "02",
    icon: "⏱️",
    title: "作業時間・作業単価がわかる",
    lead: "動画の時刻から、手順ごとの作業時間と人件費（作業単価）を自動で計算します。",
    points: [
      "手順ごとの所要時間と、1回あたりの人件費",
      "標準時間として見積もりに取り込める",
      "人による差（ばらつき）を数字で比べられる",
    ],
    href: "/manuals",
    cta: "マニュアルで見る",
  },
  {
    no: "03",
    icon: "📈",
    title: "ボトルネックと能率の改善案",
    lead: "時間のかかっている手順を見つけ、なくす・まとめる・入れ替える・簡単にする（ECRS）の改善案を出します。",
    points: [
      "時間の長い手順・待ちのある手順を一目で",
      "改善案と、浮く時間・人件費の目安",
      "ミス防止（ポカヨケ）・標準化の提案も",
    ],
    href: "/manuals",
    cta: "改善案を見る",
  },
];


const flow: { step: string; title: string; body: string }[] = [
  { step: "01", title: "撮る", body: "ベテランの作業をスマホで撮影。そのままアップロードします。" },
  { step: "02", title: "AI がマニュアルに", body: "手順分け・図解・急所・字幕・作業時間の計算までを自動で。" },
  { step: "03", title: "確かめて、配る", body: "確認する人が中身を確かめて公開。共有URL・QR・PDF で現場へ。" },
  { step: "04", title: "たまって、探せる", body: "現場・工程ごとのフォルダに技がたまり、横断検索ですぐ見つかります。" },
];

export default function HomePage() {
  return (
    <div>
      {/* Hero（案5：白×安全オレンジ。写真は AI で作ったもの・人なし） */}
      <section className="bg-white">
        <div className="mx-auto grid max-w-6xl grid-cols-1 items-center gap-6 px-4 py-6 sm:py-14 lg:grid-cols-2 lg:gap-10">
          <div className="order-2 lg:order-1">
            <p className="text-sm font-black text-brand-orange-ink">
              TSUGITE（ツギテ）｜現場のための動画マニュアルプラットフォーム
            </p>
            <h1 className="mt-3 text-4xl font-black leading-tight text-brand-ink sm:text-6xl">
              匠の技を、
              <br />
              <span className="bg-[linear-gradient(transparent_62%,#FFD8BF_62%)]">次の継ぎ手へ。</span>
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-700 sm:text-lg">
              建築・工場・畑・倉庫。どの現場でも、スマホで撮るだけ。手順・急所・作業時間まで1冊に。
            </p>
            <TopSearch />
            <p className="mt-2 text-xs text-slate-700">🎤 を押すと声でも探せます（対応ブラウザのみ）。</p>
            <div className="mt-4 grid grid-cols-1 gap-3 sm:flex sm:flex-wrap">
              <CreateManualButton className="btn-primary text-lg no-underline">
                🎥 撮ってマニュアルを作る
              </CreateManualButton>
              <Link href="/manuals" className="btn-secondary text-lg no-underline">
                📚 マニュアル一覧を見る
              </Link>
            </div>
          </div>
          <div className="order-1 overflow-hidden rounded-3xl shadow-[0_20px_50px_rgba(0,0,0,0.12)] lg:order-2">
            <Image
              src="/top-hero.jpg"
              alt="作業台の上のヘルメット・作業手袋・スマホ・メジャー・スパナ・野菜"
              width={1200}
              height={800}
              priority
              className="aspect-[3/2] h-auto w-full object-cover"
            />
          </div>
        </div>
      </section>

      {/* 業種から入る（⑤） */}
      <section className="bg-slate-50">
        <div className="mx-auto max-w-6xl px-4 py-8 sm:py-10">
          <h2 className="text-xl font-black text-brand-ink sm:text-2xl">業種から入る</h2>
          <ul className="mt-4 grid grid-cols-3 gap-2 sm:gap-3 lg:grid-cols-6" data-testid="industry-entry">
            {INDUSTRIES.map((ind) => (
              <li key={ind.id}>
                <Link
                  href={`/manuals?industry=${ind.id}`}
                  className="flex min-h-[96px] flex-col items-center justify-center gap-1 rounded-2xl border-2 border-slate-200 bg-white px-1 py-3 text-center text-sm font-bold text-brand-ink no-underline hover:border-brand-orange sm:text-base"
                >
                  <span className="text-3xl" aria-hidden="true">
                    {ind.icon}
                  </span>
                  {ind.label}
                </Link>
              </li>
            ))}
          </ul>
          <p className="mt-4 text-sm leading-relaxed text-slate-700">
            動画を入れるだけで、技術伝承から作業単価の計算・作業能率の改善までが詰まった、現場のための動画マニュアルプラットフォーム。
            ベテランの「勘どころ」を、新人も外国人スタッフも読める形に変え、会社の中に技術ノウハウのデータベースとしてためていきます。
          </p>
        </div>
      </section>

      {/* 強み3つ */}
      <section className="mx-auto max-w-6xl px-4 py-12">
        <h2 className="text-xl font-black text-brand-ink sm:text-2xl">3つの強み</h2>
        <div className="mt-6 grid grid-cols-1 gap-4 lg:grid-cols-3">
          {strengths.map((s) => (
            <div key={s.no} className="card flex flex-col border-t-[6px] border-t-brand-orange p-6">
              <div className="flex items-center gap-3">
                <span className="text-3xl">{s.icon}</span>
                <span className="text-2xl font-black text-brand-orange-ink">{s.no}</span>
              </div>
              <h3 className="mt-3 text-lg font-black text-heading">{s.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-slate-700">{s.lead}</p>
              <ul className="mt-3 flex-1 space-y-1.5 text-sm text-slate-700">
                {s.points.map((p) => (
                  <li key={p} className="flex gap-2">
                    <span className="text-emerald-600">✓</span>
                    <span>{p}</span>
                  </li>
                ))}
              </ul>
              <Link href={s.href} className="mt-4 inline-flex min-h-[48px] items-center text-sm font-bold text-link underline">
                {s.cta} →
              </Link>
            </div>
          ))}
        </div>
      </section>

      {/* 流れ */}
      <section id="flow" className="bg-white py-12">
        <div className="mx-auto max-w-6xl px-4">
          <h2 className="text-xl font-black text-heading">撮って、確かめて、たまっていく</h2>
          <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {flow.map((s) => (
              <div key={s.step} className="card p-6">
                <span className="text-3xl font-black text-brand-orange-ink">{s.step}</span>
                <h3 className="mt-2 text-base font-bold text-heading">{s.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-700">{s.body}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* オプション */}
      <section className="mx-auto max-w-6xl px-4 py-12">
        <div className="card flex flex-col gap-4 p-6 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="text-xs font-bold text-brand-orange-ink">オプション</p>
            <h2 className="mt-1 text-lg font-black text-heading">物流改善メニュー</h2>
            <p className="mt-1 text-sm text-slate-700">
              見積もり（作業単価）・WMS 取込・棚の最適化・動線・配送ルート・需要予測・受講管理。
              ヘッダーの「オプション」から使えます。
            </p>
          </div>
          <Link href="/ops" className="btn-secondary shrink-0 no-underline">
            オプションを見る
          </Link>
        </div>
      </section>
    </div>
  );
}
