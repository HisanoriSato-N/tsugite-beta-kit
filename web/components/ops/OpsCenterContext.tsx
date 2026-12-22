"use client";

// ops 各画面で共有する「いま選んでいるセンター」。
// 各ページが個別に listCenters() して先頭を選んでいたのをやめ、ここに寄せる。
// 選択は localStorage に覚える（読み書きできない環境では先頭のセンターを選ぶ）。

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { getReadiness, listCenters, seedDemo } from "@/lib/api";
import { readinessFor } from "@/lib/centerList";
import { createLatestGate } from "@/lib/latest";
import type { Center, DemoSeedResult, Readiness } from "@/lib/types";

const STORAGE_KEY = "logimanual:ops:center";

function readStored(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStored(id: string) {
  try {
    if (id) window.localStorage.setItem(STORAGE_KEY, id);
    else window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    /* 保存できなくても動く */
  }
}

export interface OpsCenterValue {
  centers: Center[];
  centerId: string;
  center: Center | null;
  setCenterId: (id: string) => void;
  /** センター一覧を読み直す（preferId があればそれを選ぶ）。 */
  reload: (preferId?: string) => Promise<void>;
  loading: boolean;
  /**
   * 直近のセンター一覧の読み込みが失敗したか。失敗したときは centers が [] でも
   * 「センターが0件」とは限らないので、初回画面を出さない（TP-BH6-02）。
   */
  loadFailed: boolean;
  error: string | null;
  setError: (msg: string | null) => void;
  readiness: Readiness | null;
  reloadReadiness: () => Promise<void>;
  /** サンプルを入れて、そのセンターを選ぶ。 */
  seed: (reset?: boolean) => Promise<DemoSeedResult | null>;
  seeding: boolean;
  /**
   * データの再読込キー。サンプル投入のたびに1つ進む。
   * 同じセンターのままでも子ページを描き直して読み直させる（layout の key に使う）。
   */
  dataVersion: number;
}

const Ctx = createContext<OpsCenterValue | null>(null);

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function OpsCenterProvider({ children }: { children: React.ReactNode }) {
  const [centers, setCenters] = useState<Center[]>([]);
  const [centerId, setCenterIdState] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [seeding, setSeeding] = useState(false);
  const [dataVersion, setDataVersion] = useState(0);

  const setCenterId = useCallback((id: string) => {
    setCenterIdState(id);
    writeStored(id);
  }, []);

  const reload = useCallback(
    async (preferId?: string) => {
      setLoading(true);
      try {
        const cs = await listCenters();
        setCenters(cs);
        setLoadFailed(false);
        const want = preferId ?? readStored() ?? "";
        const pick = cs.find((c) => c.id === want)?.id ?? cs[0]?.id ?? "";
        setCenterId(pick);
      } catch (e) {
        setLoadFailed(true);
        setError(message(e));
      } finally {
        setLoading(false);
      }
    },
    [setCenterId],
  );

  useEffect(() => {
    reload().catch(() => undefined);
  }, [reload]);

  // 準備状況の依頼の連番。前のセンターへの依頼の応答が後から届いても反映しない（TP-BH20-02）。
  const readinessGate = useRef(createLatestGate()).current;

  const reloadReadiness = useCallback(async () => {
    const token = readinessGate.begin();
    if (!centerId) {
      setReadiness(null);
      return;
    }
    try {
      const r = await getReadiness(centerId);
      if (readinessGate.isLatest(token)) setReadiness(r);
    } catch (e) {
      if (!readinessGate.isLatest(token)) return;
      setReadiness(null);
      setError(message(e));
    }
  }, [centerId, readinessGate]);

  useEffect(() => {
    setReadiness(null);
    reloadReadiness().catch(() => undefined);
  }, [reloadReadiness]);

  const seed = useCallback(
    async (reset = false) => {
      setSeeding(true);
      setError(null);
      try {
        const res = await seedDemo(reset);
        await reload(res.center.id);
        // 選んでいたのが同じサンプルセンターだと centerId が変わらず、準備状況の effect も
        // 各ページの読み込みも動かない。ここで読み直し、子ページは再読込キーで描き直す。
        const token = readinessGate.begin();
        try {
          const r = await getReadiness(res.center.id);
          if (readinessGate.isLatest(token)) setReadiness(r);
        } catch (e) {
          if (readinessGate.isLatest(token)) {
            setReadiness(null);
            setError(message(e));
          }
        }
        setDataVersion((v) => v + 1);
        return res;
      } catch (e) {
        setError(message(e));
        return null;
      } finally {
        setSeeding(false);
      }
    },
    [reload, readinessGate],
  );

  const value = useMemo<OpsCenterValue>(
    () => ({
      centers,
      centerId,
      center: centers.find((c) => c.id === centerId) ?? null,
      setCenterId,
      reload,
      loading,
      loadFailed,
      error,
      setError,
      // 選んでいるセンターと違う準備状況は出さない（TP-BH20-02）
      readiness: readinessFor(readiness, centerId),
      reloadReadiness,
      seed,
      seeding,
      dataVersion,
    }),
    [centers, centerId, setCenterId, reload, loading, loadFailed, error, readiness, reloadReadiness, seed, seeding,
      dataVersion],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useOpsCenter(): OpsCenterValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useOpsCenter は OpsCenterProvider の中で使ってください");
  return v;
}
