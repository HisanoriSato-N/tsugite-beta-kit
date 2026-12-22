// 数値1つを見出し付きで出す小さな表示（ops 各画面で共通）。

export default function Stat({
  label,
  value,
  strong,
}: {
  label: string;
  value: string;
  strong?: boolean;
}) {
  return (
    <div>
      <p className="text-xs text-slate-500">{label}</p>
      <p
        className={`tabular-nums ${
          strong ? "text-xl font-black text-opbox-bar" : "text-base font-bold text-heading"
        }`}
      >
        {value}
      </p>
    </div>
  );
}
