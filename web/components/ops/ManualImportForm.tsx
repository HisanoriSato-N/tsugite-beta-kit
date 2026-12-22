"use client";

// W6: マニュアルから作業を取り込む。
// マニュアルを選ぶ → 作業コード・名前（任意）→ POST /centers/{cid}/activities/from-manual/{mid}。
// 正味時間は動画の長さと手順の開始時刻から出す（サーバ側。余裕率は中作業 20%）。
// コード・名前を入れたときは、取り込んだあと PATCH で付け直す。
// マニュアルの候補は W3 の GET /api/learning/manual-options（最大100件・名前で絞り込み）。
// TP-BH8-01: 使用中のコード（✓）を選んだら、置き換えるか・コードを付けないかを選ぶまで取り込まない
// （見積は同じコードの先の作業しか使わないので、黙って重ねると取り込んだ作業が使われない）。

import { useEffect, useState } from "react";
import { importActivityFromManual, listManualOptions, patchActivity } from "@/lib/api";
import { codeOwner, codeTakenMessage } from "@/lib/activityCodes";
import type { Activity, ManualOption } from "@/lib/types";
import { STANDARD_CODES } from "./standardTimeLabels";

export default function ManualImportForm({
  centerId,
  activities,
  onImported,
  onCancel,
  onError,
}: {
  centerId: string;
  activities: Activity[];
  onImported: () => void;
  onCancel: () => void;
  onError: (msg: string) => void;
}) {
  const [q, setQ] = useState("");
  const [options, setOptions] = useState<ManualOption[] | null>(null);
  const [manualId, setManualId] = useState("");
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  // 使用中のコードを選んだときの扱い（null = まだ選んでいない）
  const [onTaken, setOnTaken] = useState<"replace" | "skip" | null>(null);
  const owner = code ? codeOwner(code, activities) : null;
  const needChoice = owner != null && onTaken == null;

  useEffect(() => {
    let cancelled = false;
    const t = setTimeout(() => {
      listManualOptions(q.trim() || undefined)
        .then((rows) => {
          if (cancelled) return;
          setOptions(rows);
          setManualId((cur) => (rows.some((r) => r.id === cur) ? cur : rows[0]?.id ?? ""));
        })
        .catch((e) => !cancelled && onError(e instanceof Error ? e.message : String(e)));
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [q, onError]);

  async function run() {
    if (!manualId) {
      onError("取り込むマニュアルを選んでください");
      return;
    }
    if (needChoice) {
      onError("コードを置き換えるか、付けないかを選んでください");
      return;
    }
    setBusy(true);
    try {
      const a = await importActivityFromManual(centerId, manualId);
      const patch: { code?: string; name?: string; replace_code?: boolean } = {};
      if (code && !(owner && onTaken === "skip")) {
        patch.code = code;
        if (owner) patch.replace_code = true;
      }
      if (name.trim()) patch.name = name.trim();
      if (Object.keys(patch).length) await patchActivity(a.id, patch);
      onImported();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const input = "rounded-md border border-slate-300 px-2 py-1.5 text-sm";
  return (
    <div className="mt-3 rounded-md bg-opbox-bg p-3">
      <p className="text-xs text-slate-500">
        作ったマニュアルの動画の長さから、正味時間を出して作業に足します（余裕率は 20%）。
      </p>
      <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          マニュアルを探す
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="名前の一部"
            className={input}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          マニュアル
          <select
            value={manualId}
            onChange={(e) => setManualId(e.target.value)}
            className={`${input} text-heading`}
          >
            {options === null && <option value="">読み込み中…</option>}
            {options?.length === 0 && <option value="">マニュアルがありません</option>}
            {options?.map((m) => (
              <option key={m.id} value={m.id}>
                {m.title}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          作業コード（任意）
          <select
            value={code}
            onChange={(e) => {
              setCode(e.target.value);
              setOnTaken(null);
            }}
            className={`${input} text-heading`}
          >
            <option value="">付けない</option>
            {STANDARD_CODES.map((c) => (
              <option key={c.code} value={c.code}>
                {c.code}（{c.label}）{codeOwner(c.code, activities) ? " ✓ 登録あり" : ""}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          名前（任意・空ならマニュアル名）
          <input value={name} onChange={(e) => setName(e.target.value)} className={input} />
        </label>
      </div>
      {owner && (
        <div className="mt-2 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800">
          <p>{codeTakenMessage(code, owner)}</p>
          <label className="mt-1 flex items-center gap-1.5">
            <input
              type="radio"
              name="w6-import-taken"
              checked={onTaken === "replace"}
              onChange={() => setOnTaken("replace")}
            />
            置き換える（見積にはこちらを使う。『{owner.name}』はコードなしで残ります）
          </label>
          <label className="mt-1 flex items-center gap-1.5">
            <input
              type="radio"
              name="w6-import-taken"
              checked={onTaken === "skip"}
              onChange={() => setOnTaken("skip")}
            />
            コードを付けずに足す（見積には使われません）
          </label>
        </div>
      )}
      {options?.length === 0 && !q && (
        <p className="mt-2 text-xs text-amber-700">
          まだマニュアルがありません。先に動画からマニュアルを作ってください。
        </p>
      )}
      <div className="mt-2 flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="text-xs text-slate-500 hover:underline">
          やめる
        </button>
        <button
          type="button"
          onClick={run}
          disabled={busy || !manualId || needChoice}
          className="btn-secondary !py-1.5 text-xs disabled:opacity-60"
        >
          取り込む
        </button>
      </div>
    </div>
  );
}
