"use client";

// ⑧ 配送ルート最適化。店舗（名称・緯度・経度）を入力すると、最近傍＋2-opt で
// 巡回順を最適化し、便数へ分割して各便の順路・距離・所要時間を出す。
// Google Maps の鍵を設定すると実際の道路距離で計算します（未設定なら直線距離の目安）。
// どちらで計算したかは結果の distance_source バッジで示す。

import { useMemo, useState } from "react";
import { ApiError, optimizeRoute } from "@/lib/api";
import type { RouteResult, RouteStop } from "@/lib/types";
import Stat from "@/components/ops/Stat";

const SAMPLE = `デポ,35.68,139.76
新宿店,35.69,139.70
渋谷店,35.66,139.70
品川店,35.63,139.74
池袋店,35.73,139.71
上野店,35.71,139.78`;

const COLORS = ["#1A56DB", "#D9534F", "#1c7a5b", "#a9541a", "#7c3aed", "#0891b2"];

function parseStops(text: string): RouteStop[] {
  const out: RouteStop[] = [];
  for (const line of text.split("\n")) {
    const parts = line.split(",").map((s) => s.trim());
    if (parts.length < 3) continue;
    const lat = Number(parts[1]);
    const lng = Number(parts[2]);
    if (!parts[0] || Number.isNaN(lat) || Number.isNaN(lng)) continue;
    out.push({ name: parts[0], lat, lng });
  }
  return out;
}

export default function RoutePage() {
  const [text, setText] = useState(SAMPLE);
  const [vehicles, setVehicles] = useState(2);
  const [speed, setSpeed] = useState(30);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<RouteResult | null>(null);

  const stops = useMemo(() => parseStops(text), [text]);

  async function run() {
    if (stops.length < 2) {
      setError("店舗を2つ以上入力してください（名称,緯度,経度）。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setResult(await optimizeRoute({ stops, vehicles, speed_kmph: speed }));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">
            ⑧ 配送ルート最適化
          </p>
          <h1 className="mt-1 text-3xl font-black text-heading">配送ルート最適化</h1>
          <p className="mt-1 text-sm text-slate-500">
            店舗の緯度経度から巡回順を最適化し、便ごとの距離・所要時間を算出します。
          </p>
        </div>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="card p-5">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-bold text-heading">配送先（1行に「名称,緯度,経度」／先頭がデポ）</span>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={9}
              className="rounded-md border border-slate-300 px-3 py-2 font-mono text-xs"
            />
          </label>
          <div className="mt-3 flex flex-wrap items-end gap-3">
            <label className="flex flex-col gap-1 text-xs text-slate-500">
              便数（車両）
              <input
                type="number"
                min={1}
                value={vehicles}
                onChange={(e) => setVehicles(Math.max(1, Number(e.target.value) || 1))}
                className="w-24 rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-slate-500">
              平均速度 (km/h)
              <input
                type="number"
                min={1}
                max={200}
                value={speed}
                onChange={(e) => setSpeed(Math.min(200, Math.max(1, Number(e.target.value) || 1)))}
                className="w-24 rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
              />
            </label>
            <span className="text-xs text-slate-400">{stops.length} 地点を認識</span>
            <button
              type="button"
              onClick={run}
              disabled={busy}
              className="btn-primary !py-2 ml-auto disabled:opacity-60"
            >
              {busy ? "最適化中…" : "ルートを最適化"}
            </button>
          </div>
        </div>

        <RouteMap stops={stops} result={result} />
      </div>

      {result && <RouteResultView r={result} />}
    </div>
  );
}

function RouteMap({ stops, result }: { stops: RouteStop[]; result: RouteResult | null }) {
  const pts = stops;
  const bounds = useMemo(() => {
    if (pts.length === 0) return null;
    const lats = pts.map((p) => p.lat);
    const lngs = pts.map((p) => p.lng);
    return { minLat: Math.min(...lats), maxLat: Math.max(...lats), minLng: Math.min(...lngs), maxLng: Math.max(...lngs) };
  }, [pts]);

  const W = 400;
  const H = 320;
  const pad = 24;
  function xy(lat: number, lng: number): [number, number] {
    if (!bounds) return [W / 2, H / 2];
    const dx = bounds.maxLng - bounds.minLng || 1;
    const dy = bounds.maxLat - bounds.minLat || 1;
    const x = pad + ((lng - bounds.minLng) / dx) * (W - 2 * pad);
    const y = H - pad - ((lat - bounds.minLat) / dy) * (H - 2 * pad); // 北が上
    return [x, y];
  }

  return (
    <div className="card p-4">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="配送ルート図">
        <rect x={0} y={0} width={W} height={H} fill="#f8fafc" rx={8} />
        {result?.routes.map((route, ri) => {
          const color = COLORS[ri % COLORS.length];
          const coords = route.stops.map((s) => xy(s.lat, s.lng));
          const path = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x},${y}`).join(" ");
          const closed = coords.length > 1 ? `${path} L${coords[0][0]},${coords[0][1]}` : path;
          return <path key={ri} d={closed} fill="none" stroke={color} strokeWidth={2} opacity={0.8} />;
        })}
        {pts.map((p, i) => {
          const [x, y] = xy(p.lat, p.lng);
          const isDepot = i === 0;
          return (
            <g key={i}>
              <circle cx={x} cy={y} r={isDepot ? 6 : 4} fill={isDepot ? "#111827" : "#1A56DB"} />
              <text x={x + 7} y={y + 3} fontSize={9} fill="#334155">
                {p.name}
              </text>
            </g>
          );
        })}
      </svg>
      <p className="mt-1 text-center text-xs text-slate-400">■デポ ／ 色分けは便</p>
    </div>
  );
}

function RouteResultView({ r }: { r: RouteResult }) {
  const isGoogle = r.distance_source.startsWith("google");
  return (
    <div className="mt-6 card border-l-4 border-l-opbox-bar p-5">
      <div className="mb-2">
        <span
          className={`rounded px-2 py-0.5 text-xs font-bold ${
            isGoogle ? "bg-opbox-bar text-white" : "bg-slate-200 text-slate-600"
          }`}
        >
          {isGoogle ? "実道路距離・所要時間（Google Maps）" : "直線距離の目安（Google Maps未設定）"}
        </span>
      </div>
      <div className="mb-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="便数" value={`${r.vehicles}`} />
        <Stat label="訪問地点" value={`${r.stop_count}`} />
        <Stat label="総走行距離" value={`${r.total_distance_km.toLocaleString("ja-JP")} km`} />
        <Stat label="最長便の所要" value={`${Math.round(r.total_time_min)} 分`} strong />
      </div>
      <div className="space-y-3">
        {r.routes.map((v, i) => (
          <div key={i} className="rounded-md border border-slate-200 p-3">
            <div className="mb-1 flex items-center gap-2 text-sm">
              <span
                className="inline-block h-3 w-3 rounded-full"
                style={{ backgroundColor: COLORS[i % COLORS.length] }}
              />
              <span className="font-bold text-heading">第{i + 1}便</span>
              <span className="text-slate-500">
                {v.distance_km} km ／ 約{Math.round(v.time_min)}分 ／ {v.stop_count}店
              </span>
            </div>
            <p className="text-sm text-slate-600">
              {v.stops.map((s) => s.name).join(" → ")} → （帰着）
            </p>
          </div>
        ))}
      </div>
      <p className="mt-3 text-xs text-slate-400">
        ※ Google Maps の鍵を設定すると実際の道路距離で計算します（未設定なら直線距離の目安）。
      </p>
    </div>
  );
}
