// TSUGITE のマーク。
// 日の丸（赤い丸と白い波）のマーク。形・色は変えない。
// 赤（#ed272d）はこのマークだけに使い、ボタン・強調は安全オレンジ（#FF6A13）のまま。
export const MARK_RED = "#ed272d";

export default function BrandMark({ size = 32, className = "" }: { size?: number; className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="45 14 172 172"
      width={size}
      height={size}
      className={className}
      aria-hidden="true"
      focusable="false"
    >
      <path
        transform="matrix(1,0,0,-1,213.80622,100.765079)"
        d="M0 0C0-45.024-36.499-81.523-81.523-81.523-126.547-81.523-163.046-45.024-163.046 0-163.046 45.024-126.547 81.523-81.523 81.523-36.499 81.523 0 45.024 0 0"
        fill={MARK_RED}
      />
      <path
        transform="matrix(1,0,0,-1,43.857896,172.9592)"
        d="M0 0V7.073L100.226 33.296C103.63 34.187 102.985 39.198 99.467 39.198H-5.238V46.271H182.448V39.198L74.993 12.987C71.547 12.146 72.156 7.073 75.704 7.073H176.725V0Z"
        fill="#ffffff"
      />
    </svg>
  );
}
