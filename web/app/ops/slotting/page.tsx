"use client";

// ⑤ ロケーション最適化（スロッティング）。ロケーション（棚）を登録し、
// WMS取込の出荷実績からCOIに基づいて高頻度品を出荷口近くへ配置する案と、
// 移動距離の削減率を算出する。
// W9: 現配置は出荷データの棚番から自動で読み取る。品目の容積（品目マスタ）を置く順番に反映し、
// 1歩あたりの秒・移し替え費用・効果日数・頻度の基準・期間を画面で変えられる。

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  computeSlotting,
  createLocation,
  deleteLocation,
  listLocations,
  patchLocation,
} from "@/lib/api";
import { createLatestGate } from "@/lib/latest";
import { slottingDaysText } from "@/lib/slottingText";
import type { FrequencyBasis, Location, Slotting, StorageType } from "@/lib/types";
import ItemVolumePanel from "@/components/ops/ItemVolumePanel";
import Stat from "@/components/ops/Stat";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import { num, pct, yen } from "@/lib/format";
import { parseNonNegNumber } from "@/lib/inputs";
import { inputText, nonFiniteWarning } from "@/lib/nonFinite";

// 1つの棚に置ける品目数の上限（API の LOCATION_CAPACITY_MAX と同じ。TP-BH14-06）
const LOCATION_CAPACITY_MAX = 1000;

const RANK_COLOR: Record<string, string> = {
  A: "bg-opbox-bar text-white",
  B: "bg-blue-200 text-heading",
  C: "bg-slate-200 text-slate-600",
};
const STORAGE_LABEL: Record<string, string> = {
  pallet: "パレット",
  case: "ケース",
  piece: "バラ",
};

const MOVE_COST_MAX = 10_000_000;

function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e);
}

interface Params {
  secPerDistance: number;
  moveCost: number;
  horizonDays: number;
  basis: FrequencyBasis;
  dateFrom: string;
  dateTo: string;
}

const DEFAULT_PARAMS: Params = {
  secPerDistance: 1,
  moveCost: 300,
  horizonDays: 30,
  basis: "qty",
  dateFrom: "",
  dateTo: "",
};

export default function SlottingPage() {
  const { centerId, reloadReadiness } = useOpsCenter();
  const [locations, setLocations] = useState<Location[]>([]);
  const [params, setParams] = useState<Params>(DEFAULT_PARAMS);
  const [result, setResult] = useState<Slotting | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // 依頼の連番。センターを続けて切り替えたとき、前のセンターの棚で上書きしない（TP-BH20-03）。
  const loadGate = useRef(createLatestGate()).current;

  const reload = useCallback(async (cid: string) => {
    const token = loadGate.begin();
    const locs = await listLocations(cid);
    if (loadGate.isLatest(token)) setLocations(locs);
  }, [loadGate]);

  useEffect(() => {
    setResult(null);
    setLocations([]);
    if (!centerId) return;
    reload(centerId).catch((e) => setError(String(e?.message ?? e)));
  }, [centerId, reload]);

  async function run() {
    if (!centerId) return;
    setBusy(true);
    setError(null);
    try {
      setResult(
        await computeSlotting(centerId, {
          sec_per_distance: params.secPerDistance,
          move_cost_jpy: params.moveCost,
          horizon_days: params.horizonDays,
          frequency_basis: params.basis,
          date_from: params.dateFrom || null,
          date_to: params.dateTo || null,
        }),
      );
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">
            ⑤ ロケーション最適化（スロッティング）
          </p>
          <h1 className="mt-1 text-3xl font-black text-heading">棚配置の最適化</h1>
          <p className="mt-1 text-sm text-slate-500">
            出荷の実績（WMS）から、よく出る品目を出入口の近くへ置く案を作ります。
            今の置き方は出荷データの棚番から読み取り、移し替えの手間より歩く時間が減る品目だけをすすめます。
          </p>
        </div>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      {centerId && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <LocationPanel
            centerId={centerId}
            locations={locations}
            onChanged={() => {
              reload(centerId).catch((e) => setError(String(e)));
              reloadReadiness().catch(() => undefined);
            }}
            onError={setError}
          />
          <ConditionCard
            params={params}
            onChange={setParams}
            onRun={run}
            busy={busy}
            disabled={locations.length === 0}
          />
        </div>
      )}

      {result && <SlottingResult r={result} />}

      {centerId && (
        <ItemVolumePanel
          centerId={centerId}
          onChanged={() => reloadReadiness().catch(() => undefined)}
        />
      )}
    </div>
  );
}

function NumField({
  label,
  note,
  value,
  min,
  max,
  step,
  unit,
  onChange,
}: {
  label: string;
  note?: string;
  value: number;
  min: number;
  max?: number;
  step: number;
  unit: string;
  onChange: (v: number) => void;
}) {
  return (
    <label className="flex flex-col gap-1 text-sm">
      <span className="font-bold text-heading">{label}</span>
      <span className="flex items-center gap-1">
        <input
          type="number"
          min={min}
          max={max}
          step={step}
          value={Number.isFinite(value) ? value : ""}
          onChange={(e) => onChange(e.target.value === "" ? NaN : Number(e.target.value))}
          className="w-28 rounded-md border border-slate-300 px-2 py-1.5 text-right text-sm tabular-nums"
        />
        <span className="text-xs text-slate-500">{unit}</span>
      </span>
      {note && <span className="text-xs text-slate-400">{note}</span>}
    </label>
  );
}

function ConditionCard({
  params,
  onChange,
  onRun,
  busy,
  disabled,
}: {
  params: Params;
  onChange: (p: Params) => void;
  onRun: () => void;
  busy: boolean;
  disabled: boolean;
}) {
  const set = <K extends keyof Params>(k: K, v: Params[K]) => onChange({ ...params, [k]: v });
  const invalid =
    !(params.secPerDistance >= 0 && params.secPerDistance <= 60) ||
    // API の上限（move_cost_jpy ≤ 1,000万円）と同じ。超えると 422 になる（TP-BH2-02）
    !(params.moveCost >= 0 && params.moveCost <= MOVE_COST_MAX) ||
    !(Number.isInteger(params.horizonDays) && params.horizonDays >= 1 && params.horizonDays <= 365);
  return (
    <section className="card border-l-4 border-l-opbox-bar p-5">
      <h2 className="text-lg font-bold text-heading">計算の条件</h2>
      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <NumField
          label="1歩あたりの秒"
          note="I/O距離 1 を歩くのにかかる秒（0〜60）"
          value={params.secPerDistance}
          min={0}
          max={60}
          step={0.1}
          unit="秒"
          onChange={(v) => set("secPerDistance", v)}
        />
        <NumField
          label="1品の移し替え費用"
          note="棚を入れ替える手間（1品目あたり・1,000万円まで）"
          value={params.moveCost}
          min={0}
          max={MOVE_COST_MAX}
          step={50}
          unit="円"
          onChange={(v) => set("moveCost", v)}
        />
        <NumField
          label="何日分の効果で比べるか"
          note="この日数で取り戻せる品目だけをすすめます（1〜365）"
          value={params.horizonDays}
          min={1}
          max={365}
          step={1}
          unit="日"
          onChange={(v) => set("horizonDays", v)}
        />
        <div className="flex flex-col gap-1 text-sm">
          <span className="font-bold text-heading">よく出るの数え方</span>
          <div className="flex flex-wrap gap-1">
            {(
              [
                ["qty", "出荷数"],
                ["lines", "出荷回数"],
              ] as [FrequencyBasis, string][]
            ).map(([b, label]) => (
              <button
                key={b}
                type="button"
                onClick={() => set("basis", b)}
                className={`rounded-md border px-3 py-1.5 text-xs font-bold ${
                  params.basis === b
                    ? "border-opbox-bar bg-opbox-bar text-white"
                    : "border-slate-300 bg-white text-slate-600"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <span className="text-xs text-slate-400">歩く回数に近いのは「出荷回数」（出荷データの行数）</span>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-xs text-slate-500">期間の開始日</span>
          <input
            type="date"
            value={params.dateFrom}
            onChange={(e) => set("dateFrom", e.target.value)}
            className="rounded-md border border-slate-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-xs text-slate-500">終了日</span>
          <input
            type="date"
            value={params.dateTo}
            onChange={(e) => set("dateTo", e.target.value)}
            className="rounded-md border border-slate-300 px-2 py-1 text-sm"
          />
        </label>
        {(params.dateFrom || params.dateTo) && (
          <button
            type="button"
            onClick={() => onChange({ ...params, dateFrom: "", dateTo: "" })}
            className="text-xs text-link underline"
          >
            全期間に戻す
          </button>
        )}
        <span className="text-xs text-slate-400">空欄なら全部の出荷を使います</span>
      </div>
      <button
        type="button"
        onClick={onRun}
        disabled={busy || disabled || invalid}
        className="btn-primary mt-4 w-full disabled:opacity-60"
      >
        {busy ? "計算中…" : "計算する"}
      </button>
      {disabled && <p className="mt-2 text-xs text-slate-400">先に棚を登録してください。</p>}
      {invalid && !disabled && (
        <p className="mt-2 text-xs text-amber-700">条件の数字を確かめてください。</p>
      )}
    </section>
  );
}

function LocationPanel({
  centerId,
  locations,
  onChanged,
  onError,
}: {
  centerId: string;
  locations: Location[];
  onChanged: () => void;
  onError: (m: string) => void;
}) {
  const [code, setCode] = useState("");
  // 文字のまま持つ（空欄を 0 にしない。TP-BH6-10）
  const [io, setIo] = useState("1");
  const [storage, setStorage] = useState<StorageType>("case");
  const [capacity, setCapacity] = useState(1);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);

  async function add() {
    if (!code.trim()) return;
    const ioN = parseNonNegNumber(io);
    if (ioN == null) {
      onError(io.trim() ? "I/O距離は 0 以上の数で入れてください。" : "I/O距離を入れてください。");
      return;
    }
    if (!(Number.isInteger(capacity) && capacity >= 1 && capacity <= LOCATION_CAPACITY_MAX)) {
      onError(`置ける品目数は 1〜${LOCATION_CAPACITY_MAX.toLocaleString("ja-JP")} の整数で入れてください。`);
      return;
    }
    setBusy(true);
    try {
      await createLocation(centerId, {
        code: code.trim(),
        io_distance: ioN,
        storage_type: storage,
        capacity: Math.min(LOCATION_CAPACITY_MAX, Math.max(1, Math.round(capacity) || 1)),
      });
      setCode("");
      onChanged();
    } catch (e) {
      onError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section id="locations" className="card scroll-mt-4 border-l-4 border-l-opbox-bar p-5">
      <h2 className="text-lg font-bold text-heading">ロケーション（棚）</h2>
      <p className="mt-1 text-xs text-slate-500">
        I/O距離は出荷口からの近さ（小さいほど近い）。「置ける品目数」は1つの棚に何品目まで置けるかです。
      </p>

      <div className="mt-3 max-h-72 overflow-auto">
        <table className="w-full min-w-[420px] border-collapse text-sm">
          <thead>
            <tr className="bg-slate-100 text-heading">
              <th className="px-2 py-1.5 text-left">棚コード</th>
              <th className="px-2 py-1.5 text-right">I/O距離</th>
              <th className="px-2 py-1.5 text-left">保管</th>
              <th className="px-2 py-1.5 text-right">置ける品目数</th>
              <th className="px-2 py-1.5 text-left">区分</th>
              <th className="px-2 py-1.5"></th>
            </tr>
          </thead>
          <tbody>
            {locations.length === 0 && (
              <tr>
                <td colSpan={6} className="px-2 py-3 text-slate-400">
                  未登録です。
                </td>
              </tr>
            )}
            {locations.map((l) =>
              editing === l.id ? (
                <LocationEditRow
                  key={l.id}
                  loc={l}
                  onCancel={() => setEditing(null)}
                  onSaved={() => {
                    setEditing(null);
                    onChanged();
                  }}
                  onError={onError}
                />
              ) : (
                <tr key={l.id} className="border-b border-slate-100">
                  <td className="px-2 py-1.5 font-mono text-xs">
                    {l.code}
                    {nonFiniteWarning(l) && (
                      <span className="mt-0.5 block rounded bg-red-50 px-1.5 py-0.5 font-sans text-xs text-red-800">
                        {nonFiniteWarning(l)}
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{l.io_distance ?? "—"}</td>
                  <td className="px-2 py-1.5">{STORAGE_LABEL[l.storage_type] ?? l.storage_type}</td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{l.capacity}</td>
                  <td className="px-2 py-1.5 text-xs text-slate-500">{l.hazard_flags ?? ""}</td>
                  <td className="whitespace-nowrap px-2 py-1.5 text-right">
                    <button
                      type="button"
                      onClick={() => setEditing(l.id)}
                      className="mr-2 text-xs text-link underline"
                    >
                      編集
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          await deleteLocation(l.id);
                          onChanged();
                        } catch (e) {
                          onError(errText(e));
                        }
                      }}
                      className="text-xs text-slate-400 hover:text-safety"
                      aria-label={`${l.code} を削除`}
                    >
                      ✕
                    </button>
                  </td>
                </tr>
              ),
            )}
          </tbody>
        </table>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5">
        <input
          value={code}
          onChange={(e) => setCode(e.target.value)}
          placeholder="棚コード A-01"
          aria-label="棚コード"
          className="rounded-md border border-slate-300 px-3 py-2 text-sm"
        />
        <input
          type="number"
          min={0}
          step={0.5}
          value={io}
          onChange={(e) => setIo(e.target.value)}
          placeholder="I/O距離"
          aria-label="I/O距離"
          className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
        />
        <select
          value={storage}
          onChange={(e) => setStorage(e.target.value as StorageType)}
          aria-label="保管"
          className="rounded-md border border-slate-300 px-2 py-2 text-sm"
        >
          <option value="pallet">パレット</option>
          <option value="case">ケース</option>
          <option value="piece">バラ</option>
        </select>
        <input
          type="number"
          min={1}
          max={LOCATION_CAPACITY_MAX}
          step={1}
          value={capacity}
          onChange={(e) => setCapacity(Number(e.target.value) || 1)}
          placeholder="置ける品目数"
          aria-label="置ける品目数"
          className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
        />
        <button
          type="button"
          onClick={add}
          disabled={busy || !code.trim()}
          className="btn-secondary col-span-2 !py-2 disabled:opacity-60 sm:col-span-1"
        >
          棚を追加
        </button>
      </div>
    </section>
  );
}

function LocationEditRow({
  loc,
  onCancel,
  onSaved,
  onError,
}: {
  loc: Location;
  onCancel: () => void;
  onSaved: () => void;
  onError: (m: string) => void;
}) {
  const [io, setIo] = useState(inputText(loc.io_distance));
  const [capacity, setCapacity] = useState(String(loc.capacity));
  const [hazard, setHazard] = useState(loc.hazard_flags ?? "");
  const [busy, setBusy] = useState(false);

  async function save() {
    const ioN = parseNonNegNumber(io);
    const capN = Number(capacity);
    if (!io.trim()) {
      onError("I/O距離を入れてください。");
      return;
    }
    if (ioN == null || !(Number.isInteger(capN) && capN >= 1 && capN <= LOCATION_CAPACITY_MAX)) {
      onError(
        `I/O距離は 0 以上、置ける品目数は 1〜${LOCATION_CAPACITY_MAX.toLocaleString("ja-JP")} の整数で入れてください。`,
      );
      return;
    }
    setBusy(true);
    try {
      await patchLocation(loc.id, { io_distance: ioN, capacity: capN, hazard_flags: hazard.trim() });
      onSaved();
    } catch (e) {
      onError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr className="border-b border-slate-100 bg-blue-50/40">
      <td className="px-2 py-1.5 font-mono text-xs">{loc.code}</td>
      <td className="px-2 py-1.5 text-right">
        <input
          type="number"
          min={0}
          step={0.5}
          value={io}
          onChange={(e) => setIo(e.target.value)}
          aria-label="I/O距離"
          className="w-20 rounded-md border border-slate-300 px-2 py-1 text-right text-sm tabular-nums"
        />
      </td>
      <td className="px-2 py-1.5">{STORAGE_LABEL[loc.storage_type] ?? loc.storage_type}</td>
      <td className="px-2 py-1.5 text-right">
        <input
          type="number"
          min={1}
          max={LOCATION_CAPACITY_MAX}
          step={1}
          value={capacity}
          onChange={(e) => setCapacity(e.target.value)}
          aria-label="置ける品目数"
          className="w-16 rounded-md border border-slate-300 px-2 py-1 text-right text-sm tabular-nums"
        />
      </td>
      <td className="px-2 py-1.5">
        <input
          value={hazard}
          onChange={(e) => setHazard(e.target.value)}
          placeholder="なし"
          aria-label="区分"
          className="w-24 rounded-md border border-slate-300 px-2 py-1 text-sm"
        />
      </td>
      <td className="whitespace-nowrap px-2 py-1.5 text-right">
        <button type="button" onClick={save} disabled={busy} className="mr-2 text-xs font-bold text-opbox-bar">
          保存
        </button>
        <button type="button" onClick={onCancel} className="text-xs text-slate-500">
          やめる
        </button>
      </td>
    </tr>
  );
}

function SlottingResult({ r }: { r: Slotting }) {
  const base = r.travel_baseline;
  const optPct = base > 0 ? (r.travel_optimized / base) * 100 : 100;
  const baseLabel = r.baseline_source === "current" ? "今の置き方" : "コード順に置いた場合";
  const notRecommended = r.moves.length - r.recommended_moves.length;
  return (
    <div className="mt-6 flex flex-col gap-6">
      <CurrentPlacementNote r={r} />

      <section className="card p-5">
        <h2 className="mb-3 text-lg font-bold text-heading">歩く距離はどれだけ減るか</h2>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="対象品目" value={`${num(r.item_count)} 品`} />
          <Stat label="棚数" value={num(r.location_count)} />
          <Stat label={`比べる相手（${baseLabel}）`} value={num(base)} />
          <Stat label="減る割合" value={pct(r.reduction_pct)} strong />
        </div>
        <div className="mt-4 space-y-2">
          <TravelBar label={baseLabel} pct={100} value={base} tone="bg-slate-300" />
          <TravelBar label="提案の置き方" pct={optPct} value={r.travel_optimized} tone="bg-opbox-bar" />
        </div>
        <p className="mt-2 text-xs text-slate-500">
          歩く量の目安 ＝ 品目ごとの（よく出る数 × 出入口からの距離）の合計。
          {r.baseline_source === "current"
            ? "今の置き方と比べています。"
            : "今の置き方が分からないので、商品コード順に並べた場合と比べています。"}
          {r.baseline_source === "current" && (
            <> 参考：コード順に置いた場合は {num(r.travel_naive)}。</>
          )}
        </p>
        <p className="mt-1 text-xs text-slate-400">
          {r.volume_source === "master"
            ? `品目の容積を ${num(r.volume_items)} 品目で使いました（よく出る数が同じ品目どうしでは、小さい品目を近くに）。`
            : "品目の容積はまだ入っていないので、全部同じ大きさとして計算しました。"}
          よく出る品目ほど近くに置きます。棚は「何品目置けるか」で数えるので、容積で順番は逆にしません。
        </p>
      </section>

      <section className="card p-5">
        <h2 className="mb-1 text-lg font-bold text-heading">移し替えをすすめる品目</h2>
        <p className="mb-3 text-xs text-slate-500">
          {/* 計算に使った稼働日の数を出す（TP-BH12-06） */}
          {slottingDaysText(r.params, r.period_days).horizon}で減る歩く時間の人件費から、移し替え費用を引いて得になる品目だけです（得の大きい順）。
          ほかの品目をどかして入れるときは、どかす品目も「入れ替え」として一緒に出し、組の合計で損得を見ています。
          {slottingDaysText(r.params, r.period_days).basis}
        </p>
        {(r.warnings ?? []).map((w) => (
          <p key={w} className="mb-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
            {w}
          </p>
        ))}
        {r.current_source === "none" ? (
          <p className="text-sm text-slate-500">
            今の置き方が分からないため、移し替えの損得は出せません。出荷データに棚番の列を入れて取り込んでください。
          </p>
        ) : r.recommended_moves.length === 0 ? (
          <p className="text-sm text-slate-500">
            いまの条件では、得になる移し替えはありません。移し替え費用を下げるか、効果を見る日数を延ばすと出ることがあります。
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[520px] border-collapse text-sm">
              <thead>
                <tr className="bg-slate-100 text-heading">
                  <th className="px-2 py-1.5 text-left">商品</th>
                  <th className="px-2 py-1.5 text-right">距離（今→提案）</th>
                  <th className="px-2 py-1.5 text-left">移す先の棚</th>
                  <th className="px-2 py-1.5 text-right">減る時間</th>
                  <th className="px-2 py-1.5 text-right">差し引きの得</th>
                </tr>
              </thead>
              <tbody>
                {r.recommended_moves.map((m) => (
                  <tr key={m.item_code} className="border-b border-slate-100">
                    <td className="px-2 py-1.5">
                      <span className="font-mono text-xs text-slate-500">{m.item_code}</span>{" "}
                      {m.item_name ?? ""}
                    </td>
                    <td className="px-2 py-1.5 text-right tabular-nums">
                      {num(m.from_io)} → {num(m.to_io)}
                    </td>
                    <td className="px-2 py-1.5 font-mono text-xs">
                      {m.to_location}
                      {m.group_size > 1 && (
                        <span className="ml-1 font-sans text-[11px] text-slate-500">
                          （{num(m.group_size)}品目の入れ替え・組の得 {yen(m.group_net_benefit_jpy ?? 0)}）
                        </span>
                      )}
                    </td>
                    <td className="px-2 py-1.5 text-right tabular-nums">{(m.saved_sec / 3600).toFixed(1)} 時間</td>
                    <td className="px-2 py-1.5 text-right font-bold tabular-nums text-opbox-bar">
                      {yen(m.net_benefit_jpy)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {notRecommended > 0 && (
          <p className="mt-2 text-xs text-slate-400">
            ほかに {num(notRecommended)} 品目は置き場所が変わりますが、移し替えると損になるか、移す先の棚が空かないのですすめていません。
          </p>
        )}
      </section>

      <section className="card border-l-4 border-l-opbox-bar p-5">
        <h2 className="mb-3 text-lg font-bold text-heading">提案の置き方</h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[480px] border-collapse text-sm">
            <thead>
              <tr className="bg-slate-100 text-heading">
                <th className="px-2 py-1.5 text-center">ランク</th>
                <th className="px-2 py-1.5 text-left">商品</th>
                <th className="px-2 py-1.5 text-right">
                  {r.params?.frequency_basis === "lines" ? "出荷回数" : "出荷数"}
                </th>
                <th className="px-2 py-1.5 text-left">置く棚</th>
                <th className="px-2 py-1.5 text-right">I/O距離</th>
              </tr>
            </thead>
            <tbody>
              {r.placements.map((p) => (
                <tr key={p.item_code} className="border-b border-slate-100">
                  <td className="px-2 py-1.5 text-center">
                    <span className={`inline-block rounded px-2 py-0.5 text-xs font-bold ${RANK_COLOR[p.rank] ?? ""}`}>
                      {p.rank}
                    </span>
                  </td>
                  <td className="px-2 py-1.5">
                    <span className="font-mono text-xs text-slate-500">{p.item_code}</span>{" "}
                    {p.item_name ?? ""}
                  </td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{num(p.frequency)}</td>
                  <td className="px-2 py-1.5 font-mono text-xs">{p.location_code}</td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{p.io_distance}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {r.unplaced.length > 0 && (
          <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
            置き場所が決まらない品目：
            {r.unplaced
              .map((u) => {
                // 理由（区分が合う棚がない・棚が足りない）を品目ごとに出す（TP-BH15-11）
                const parts = [
                  u.storage_type ? `${STORAGE_LABEL[u.storage_type] ?? u.storage_type}の棚` : null,
                  u.reason ?? null,
                ].filter(Boolean);
                return parts.length ? `${u.item_code}（${parts.join("・")}）` : u.item_code;
              })
              .join(", ")}
            （棚を増やすか、「置ける品目数」を増やしてください。品目は荷姿に合う種類の棚にだけ置きます）
          </p>
        )}
      </section>
    </div>
  );
}

function CurrentPlacementNote({ r }: { r: Slotting }) {
  if (r.current_source === "request") {
    return (
      <p className="rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600">
        今の置き方は、指定された値（{num(r.current_matched)} 品目）を使いました。
      </p>
    );
  }
  const hasIssue = r.current_unmatched_count > 0 || r.current_missing > 0;
  return (
    <div className="rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600">
      {r.current_source === "wms" ? (
        <p>
          今の置き方は、出荷データの棚番から自動で読み取りました（一致 {num(r.current_matched)} 品目
          {r.current_unmatched_count > 0 && `・棚の一覧にない棚番 ${num(r.current_unmatched_count)} 件`}
          {r.current_missing > 0 && `・棚番なし ${num(r.current_missing)} 品目`}）。
        </p>
      ) : (
        <p>
          出荷データの棚番から今の置き方を読み取れませんでした
          {r.current_unmatched_count > 0
            ? `（棚の一覧にない棚番が ${num(r.current_unmatched_count)} 件）`
            : "（棚番の列がありません）"}
          。
        </p>
      )}
      {hasIssue && (
        <p className="mt-1 text-xs text-slate-500">
          読み取れなかった品目は、提案どおりに置くものとして比べています。
        </p>
      )}
      {r.current_unmatched.length > 0 && (
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-link">棚の一覧にない棚番を見る</summary>
          <ul className="mt-1 grid grid-cols-1 gap-x-4 sm:grid-cols-2">
            {r.current_unmatched.map((u) => (
              <li key={u.item_code} className="font-mono">
                {u.item_code} → {u.location_code}
              </li>
            ))}
          </ul>
          {r.current_unmatched_count > r.current_unmatched.length && (
            <p className="mt-1 text-slate-400">先頭 {num(r.current_unmatched.length)} 件だけ表示しています。</p>
          )}
          <p className="mt-1 text-slate-400">棚の一覧に同じ棚コードを登録すると、次の計算から使われます。</p>
        </details>
      )}
    </div>
  );
}

function TravelBar({
  label,
  pct,
  value,
  tone,
}: {
  label: string;
  pct: number;
  value: number;
  tone: string;
}) {
  return (
    <div className="flex items-center gap-3">
      <span className="w-28 shrink-0 text-xs text-slate-500">{label}</span>
      <div className="h-4 flex-1 overflow-hidden rounded bg-slate-100">
        <div className={`h-full ${tone}`} style={{ width: `${Math.max(2, pct)}%` }} />
      </div>
      <span className="w-24 text-right text-xs tabular-nums text-heading">
        {value.toLocaleString("ja-JP")}
      </span>
    </div>
  );
}
