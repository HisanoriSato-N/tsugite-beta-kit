"use client";

// W5: 作業ごとの「振り分けの数値」入力（面積・稼働時間・使用量・人数・売上・月の処理回数）。
// 空欄は未入力（null）として保存する。読めない値は保存しない（TP-BH17-08。欄は文字で持ち、打ちかけの値も見分ける）。保存は PATCH /api/ops/activities/{id}（drivers を丸ごと置き換え）。

import { useState } from "react";
import { patchActivity } from "@/lib/api";
import type { Activity, ActivityDrivers } from "@/lib/types";
import { readDrivers } from "@/lib/inputs";
import { DRIVER_FIELDS } from "./costLabels";

type Draft = Record<keyof ActivityDrivers, string>;

function toDraft(d: ActivityDrivers | null): Draft {
  const out = {} as Draft;
  for (const f of DRIVER_FIELDS) {
    const v = d?.[f.key];
    out[f.key] = v == null ? "" : String(v);
  }
  return out;
}

export default function ActivityDriversForm({
  activity,
  onSaved,
  onCancel,
  onError,
}: {
  activity: Activity;
  onSaved: () => void;
  onCancel: () => void;
  onError: (msg: string) => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(activity.drivers));
  const [busy, setBusy] = useState(false);

  async function save() {
    // 読めない値はエラーにして保存しない。空にした項目だけ消す。全角数字も読む（TP-BH17-08）
    const read = readDrivers(DRIVER_FIELDS, draft);
    if (!read.ok) {
      onError(read.error);
      return;
    }
    const drivers: ActivityDrivers = read.drivers;
    setBusy(true);
    try {
      await patchActivity(activity.id, {
        drivers: Object.keys(drivers).length ? drivers : null,
      });
      onSaved();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-md bg-opbox-bg p-3">
      <p className="text-xs text-slate-500">
        振り分けの数値（月あたり）。空欄は未入力です。月の処理回数が空なら出荷データの実績を使います。
      </p>
      <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
        {DRIVER_FIELDS.map((f) => (
          <label key={f.key} className="flex flex-col gap-1 text-xs text-slate-500">
            {f.label}（{f.unit}）
            <input
              inputMode="decimal"
              value={draft[f.key]}
              onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
              className="rounded-md border border-slate-300 px-2 py-1.5 text-right text-sm tabular-nums"
            />
          </label>
        ))}
      </div>
      <div className="mt-2 flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="text-xs text-slate-500 hover:underline">
          やめる
        </button>
        <button
          type="button"
          onClick={save}
          disabled={busy}
          className="btn-secondary !py-1.5 text-xs disabled:opacity-60"
        >
          保存
        </button>
      </div>
    </div>
  );
}
