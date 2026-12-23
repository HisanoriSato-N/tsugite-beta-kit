/** @type {import('next').NextConfig} */

// Vercel のプレビュー（VERCEL_ENV=preview）と API_PROXY=1 のローカルでは、
// 画面から同じ origin の /api-proxy/* を呼び、ここで API へ中継する。
// 本番 API の CORS は本番ドメインだけを許可しているため、プレビューのドメインから直接は呼べない。
// 本番（VERCEL_ENV=production）は従来どおり NEXT_PUBLIC_API_BASE_URL を直接呼ぶ（動画の大きな
// アップロードを Vercel に通さないため）。
const useProxy = process.env.VERCEL_ENV === "preview" || process.env.API_PROXY === "1";
const apiTarget = (
  process.env.API_PROXY_TARGET ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "http://localhost:8000"
).replace(/\/+$/, "");

const nextConfig = {
  reactStrictMode: true,
  output: "standalone",
  images: {
    // 注釈付き画像・フレームは API / ストレージ由来。最適化は無効化し素のURLを使う。
    unoptimized: true,
  },
  env: {
    NEXT_PUBLIC_API_PROXY: useProxy ? "1" : "0",
  },
  async rewrites() {
    if (!useProxy) return [];
    return [{ source: "/api-proxy/:path*", destination: `${apiTarget}/:path*` }];
  },
};

module.exports = nextConfig;
