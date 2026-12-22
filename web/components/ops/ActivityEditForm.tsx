"use client";

// W6: 作業の行内編集（名前・コード・単位・作業強度・正味秒・余裕率・資材費）。
// 保存は PATCH /api/ops/activities/{id}。標準時間はサーバが 正味×(1+余裕率) で出し直す
// （正味時間・余裕率を変えたときだけ。変えていない欄は今の値のまま送らないか、同じ値を送る）。
// TP-BH8-01: ほかの作業が使っているコードに変えるときは、置き換えるか・コードを変えないかを選ぶ。

import { useState } from "react";
import { patchActivity } from "@/lib/api";
import { codeOwner, codeTakenMessage } from "@/lib/activityCodes";
import { numFromInput, parseNonNegNumber, pctFromInput, pctInputText } from "@/lib/inputs";
import type { Activity, ActivityPatch, Strain } from "@/lib/types";
import { STANDARD_CODES, STRAIN_LABEL } from "./standardTimeLabels";
import { inputText } from "@/lib/nonFinite";

export default function ActivityEditForm({
  activity,
  activities,
  onSaved,
  onCancel,
  onError,
}: {
  activity: Activity;
  activities: Activity[];
  onSaved: () => void;
  onCancel: () => void;
  onError: (msg: string) => void;
}) {
  const [name, setName] = useState(activity.name);
  const [code, setCode] = useState(activity.code ?? "");
  const [uom, setUom] = useState(activity.uom);
  const [strain, setStrain] = useState<Strain>(
    (Object.keys(STRAIN_LABEL) as Strain[]).includes(activity.strain as Strain)
      ? (activity.strain as Strain)
      : "normal",
  );
  // 修正 O3: 壊れた値（null）は空欄から入れ直す
  const netInitial = inputText(activity.net_sec);
  const [netSec, setNetSec] = useState(netInitial);
  // 保存してある値と同じ桁で出す（小数1桁に丸めると、名前だけ直しても余裕率と標準時間が変わる。TP-BH10-05）
  const allowanceInitial = pctInputText(activity.allowance_pct);
  const [allowance, setAllowance] = useState(allowanceInitial);
  const [material, setMaterial] = useState(inputText(activity.material_cost_jpy));
  const [busy, setBusy] = useState(false);
  const [onTaken, setOnTaken] = useState<"replace" | "keep" | null>(null);
  const newCode = code.trim();
  const owner = newCode && newCode !== (activity.code ?? "") ? codeOwner(newCode, activities, activity.id) : null;
  const needChoice = owner != null && onTaken == null;

  // 空欄・読めない値は null（0 にしない。TP-BH6-09）
  const allowNum = parseNonNegNumber(allowance);
  const outOfRange = allowNum != null && (allowNum < 16 || allowNum > 30);

  async function save() {
    if (!name.trim()) {
      onError("名前を入れてください");
      return;
    }
    // 欄を変えていなければ net_sec を送らない（標準時間を直接入れた作業で 0 秒にしない。TP-BH11-04）
    const netIn = numFromInput(netSec, netInitial, activity.net_sec);
    const net = netIn.changed ? parseNonNegNumber(netSec) : netIn.value;
    const mat = parseNonNegNumber(material);
    if (!netSec.trim()) {
      onError("正味時間を入れてください");
      return;
    }
    if (net == null) {
      onError("正味時間は0以上の秒数で入力してください");
      return;
    }
    if (!allowance.trim()) {
      onError("余裕率を入れてください");
      return;
    }
    if (allowNum == null || allowNum > 100) {
      onError("余裕率は0〜100%で入力してください");
      return;
    }
    if (!material.trim()) {
      onError("資材費を入れてください（なければ 0）");
      return;
    }
    if (mat == null) {
      onError("資材費は0以上で入力してください");
      return;
    }
    if (needChoice) {
      onError("コードを置き換えるか、変えないかを選んでください");
      return;
    }
    const keepCode = owner != null && onTaken === "keep";
    const payload: ActivityPatch = {
      name: name.trim(),
      code: keepCode ? activity.code : newCode || null,
      uom: uom.trim() || activity.uom,
      material_cost_jpy: mat,
    };
    if (netIn.changed) payload.net_sec = net;
    if (owner && onTaken === "replace") payload.replace_code = true;
    if (strain !== activity.strain) payload.strain = strain;
    // 作業強度だけ変えたときは、その強度の余裕率に合わせる（余裕率を直接変えたらそちらを優先）。
    // 欄を変えていなければ保存してある値をそのまま送る（TP-BH10-05）
    const allowValue = pctFromInput(allowance, allowanceInitial, activity.allowance_pct) ?? allowNum / 100;
    const allowChanged =
      activity.allowance_pct == null || Math.abs(allowValue - activity.allowance_pct) > 1e-9;
    if (allowChanged || strain === activity.strain) payload.allowance_pct = allowValue;
    setBusy(true);
    try {
      await patchActivity(activity.id, payload);
      onSaved();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const input = "rounded-md border border-slate-300 px-2 py-1.5 text-sm";
  return (
    <div className="rounded-md bg-opbox-bg p-3">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <label className="flex flex-col gap-1 text-xs text-slate-500 sm:col-span-2">
          名前
          <input value={name} onChange={(e) => setName(e.target.value)} className={input} />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          コード
          <input
            value={code}
            onChange={(e) => {
              setCode(e.target.value);
              setOnTaken(null);
            }}
            list="w6-standard-codes"
            className={`${input} font-mono`}
          />
          <datalist id="w6-standard-codes">
            {STANDARD_CODES.map((c) => (
              <option key={c.code} value={c.code}>
                {c.label}
              </option>
            ))}
          </datalist>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          単位
          <input value={uom} onChange={(e) => setUom(e.target.value)} className={input} />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500 sm:col-span-2">
          作業強度
          <select
            value={strain}
            onChange={(e) => setStrain(e.target.value as Strain)}
            className={`${input} text-heading`}
          >
            {(Object.keys(STRAIN_LABEL) as Strain[]).map((s) => (
              <option key={s} value={s}>
                {STRAIN_LABEL[s]}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          正味時間（秒）
          <input
            type="number"
            min={0}
            step="any"
            value={netSec}
            onChange={(e) => setNetSec(e.target.value)}
            className={`${input} text-right tabular-nums`}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          余裕率（%）
          <input
            type="number"
            min={0}
            max={100}
            step="any"
            value={allowance}
            onChange={(e) => setAllowance(e.target.value)}
            className={`${input} text-right tabular-nums`}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          資材費（円/回）
          <input
            type="number"
            min={0}
            step="any"
            value={material}
            onChange={(e) => setMaterial(e.target.value)}
            className={`${input} text-right tabular-nums`}
          />
        </label>
      </div>
      {outOfRange && (
        <p className="mt-2 text-xs text-amber-700">
          余裕率の目安は 16〜30% です。外れていても保存できます。
        </p>
      )}
      {owner && (
        <div className="mt-2 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800">
          <p>{codeTakenMessage(newCode, owner)}</p>
          <label className="mt-1 flex items-center gap-1.5">
            <input
              type="radio"
              name={`w6-edit-taken-${activity.id}`}
              checked={onTaken === "replace"}
              onChange={() => setOnTaken("replace")}
            />
            置き換える（見積にはこの作業を使う。『{owner.name}』はコードなしで残ります）
          </label>
          <label className="mt-1 flex items-center gap-1.5">
            <input
              type="radio"
              name={`w6-edit-taken-${activity.id}`}
              checked={onTaken === "keep"}
              onChange={() => setOnTaken("keep")}
            />
            コードは変えない（{activity.code ? `${activity.code} のまま` : "コードなしのまま"}）
          </label>
        </div>
      )}
      {code.trim() && !STANDARD_CODES.some((c) => c.code === code.trim()) && (
        <p className="mt-1 text-xs text-slate-500">
          このコードは見積の作業に入りません（見積で使うのは {STANDARD_CODES.map((c) => c.code).join("・")}）。
        </p>
      )}
      <div className="mt-2 flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="text-xs text-slate-500 hover:underline">
          やめる
        </button>
        <button
          type="button"
          onClick={save}
          disabled={busy || needChoice}
          className="btn-secondary !py-1.5 text-xs disabled:opacity-60"
        >
          保存
        </button>
      </div>
    </div>
  );
}
