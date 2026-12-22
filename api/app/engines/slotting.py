"""ロケーション最適化（スロッティング）エンジン（決定論部分）。

出荷頻度（WMS実績）とロケーションのI/O口距離から、高頻度品を出荷口近くへ
配置する案を作る。理論的裏付け:

  - COI（Cube-per-Order Index, Heskett）= 保管キューブ ÷ ピック頻度。
    小さい（高頻度・省スペース）ほど出荷口近くへ。単一ピックでは移動最小を証明済み。
  - 配置: ロケーションをI/O距離昇順、品目をCOI昇順にソートしてリンク。
  - 効果: 期待移動 ≈ Σ(ピック頻度 × I/O距離)。最適配置とベースライン（品目コード順の
    素朴配置）の差で削減率を出す。
  - リスロッティング: 純便益 = Σ(削減移動時間 × 人件費) − 再配置コスト。>0 のみ推奨。
  - 相関配置: 同一オーダーでの共起から、競合時に低速品を高速品の近傍へ寄せる。

すべて純粋関数。ハード制約（危険物区分）はソートではなく適合判定で扱う。

W9（設計書 §11）で足したもの:
  - 現配置の自動導出（``derive_current_placement``）: 出荷明細の location_code の最頻値。
  - 頻度の基準（``item_frequencies``）: qty=出荷数量（従来）/ lines=ピッキング回数（出荷行数）。
    動線（歩く回数）に効くのは回数なので、Heskett の COI の「ピック頻度」には lines が素直。
    互換のため API の既定は qty のまま。
  - 品目の容積（item_masters.unit_volume）を COI の分子に入れる。容積は「並べる順番」にだけ
    効き、棚の容量チェックは今までどおり capacity（何品目置けるか）のスロット数で行う。
  - TP-BH7-08: 棚の容量を「スロット数」で数える間は、大きい品目を後回しにしても場所は空かない。
    COI（容積 ÷ 頻度）の順に並べると期待移動 Σ(頻度 × I/O距離) が増えるだけなので、並べる順番は
    頻度の多い順（並べ替え不等式で Σ 頻度×距離 が最小）にし、COI は同じ頻度の中の順番にだけ使う。
  - TP-BH7-09: 移し替えの損得は、入れ替えでつながる移し替えの組ごとに出す（``reslotting_moves``）。
  - 比較の基準を「現配置」にできる（``build_proposal(compare_with_current=True)``）。
  - 品目マスタ CSV の列対応と行の読み取り（``map_item_master_columns`` / ``parse_item_master_rows``）。
"""
from __future__ import annotations

import math
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import combinations
from typing import Dict, FrozenSet, Iterable, List, Literal, Mapping, Optional, Tuple

from . import ship_dates


@dataclass
class SlotItem:
    code: str
    name: Optional[str] = None
    frequency: float = 0.0          # ピック頻度（出荷数/回数）
    volume: float = 1.0             # 保管キューブ（未知なら1）
    rank: str = ""                  # A/B/C（rank_items で付与）
    hazard: FrozenSet[str] = field(default_factory=frozenset)
    storage_type: Optional[str] = None   # 置く棚の種類（pallet/case/piece。None は問わない）


@dataclass
class SlotLocation:
    id: str
    code: str
    io_distance: float = 0.0
    storage_type: str = "case"
    capacity: int = 1
    hazard: FrozenSet[str] = field(default_factory=frozenset)


def coi(volume: float, frequency: float) -> float:
    """Cube-per-Order Index。小さいほど配置優先（高頻度・省スペース）。"""
    return (float(volume) / frequency) if frequency > 0 else math.inf


def rank_items(items: List[SlotItem]) -> None:
    """出荷頻度のパレート分析で A/B/C を破壊的に付与（累積70/90/100）。

    先頭（いちばん頻度の高い）の品目は必ず A（TP-BH3-05）。ABC 分析（``wms._abc_assign``）・
    需要予測（``forecast.abc_ranks``）と同じ規則。1品目で70%を超えると A が0件になり、
    いちばん出る品目が B や C と出て、同じデータで画面ごとにランクが食い違うのを防ぐ。
    同じ頻度の品目は品目コードの昇順に並べる（ABC 分析と同じ。TP-BH9-04）。
    """
    total = sum(max(0.0, i.frequency) for i in items)
    if total <= 0:
        # 合計が0以下（返品・訂正だけの期間）は分ける根拠がないので全品目 C（wms._abc_assign と同じ）。
        # 以前は合計を 1.0 に置き換えたため、累積が0のまま全品目 A になっていた（TP-BH16-04）。
        for it in items:
            it.rank = "C"
        return
    cum = 0.0
    # 同じ頻度は品目コードの昇順（wms._abc_rank_order・forecast.abc_ranks と同じ。TP-BH9-04）。
    # 読んだ順のままだと、同じデータでも棚最適化と ABC 分析でランクが入れ替わる。
    for k, it in enumerate(sorted(items, key=lambda x: (-x.frequency, x.code))):
        cum += max(0.0, it.frequency) / total
        if k == 0 or cum <= 0.70 + 1e-9:
            it.rank = "A"
        elif cum <= 0.90 + 1e-9:
            it.rank = "B"
        else:
            it.rank = "C"


def _compatible(item: SlotItem, loc: SlotLocation) -> bool:
    # ハード制約: 品目が要する危険物区分をロケーションが満たすこと、
    # 品目の荷姿に合う種類の棚であること（TP-BH4-01。品目側が None なら種類は問わない）。
    if item.storage_type is not None and item.storage_type != loc.storage_type:
        return False
    return item.hazard.issubset(loc.hazard)


# 出荷明細の荷姿（wms.normalize_uom の値）→ 置く棚の種類（locations.storage_type）。
# ボール（BL）はケースと同じ棚に置く（wms._UOM_TO_PICK の PICK-CASE と同じ扱い）。
UOM_TO_STORAGE: Dict[str, str] = {"PL": "pallet", "CS": "case", "BL": "case", "PC": "piece"}


def item_storage_types(records: Iterable[Mapping]) -> Dict[str, str]:
    """出荷明細の荷姿（uom）から、品目ごとに置く棚の種類を決める（TP-BH4-01）。

    品目ごとに荷姿の行数を数え、いちばん多い荷姿（同数なら pallet → case → piece の順）を
    その品目の荷姿とし、``UOM_TO_STORAGE`` で棚の種類に直す。数量が0以下の行（返品など）は
    ピッキングが起きないので数えない（``item_frequencies`` と同じ）。読めない荷姿は数えない。
    根拠: パレット品は パレット棚、ケース品は ケース棚、バラ品は バラ棚（ピッキング単位ごとの保管
    区画。棚の追加フォームの「棚の種類」と同じ区分）。
    """
    order = {"pallet": 0, "case": 1, "piece": 2}
    counts: Dict[str, Counter] = {}
    for r in records:
        code = r.get("item_code")
        if not code:
            continue
        try:
            q = float(r.get("qty") or 0.0)
        except (TypeError, ValueError):
            q = 0.0
        if q <= 0:
            continue
        st = UOM_TO_STORAGE.get(str(r.get("uom") or "").strip().upper())
        if st is None:
            continue
        counts.setdefault(code, Counter())[st] += 1
    return {
        code: sorted(c.items(), key=lambda kv: (-kv[1], order[kv[0]]))[0][0]
        for code, c in counts.items() if c
    }


def _effective_items(items: List[SlotItem], locations: List[SlotLocation]) -> List[SlotItem]:
    """棚の種類の制約を、センターにその種類の棚が1つでもあるときだけ効かせる（TP-BH4-01）。

    種類の棚が1つも無い（例: 棚がすべて既定の「ケース」で、WMS に荷姿の列が無く全品目がバラ扱い）
    ときに全品目を「置けない」にすると、棚の種類を使っていないセンターで最適化が止まる。
    その種類の棚があって全部埋まっているときは、従来どおり unplaced（置けない）に入れる。
    """
    present = {loc.storage_type for loc in locations}
    return [
        replace(it, storage_type=None)
        if it.storage_type is not None and it.storage_type not in present else it
        for it in items
    ]


def _slots(locations: List[SlotLocation], limit: Optional[int] = None) -> List[SlotLocation]:
    """capacity を展開したスロット列（I/O距離昇順）。

    ``limit``（置く品目の数）を渡すと、1つの棚の枠はその数で打ち切る。どの品目も1枠しか使わないので、
    品目の数より多い枠は結果を変えない。打ち切らないと、対策前に保存された capacity=20億の棚1つで
    20億個のリストを作り、棚最適化・ヒートマップが止まる（TP-BH14-06）。
    """
    out: List[SlotLocation] = []
    for loc in sorted(locations, key=lambda x: x.io_distance):
        n = max(1, int(loc.capacity))
        if limit is not None:
            n = min(n, max(1, int(limit)))
        out.extend([loc] * n)
    return out


_ItemKey = Tuple[Optional[str], FrozenSet[str]]
_SlotKey = Tuple[str, FrozenSet[str]]


def _keys_compatible(ik: _ItemKey, sk: _SlotKey) -> bool:
    """``_compatible`` を（棚の種類, 区分）の組どうしで判定する（同じ組なら結果も同じ）。"""
    st, hz = ik
    if st is not None and st != sk[0]:
        return False
    return hz.issubset(sk[1])


def _max_flow_count(item_counts: Mapping[_ItemKey, int], slot_counts: Mapping[_SlotKey, int]) -> int:
    """区分つきの品目と空きスロットの最大マッチング数を、組（種類・区分）ごとの最大流で数える。

    根拠: 品目どうし・スロットどうしは（棚の種類, 危険物区分）が同じなら置ける相手も同じなので、
    二部グラフの最大マッチング（Kuhn の増加路法）は「品目の組 → 棚の組」の容量つき最大流
    （Edmonds–Karp。幅優先で増加路を探す）と同じ値になる。組の数は品目数・棚数よりずっと少なく、
    増加路は反復（キュー）で探すので、区分つきの品目が千件あっても再帰の上限に当たらない（TP-BH5-10）。
    """
    iks = [k for k, n in item_counts.items() if n > 0]
    sks = [k for k, n in slot_counts.items() if n > 0]
    if not iks or not sks:
        return 0
    ni, ns = len(iks), len(sks)
    src, snk = 0, ni + ns + 1
    size = ni + ns + 2
    cap: List[Dict[int, int]] = [dict() for _ in range(size)]
    big = sum(item_counts[k] for k in iks)
    for i, ik in enumerate(iks):
        cap[src][1 + i] = item_counts[ik]
        for j, sk in enumerate(sks):
            if _keys_compatible(ik, sk):
                cap[1 + i][1 + ni + j] = big
    for j, sk in enumerate(sks):
        cap[1 + ni + j][snk] = slot_counts[sk]
    for u in range(size):
        for v in list(cap[u]):
            cap[v].setdefault(u, 0)
    flow = 0
    while True:
        prev = [-1] * size
        prev[src] = src
        queue = [src]
        k = 0
        while k < len(queue) and prev[snk] < 0:
            u = queue[k]
            k += 1
            for v, c in cap[u].items():
                if c > 0 and prev[v] < 0:
                    prev[v] = u
                    queue.append(v)
        if prev[snk] < 0:
            return flow
        add = big
        v = snk
        while v != src:
            add = min(add, cap[prev[v]][v])
            v = prev[v]
        v = snk
        while v != src:
            u = prev[v]
            cap[u][v] -= add
            cap[v][u] += add
            v = u
        flow += add


def _item_key(it: SlotItem) -> _ItemKey:
    return (it.storage_type, it.hazard)


def _slot_key(loc: SlotLocation) -> _SlotKey:
    return (loc.storage_type, loc.hazard)


def _max_matching(items: List[SlotItem], slots: List[SlotLocation], free: List[bool]) -> int:
    """区分つきの品目と空きスロットの最大マッチング数（``_max_flow_count`` で数える）。"""
    ic = Counter(_item_key(it) for it in items)
    sc = Counter(_slot_key(loc) for j, loc in enumerate(slots) if free[j])
    return _max_flow_count(ic, sc)


def _constrained(it: SlotItem) -> bool:
    """置ける棚が限られる品目か（危険物区分つき、または棚の種類が決まっている）。"""
    return bool(it.hazard) or it.storage_type is not None


def _greedy_assign(
    ordered: List[SlotItem], slots: List[SlotLocation]
) -> Tuple[List[Tuple[SlotItem, SlotLocation]], List[SlotItem]]:
    """並べた順に、I/O距離の近い適合スロットへ貪欲に割り付ける（危険物棚の取り合いを避ける）。

    危険物用の棚（区分つき）は、まだ置いていない区分つきの品目が使うかもしれない。
    品目がその棚を取ると「残りの区分つき品目を同時に置ける最大数」（``_max_matching``）が減り、
    しかも自分は別の空きスロットに置けるなら、その棚は譲って次に近い棚を見る（TP-BH3-03）。
    区分つきの品目が残っていない／その棚を使えない間は、従来どおりいちばん近い棚に置く。
    最大数は（棚の種類, 区分）の組ごとの空き数で数え、同じ組の棚は1回だけ数える（結果は棚1つずつ
    数えたときと同じ。区分つきの品目が千件でも数秒以内。TP-BH5-10）。
    棚の種類が決まった品目（storage_type が None でない）も、危険物の品目と同じく「残りの品目」に数えて
    守る。種類を問わない品目がケース棚の唯一の空きを先に取り、ケース品が置けなくなっていた（TP-BH18-03）。
    コード順の素朴配置でも同じ規則で置くので、最適配置で置けた品目の組はすべて置ける（TP-BH18-02）。
    """
    used = [False] * len(slots)
    skeys = [_slot_key(loc) for loc in slots]
    free_counts: Counter = Counter(skeys)
    pending: Counter = Counter(_item_key(it) for it in ordered if _constrained(it))
    out: List[Tuple[SlotItem, SlotLocation]] = []
    unplaced: List[SlotItem] = []
    for it in ordered:
        ik = _item_key(it)
        if _constrained(it):
            pending[ik] -= 1
            if pending[ik] <= 0:
                del pending[ik]
        cands = [j for j, loc in enumerate(slots) if not used[j] and _compatible(it, loc)]
        if not cands:
            unplaced.append(it)
            continue
        idx = cands[0]
        if pending:
            base_m: Optional[int] = None
            after: Dict[_SlotKey, int] = {}
            for j in cands:
                sk = skeys[j]
                if not any(_keys_compatible(pk, sk) for pk in pending):
                    idx = j
                    break
                if base_m is None:
                    base_m = _max_flow_count(pending, free_counts)
                if sk not in after:
                    free_counts[sk] -= 1
                    after[sk] = _max_flow_count(pending, free_counts)
                    free_counts[sk] += 1
                if after[sk] >= base_m:
                    idx = j
                    break
            else:
                idx = cands[0]   # どの棚を取っても減るなら、いちばん近い棚（置ける品目の数は同じ）
        used[idx] = True
        free_counts[skeys[idx]] -= 1
        out.append((it, slots[idx]))
    return out, unplaced


def placement_order_key(it: SlotItem) -> Tuple[float, float, str]:
    """品目を並べる順番（先ほど出荷口の近く）。頻度の多い順 → 同じ頻度なら COI の小さい順 → コード順。

    根拠: 棚の容量は capacity（何品目置けるか）のスロット数で数えるので、どの品目も1スロットを
    使う。このとき期待移動 Σ(頻度 × I/O距離) は、頻度の多い品目ほど近いスロットに置くと最小になる
    （並べ替え不等式）。Heskett の COI（容積 ÷ 頻度）が最適になるのは、棚の場所を容積に比例して
    割り当てるとき。スロット数で数える間に COI の順で大きい品目を後回しにすると、場所は空かずに
    歩く量だけが増える（TP-BH7-08: 容積1000・頻度100 の品目が遠くへ回り、移動が5倍になった）。
    そこで容積（COI）は、同じ頻度の品目どうしの順番にだけ使う。
    """
    return (-float(it.frequency), coi(it.volume, it.frequency), it.code)


def assign(
    items: List[SlotItem], locations: List[SlotLocation]
) -> Tuple[List[Dict], List[SlotItem]]:
    """``placement_order_key`` の順の品目を、I/O距離昇順の適合スロットへ貪欲に割り付ける（``_greedy_assign``）。"""
    ordered = sorted(_effective_items(items, locations), key=placement_order_key)
    slots = _slots(locations, limit=len(ordered))
    pairs, unplaced = _greedy_assign(ordered, slots)
    placements: List[Dict] = []
    for it, loc in pairs:
        placements.append({
            "item_code": it.code,
            "item_name": it.name,
            "rank": it.rank,
            "frequency": it.frequency,
            "location_id": loc.id,
            "location_code": loc.code,
            "io_distance": loc.io_distance,
            "storage_type": loc.storage_type,
        })
    return placements, unplaced


def travel_of(placements: List[Dict]) -> float:
    """期待移動量 = Σ(頻度 × I/O距離)。"""
    return sum(float(p["frequency"]) * float(p["io_distance"]) for p in placements)


def baseline_assign(items: List[SlotItem], locations: List[SlotLocation]) -> List[Dict]:
    """品目コード順の素朴配置（最適化しない比較ベースライン）。

    棚の取り合いの扱いは最適配置と同じ（``_greedy_assign``）。違うのは並べる順番だけにして、
    同じ品目の組を置いて比べる（TP-BH3-03）。
    """
    ordered = sorted(_effective_items(items, locations), key=lambda x: x.code)
    pairs, _ = _greedy_assign(ordered, _slots(locations, limit=len(ordered)))
    return [
        {"item_code": it.code, "frequency": it.frequency, "io_distance": loc.io_distance}
        for it, loc in pairs
    ]


def reduction_pct(baseline: float, optimized: float) -> float:
    """削減率 = (基準 − 最適) ÷ 基準。0〜1 に収める（頻度は0以上なので最適は0以上。TP-BH4-04）。"""
    if baseline <= 0:
        return 0.0
    return round(min(1.0, max(0.0, (baseline - optimized) / baseline)), 4)


def cooccurrence(orders: List[List[str]]) -> Dict[FrozenSet[str], int]:
    """オーダー履歴（各オーダー＝商品コード列）から共起ペア回数を数える。"""
    counts: Dict[FrozenSet[str], int] = {}
    for order in orders:
        uniq = sorted(set(c for c in order if c))
        for a, b in combinations(uniq, 2):
            key = frozenset((a, b))
            counts[key] = counts.get(key, 0) + 1
    return counts


def reslotting_moves(
    placements: List[Dict],
    current: Mapping[str, float],
    *,
    hourly_rate_jpy: float,
    sec_per_distance: float = 1.0,
    move_cost_jpy: float = 300.0,
    horizon_days: int = 30,
    period_days: float = 1.0,
    locations: Optional[List[SlotLocation]] = None,
    period_work_days: Optional[float] = None,
    work_days_per_week: int = 7,
) -> List[Dict]:
    """現配置（item→現I/O距離）と提案配置を比べ、移動あたりの純便益を出す。

    純便益 = 期間内の削減移動時間 × 人件費 − 再配置コスト。
    推奨（recommend）は1件ずつではなく「組」で決める（TP-BH7-09。locations を渡したとき）:
      - 棚は I/O 距離ごとにまとめて数える（同じ距離の棚どうしは入れ替えても移動は変わらない）。
        容量 = その距離の棚の capacity の合計、今いる品目 = 現配置がその距離の品目（出荷のない品目も含む）。
      - 移し替え（今の距離 → 提案の距離）を線として、距離どうしがつながる移し替えを1つの組にする。
        例: B を NEAR へ移すには NEAR にいる A を FAR へどかす → {B, A} が1組。
      - 組の純便益 = 組の中の移し替えの純便益の合計（どかす品目の損と、全員分の移し替え費用を引く）。
      - 組を全部移したあと、どの距離も容量を超えないこと（動かない品目が先の棚を埋めていれば
        blocked=True で推奨しない）。今すでに容量より多く置かれている距離は、今の数までは置けるとみなす
        （棚の capacity が既定の1のまま、実際は1つの棚に何品目も置いている現場があるため）。
      - recommend = 組の純便益 > 0 かつ blocked でない。組の中の移し替えはまとめて推奨する。
    locations を渡さないときは、従来どおり1件ずつ（純便益 > 0 なら推奨）。
    削減移動時間 = (頻度 ÷ 集計日数) × (現 I/O − 新 I/O) × 秒/距離 × 効果を見る日数。
    period_work_days（集計期間の稼働日数）を渡すと、集計日数 = 稼働日数、効果を見る日数 =
    horizon_days × work_days_per_week ÷ 7（その日数のうちの稼働日）にそろえる（TP-BH11-06）。
    period_days は頻度を数えた日数（W9。既定 1 = 頻度を1日あたりとみなす従来の式）。
    2年分の出荷を合計した頻度をそのまま日数倍すると効果が数百倍に膨らむため、1日あたりに直す。
    """
    rate_per_sec = float(hourly_rate_jpy) / 3600.0
    # TP-BH11-06: 1日あたりの回数と効果を見る日数を同じ数え方（稼働日）にそろえる。
    # period_work_days を渡さなければ従来どおり暦日（頻度 ÷ period_days × horizon_days）
    if period_work_days is not None:
        days = max(float(period_work_days), 1e-9)
        horizon = float(horizon_days) * max(1, min(7, int(work_days_per_week))) / 7.0
    else:
        days = max(float(period_days), 1e-9)
        horizon = float(horizon_days)
    moves: List[Dict] = []
    for p in placements:
        code = p["item_code"]
        if code not in current:
            continue
        cur_io = float(current[code])
        new_io = float(p["io_distance"])
        if abs(cur_io - new_io) < 1e-9:
            continue
        delta = cur_io - new_io  # 正=改善（近くなる）
        saved_sec = float(p["frequency"]) / days * delta * float(sec_per_distance) * horizon
        saved_cost = saved_sec * rate_per_sec
        net = saved_cost - float(move_cost_jpy)
        moves.append({
            "item_code": code,
            "item_name": p.get("item_name"),
            "from_io_exact": cur_io,
            "to_io_exact": new_io,
            "from_io": round(cur_io, 2),
            "to_io": round(new_io, 2),
            "to_location": p["location_code"],
            "saved_sec": round(saved_sec, 1),
            "saved_cost_jpy": round(saved_cost, 2),
            "net_benefit_jpy": round(net, 2),
            "recommend": net > 0,
            "group_size": 1,
            "group_net_benefit_jpy": round(net, 2),
            "blocked": False,
            "_net": net,
        })
    if locations is not None:
        _group_moves(moves, current, locations)
    for m in moves:
        for k in ("_net", "from_io_exact", "to_io_exact"):
            m.pop(k, None)
    moves.sort(key=lambda m: (m["group_net_benefit_jpy"], m["net_benefit_jpy"]), reverse=True)
    return moves


def _io_key(io: float) -> float:
    """I/O 距離を棚のまとまりの鍵にする（浮動小数の誤差をならす）。"""
    return round(float(io), 6)


def _group_moves(
    moves: List[Dict], current: Mapping[str, float], locations: List[SlotLocation]
) -> None:
    """移し替えを、距離どうしがつながる組にまとめ、組ごとに推奨を決め直す（破壊的。TP-BH7-09）。"""
    capacity: Counter = Counter()
    for loc in locations:
        capacity[_io_key(loc.io_distance)] += max(1, int(loc.capacity))
    occupied: Counter = Counter(_io_key(v) for v in current.values())
    # 距離を点、移し替えを線とした連結成分（union-find）
    parent: Dict[float, float] = {}

    def find(x: float) -> float:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for m in moves:
        a, b = find(_io_key(m["from_io_exact"])), find(_io_key(m["to_io_exact"]))
        if a != b:
            parent[a] = b
    groups: Dict[float, List[Dict]] = {}
    for m in moves:
        groups.setdefault(find(_io_key(m["from_io_exact"])), []).append(m)
    for ms in groups.values():
        after = Counter()
        for m in ms:
            after[_io_key(m["from_io_exact"])] -= 1
            after[_io_key(m["to_io_exact"])] += 1
        # 今すでに容量より多く置かれている距離（棚の capacity が実態より少なく登録されている）は、
        # 今の数までは置けるとみなす。それより増やす移し替えだけを止める。
        blocked = any(
            delta > 0 and occupied[k] + delta > max(capacity[k], occupied[k])
            for k, delta in after.items()
        )
        net = sum(m["_net"] for m in ms)
        for m in ms:
            m["group_size"] = len(ms)
            m["group_net_benefit_jpy"] = round(net, 2)
            m["blocked"] = blocked
            m["recommend"] = net > 0 and not blocked


def unplaced_reason(item: SlotItem, locations: List[SlotLocation]) -> str:
    """置けなかった品目の理由（画面に出す短い文。TP-BH15-11）。"""
    if not any(_compatible(item, loc) for loc in locations):
        if item.hazard and not any(item.hazard.issubset(loc.hazard) for loc in locations):
            return f"危険物区分（{'・'.join(sorted(item.hazard))}）が合う棚がありません"
        return "荷姿や危険物区分が合う棚がありません"
    return "置ける棚が足りません"


def build_proposal(
    items: List[SlotItem],
    locations: List[SlotLocation],
    *,
    current: Optional[Mapping[str, float]] = None,
    hourly_rate_jpy: float = 1200.0,
    sec_per_distance: float = 1.0,
    move_cost_jpy: float = 300.0,
    horizon_days: int = 30,
    compare_with_current: bool = False,
    period_days: float = 1.0,
    period_work_days: Optional[float] = None,
    work_days_per_week: int = 7,
) -> Dict:
    """スロッティング提案一式（配置・移動削減・リスロッティング移動）を返す。

    比較の基準（travel_baseline）:
      - 既定（compare_with_current=False）は従来どおり「品目コード順の素朴配置」。素朴配置に入れる品目は
        最適配置で棚に置けた品目だけ（同じ品目の組で比べる。棚が足りず置けなかった品目は両方から外す）。
      - compare_with_current=True かつ current が配置済み品目を1件以上含むときは「現配置」。
        現配置の期待移動 = Σ 頻度 × 現 I/O 距離。現配置が分からない品目は提案どおりに置くと
        みなす（両方に同じ値が入るので差に影響しない）。baseline_source="current"。
    素朴配置の値（travel_naive）と現配置の値（travel_current）は両方返す。
    提案のほうが基準より歩く量が多いときは warnings に知らせを入れる（削減率は0%。TP-BH7-08）。
    期待移動量は「集計期間の合計」のまま（比率の削減率には日数が効かない）。移し替えの損得だけ
    period_days（頻度を数えた日数）で1日あたりに直して効果日数を掛ける（``reslotting_moves``）。
    period_work_days・work_days_per_week を渡すと稼働日でそろえる（TP-BH11-06）。
    """
    rank_items(items)
    placements, unplaced = assign(items, locations)
    optimized = travel_of(placements)
    # 素朴配置は「最適配置で置けた品目」と同じ組で比べる。棚が足りないとき全品目で作ると、
    # コード順で先の品目（よく出るとは限らない）だけが置かれ、別の品目の組どうしを比べて
    # 削減率が 0% などと出る（TP-BH2-10）。
    placed_codes = {p["item_code"] for p in placements}
    naive = travel_of([
        {"frequency": p["frequency"], "io_distance": p["io_distance"]}
        for p in baseline_assign([it for it in items if it.code in placed_codes], locations)
    ])
    moves = (
        reslotting_moves(
            placements, current,
            hourly_rate_jpy=hourly_rate_jpy, sec_per_distance=sec_per_distance,
            move_cost_jpy=move_cost_jpy, horizon_days=horizon_days,
            period_days=period_days, locations=locations,
            period_work_days=period_work_days, work_days_per_week=work_days_per_week,
        )
        if current else []
    )
    travel_cur: Optional[float] = None
    covered = 0
    if current:
        covered = sum(1 for p in placements if p["item_code"] in current)
        if covered:
            travel_cur = current_travel(
                current,
                {p["item_code"]: float(p["frequency"]) for p in placements},
                fallback={p["item_code"]: float(p["io_distance"]) for p in placements},
            )
    use_current = compare_with_current and travel_cur is not None
    base = travel_cur if use_current else naive
    # 提案が比べる相手より歩く量を増やすときは、削減率を0%に丸めて隠さず知らせる（TP-BH7-08）
    warnings: List[str] = []
    if base > 0 and optimized > base * (1 + 1e-9):
        label = "今の置き方" if use_current else "コード順に置いた場合"
        warnings.append(
            f"提案の置き方は{label}より歩く量が増えます（{round((optimized - base) / base * 100, 1):g}% 増）。"
            "棚の種類や危険物の決まりで置ける棚が限られているためです。提案どおりに移さないでください。"
        )
    return {
        "placements": placements,
        "unplaced": [
            {"item_code": i.code, "item_name": i.name, "rank": i.rank, "storage_type": i.storage_type,
             "reason": unplaced_reason(i, locations)}
            for i in unplaced
        ],
        "travel_baseline": round(base, 1),
        "travel_optimized": round(optimized, 1),
        "reduction_pct": reduction_pct(base, optimized),
        "travel_naive": round(naive, 1),
        "travel_current": round(travel_cur, 1) if travel_cur is not None else None,
        "baseline_source": "current" if use_current else "naive",
        "current_covered": covered,
        "period_days": period_days,
        "moves": moves,
        "recommended_moves": [m for m in moves if m["recommend"]],
        "warnings": warnings,
        "location_count": len(locations),
        "item_count": len(items),
    }


# --------------------------------------------------------------------------
# W9: 頻度の基準・現配置の自動導出・現配置の移動量
# --------------------------------------------------------------------------
FrequencyBasis = Literal["qty", "lines"]


def parse_flags(flags: Optional[str]) -> FrozenSet[str]:
    """'flammable, cold' のようなカンマ区切りの区分を集合にする（空・None は空集合）。

    大文字・小文字はそろえる（casefold）。棚が 'flammable'・品目が 'Flammable' だと照合で外れ、
    品目がどの棚にも置けなかった（TP-BH15-11）。
    「なし」「無」「-」「非該当」など『区分がない』を表す値は区分なし（空）として扱う。危険物の列は
    該当しない品目をこうした値で埋めて書き出すのがふつうで、区分「なし」のまま照合するとその品目が
    どの棚にも置けなかった（TP-BH20-05。在庫 CSV の ``forecast._FALSE_WORDS`` と同じ考え方）。
    """
    if not flags:
        return frozenset()
    s = unicodedata.normalize("NFKC", str(flags)).casefold()
    return frozenset(
        f for f in (x.strip() for x in s.replace("、", ",").split(","))
        if f and f not in _NO_HAZARD_WORDS
    )


# 『区分がない』を表す値（NFKC・casefold 後）。全角の「－」は NFKC で "-" になる（TP-BH20-05）。
_NO_HAZARD_WORDS = frozenset({
    "なし", "無", "無し", "無い", "ない", "非該当", "該当なし", "該当無し", "対象外",
    "-", "--", "ー", "―", "‐", "—", "–", "×", "✕",
    "none", "n/a", "na", "nil", "null", "no", "false", "0",
})


def item_frequencies(
    records: Iterable[Mapping], *, basis: FrequencyBasis = "lines"
) -> Dict[str, Tuple[float, Optional[str]]]:
    """出荷明細から品目ごとの頻度と品名を数える。

    basis="lines": ピッキング回数 ＝ 出荷明細の行数（1行＝棚へ1回取りに行く）。歩く回数に
      直接効くので COI の「ピック頻度」として素直（W8 の ABC の行数基準と同じ考え方）。
    basis="qty": 出荷数量の合計（従来）。まとめ出荷が多い品は実際の歩行より高く出る。
    数量が0以下の行（返品・訂正）の扱いは ABC（``wms.compute_abc_center``・TP-BH3-09）と同じ（TP-BH4-04）:
      lines は数量が0より大きい行だけを1回のピッキングとして数える（0以下の行では棚へ取りに行かない）。
      qty は差し引きで足し、品目の合計が負なら0にそろえる。負の頻度のままだと COI が inf になって
      いちばん遠い棚に置かれ、期待移動が負になって削減率が100%を超え、移し替えの損得も逆転する。
    品名は品目の中で最小の文字列（従来の SQL の min(item_name) と同じ）。商品コードが空の行は数えない。
    """
    freq: Dict[str, float] = {}
    names: Dict[str, Optional[str]] = {}
    for r in records:
        code = r.get("item_code")
        if not code:
            continue
        q = float(r.get("qty") or 0.0)
        if basis == "lines":
            add = 1.0 if q > 0 else 0.0
        else:
            add = q
        freq[code] = freq.get(code, 0.0) + add
        name = r.get("item_name")
        if name:
            prev = names.get(code)
            names[code] = name if prev is None or name < prev else prev
        else:
            names.setdefault(code, None)
    return {code: (max(0.0, freq[code]), names.get(code)) for code in freq}


@dataclass
class CurrentPlacement:
    """出荷明細の棚番から読み取った現配置。"""

    current: Dict[str, float]            # item_code → 現 I/O 距離（棚マスタにあった品目だけ）
    location_by_item: Dict[str, str]     # item_code → 現 location_code（棚マスタにあった品目だけ）
    matched: int                         # 棚マスタにあった品目数
    unmatched: List[Dict]                # 棚マスタにない棚番: [{item_code, location_code}]（コード順）
    missing: int                         # 棚番が1行も入っていない品目数


def derive_current_placement(
    records: Iterable[Mapping], locations: List[SlotLocation]
) -> CurrentPlacement:
    """出荷明細の location_code から、品目ごとの「今の棚」を決める。

    品目ごとに棚番の出現行数を数え、最も多い棚（同数なら棚コードの昇順で先のもの）を現配置と
    する。ロケーション移動の途中や誤登録で棚番が混ざっても、最頻値なら実態に近い棚を選べる。
    棚コードは前後の空白を除いて棚マスタと完全一致で照合する。棚マスタにない棚番の品目は
    unmatched、棚番が1行も無い品目は missing として数える（どちらも current には入れない）。
    """
    by_code = {loc.code.strip(): loc for loc in locations}
    counts: Dict[str, Counter] = {}
    for r in records:
        code = r.get("item_code")
        if not code:
            continue
        c = counts.setdefault(code, Counter())
        loc = r.get("location_code")
        loc = str(loc).strip() if loc is not None else ""
        if loc:
            c[loc] += 1
    current: Dict[str, float] = {}
    loc_by_item: Dict[str, str] = {}
    unmatched: List[Dict] = []
    missing = 0
    for code in sorted(counts):
        c = counts[code]
        if not c:
            missing += 1
            continue
        best = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        loc = by_code.get(best)
        if loc is None:
            unmatched.append({"item_code": code, "location_code": best})
            continue
        current[code] = float(loc.io_distance)
        loc_by_item[code] = loc.code
    return CurrentPlacement(
        current=current, location_by_item=loc_by_item, matched=len(current),
        unmatched=unmatched, missing=missing,
    )


def current_travel(
    current: Mapping[str, float],
    freq: Mapping[str, float],
    *,
    fallback: Optional[Mapping[str, float]] = None,
) -> float:
    """現配置の期待移動量 ＝ Σ 頻度 × 現 I/O 距離（Heskett の期待移動と同じ式）。

    freq にある品目について数える。現配置が分からない品目は fallback（提案の I/O 距離など）が
    あればその値、無ければ数えない。
    """
    total = 0.0
    for code, f in freq.items():
        if code in current:
            d = float(current[code])
        elif fallback is not None and code in fallback:
            d = float(fallback[code])
        else:
            continue
        total += float(f) * d
    return total


def period_days_of(
    records: Iterable[Mapping], date_from: Optional[str] = None, date_to: Optional[str] = None,
    *, today: Optional[date] = None, span_records: Optional[Iterable[Mapping]] = None,
) -> int:
    """頻度を数えた日数（暦日・両端を含む）。

    日数は「指定した期間」と「実際に出荷がある期間（最初の出荷日〜最後の出荷日）」の重なりで数える:
    始まり = max(date_from, 最初の出荷日)、終わり = min(date_to, 最後の出荷日)。指定が無い側は
    出荷日をそのまま使う。期間の端をそのまま使うと、出荷が1日も無い日（データの前・まだ来ていない日・
    9999-12-31 の指定）まで日数に入り、1日あたり頻度＝合計÷日数が薄まって、得になる移し替えが
    「推奨なし」になるため（TP-BH6-06）。

    span_records: 「実際に出荷がある期間」を決める明細（期間で絞る前の全部）。None なら records。
    日付として読めない値は数えない。9999/12/31（日付なしの代わり）・1900/1/1・遠い未来の打ち間違い
    など、ありえない日（``ship_dates.plausible_bounds``）も数えない（TP-BH5-04・11）。
    読める出荷日が1つもないときは指定した期間（終わりは今日＋14日まで）、それも無ければ 1。
    today が None なら日本時間の今日。
    """
    _days, lo, hi = _period_window(records, date_from, date_to, today=today, span_records=span_records)
    if lo is None or hi is None or hi < lo:
        return 1
    return (hi - lo).days + 1


def _period_window(
    records: Iterable[Mapping], date_from: Optional[str], date_to: Optional[str],
    *, today: Optional[date], span_records: Optional[Iterable[Mapping]],
) -> Tuple[List[date], Optional[date], Optional[date]]:
    """(数える出荷日, 始まり, 終わり)。period_days_of・period_work_days_of の共通部分。"""
    days, _ignored = ignored_ship_days(records if span_records is None else span_records, today=today)
    lo = date.fromisoformat(date_from) if date_from else None
    hi = date.fromisoformat(date_to) if date_to else None
    if days:
        lo = max(lo, days[0]) if lo else days[0]
        hi = min(hi, days[-1]) if hi else days[-1]
    elif hi is not None:
        hi = min(hi, ship_dates.plausible_bounds([], today=today)[1])
    return days, lo, hi


def period_work_days_of(
    records: Iterable[Mapping], date_from: Optional[str] = None, date_to: Optional[str] = None,
    *, today: Optional[date] = None, span_records: Optional[Iterable[Mapping]] = None,
) -> Tuple[int, int]:
    """(頻度を数えた期間の稼働日数, 1週の稼働曜日数)。期間は period_days_of と同じ（TP-BH11-06）。

    平日は常に稼働、土日は出荷（span_records。None なら records）があれば稼働（``ship_dates.work_weekdays``）。
    1日あたりの回数 = 頻度 ÷ 稼働日数、効果を見る日数のうち稼働日 = horizon_days × 稼働曜日数 ÷ 7
    （``reslotting_moves``）。月〜金の1週間分だけの出荷で、30日ずっと毎日取りに行く前提にしない。
    読める出荷日が1つもないときは暦日（period_days_of の日数, 7）。
    """
    days, lo, hi = _period_window(records, date_from, date_to, today=today, span_records=span_records)
    if not days or lo is None or hi is None or hi < lo:
        return period_days_of(records, date_from, date_to, today=today, span_records=span_records), 7
    weekdays = ship_dates.work_weekdays(days)
    return max(1, ship_dates.count_work_days(lo, hi, weekdays)), len(weekdays)


def ignored_ship_days(
    records: Iterable[Mapping], *, today: Optional[date] = None,
) -> Tuple[List[date], List[date]]:
    """出荷明細の出荷日を（数える日, ありえないので外す日）に分ける（重複は1日にまとめる）。"""
    days = {d for d in (ship_dates.parse_day(r.get("ship_date")) for r in records) if d is not None}
    return ship_dates.split_plausible(sorted(days), today=today)


# --------------------------------------------------------------------------
# W9: 品目マスタ（容積・危険物区分）の CSV
# --------------------------------------------------------------------------
_ITEM_CODE_ALIASES = ("商品コード", "品目コード", "品番", "item_code", "sku", "jan", "コード")
_ITEM_NAME_ALIASES = ("商品名", "品目名", "品名", "item_name", "name")
_ITEM_VOLUME_ALIASES = ("容積", "体積", "unit_volume", "volume", "才数", "m3", "㎥")
# 危険物区分の列は、はっきり危険物を指す見出しだけで探す。「区分」だけで探すと「温度区分」「商品区分」
# 「保管区分」を危険物区分として読み、常温・冷凍などの値が区分になって全品目が置けなくなる（TP-BH5-14）。
_ITEM_HAZARD_ALIASES = ("危険物区分", "危険物", "hazard_flags", "hazard")


def map_item_master_columns(headers: List[str]) -> Dict[str, Optional[str]]:
    """見出しから 商品コード・商品名・容積・危険物区分 の列を探す（完全一致 → 部分一致）。"""
    norm = [(h, unicodedata.normalize("NFKC", h or "").strip().lower()) for h in headers]
    used: set = set()

    def find(aliases: Tuple[str, ...]) -> Optional[str]:
        keys = [unicodedata.normalize("NFKC", a).lower() for a in aliases]
        for a in keys:
            for h, n in norm:
                if h not in used and n == a:
                    used.add(h)
                    return h
        for a in keys:
            for h, n in norm:
                if h not in used and a in n:
                    used.add(h)
                    return h
        return None

    # 「商品コード」が「商品名」より先に部分一致で取られないよう、コード → 名前の順で探す。
    code = find(_ITEM_CODE_ALIASES)
    volume = find(_ITEM_VOLUME_ALIASES)
    hazard = find(_ITEM_HAZARD_ALIASES)
    name = find(_ITEM_NAME_ALIASES)
    return {"item_code": code, "item_name": name, "unit_volume": volume, "hazard_flags": hazard}


# 容積の上限（CSV 取込と PUT /items の ItemMasterIn で共通。TP-BH4-07）。単位は現場ごと（㎥・cm³ など）
# なので、cm³ で 1.1m×1.1m×1.5m のパレット（約 1,815,000）も入る大きさにする。
MAX_UNIT_VOLUME = 1_000_000_000.0
VOLUME_REASON = "容積は 0 より大きい数字で入れてください"
VOLUME_TOO_LARGE_REASON = "容積が大きすぎます（10億まで）"


def _parse_volume(value: Optional[str]) -> Tuple[Optional[float], bool]:
    """容積の文字列 → (値, 読めたか)。空は (None, True)。0 以下・数字でない・上限超えは (None, False)。"""
    s = unicodedata.normalize("NFKC", value or "").strip().replace(",", "")
    if not s:
        return None, True
    try:
        v = float(s)
    except ValueError:
        return None, False
    if not math.isfinite(v) or v <= 0 or v > MAX_UNIT_VOLUME:
        return None, False
    return v, True


def _volume_reason(value: Optional[str]) -> str:
    s = unicodedata.normalize("NFKC", value or "").strip().replace(",", "")
    try:
        if float(s) > MAX_UNIT_VOLUME:
            return VOLUME_TOO_LARGE_REASON
    except ValueError:
        pass
    return VOLUME_REASON


def parse_item_master_rows(
    rows: List[Mapping[str, str]], mapping: Mapping[str, Optional[str]]
) -> Tuple[List[Dict], List[Dict]]:
    """CSV の行 → (取り込む行, 飛ばした行 [{line, reason}])。

    行番号は見出しを1行目として数える（データの先頭が2行目）。商品コードが空の行と、容積が
    0 以下・数字でない行は飛ばす。容積が空の行は「容積なし」として取り込む（区分だけの登録）。
    同じ商品コードが2回あれば後の行を使う。容積・危険物区分の列そのものが無いときは、その項目の
    キーを行に入れない（取り込み側は登録済みの値を残す）。
    商品コードは前後の空白を取るだけ（WMS 取込・PUT /items と同じ）。NFKC などで全角を半角に
    変えると、全角コードで保存された出荷（例「ＳＫＵ１」）と別の品目になり、容積がつながらない。
    """
    good: Dict[str, Dict] = {}
    skipped: List[Dict] = []
    col_code = mapping.get("item_code")
    col_name = mapping.get("item_name")
    col_vol = mapping.get("unit_volume")
    col_hz = mapping.get("hazard_flags")
    for i, r in enumerate(rows):
        line = i + 2
        code = ((r.get(col_code) or "") if col_code else "").strip()
        if not code:
            skipped.append({"line": line, "reason": "商品コードが空です"})
            continue
        vol, ok = _parse_volume(r.get(col_vol) if col_vol else None)
        if not ok:
            skipped.append({"line": line, "reason": _volume_reason(r.get(col_vol) if col_vol else None)})
            continue
        name = (r.get(col_name) or "").strip() if col_name else ""
        hz = ",".join(sorted(parse_flags(r.get(col_hz) if col_hz else None)))
        row: Dict = {"item_code": code, "item_name": name or None}
        # CSV に無い列（mapping が None）はキーを入れない＝登録済みの値を変えない（TP-BH2-11）。
        # 列はあるがセルが空なら「容積なし」「区分なし」として None を入れる。
        if col_vol:
            row["unit_volume"] = vol
        if col_hz:
            row["hazard_flags"] = hz or None
        good[code] = row
    return list(good.values()), skipped
