import type { Config } from "tailwindcss";

// STYLE SPEC（docs/CONVENTIONS.md 準拠）の配色をトークン化。
const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "Noto Sans CJK JP",
          "Noto Sans JP",
          "Hiragino Kaku Gothic ProN",
          "Meiryo",
          "system-ui",
          "sans-serif",
        ],
      },
      colors: {
        // 見出し
        heading: "#2C3E50",
        // 安全・危険
        safety: "#D9534F",
        // マーカー（注釈番号・赤丸）
        marker: "#FF0000",
        // リンク（②：白地で 7:1 以上になる濃さ。旧 #0066CC は 5.6:1）
        link: "#0052A3",
        // ブランド（案5）：安全オレンジはボタン・強調。赤はマークだけ（BrandMark）
        brand: {
          orange: "#FF6A13",
          "orange-soft": "#FFE3D1",
          "orange-ink": "#9A3412",
          ink: "#1B1F24",
        },
        // 屋外でも読める明暗差（②）：薄い灰色の文字を濃くする（白地で 7:1 前後）
        slate: {
          400: "#4B5A6E",
          500: "#475569",
        },
        // 操作ボックス
        opbox: {
          bg: "#EBF5FF",
          bar: "#1A56DB",
        },
        // 危険／安全ボックス
        dangerbox: {
          bg: "#F2DEDE",
          bar: "#D9534F",
        },
        // AI 免責ボックス
        disclaimer: {
          bg: "#FFFBEA",
          border: "#FFDDAA",
        },
      },
    },
  },
  plugins: [],
};

export default config;
