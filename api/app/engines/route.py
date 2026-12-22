"""配送ルート最適化エンジン（決定論・外部API不使用）。

緯度経度からハバサイン距離行列を作り、最近傍法＋2-opt で巡回順を最適化する。
複数便（車両）へは、最適化した1本の順路を距離が均等になるよう分割して割り当てる。

Google Maps 等の実道路距離・渋滞は将来の拡張（鍵ありで精度向上）。本エンジンは
鍵無しで動く直線距離ベースの近似で、順路・総距離・所要時間の目安を出す。
"""
from __future__ import annotations

import json
import logging
import math
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

log = logging.getLogger("logimanual.engines.route")

EARTH_KM = 6371.0088


@dataclass
class Stop:
    name: str
    lat: float
    lng: float


def haversine_km(a: Stop, b: Stop) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dphi = math.radians(b.lat - a.lat)
    dlmb = math.radians(b.lng - a.lng)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(h)))


def distance_matrix(stops: Sequence[Stop]) -> List[List[float]]:
    n = len(stops)
    d = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            dist = haversine_km(stops[i], stops[j])
            d[i][j] = d[j][i] = dist
    return d


def _route_len(order: Sequence[int], d: List[List[float]], *, closed: bool) -> float:
    total = sum(d[order[i]][order[i + 1]] for i in range(len(order) - 1))
    if closed and len(order) > 1:
        total += d[order[-1]][order[0]]
    return total


def nearest_neighbor(d: List[List[float]], start: int = 0) -> List[int]:
    n = len(d)
    unvisited = set(range(n))
    unvisited.discard(start)
    order = [start]
    cur = start
    while unvisited:
        nxt = min(unvisited, key=lambda j: d[cur][j])
        order.append(nxt)
        unvisited.discard(nxt)
        cur = nxt
    return order


def two_opt(order: List[int], d: List[List[float]], *, closed: bool, max_pass: int = 20) -> List[int]:
    best = order[:]
    improved = True
    passes = 0
    while improved and passes < max_pass:
        improved = False
        passes += 1
        for i in range(1, len(best) - 1):
            for k in range(i + 1, len(best)):
                cand = best[:i] + best[i:k + 1][::-1] + best[k + 1:]
                if _route_len(cand, d, closed=closed) + 1e-9 < _route_len(best, d, closed=closed):
                    best = cand
                    improved = True
    return best


def _split_balanced(order_no_depot: List[int], vehicles: int) -> List[List[int]]:
    """デポ以外の訪問順を、車両数へ連続チャンクで均等分割する。"""
    v = max(1, min(vehicles, len(order_no_depot))) if order_no_depot else max(1, vehicles)
    chunks: List[List[int]] = [[] for _ in range(v)]
    base, extra = divmod(len(order_no_depot), v)
    idx = 0
    for c in range(v):
        take = base + (1 if c < extra else 0)
        chunks[c] = order_no_depot[idx:idx + take]
        idx += take
    return [c for c in chunks if c]


def _parse_duration_sec(value) -> Optional[float]:
    """Routes API の duration（"160s" 形式）を秒に変換する。"""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.endswith("s"):
        try:
            return float(value[:-1])
        except ValueError:
            return None
    return None


def routes_api_matrix(
    stops: Sequence[Stop], api_key: str, *, timeout: float = 12.0
) -> Optional[Tuple[List[List[float]], List[List[float]]]]:
    """Routes API computeRouteMatrix で実道路の (距離km, 所要min) 行列を得る。

    Distance Matrix API の後継。1リクエスト最大625要素（origins×destinations）
    のため、原点をブロック分割して呼ぶ。取得できなかったペアは直線距離由来の
    既定値のままにして、部分的な欠落でも全体が壊れないようにする。
    失敗時は None を返し、呼び出し側がレガシーAPI／ハバサインへフォールバックする。
    """
    n = len(stops)
    if n == 0 or not api_key:
        return None
    # 既定値は直線距離（未取得ペアの穴埋め）。
    dist = distance_matrix(stops)
    dur = [[dist[i][j] / 30.0 * 60.0 for j in range(n)] for i in range(n)]

    def wp(s: Stop) -> dict:
        return {"waypoint": {"location": {"latLng": {"latitude": s.lat, "longitude": s.lng}}}}

    block = max(1, 625 // max(1, n))  # origins×destinations ≤ 625
    try:
        for i0 in range(0, n, block):
            origins = [wp(s) for s in stops[i0:i0 + block]]
            body = json.dumps({
                "origins": origins,
                "destinations": [wp(s) for s in stops],
                "travelMode": "DRIVE",
                "routingPreference": "TRAFFIC_AWARE",
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix",
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-Goog-Api-Key": api_key,
                    "X-Goog-FieldMask":
                        "originIndex,destinationIndex,duration,distanceMeters,condition",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                elements = json.loads(resp.read().decode("utf-8"))
            if not isinstance(elements, list):
                return None
            for el in elements:
                if el.get("condition") != "ROUTE_EXISTS":
                    continue
                oi = i0 + int(el.get("originIndex", 0))
                di = int(el.get("destinationIndex", 0))
                meters = el.get("distanceMeters")
                secs = _parse_duration_sec(el.get("duration"))
                if meters is not None:
                    dist[oi][di] = float(meters) / 1000.0
                if secs is not None:
                    dur[oi][di] = secs / 60.0
        return dist, dur
    except Exception:  # noqa: BLE001 - any failure → caller falls back
        log.warning("routes api matrix failed; falling back", exc_info=True)
        return None


def google_distance_matrix(
    stops: Sequence[Stop], api_key: str, *, timeout: float = 8.0
) -> Optional[Tuple[List[List[float]], List[List[float]]]]:
    """Google Distance Matrix API で実道路の (距離km, 所要min) 行列を得る。

    失敗（キー不正・ネットワーク・上限超過）時は None を返し、呼び出し側は
    ハバサイン直線距離へフォールバックする。25×25 を超える場合は行チャンクする。
    """
    n = len(stops)
    if n == 0 or not api_key:
        return None
    coords = [f"{s.lat},{s.lng}" for s in stops]
    dist = [[0.0] * n for _ in range(n)]
    dur = [[0.0] * n for _ in range(n)]
    try:
        for i0 in range(0, n, 25):
            origins = coords[i0:i0 + 25]
            for j0 in range(0, n, 25):
                dests = coords[j0:j0 + 25]
                params = urllib.parse.urlencode({
                    "origins": "|".join(origins),
                    "destinations": "|".join(dests),
                    "key": api_key,
                    "mode": "driving",
                })
                url = f"https://maps.googleapis.com/maps/api/distancematrix/json?{params}"
                with urllib.request.urlopen(url, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if data.get("status") != "OK":
                    log.warning("google distance matrix status=%s", data.get("status"))
                    return None
                for ri, row in enumerate(data.get("rows", [])):
                    for cj, el in enumerate(row.get("elements", [])):
                        if el.get("status") != "OK":
                            return None
                        dist[i0 + ri][j0 + cj] = el["distance"]["value"] / 1000.0  # m→km
                        dur[i0 + ri][j0 + cj] = el["duration"]["value"] / 60.0     # s→min
        return dist, dur
    except Exception:  # noqa: BLE001 - any failure → haversine fallback
        log.warning("google distance matrix failed; falling back to haversine", exc_info=True)
        return None


def optimize(
    stops: List[Stop],
    *,
    depot_index: int = 0,
    vehicles: int = 1,
    speed_kmph: float = 30.0,
    service_min_per_stop: float = 5.0,
    matrix: Optional[List[List[float]]] = None,
    duration_matrix: Optional[List[List[float]]] = None,
    distance_source: str = "haversine",
) -> dict:
    """順路最適化。1本の最適順路を作り、便数へ分割して各便の順路を返す。

    ``matrix`` を渡すとその距離行列で最適化する（例: Google の実道路距離）。
    ``duration_matrix`` があれば所要時間はそれを使う（渋滞込みの実所要時間）。
    """
    n = len(stops)
    if n == 0:
        return {"routes": [], "total_distance_km": 0.0, "total_time_min": 0.0,
                "stop_count": 0, "vehicles": 0, "distance_source": distance_source}
    d = matrix if matrix is not None else distance_matrix(stops)
    order = nearest_neighbor(d, start=depot_index)
    order = two_opt(order, d, closed=True)
    # デポを先頭に回す
    di = order.index(depot_index)
    order = order[di:] + order[:di]
    rest = [i for i in order if i != depot_index]
    groups = _split_balanced(rest, vehicles) or [[]]

    routes = []
    total_dist = 0.0
    total_time = 0.0
    speed = max(1e-6, speed_kmph)
    for g in groups:
        seq = [depot_index] + g
        # 各便もデポ発・デポ着で 2-opt
        seq = two_opt(seq, d, closed=True) if len(seq) > 3 else seq
        di2 = seq.index(depot_index)
        seq = seq[di2:] + seq[:di2]
        dist = _route_len(seq, d, closed=True)
        if duration_matrix is not None:
            drive_min = _route_len(seq, duration_matrix, closed=True)
        else:
            drive_min = dist / speed * 60.0
        service_min = service_min_per_stop * len(g)
        rmin = drive_min + service_min
        total_dist += dist
        total_time = max(total_time, rmin)  # 便は並行なので最長便が全体所要
        routes.append({
            "stops": [{"name": stops[i].name, "lat": stops[i].lat, "lng": stops[i].lng} for i in seq],
            "order_index": seq,
            "distance_km": round(dist, 2),
            "drive_min": round(drive_min, 1),
            "service_min": round(service_min, 1),
            "time_min": round(rmin, 1),
            "stop_count": len(g),
        })
    return {
        "routes": routes,
        "total_distance_km": round(total_dist, 2),
        "total_time_min": round(total_time, 1),   # 最長便（並行運行の完了時刻目安）
        "stop_count": n - 1,
        "vehicles": len(routes),
        "distance_source": distance_source,        # google | haversine
    }
