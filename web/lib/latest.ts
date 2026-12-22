// 「いちばん新しい依頼の応答だけを使う」ための小さな連番（node --test で直接読めるよう依存なし）。
// センターを続けて切り替えると、前のセンターへの依頼の応答が後から届くことがある。
// 依頼のたびに begin() で番号をもらい、応答が届いたら isLatest(番号) が真のときだけ画面に反映する（TP-BH20-02・03）。
export interface LatestGate {
  begin: () => number;
  isLatest: (token: number) => boolean;
}

export function createLatestGate(): LatestGate {
  let seq = 0;
  return {
    begin: () => ++seq,
    isLatest: (token: number) => token === seq,
  };
}
