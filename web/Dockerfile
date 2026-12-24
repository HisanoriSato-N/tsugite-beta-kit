# LogiManual web (Next.js 14 / App Router) — multi-stage build
FROM node:20-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci

FROM node:20-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# ビルド時に公開する API ベース URL。実行時上書きしたい場合は standalone を再ビルド。
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
# 手元モード：1 でログインの画面を出さない（api の TSUGITE_LOCAL_MODE と同じ値を渡す）
ARG NEXT_PUBLIC_TSUGITE_LOCAL_MODE=0
ENV NEXT_PUBLIC_TSUGITE_LOCAL_MODE=$NEXT_PUBLIC_TSUGITE_LOCAL_MODE
# 物流改善メニュー（オプション）を出すか。1=出す（既定）／0=隠す
ARG NEXT_PUBLIC_SHOW_OPS=1
ENV NEXT_PUBLIC_SHOW_OPS=$NEXT_PUBLIC_SHOW_OPS
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:20-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
RUN addgroup --system --gid 1001 nodejs \
  && adduser --system --uid 1001 nextjs

# output: "standalone" の成果物をコピー
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME=0.0.0.0
CMD ["node", "server.js"]
