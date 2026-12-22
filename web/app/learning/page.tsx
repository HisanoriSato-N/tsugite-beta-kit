"use client";

// 受講管理（段1・W3）の管理画面。タブ4つ: 名簿・割当・進み具合・催促。
// 名簿は全体で1つ（センターとは結び付けない）。計算・採点はすべて API（/api/learning/*）。

import { useCallback, useEffect, useState } from "react";
import AssignTab from "@/components/learning/AssignTab";
import { errText } from "@/components/learning/LearningParts";
import ProgressTab from "@/components/learning/ProgressTab";
import ReminderTab from "@/components/learning/ReminderTab";
import RosterTab from "@/components/learning/RosterTab";
import FeatureBadge from "@/components/ops/FeatureBadge";
import { listLearners, listLearningTeams } from "@/lib/api";
import type { Learner, LearningTeam } from "@/lib/types";

type Tab = "roster" | "assign" | "progress" | "remind";

const TABS: { key: Tab; label: string }[] = [
  { key: "roster", label: "1. 名簿" },
  { key: "assign", label: "2. 割当" },
  { key: "progress", label: "3. 進み具合" },
  { key: "remind", label: "4. 催促" },
];

export default function LearningPage() {
  const [tab, setTab] = useState<Tab>("roster");
  const [learners, setLearners] = useState<Learner[]>([]);
  const [teams, setTeams] = useState<LearningTeam[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // タブをまたいで同じマニュアルを選んだままにする
  const [manualId, setManualId] = useState("");

  const reload = useCallback(async () => {
    try {
      const [l, t] = await Promise.all([listLearners(), listLearningTeams()]);
      setLearners(l);
      setTeams(t);
      setError(null);
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    reload().catch(() => undefined);
  }, [reload]);

  // 名簿が0件で開いたときは名簿タブ、いるときは割当から始める
  useEffect(() => {
    if (loaded && learners.length > 0) setTab((t) => (t === "roster" ? "assign" : t));
    // 初回の読み込み直後だけ切り替える
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded]);

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <FeatureBadge kind="standalone" />
        <span>必要なデータ：動画マニュアル（確認テストがあれば採点）</span>
      </div>
      <div className="mb-5">
        <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">受講管理（段1）</p>
        <h1 className="mt-1 text-3xl font-black text-heading">誰がどのマニュアルを見たか</h1>
        <p className="mt-1 text-sm text-slate-500">
          作業者の名簿にマニュアルを割り当て、読んだか・確認テストに合格したかを班ごとに確かめます。
          確認テストがないマニュアルは「読み終えた」で修了です。
        </p>
      </div>

      <div role="tablist" aria-label="受講管理のメニュー" className="-mx-4 mb-5 overflow-x-auto px-4">
        <div className="flex w-max gap-2">
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={tab === t.key}
              onClick={() => setTab(t.key)}
              className={`whitespace-nowrap rounded-md border px-4 py-2 text-sm font-bold ${
                tab === t.key
                  ? "border-opbox-bar bg-opbox-bar text-white"
                  : "border-slate-200 bg-white text-slate-600 hover:border-opbox-bar hover:text-opbox-bar"
              }`}
            >
              {t.label}
              {t.key === "roster" && loaded && (
                <span className="ml-1 text-xs font-normal opacity-80">（{learners.length}人）</span>
              )}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      {!loaded ? (
        <p className="text-sm text-slate-400">読み込み中…</p>
      ) : tab === "roster" ? (
        <RosterTab learners={learners} onChanged={reload} />
      ) : tab === "assign" ? (
        <AssignTab
          manualId={manualId}
          setManualId={setManualId}
          learners={learners}
          teams={teams}
          onAssigned={reload}
        />
      ) : tab === "progress" ? (
        <ProgressTab manualId={manualId} setManualId={setManualId} />
      ) : (
        <ReminderTab manualId={manualId} setManualId={setManualId} teams={teams} />
      )}
    </div>
  );
}
