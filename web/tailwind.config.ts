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
        // リンク
        link: "#0066CC",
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
