// 業種の入口（案5 ⑤）。トップ・一覧・アップロードで同じ並びを使う。
// keywords は一覧で「この言葉で探す」の候補。tip はアップロード画面の撮り方のコツ。
export type Industry = { id: string; label: string; icon: string; keywords: string[]; tip: string };

export const INDUSTRIES: Industry[] = [
  { id: "kensetsu", label: "建築・建設", icon: "🏗️", keywords: ["足場", "墨出し", "型枠", "配筋", "仕口", "養生"], tip: "手元と道具が両方入る距離で。高所は安全帯をつけた状態から撮り始める。" },
  { id: "kojo", label: "工場・製造", icon: "🏭", keywords: ["段取り", "検査", "組立", "治具", "シーラー", "梱包"], tip: "機械の音に負けないよう、急所は近くで声に出す。設備の名前も一言入れる。" },
  { id: "nogyo", label: "農業・出荷", icon: "🌾", keywords: ["収穫", "選別", "出荷", "袋詰め", "剪定", "定植"], tip: "朝夕の斜めの光は手が影になりやすい。太陽を背にしない向きで撮る。" },
  { id: "butsuryu", label: "物流・倉庫", icon: "📦", keywords: ["ピッキング", "検品", "梱包", "テープ", "フォークリフト", "棚入れ"], tip: "歩く動線も入るように少し引いて撮り、手元の作業は寄って撮る。" },
  { id: "shokuhin", label: "食品・調理", icon: "🍳", keywords: ["仕込み", "盛り付け", "計量", "包装", "衛生", "洗浄"], tip: "真上か斜め上から。手袋・帽子など衛生の手順も最初に映す。" },
  { id: "seisou", label: "清掃・保守", icon: "🧹", keywords: ["点検", "清掃", "交換", "洗浄", "給油", "記録"], tip: "作業前と作業後の状態を、同じ位置から撮っておく。" },
];

export function findIndustry(id: string | null | undefined): Industry | undefined {
  return INDUSTRIES.find((x) => x.id === id);
}
