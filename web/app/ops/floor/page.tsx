"use client";

// ⑤ フロアマップ（本格D&D）＋ ⑦ 動線ヒートマップ。
// 棚とI/O口をドラッグで配置して保存すると、各棚の I/O距離（ユークリッド）が
// 再計算され、スロッティング最適化に反映される。ヒートマップは棚別の出荷頻度を
// 色で重ねて「混雑（動線）」を可視化する。

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  getFloor,
  getHeatmap,
  listLocations,
  saveFloor,
} from "@/lib/api";
import type { Heatmap, HeatmapMode } from "@/lib/types";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";

const VIEW_W = 640;
const VIEW_H = 420;

interface Node {
  id: string;
  code: string;
  x: number;
  y: number;
  io_distance: number | null;
}

function heatColor(ratio: number): string {
  // 0 → 薄青、1 → 赤（混雑）
  const r = Math.round(60 + ratio * 195);
  const g = Math.round(120 - ratio * 90);
  const b = Math.round(219 - ratio * 180);
  return `rgb(${r},${g},${b})`;
}

export default function FloorPage() {
  const { centerId, readiness } = useOpsCenter();
  const [nodes, setNodes] = useState<Node[]>([]);
  const [io, setIo] = useState<{ x: number; y: number }>({ x: 40, y: VIEW_H / 2 });
  const [heat, setHeat] = useState<Heatmap | null>(null);
  const [showHeat, setShowHeat] = useState(false);
  const [heatMode, setHeatMode] = useState<HeatmapMode>("optimized");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const drag = useRef<{ type: "loc" | "io"; id?: string } | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);

  const load = useCallback(async (cid: string) => {
    const [floor, locs] = await Promise.all([getFloor(cid), listLocations(cid)]);
    const ns: Node[] = locs.map((l, i) => ({
      id: l.id,
      code: l.code,
      x: l.x ?? 90 + (i % 6) * 95,
      y: l.y ?? 90 + Math.floor(i / 6) * 75,
      io_distance: l.io_distance,
    }));
    setNodes(ns);
    if (floor.io_x != null && floor.io_y != null) setIo({ x: floor.io_x, y: floor.io_y });
    setHeat(null);
    setShowHeat(false);
  }, []);

  useEffect(() => {
    setNodes([]);
    setHeat(null);
    setShowHeat(false);
    if (!centerId) return;
    load(centerId).catch((e) => setError(String(e?.message ?? e)));
  }, [centerId, load]);

  function toSvg(clientX: number, clientY: number): { x: number; y: number } {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return {
      x: ((clientX - rect.left) / rect.width) * VIEW_W,
      y: ((clientY - rect.top) / rect.height) * VIEW_H,
    };
  }

  function onMove(e: React.PointerEvent) {
    if (!drag.current) return;
    const p = toSvg(e.clientX, e.clientY);
    const x = Math.max(8, Math.min(VIEW_W - 8, p.x));
    const y = Math.max(8, Math.min(VIEW_H - 8, p.y));
    if (drag.current.type === "io") {
      setIo({ x, y });
    } else {
      setNodes((ns) => ns.map((n) => (n.id === drag.current!.id ? { ...n, x, y } : n)));
    }
    setSaved(false);
  }

  async function save() {
    if (!centerId) return;
    try {
      const res = await saveFloor(
        centerId,
        io.x,
        io.y,
        nodes.map((n) => ({ id: n.id, x: n.x, y: n.y })),
      );
      setNodes((ns) =>
        ns.map((n) => {
          const upd = res.locations.find((l) => l.id === n.id);
          return upd ? { ...n, io_distance: upd.io_distance } : n;
        }),
      );
      // 提案の置き方の色分けは I/O 距離で決まる。古い結果を捨て、表示中なら同じモードで出し直す。
      // 出し直しに失敗しても古い色分けは残さない（TP-BH6-01）。
      setHeat(null);
      if (showHeat) await loadHeat(heatMode);
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function loadHeat(mode: HeatmapMode) {
    try {
      setHeat(await getHeatmap(centerId, mode));
      setHeatMode(mode);
      setShowHeat(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function toggleHeat() {
    if (showHeat) {
      setShowHeat(false);
      return;
    }
    await loadHeat(heatMode);
  }

  const heatByLoc = new Map(heat?.cells.map((c) => [c.location_id, c]) ?? []);
  const maxF = heat?.max_frequency || 1;

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">
            ⑤ フロアマップ ＋ ⑦ 動線ヒートマップ
          </p>
          <h1 className="mt-1 text-3xl font-black text-heading">フロアマップ</h1>
          <p className="mt-1 text-sm text-slate-500">
            棚とI/O口をドラッグで配置して保存すると、I/O距離が再計算され棚最適化に反映されます。
          </p>
        </div>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      <div className="card p-4">
        <div className="flex flex-wrap items-end gap-4">
          <p className="text-xs text-slate-500">
            色分け（動線ヒートマップ）は出荷データを使います
            {readiness && readiness.shipment_lines === 0 ? "（まだ出荷データがありません）" : ""}。
          </p>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {showHeat && (
              <div className="flex gap-1" role="group" aria-label="色分けの置き方">
                {(
                  [
                    ["current", "今の置き方"],
                    ["optimized", "提案の置き方"],
                  ] as [HeatmapMode, string][]
                ).map(([m, label]) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => loadHeat(m)}
                    className={`rounded-md border px-3 py-1.5 text-xs font-bold ${
                      heatMode === m
                        ? "border-opbox-bar bg-opbox-bar text-white"
                        : "border-slate-300 bg-white text-slate-600"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            <button type="button" onClick={toggleHeat} disabled={!centerId || nodes.length === 0} className="btn-secondary !py-2 disabled:opacity-60">
              {showHeat ? "ヒートマップOFF" : "動線ヒートマップ"}
            </button>
            <button type="button" onClick={save} disabled={!centerId || nodes.length === 0} className="btn-primary !py-2 disabled:opacity-60">
              配置を保存
            </button>
          </div>
        </div>
        {saved && <p className="mt-2 text-xs text-emerald-700">保存しました。I/O距離を再計算し棚最適化に反映しました。</p>}
        {nodes.length === 0 && centerId && (
          <p className="mt-2 text-xs text-slate-400">
            棚が未登録です。<Link href="/ops/slotting" className="text-opbox-bar underline">棚最適化</Link>で棚を登録してください。
          </p>
        )}
      </div>

      <div className="mt-4 card p-3">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          className="w-full touch-none select-none"
          style={{ aspectRatio: `${VIEW_W} / ${VIEW_H}` }}
          onPointerMove={onMove}
          onPointerUp={() => (drag.current = null)}
          onPointerLeave={() => (drag.current = null)}
          role="img"
          aria-label="フロアマップ"
        >
          <rect x={0} y={0} width={VIEW_W} height={VIEW_H} fill="#f8fafc" rx={10} />
          {/* grid */}
          {Array.from({ length: Math.floor(VIEW_W / 40) }).map((_, i) => (
            <line key={`v${i}`} x1={i * 40} y1={0} x2={i * 40} y2={VIEW_H} stroke="#eef2f7" />
          ))}
          {Array.from({ length: Math.floor(VIEW_H / 40) }).map((_, i) => (
            <line key={`h${i}`} x1={0} y1={i * 40} x2={VIEW_W} y2={i * 40} stroke="#eef2f7" />
          ))}

          {/* I/O から各棚への線（配置イメージ） */}
          {nodes.map((n) => (
            <line key={`io${n.id}`} x1={io.x} y1={io.y} x2={n.x} y2={n.y} stroke="#dbe3ec" strokeDasharray="3 3" />
          ))}

          {/* 棚ノード */}
          {nodes.map((n) => {
            const cell = heatByLoc.get(n.id);
            const ratio = showHeat && cell ? cell.frequency / maxF : 0;
            const fill = showHeat && cell ? heatColor(ratio) : "#1A56DB";
            return (
              <g
                key={n.id}
                onPointerDown={(e) => {
                  drag.current = { type: "loc", id: n.id };
                  (e.target as Element).setPointerCapture?.(e.pointerId);
                }}
                style={{ cursor: "grab" }}
              >
                <circle cx={n.x} cy={n.y} r={showHeat ? 12 : 9} fill={fill} opacity={showHeat ? 0.85 : 1} />
                <text x={n.x} y={n.y + 3} fontSize={8} fill="#fff" textAnchor="middle">
                  {n.code.slice(0, 4)}
                </text>
                {showHeat && cell && (
                  <text x={n.x} y={n.y - 15} fontSize={8} fill="#334155" textAnchor="middle">
                    {cell.frequency.toLocaleString("ja-JP")}
                  </text>
                )}
              </g>
            );
          })}

          {/* I/O 口 */}
          <g
            onPointerDown={(e) => {
              drag.current = { type: "io" };
              (e.target as Element).setPointerCapture?.(e.pointerId);
            }}
            style={{ cursor: "grab" }}
          >
            <rect x={io.x - 14} y={io.y - 12} width={28} height={24} rx={4} fill="#111827" />
            <text x={io.x} y={io.y + 3} fontSize={9} fill="#fff" textAnchor="middle">
              I/O
            </text>
          </g>
        </svg>
        <div className="mt-2 flex items-center justify-between text-xs text-slate-500">
          <span>■ I/O口（出荷口）をドラッグ ／ ● 棚をドラッグ</span>
          {showHeat && (
            <span className="flex items-center gap-1">
              低
              <span className="inline-block h-2 w-24 rounded" style={{ background: "linear-gradient(90deg, rgb(60,120,219), rgb(255,30,39))" }} />
              高（出荷数・{heatMode === "current" ? "今の置き方：出荷データの棚番" : "提案の置き方"}）
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
