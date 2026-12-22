// ops（物流改善）の共通サブナビとヘッダーのリンク一覧。
// 並び順・バッジ・必要なデータはここだけで管理する（設計書 W1 の表）。

import type { Readiness } from "./types";

export type FeatureKind = "standalone" | "linked";

/**
 * そのページで使うデータ（Readiness の項目）と、無いときの案内先。
 * 案内先は入力欄の id つき（#…）。同じページの欄なら、そこへスクロールして開く（TP-BH2-05）。
 */
export interface Need {
  key: keyof Readiness;
  label: string;
  href: string;
  linkLabel: string;
}

export interface OpsTab {
  href: string;
  label: string;
  kind: FeatureKind;
  /** バッジの補足（例: ヒートマップだけ連携が必要）。 */
  kindNote?: string;
  isNew?: boolean;
  /** 「必要なデータ」の短い説明。 */
  needsText: string;
  needs: Need[];
  /** センターを選ばなくても使えるページ。 */
  centerFree?: boolean;
}

const NEED_ACTIVITIES: Need = {
  key: "activities", label: "作業の標準時間", href: "/ops#activities", linkLabel: "見積もりで登録",
};
const NEED_POOLS: Need = {
  key: "cost_pools", label: "費目（人件費など）", href: "/ops#cost-pools", linkLabel: "見積もりで登録",
};
const NEED_SHIP: Need = {
  key: "shipment_lines", label: "出荷データ", href: "/ops/wms", linkLabel: "WMS取込へ",
};
const NEED_LOCS: Need = {
  key: "locations", label: "棚", href: "/ops/slotting#locations", linkLabel: "棚最適化で登録",
};
const NEED_ITEMS: Need = {
  key: "item_masters", label: "品目の容積（なくても計算できます）", href: "/ops/slotting#items",
  linkLabel: "品目の容積を入れる",
};
const NEED_REVENUE: Need = {
  key: "revenue_days", label: "売上", href: "/ops/dashboard#revenue", linkLabel: "売上を取り込む",
};

export const OPS_TABS: OpsTab[] = [
  {
    href: "/ops", label: "① 見積もり", kind: "standalone",
    needsText: "標準時間・費目（手入力）", needs: [NEED_ACTIVITIES, NEED_POOLS],
  },
  {
    href: "/ops/wms", label: "④ WMS取込", kind: "linked",
    needsText: "WMS の出荷書き出し（CSV）", needs: [NEED_ACTIVITIES],
  },
  {
    href: "/ops/abc", label: "ABC分析", kind: "linked", isNew: true,
    needsText: "出荷データ", needs: [NEED_SHIP],
  },
  {
    href: "/ops/slotting", label: "⑤ 棚最適化", kind: "linked",
    needsText: "棚（手入力）＋出荷データ（品目の容積は任意）", needs: [NEED_LOCS, NEED_SHIP, NEED_ITEMS],
  },
  {
    href: "/ops/floor", label: "⑤⑦ フロア/動線", kind: "standalone",
    kindNote: "色分け（ヒートマップ）は出荷データが必要",
    needsText: "棚（手入力）。色分けは出荷データ", needs: [NEED_LOCS],
  },
  {
    href: "/ops/route", label: "⑧ 配送ルート", kind: "standalone", centerFree: true,
    needsText: "配送先の緯度経度（Google の鍵は任意）", needs: [],
  },
  {
    href: "/ops/dashboard", label: "⑨ 日次ダッシュボード", kind: "linked",
    needsText: "出荷データ＋売上（CSV）", needs: [NEED_SHIP, NEED_REVENUE],
  },
  {
    href: "/ops/forecast", label: "需要予測", kind: "linked", isNew: true,
    needsText: "出荷データ（2年あると精度が上がる）＋在庫（CSV）", needs: [NEED_SHIP],
  },
  {
    href: "/learning", label: "受講管理", kind: "standalone", isNew: true, centerFree: true,
    needsText: "動画マニュアル（クイズがあれば採点）", needs: [],
  },
];

/** 「① 見積もり」タブに含めるページ（見積もり履歴・内訳書）。 */
const QUOTE_PAGES = "/ops/quotes";

function under(pathname: string, base: string): boolean {
  return pathname === base || pathname.startsWith(`${base}/`);
}

/** パスに一致するタブ（/ops は完全一致と /ops/quotes 以下、それ以外は前方一致）。 */
export function findTab(pathname: string | null): OpsTab | undefined {
  if (!pathname) return undefined;
  return OPS_TABS.find((t) =>
    t.href === "/ops" ? pathname === "/ops" || under(pathname, QUOTE_PAGES) : under(pathname, t.href),
  );
}

/**
 * 案内先が「いま開いているページの中の欄」なら、その欄の id を返す（それ以外は null）。
 * 同じページへのリンクは押しても画面が動かないので、ReadinessList はこの id へスクロールする。
 */
export function samePageAnchor(pathname: string | null, href: string): string | null {
  const i = href.indexOf("#");
  if (i < 0 || !pathname) return null;
  const path = href.slice(0, i) || pathname;
  const id = href.slice(i + 1);
  return id && path === pathname ? id : null;
}

/** id の欄へスクロールする。折りたたみ（details）なら開く。 */
export function revealAnchor(id: string): boolean {
  if (typeof document === "undefined") return false;
  const el = document.getElementById(id);
  if (!el) return false;
  if (el.tagName === "DETAILS") (el as HTMLDetailsElement).open = true;
  el.scrollIntoView({ behavior: "smooth", block: "start" });
  return true;
}
