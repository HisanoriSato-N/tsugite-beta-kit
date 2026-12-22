"use client";

// 物流ABC 見積もりエンジンの操作画面。
// センター（テナント）を選び、③フルコスト費目 と ②標準時間アクティビティ を
// 用意した上で、①見積もり診断シートに答えると 1個あたり原価・総額が出る。

import Link from "next/link";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  createActivity,
  createCostPool,
  createQuote,
  deleteActivity,
  deleteCostPool,
  getChargeRate,
  getQuote,
  listActivities,
  listCostPools,
} from "@/lib/api";
import type {
  Activity,
  AllocBasis,
  ChargeRate,
  CostKind,
  CostPeriod,
  CostPool,
  Quote,
  QuoteRequest,
  Strain,
} from "@/lib/types";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import QuoteHistory from "@/components/ops/QuoteHistory";
import { costRatioStyle } from "@/components/ops/CostRatioBadge";
import AllocationBreakdown from "@/components/ops/AllocationBreakdown";
import ActivityDriversForm from "@/components/ops/ActivityDriversForm";
import CostPoolEditor from "@/components/ops/CostPoolEditor";
import { BASIS_LABEL, DRIVER_FIELDS, PERIOD_LABEL, periodLabel } from "@/components/ops/costLabels";
import ActivityEditForm from "@/components/ops/ActivityEditForm";
import ObservationForm from "@/components/ops/ObservationForm";
import ManualImportForm from "@/components/ops/ManualImportForm";
import { STANDARD_CODES, STRAIN_LABEL } from "@/components/ops/standardTimeLabels";
import { costRatioText, pct, quoteShownParts, yen, yen2 } from "@/lib/format";
import { codeInUseMessage, codeOwner, conflictText, duplicateWarning, shadowedBy } from "@/lib/activityCodes";
import { nonFiniteWarning, secText } from "@/lib/nonFinite";
import { driverHints } from "@/lib/driverHints";
import { createLatestGate } from "@/lib/latest";

// 作業コードの候補（STANDARD_CODES）と作業強度のラベルは components/ops/standardTimeLabels.ts（W6）。

const COST_KIND_LABEL: Record<CostKind, string> = {
  labor: "人件費",
  space: "スペース費（地代・光熱・償却）",
  equipment: "設備費",
  material: "資材費",
  overhead: "本社・管理間接費",
};


export default function OpsPage() {
  const { centerId, center, reloadReadiness } = useOpsCenter();
  // W6: センターの時給を変えたら時間単価を読み直す（センター一覧の再読込で値が変わる）。
  const hourlyRate = center?.hourly_rate_jpy;
  const [activities, setActivities] = useState<Activity[]>([]);
  const [pools, setPools] = useState<CostPool[]>([]);
  const [rate, setRate] = useState<ChargeRate | null>(null);
  const [error, setError] = useState<string | null>(null);

  // 依頼の連番。センターを続けて切り替えたとき、前のセンターの応答で一覧を上書きしない（TP-BH20-03）。
  const loadGate = useRef(createLatestGate()).current;

  const reloadCenter = useCallback(async (cid: string) => {
    const token = loadGate.begin();
    if (!cid) return;
    const [a, p, r] = await Promise.all([
      listActivities(cid),
      listCostPools(cid),
      getChargeRate(cid),
    ]);
    if (!loadGate.isLatest(token)) return;
    setActivities(a);
    setPools(p);
    setRate(r);
    reloadReadiness().catch(() => undefined);
  }, [reloadReadiness, loadGate]);

  useEffect(() => {
    setActivities([]);
    setPools([]);
    setRate(null);
    if (!centerId) return;
    let cancelled = false;
    reloadCenter(centerId).catch((e) => !cancelled && setError(String(e?.message ?? e)));
    return () => {
      cancelled = true;
    };
  }, [centerId, hourlyRate, reloadCenter]);

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">
            物流ABC 見積もりエンジン
          </p>
          <h1 className="mt-1 text-3xl font-black text-heading">見積もり診断シート</h1>
          <p className="mt-1 text-sm text-slate-500">
            出荷スタイルを入力すると、標準時間×フルコストで 1個あたり物流コストと総額を算出します。
          </p>
        </div>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      {centerId && (
        <>
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <CostPanel
              centerId={centerId}
              pools={pools}
              rate={rate}
              onChanged={() => reloadCenter(centerId).catch((e) => setError(String(e)))}
              onError={setError}
            />
            <ActivityPanel
              centerId={centerId}
              activities={activities}
              rate={rate}
              onChanged={() => reloadCenter(centerId).catch((e) => setError(String(e)))}
              onError={setError}
            />
          </div>

          <AllocationBreakdown rate={rate} />

          <QuotePanel centerId={centerId} activities={activities} onError={setError} />
        </>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------
// ③ フルコスト費目 + チャージレート
// --------------------------------------------------------------------------
function CostPanel({
  centerId,
  pools,
  rate,
  onChanged,
  onError,
}: {
  centerId: string;
  pools: CostPool[];
  rate: ChargeRate | null;
  onChanged: () => void;
  onError: (msg: string) => void;
}) {
  const [kind, setKind] = useState<CostKind>("labor");
  const [name, setName] = useState("");
  const [amount, setAmount] = useState(0);
  const [period, setPeriod] = useState<CostPeriod>("monthly");
  const [basis, setBasis] = useState<AllocBasis>("time");
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function add() {
    if (!name.trim()) return;
    setBusy(true);
    try {
      await createCostPool(centerId, {
        kind,
        name: name.trim(),
        amount_jpy: amount,
        period: period === "monthly" ? null : period,
        alloc_basis: kind === "labor" ? "time" : basis,
      });
      setName("");
      setAmount(0);
      onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section id="cost-pools" className="card scroll-mt-4 border-l-4 border-l-opbox-bar p-5">
      <h2 className="text-lg font-bold text-heading">③ フルコスト設定（費目）</h2>
      <p className="mt-1 text-xs text-slate-500">
        費目ごとに振り分けの基準を選びます。作業時間の費目は時間単価に上乗せし、面積・稼働時間などの費目は作業へ直接振り分けます。
      </p>

      {rate && (
        <div className="mt-3 grid grid-cols-3 gap-2 rounded-md bg-opbox-bg p-3 text-center">
          <Stat label="直接時給" value={yen(rate.labor_rate_jpy)} />
          <Stat label="時間に上乗せ" value={pct(rate.time_overhead_ratio)} />
          <Stat label="時間単価" value={`${yen(rate.full_rate_jpy)}/時`} strong />
        </div>
      )}

      <ul className="mt-3 divide-y divide-slate-100">
        {pools.length === 0 && (
          <li className="py-2 text-sm text-slate-400">費目が未登録です（人件費だけの単価になります）。</li>
        )}
        {pools.map((p) =>
          editing === p.id ? (
            <li key={p.id} className="py-1.5">
              <CostPoolEditor
                pool={p}
                onSaved={() => {
                  setEditing(null);
                  onChanged();
                }}
                onCancel={() => setEditing(null)}
                onError={onError}
              />
            </li>
          ) : (
          <li key={p.id} className="flex items-center justify-between py-1.5 text-sm">
            <span>
              <span className="mr-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">
                {COST_KIND_LABEL[p.kind as CostKind] ?? p.kind}
              </span>
              {p.name}
              {nonFiniteWarning(p) && (
                <span className="mt-1 block text-xs text-red-700">{nonFiniteWarning(p)}</span>
              )}
              {p.kind !== "labor" && (
                <span className="ml-2 text-xs text-slate-400">
                  {BASIS_LABEL[p.alloc_basis as AllocBasis] ?? p.alloc_basis}で振り分け
                </span>
              )}
            </span>
            <span className="flex items-center gap-3">
              <span className="tabular-nums">
                {yen(p.amount_jpy)}
                <span className="ml-1 text-xs text-slate-400">{periodLabel(p.period)}</span>
              </span>
              <button
                type="button"
                onClick={() => setEditing(p.id)}
                className="text-xs text-opbox-bar hover:underline"
              >
                編集
              </button>
              <button
                type="button"
                onClick={async () => {
                  try {
                    await deleteCostPool(p.id);
                    onChanged();
                  } catch (e) {
                    onError(e instanceof Error ? e.message : String(e));
                  }
                }}
                className="text-xs text-slate-400 hover:text-safety"
                aria-label="削除"
              >
                ✕
              </button>
            </span>
          </li>
          ),
        )}
      </ul>

      <div className="mt-3 flex flex-wrap items-end gap-2">
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value as CostKind)}
          className="rounded-md border border-slate-300 px-2 py-2 text-sm"
        >
          {(Object.keys(COST_KIND_LABEL) as CostKind[]).map((k) => (
            <option key={k} value={k}>
              {COST_KIND_LABEL[k]}
            </option>
          ))}
        </select>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="費目名"
          className="w-28 rounded-md border border-slate-300 px-3 py-2 text-sm"
        />
        <input
          type="number"
          min={0}
          value={amount}
          onChange={(e) => setAmount(Number(e.target.value) || 0)}
          placeholder="金額(円)"
          className="w-32 rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
        />
        <select
          value={period}
          onChange={(e) => setPeriod(e.target.value as CostPeriod)}
          className="rounded-md border border-slate-300 px-2 py-2 text-sm"
          aria-label="期間"
        >
          {(Object.keys(PERIOD_LABEL) as CostPeriod[]).map((p) => (
            <option key={p} value={p}>
              {PERIOD_LABEL[p]}
            </option>
          ))}
        </select>
        {kind !== "labor" && (
          <select
            value={basis}
            onChange={(e) => setBasis(e.target.value as AllocBasis)}
            className="rounded-md border border-slate-300 px-2 py-2 text-sm"
            aria-label="振り分けの基準"
          >
            {(Object.keys(BASIS_LABEL) as AllocBasis[]).map((b) => (
              <option key={b} value={b}>
                {BASIS_LABEL[b]}で振り分け
              </option>
            ))}
          </select>
        )}
        <button
          type="button"
          onClick={add}
          disabled={busy || !name.trim()}
          className="btn-secondary !py-2 disabled:opacity-60"
        >
          費目追加
        </button>
      </div>
    </section>
  );
}

// --------------------------------------------------------------------------
// ② 標準時間アクティビティ
// --------------------------------------------------------------------------
function ActivityPanel({
  centerId,
  activities,
  rate,
  onChanged,
  onError,
}: {
  centerId: string;
  activities: Activity[];
  rate: ChargeRate | null;
  onChanged: () => void;
  onError: (msg: string) => void;
}) {
  // 行ごとに開く入力欄: drivers = 振り分けの数値（W5）、edit = 編集、observe = 実測から作る（W6）。
  const [editing, setEditing] = useState<{ id: string; mode: "drivers" | "edit" | "observe" } | null>(
    null,
  );
  const [importing, setImporting] = useState(false);
  const toggle = (id: string, mode: "drivers" | "edit" | "observe") =>
    setEditing(editing?.id === id && editing.mode === mode ? null : { id, mode });
  // W5: 振り分けの数値の注意。空欄は「その作業は使わない（0）」なので、費目が作業時間での
  // 代わりの配分（fallback_time）になっているときだけ、原因の作業に出す（TP-BH8-02）。
  const missingHints = (a: Activity): string[] => driverHints(a, activities, rate, DRIVER_FIELDS);

  // 追加フォームの初期コードは先頭の PICK-PALLET（並びは api/app/engines/quote.py と同じ）。
  const [code, setCode] = useState(STANDARD_CODES[0].code);
  const [name, setName] = useState("");
  const [netSec, setNetSec] = useState(0);
  const [strain, setStrain] = useState<Strain>("normal");
  const [material, setMaterial] = useState(0);
  const [busy, setBusy] = useState(false);
  // 修正 O2: 作業追加の 409（同時に同じコードが足された場合など）をフォームの下に出す。
  const [addError, setAddError] = useState<string | null>(null);
  const takenBy = codeOwner(code, activities);

  const codeLabel = useMemo(
    () => STANDARD_CODES.find((c) => c.code === code)?.label ?? "",
    [code],
  );

  async function add() {
    if (takenBy) return;
    setBusy(true);
    setAddError(null);
    try {
      await createActivity(centerId, {
        code,
        name: name.trim() || codeLabel,
        net_sec: netSec,
        strain,
        material_cost_jpy: material,
        uom: "回",
      });
      setName("");
      setNetSec(0);
      setMaterial(0);
      onChanged();
    } catch (e) {
      const conflict = conflictText(e);
      if (conflict) setAddError(conflict);
      if (conflict) onChanged(); // 一覧を読み直して、使用中の作業を見せる
      else onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const definedCodes = new Set(activities.map((a) => a.code));

  return (
    <section id="activities" className="card scroll-mt-4 border-l-4 border-l-opbox-bar p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h2 className="text-lg font-bold text-heading">② 標準時間アクティビティ</h2>
        <button
          type="button"
          onClick={() => setImporting((v) => !v)}
          className="text-xs text-opbox-bar hover:underline"
        >
          {importing ? "取り込みを閉じる" : "マニュアルから取り込む"}
        </button>
      </div>
      <p className="mt-1 text-xs text-slate-500">
        正味時間＋作業強度から標準時間（＝正味×(1+余裕率)）を自動算出します。［実測から作る］で測った秒数からも作れます。
      </p>
      {importing && (
        <ManualImportForm
          centerId={centerId}
          activities={activities}
          onImported={() => {
            setImporting(false);
            onChanged();
          }}
          onCancel={() => setImporting(false)}
          onError={onError}
        />
      )}

      <div className="mt-3 overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="bg-slate-100 text-heading">
              <th className="px-2 py-1.5 text-left">コード / 名称</th>
              <th className="px-2 py-1.5 text-right">正味</th>
              <th className="px-2 py-1.5 text-right">余裕</th>
              <th className="px-2 py-1.5 text-right">標準時間</th>
              <th className="px-2 py-1.5 text-right">資材費</th>
              <th className="px-2 py-1.5"></th>
            </tr>
          </thead>
          <tbody>
            {activities.length === 0 && (
              <tr>
                <td colSpan={6} className="px-2 py-3 text-slate-400">
                  未登録です。下のフォームか、右上の「マニュアルから取り込む」で足せます。
                </td>
              </tr>
            )}
            {activities.map((a) => (
              <Fragment key={a.id}>
              <tr className="border-b border-slate-100">
                <td className="px-2 py-1.5">
                  {a.code && (
                    <span className="mr-1.5 rounded bg-opbox-bg px-1.5 py-0.5 font-mono text-xs text-opbox-bar">
                      {a.code}
                    </span>
                  )}
                  {a.name}
                  {a.sample_n != null && (
                    <span className="mt-0.5 block text-xs text-slate-500">
                      実測 {a.sample_n}回・ばらつき {pct(a.cv)}
                      {a.required_n != null && a.sample_n < a.required_n
                        ? `（あと ${a.required_n - a.sample_n} 回で確か）`
                        : ""}
                    </span>
                  )}
                  {a.allowance_warning && (
                    <span className="mt-0.5 block rounded bg-amber-50 px-1.5 py-0.5 text-xs text-amber-800">
                      {a.allowance_warning}
                    </span>
                  )}
                  {duplicateWarning(a) && (
                    <span className="mt-0.5 block rounded bg-red-50 px-1.5 py-0.5 text-xs text-red-800">
                      {duplicateWarning(a)}
                    </span>
                  )}
                  {nonFiniteWarning(a) && (
                    <span className="mt-0.5 block rounded bg-red-50 px-1.5 py-0.5 text-xs text-red-800">
                      {nonFiniteWarning(a)}
                    </span>
                  )}
                  {shadowedBy(a, activities) && (
                    <span className="mt-0.5 block rounded bg-amber-50 px-1.5 py-0.5 text-xs text-amber-800">
                      同じコードの『{shadowedBy(a, activities)?.name}』が先にあるため、この作業は見積に使われません。
                      どちらかのコードを直してください。
                    </span>
                  )}
                  {missingHints(a).map((h) => (
                    <span key={h} className="mt-0.5 block text-xs text-amber-700">
                      {h}
                    </span>
                  ))}
                </td>
                <td className="px-2 py-1.5 text-right tabular-nums">{secText(a.net_sec)}</td>
                <td
                  className={`px-2 py-1.5 text-right tabular-nums ${a.allowance_warning ? "bg-amber-50 text-amber-800" : ""}`}
                >
                  {pct(a.allowance_pct)}
                </td>
                <td className="px-2 py-1.5 text-right font-bold tabular-nums">
                  {secText(a.std_sec)}
                </td>
                <td className="px-2 py-1.5 text-right tabular-nums">{yen(a.material_cost_jpy)}</td>
                <td className="whitespace-nowrap px-2 py-1.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggle(a.id, "edit")}
                    className="mr-2 text-xs text-opbox-bar hover:underline"
                  >
                    編集
                  </button>
                  <button
                    type="button"
                    onClick={() => toggle(a.id, "observe")}
                    className="mr-2 text-xs text-opbox-bar hover:underline"
                  >
                    実測から作る
                  </button>
                  <button
                    type="button"
                    onClick={() => toggle(a.id, "drivers")}
                    className="mr-2 text-xs text-opbox-bar hover:underline"
                  >
                    数値
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await deleteActivity(a.id);
                        onChanged();
                      } catch (e) {
                        onError(e instanceof Error ? e.message : String(e));
                      }
                    }}
                    className="text-xs text-slate-400 hover:text-safety"
                    aria-label="削除"
                  >
                    ✕
                  </button>
                </td>
              </tr>
              {editing?.id === a.id && (
                <tr className="border-b border-slate-100">
                  <td colSpan={6} className="px-2 py-2">
                    {editing.mode === "drivers" && (
                      <ActivityDriversForm
                        activity={a}
                        onSaved={() => {
                          setEditing(null);
                          onChanged();
                        }}
                        onCancel={() => setEditing(null)}
                        onError={onError}
                      />
                    )}
                    {editing.mode === "edit" && (
                      <ActivityEditForm
                        activity={a}
                        activities={activities}
                        onSaved={() => {
                          setEditing(null);
                          onChanged();
                        }}
                        onCancel={() => setEditing(null)}
                        onError={onError}
                      />
                    )}
                    {editing.mode === "observe" && (
                      <ObservationForm
                        activity={a}
                        onSaved={() => {
                          setEditing(null);
                          onChanged();
                        }}
                        onCancel={() => setEditing(null)}
                        onError={onError}
                      />
                    )}
                  </td>
                </tr>
              )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          コード
          <select
            value={code}
            onChange={(e) => {
              setCode(e.target.value);
              setAddError(null);
            }}
            className="rounded-md border border-slate-300 px-2 py-2 text-sm text-heading"
          >
            {STANDARD_CODES.map((c) => (
              <option key={c.code} value={c.code}>
                {c.code}
                {definedCodes.has(c.code) ? " ✓" : ""}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          名称（任意）
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={codeLabel}
            className="rounded-md border border-slate-300 px-3 py-2 text-sm"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          作業強度
          <select
            value={strain}
            onChange={(e) => setStrain(e.target.value as Strain)}
            className="rounded-md border border-slate-300 px-2 py-2 text-sm text-heading"
          >
            {(Object.keys(STRAIN_LABEL) as Strain[]).map((s) => (
              <option key={s} value={s}>
                {STRAIN_LABEL[s]}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          正味時間（秒/回）
          <input
            type="number"
            min={0}
            step={0.1}
            value={netSec}
            onChange={(e) => setNetSec(Number(e.target.value) || 0)}
            className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          資材費（円/回）
          <input
            type="number"
            min={0}
            value={material}
            onChange={(e) => setMaterial(Number(e.target.value) || 0)}
            className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
          />
        </label>
        {takenBy && (
          <p className="col-span-2 text-xs text-amber-700 sm:col-span-3">{codeInUseMessage(code, takenBy)}</p>
        )}
        {addError && (
          <p role="alert" className="col-span-2 text-xs text-red-700 sm:col-span-3">
            {addError}
          </p>
        )}
        <div className="flex items-end">
          <button
            type="button"
            onClick={add}
            disabled={busy || takenBy != null}
            className="btn-secondary !py-2 w-full disabled:opacity-60"
          >
            作業追加
          </button>
        </div>
      </div>
    </section>
  );
}

// --------------------------------------------------------------------------
// ① 見積もり診断シート + 結果
// --------------------------------------------------------------------------
function QuotePanel({
  centerId,
  activities,
  onError,
}: {
  centerId: string;
  activities: Activity[];
  onError: (msg: string) => void;
}) {
  const [customer, setCustomer] = useState("");
  const [pallet, setPallet] = useState(0);
  const [caseShare, setCaseShare] = useState(0.5);
  const [piece, setPiece] = useState(0.5);
  const [wrap, setWrap] = useState(false);
  const [insertCount, setInsertCount] = useState(0);
  const [splitUnit, setSplitUnit] = useState(0);
  const [inspect, setInspect] = useState<"all" | "sample" | "none">("none");
  const [monthlyQty, setMonthlyQty] = useState(30000);
  const [storageUnits, setStorageUnits] = useState(0);
  const [storagePrice, setStoragePrice] = useState(5000);
  const [shipping, setShipping] = useState(0);
  const [sga, setSga] = useState(0.1);
  const [margin, setMargin] = useState(0.15);
  const [cargoValue, setCargoValue] = useState<number | "">("");
  const [busy, setBusy] = useState(false);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [historyKey, setHistoryKey] = useState(0);

  // 荷姿の割合の合計（API と同じく 100%±1% を正とする）。
  const mixTotal = pallet + caseShare + piece;
  const mixOk = Math.abs(mixTotal - 1) <= 0.01 + 1e-9;
  const qtyOk = monthlyQty > 0;

  useEffect(() => {
    setQuote(null);
  }, [centerId]);

  async function openQuote(q: Quote) {
    if (!q.id) return;
    try {
      setQuote(await getQuote(q.id));
    } catch (e) {
      onError(e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e));
    }
  }

  async function run() {
    if (!mixOk) {
      onError(`荷姿の割合（パレット・ケース・バラ）の合計を100%にしてください（今は ${Math.round(mixTotal * 1000) / 10}%）`);
      return;
    }
    if (!qtyOk) {
      onError("月の出荷数を入力してください");
      return;
    }
    setBusy(true);
    try {
      const req: QuoteRequest = {
        customer: customer.trim() || null,
        pack_mix: { pallet, case: caseShare, piece },
        split_unit: splitUnit,
        wrap,
        insert_count: insertCount,
        inspect,
        pack: true,
        monthly_qty: monthlyQty,
        storage_units: storageUnits,
        storage_unit_price_jpy: storagePrice,
        shipping_jpy_per_unit: shipping,
        sga_pct: sga,
        margin_pct: margin,
        cargo_value_per_unit_jpy: cargoValue === "" ? null : cargoValue,
      };
      setQuote(await createQuote(centerId, req));
      setHistoryKey((k) => k + 1);
    } catch (e) {
      onError(e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const hasActivities = activities.length > 0;

  return (
    <section className="mt-6">
      <h2 className="mb-3 border-b-2 border-slate-200 pb-2 text-xl font-black text-heading">
        ① 見積もり診断シート
      </h2>

      {!hasActivities && (
        <p className="mb-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          先に②で標準時間アクティビティを登録してください（未登録の作業は見積もりから除外されます）。
        </p>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* 入力 */}
        <div className="card p-5">
          <label className="mb-3 flex flex-col gap-1 text-sm">
            <span className="font-bold text-heading">顧客名（任意）</span>
            <input
              value={customer}
              onChange={(e) => setCustomer(e.target.value)}
              maxLength={200}
              placeholder="西村商店"
              className="rounded-md border border-slate-300 px-3 py-2"
            />
          </label>

          <p className="mb-1 text-xs font-bold text-slate-500">出荷荷姿の内訳（割合）</p>
          <div className="mb-3 grid grid-cols-3 gap-2">
            <NumField label="パレット" value={pallet} step={0.1} onChange={setPallet} />
            <NumField label="ケース" value={caseShare} step={0.1} onChange={setCaseShare} />
            <NumField label="バラ" value={piece} step={0.1} onChange={setPiece} />
          </div>
          <p
            className={`-mt-2 mb-3 text-xs font-bold ${mixOk ? "text-emerald-700" : "text-red-600"}`}
            aria-live="polite"
          >
            {mixOk
              ? `合計 ${Math.round(mixTotal * 1000) / 10}%`
              : `合計 ${Math.round(mixTotal * 1000) / 10}% — 合計を100%に（例: ケース 0.6・バラ 0.4）`}
          </p>

          <div className="mb-3 grid grid-cols-2 gap-2">
            <label className="flex items-center gap-2 text-sm text-heading">
              <input
                type="checkbox"
                checked={wrap}
                onChange={(e) => setWrap(e.target.checked)}
                className="h-4 w-4"
              />
              ラッピングあり
            </label>
            <label className="flex flex-col gap-1 text-xs text-slate-500">
              封入点数
              <input
                type="number"
                min={0}
                value={insertCount}
                onChange={(e) => setInsertCount(Number(e.target.value) || 0)}
                className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-slate-500">
              小分け単位（0=無し）
              <input
                type="number"
                min={0}
                value={splitUnit}
                onChange={(e) => setSplitUnit(Number(e.target.value) || 0)}
                className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-slate-500">
              検品
              <select
                value={inspect}
                onChange={(e) => setInspect(e.target.value as "all" | "sample" | "none")}
                className="rounded-md border border-slate-300 px-2 py-2 text-sm text-heading"
              >
                <option value="none">なし</option>
                <option value="sample">抜取</option>
                <option value="all">全数</option>
              </select>
            </label>
          </div>

          <p className="mb-1 text-xs font-bold text-slate-500">物量・保管・配送</p>
          <div className="mb-3 grid grid-cols-2 gap-2">
            <NumField label="想定出荷量（個/月）" value={monthlyQty} step={1000} onChange={setMonthlyQty} />
            <NumField label="配送費（円/個）" value={shipping} onChange={setShipping} />
            <NumField label="保管数量（坪/PL）" value={storageUnits} onChange={setStorageUnits} />
            <NumField label="保管単価（円/月）" value={storagePrice} step={500} onChange={setStoragePrice} />
          </div>

          <p className="mb-1 text-xs font-bold text-slate-500">上乗せ・妥当性</p>
          <div className="grid grid-cols-3 gap-2">
            <NumField label="販管費率" value={sga} step={0.05} onChange={setSga} />
            <NumField label="目標利益率" value={margin} step={0.05} onChange={setMargin} />
            <label className="flex flex-col gap-1 text-xs text-slate-500">
              貨物金額（円/個）
              <input
                type="number"
                min={0}
                value={cargoValue}
                onChange={(e) =>
                  setCargoValue(e.target.value === "" ? "" : Number(e.target.value) || 0)
                }
                placeholder="任意"
                className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
              />
            </label>
          </div>

          <button
            type="button"
            onClick={run}
            disabled={busy || !mixOk || !qtyOk}
            className="btn-primary mt-4 w-full disabled:opacity-60"
          >
            {busy ? "計算中…" : "見積もりを算出"}
          </button>
          {!qtyOk && <p className="mt-1 text-xs text-red-600">月の出荷数を入力してください</p>}
        </div>

        {/* 結果 */}
        <QuoteResult quote={quote} />
      </div>

      <div className="card mt-6 p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-base font-black text-heading">見積もり履歴</h3>
          <Link href="/ops/quotes" className="text-xs">
            履歴をすべて見る
          </Link>
        </div>
        <QuoteHistory
          centerId={centerId}
          refreshKey={historyKey}
          onOpen={openQuote}
          onDeleted={(id) => setQuote((cur) => (cur?.id === id ? null : cur))}
          onError={onError}
        />
      </div>
    </section>
  );
}

function QuoteResult({ quote }: { quote: Quote | null }) {
  if (!quote) {
    return (
      <div className="card flex items-center justify-center p-5 text-sm text-slate-400">
        左のシートに答えて「見積もりを算出」を押すと、ここに 1個あたり原価と総額が出ます。
      </div>
    );
  }
  // 修正 O3: 壊れた値（null）は 0 として棒の長さだけ計算する（数字の欄は「—」）
  // TP-BH14-05: 3つの欄の表示の和を「1個あたり原価」の表示に、明細の金額/個の和を作業原価の表示にそろえる
  const shown = quoteShownParts(
    [quote.work_cost_per_unit_jpy, quote.storage_per_unit_jpy, quote.shipping_per_unit_jpy],
    quote.per_unit_cost_jpy,
    quote.lines.map((l) => l.amount_jpy),
  );
  const comp: { label: string; v: number; shown: number | null | undefined }[] = [
    { label: "作業原価", v: quote.work_cost_per_unit_jpy ?? 0, shown: shown.parts[0] },
    { label: "保管費", v: quote.storage_per_unit_jpy ?? 0, shown: shown.parts[1] },
    { label: "配送費", v: quote.shipping_per_unit_jpy ?? 0, shown: shown.parts[2] },
  ];
  const total = Math.max(1, quote.per_unit_cost_jpy ?? 0);

  return (
    <div className="card border-l-4 border-l-opbox-bar p-5">
      {nonFiniteWarning(quote) && (
        <p className="mb-3 rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">{nonFiniteWarning(quote)}</p>
      )}
      <div className="grid grid-cols-2 gap-3">
        <Stat label="1個あたり原価" value={yen2(quote.per_unit_cost_jpy)} />
        <Stat label="見積単価（利益込）" value={yen2(quote.per_unit_price_jpy)} strong />
        <Stat label="想定出荷量" value={quote.monthly_qty == null ? "—" : `${quote.monthly_qty.toLocaleString("ja-JP")} 個/月`} />
        <Stat label="月間総額" value={yen(quote.total_jpy)} strong />
      </div>

      {quote.cost_ratio != null && (
        <div className={`mt-3 rounded-md border px-3 py-2 text-sm ${costRatioStyle(quote.cost_ratio_band).cls}`}>
          物流費率 <b className="tabular-nums">{costRatioText(quote.cost_ratio)}</b>（貨物金額比）—{" "}
          {quote.cost_ratio_band === "low"
            ? "3%未満です。作業や費用の抜けがないか確認してください。"
            : quote.cost_ratio_band === "high"
              ? "8%を超えています。作業内容か単価の見直し候補です。"
              : "目安（3〜8%）の範囲です。"}
        </div>
      )}

      <p className="mt-4 mb-1 text-xs font-bold text-slate-500">1個あたり原価の構成</p>
      <div className="flex h-3 w-full overflow-hidden rounded bg-slate-100">
        {comp.map((c) => (
          <div
            key={c.label}
            className="h-full"
            style={{
              width: `${(c.v / total) * 100}%`,
              backgroundColor:
                c.label === "作業原価" ? "#1A56DB" : c.label === "保管費" ? "#60A5FA" : "#93C5FD",
            }}
            title={`${c.label} ${yen2(c.shown)}`}
          />
        ))}
      </div>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
        {comp.map((c) => (
          <span key={c.label}>
            {c.label} <span className="tabular-nums text-heading">{yen2(c.shown)}</span>
          </span>
        ))}
      </div>

      {quote.lines.length > 0 && (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="bg-slate-100 text-heading">
                <th className="px-2 py-1.5 text-left">アクティビティ</th>
                <th className="px-2 py-1.5 text-right">回数</th>
                <th className="px-2 py-1.5 text-right">単価</th>
                <th className="px-2 py-1.5 text-right">金額/個</th>
              </tr>
            </thead>
            <tbody>
              {quote.lines.map((l, i) => (
                <tr key={i} className="border-b border-slate-100">
                  <td className="px-2 py-1.5">{l.label}</td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{l.occurrences}</td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{yen2(l.unit_rate_jpy)}</td>
                  <td className="px-2 py-1.5 text-right font-bold tabular-nums">
                    {yen2(shown.lines[i])}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {quote.missing_codes.length > 0 && (
        <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          未登録のため除外：{quote.missing_codes.join(", ")}（②で標準時間を登録すると反映されます）
        </p>
      )}

      {(quote.notes ?? []).length > 0 && (
        <ul className="mt-3 space-y-1 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          {(quote.notes ?? []).map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}

      {quote.id && (
        <div className="mt-4 flex justify-end">
          <Link href={`/ops/quotes/${quote.id}/print`} className="btn-secondary !py-2 no-underline">
            内訳書を開く（印刷）
          </Link>
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------
// 小物
// --------------------------------------------------------------------------
function Stat({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div>
      <p className="text-xs text-slate-500">{label}</p>
      <p className={`tabular-nums ${strong ? "text-xl font-black text-opbox-bar" : "text-base font-bold text-heading"}`}>
        {value}
      </p>
    </div>
  );
}

function NumField({
  label,
  value,
  onChange,
  step,
}: {
  label: string;
  value: number;
  onChange: (n: number) => void;
  step?: number;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs text-slate-500">
      {label}
      <input
        type="number"
        min={0}
        step={step ?? 1}
        value={value}
        onChange={(e) => onChange(Number(e.target.value) || 0)}
        className="rounded-md border border-slate-300 px-3 py-2 text-right text-sm tabular-nums"
      />
    </label>
  );
}
