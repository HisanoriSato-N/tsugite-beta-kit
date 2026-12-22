/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  output: "standalone",
  images: {
    // 注釈付き画像・フレームは API / ストレージ由来。最適化は無効化し素のURLを使う。
    unoptimized: true,
  },
};

module.exports = nextConfig;
