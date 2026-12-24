/** AI 生成物であることを明示する免責ボックス（STYLE SPEC: bg #FFFBEA / dashed #FFDDAA）。 */
export default function DisclaimerBox({ source = "video" }: { source?: "video" | "document" }) {
  return (
    <div className="disclaimer-box" role="note">
      <p className="font-bold">⚠ ご確認ください（AI 生成マニュアル）</p>
      <p className="mt-1">
        {source === "document" ? "本マニュアルは手順書（文書）から自動で切り出した下書きです。" : "本マニュアルは作業動画から AI が自動生成した下書きです。"}
        手順・注釈・安全上の注意は誤りを含む場合があります。
        現場での運用前に、必ず作業内容を理解した有識者による確認・修正を行ってください。
      </p>
      {source === "video" && (
        <p className="mt-1">
          <b>〔AI補足〕</b>の印は、動画では触れていない、AI が足した一般的な内容です。自社の決まりに合うか確かめてください。
        </p>
      )}
    </div>
  );
}
