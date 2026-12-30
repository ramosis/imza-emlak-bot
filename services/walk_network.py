from __future__ import annotations

import gzip
import heapq
import json
import math
import os
import time
from typing import Any, Dict, List, Optional, Tuple

_DEFAULT_GRAPH_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "assets", "kutahya_walk_graph.json.gz"
)
_GRID_DEG = 0.002  # ~220 m enlem x ~170 m boylam ızgara hücresi
_EARTH_M_PER_LAT = 111132.0
_KUTAHYA_COS_LAT = math.cos(math.radians(39.425))
_EARTH_M_PER_LNG = _EARTH_M_PER_LAT * _KUTAHYA_COS_LAT


def _dist_m_fast(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    dy = (lat2 - lat1) * _EARTH_M_PER_LAT
    dx = (lng2 - lng1) * _EARTH_M_PER_LNG
    return math.hypot(dx, dy)


def _point_to_segment_proj(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> Tuple[float, float, float]:
    """Düzlem metre koordinatında noktanın [a, b] kenarına dik izdüşümünü (t in [0,1], dist_m, seg_len_m) döner."""
    vx = bx - ax
    vy = by - ay
    seg_len2 = vx * vx + vy * vy
    if seg_len2 <= 1e-9:
        return 0.0, math.hypot(px - ax, py - ay), 0.0
    t = ((px - ax) * vx + (py - ay) * vy) / seg_len2
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    proj_x = ax + t * vx
    proj_y = ay + t * vy
    return t, math.hypot(px - proj_x, py - proj_y), math.sqrt(seg_len2)


class WalkGraph:
    """Kütahya yerel yaya yolu ağı ve milisaniye altı Dijkstra isochrone motoru."""

    def __init__(self, graph_data: Dict[str, Any]) -> None:
        raw_nodes = graph_data.get("nodes") or []
        raw_edges = graph_data.get("edges") or []
        bbox = graph_data.get("bbox") or [39.375, 29.865, 39.505, 30.085]
        self.bbox: Tuple[float, float, float, float] = (
            float(bbox[0]),
            float(bbox[1]),
            float(bbox[2]),
            float(bbox[3]),
        )

        self.nodes: List[Tuple[float, float]] = [
            (n[0] / 1_000_000.0 if abs(n[0]) > 90 else float(n[0]),
             n[1] / 1_000_000.0 if abs(n[1]) > 180 else float(n[1]))
            for n in raw_nodes
        ]
        n_cnt = len(self.nodes)
        self.adj: List[List[Tuple[int, int]]] = [[] for _ in range(n_cnt)]
        self.grid: Dict[Tuple[int, int], List[int]] = {}

        for idx, (lat, lng) in enumerate(self.nodes):
            key = (int(math.floor(lat / _GRID_DEG)), int(math.floor(lng / _GRID_DEG)))
            self.grid.setdefault(key, []).append(idx)

        for e in raw_edges:
            u, v, w = int(e[0]), int(e[1]), max(1, int(e[2]))
            if 0 <= u < n_cnt and 0 <= v < n_cnt and u != v:
                self.adj[u].append((v, w))
                self.adj[v].append((u, w))
        self._snap_cache: Dict[Tuple[int, int, int], Optional[Tuple[int, int, float, float, float]]] = {}

    def in_bounds(self, lat: float, lng: float, margin_deg: float = 0.003) -> bool:
        s, w, n, e = self.bbox
        return (s - margin_deg) <= lat <= (n + margin_deg) and (w - margin_deg) <= lng <= (e + margin_deg)

    def _snap_to_street(
        self, lat: float, lng: float, max_snap_m: float = 260.0
    ) -> Optional[Tuple[int, int, float, float, float]]:
        """
        Koordinatı en yakın sokak kenarına (u, v, t, snap_m, edge_len_m) eşler.
        Önce dar 3x3 ızgara halkasına bakar, yalnızca gerekirse dışa genişler ve sonuçları önbellekler.
        """
        if not self.nodes:
            return None
        ckey = (int(round(lat * 1_000_000)), int(round(lng * 1_000_000)), int(round(max_snap_m)))
        if ckey in self._snap_cache:
            return self._snap_cache[ckey]

        gx = int(math.floor(lat / _GRID_DEG))
        gy = int(math.floor(lng / _GRID_DEG))
        cell_r = max(1, int(math.ceil(max_snap_m / 160.0)))
        limit_d = max_snap_m + 60.0
        candidates: List[Tuple[float, int]] = []

        # 1. Halka (-1..+1 = 9 hücre): çoğu şehir içi eşleme burada biter
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for nid in self.grid.get((gx + dx, gy + dy), ()):
                    nlat, nlng = self.nodes[nid]
                    d = _dist_m_fast(lat, lng, nlat, nlng)
                    if d <= limit_d:
                        candidates.append((d, nid))

        # Yakında yeterli düğüm yoksa (ör. kırsal / geniş yarıçap), dış halkaları tara
        if cell_r > 1 and (not candidates or min(c[0] for c in candidates) > 130.0):
            for dx in range(-cell_r, cell_r + 1):
                for dy in range(-cell_r, cell_r + 1):
                    if -1 <= dx <= 1 and -1 <= dy <= 1:
                        continue
                    for nid in self.grid.get((gx + dx, gy + dy), ()):
                        nlat, nlng = self.nodes[nid]
                        d = _dist_m_fast(lat, lng, nlat, nlng)
                        if d <= limit_d:
                            candidates.append((d, nid))

        if not candidates:
            if len(self._snap_cache) > 25_000:
                self._snap_cache.clear()
            self._snap_cache[ckey] = None
            return None
        candidates.sort(key=lambda x: x[0])

        px = (lng - self.bbox[1]) * _EARTH_M_PER_LNG
        py = (lat - self.bbox[0]) * _EARTH_M_PER_LAT

        best: Optional[Tuple[int, int, float, float, float]] = None
        best_snap = max_snap_m + 1.0
        seen_edges: set[Tuple[int, int]] = set()

        for d_node, u in candidates[:8]:
            if d_node > best_snap + 55.0:
                break
            if not self.adj[u]:
                if d_node < best_snap:
                    best_snap = d_node
                    best = (u, u, 0.0, d_node, 0.0)
                continue
            ulat, ulng = self.nodes[u]
            ax = (ulng - self.bbox[1]) * _EARTH_M_PER_LNG
            ay = (ulat - self.bbox[0]) * _EARTH_M_PER_LAT
            for v, w in self.adj[u]:
                ek = (u, v) if u < v else (v, u)
                if ek in seen_edges:
                    continue
                seen_edges.add(ek)
                vlat, vlng = self.nodes[v]
                bx = (vlng - self.bbox[1]) * _EARTH_M_PER_LNG
                by = (vlat - self.bbox[0]) * _EARTH_M_PER_LAT
                t, sd, seg_len = _point_to_segment_proj(px, py, ax, ay, bx, by)
                if sd < best_snap:
                    best_snap = sd
                    if u < v:
                        best = (u, v, t, sd, max(1.0, seg_len))
                    else:
                        best = (v, u, 1.0 - t, sd, max(1.0, seg_len))

        if best is None or best[3] > max_snap_m:
            best = None
        if len(self._snap_cache) > 25_000:
            self._snap_cache.clear()
        self._snap_cache[ckey] = best
        return best

    def compute_walk_zone(
        self,
        origin_lat: float,
        origin_lng: float,
        max_dist_m: int,
        targets: Optional[List[Tuple[int, float, float]]] = None,
        measure_dist_m: Optional[int] = None,
        skip_geometry: bool = False,
    ) -> Dict[str, Any]:
        """
        Verilen başlangıç koordinatından yerel sokak ağı boyunca max_dist_m yürüyüş poligonu,
        sokak akış segmentleri ve hedef noktaların gerçek sokak yürüyüş mesafelerini hesaplar.
        """
        if not self.in_bounds(origin_lat, origin_lng):
            return {"in_coverage": False, "isochrone": None, "segments": [], "distances": {}}

        snap = self._snap_to_street(origin_lat, origin_lng, max_snap_m=450.0)
        if snap is None:
            return {"in_coverage": False, "isochrone": None, "segments": [], "distances": {}}

        ou, ov, ot, o_snap, o_len = snap
        # Bina/parsel ön cephe payı: sokağa <= 65 m içindeysek kaldırımdan başlat, uzaksa fazlasını ekle
        origin_penalty = max(0.0, o_snap - 65.0)
        zone_budget = max(30.0, float(max_dist_m) - origin_penalty)
        eff_measure_m = max(float(max_dist_m), float(measure_dist_m or max_dist_m))
        dijkstra_budget = max(zone_budget, eff_measure_m - origin_penalty)

        dist: Dict[int, float] = {}
        pq: List[Tuple[float, int]] = []
        if ou == ov:
            dist[ou] = 0.0
            heapq.heappush(pq, (0.0, ou))
        else:
            du = ot * o_len
            dv = (1.0 - ot) * o_len
            dist[ou] = du
            dist[ov] = dv
            heapq.heappush(pq, (du, ou))
            heapq.heappush(pq, (dv, ov))

        while pq:
            d, u = heapq.heappop(pq)
            if d > dijkstra_budget:
                break
            if d > dist.get(u, 1e18) + 1e-6:
                continue
            for v, w in self.adj[u]:
                nd = d + w
                if nd <= dijkstra_budget and nd < dist.get(v, 1e18):
                    dist[v] = nd
                    heapq.heappush(pq, (nd, v))

        # Ulaşılan tüm düğümler + sokak akış animasyonu için yönlü segmentler ([lat1, lng1, lat2, lng2, d0, d1])
        reached_pts: List[Tuple[float, float]] = [(origin_lat, origin_lng)]
        segments: List[List[Any]] = []
        zone_node_count = 0
        isochrone = None

        if not skip_geometry:
            # Başlangıç noktasının snapped sokak kenarı üzerindeki dalga çıkışı
            if ou != ov:
                ulat0, ulng0 = self.nodes[ou]
                vlat0, vlng0 = self.nodes[ov]
                slat = ulat0 + ot * (vlat0 - ulat0)
                slng = ulng0 + ot * (vlng0 - ulng0)
                if 2.0 <= o_snap <= float(max_dist_m):
                    segments.append([round(origin_lat, 6), round(origin_lng, 6), round(slat, 6), round(slng, 6), 0, int(round(origin_penalty))])
                du0 = ot * o_len
                dv0 = (1.0 - ot) * o_len
                if du0 > 0.5:
                    f0 = min(1.0, zone_budget / du0)
                    elat = slat + f0 * (ulat0 - slat)
                    elng = slng + f0 * (ulng0 - slng)
                    segments.append([round(slat, 6), round(slng, 6), round(elat, 6), round(elng, 6), int(round(origin_penalty)), int(round(origin_penalty + min(zone_budget, du0)))])
                if dv0 > 0.5:
                    f1 = min(1.0, zone_budget / dv0)
                    elat = slat + f1 * (vlat0 - slat)
                    elng = slng + f1 * (vlng0 - slng)
                    segments.append([round(slat, 6), round(slng, 6), round(elat, 6), round(elng, 6), int(round(origin_penalty)), int(round(origin_penalty + min(zone_budget, dv0)))])

            for u, du in dist.items():
                if du > zone_budget:
                    continue
                zone_node_count += 1
                ulat, ulng = self.nodes[u]
                reached_pts.append((ulat, ulng))
                for v, w in self.adj[u]:
                    if ou != ov and ((u == ou and v == ov) or (u == ov and v == ou)):
                        continue
                    dv_raw = dist.get(v)
                    dv = dv_raw if (dv_raw is not None and dv_raw <= zone_budget) else None
                    vlat, vlng = self.nodes[v]
                    if dv is None:
                        rem = zone_budget - du
                        if 0.5 < rem < w:
                            frac = rem / float(w)
                            plat = ulat + frac * (vlat - ulat)
                            plng = ulng + frac * (vlng - ulng)
                            reached_pts.append((plat, plng))
                            segments.append([round(ulat, 6), round(ulng, 6), round(plat, 6), round(plng, 6), int(round(origin_penalty + du)), int(round(origin_penalty + zone_budget))])
                    elif u < v:
                        if w > 18:
                            steps = max(2, int(w // 16))
                            for k in range(1, steps):
                                f = k / float(steps)
                                reached_pts.append((ulat + f * (vlat - ulat), ulng + f * (vlng - ulng)))
                        if du <= dv:
                            a_lat, a_lng, da = ulat, ulng, du
                            b_lat, b_lng, db = vlat, vlng, dv
                        else:
                            a_lat, a_lng, da = vlat, vlng, dv
                            b_lat, b_lng, db = ulat, ulng, du
                        if db - da >= w - 1.0:
                            segments.append([round(a_lat, 6), round(a_lng, 6), round(b_lat, 6), round(b_lng, 6), int(round(origin_penalty + da)), int(round(origin_penalty + min(zone_budget, da + w)))])
                        else:
                            d_meet = min(zone_budget, 0.5 * (da + db + w))
                            fm = max(0.05, min(0.95, (d_meet - da) / float(w))) if w > 0 else 0.5
                            mlat = a_lat + fm * (b_lat - a_lat)
                            mlng = a_lng + fm * (b_lng - a_lng)
                            segments.append([round(a_lat, 6), round(a_lng, 6), round(mlat, 6), round(mlng, 6), int(round(origin_penalty + da)), int(round(origin_penalty + d_meet))])
                            segments.append([round(b_lat, 6), round(b_lng, 6), round(mlat, 6), round(mlng, 6), int(round(origin_penalty + db)), int(round(origin_penalty + d_meet))])

            if len(segments) > 4500:
                segments.sort(key=lambda s: s[4])
                segments = segments[:4500]
            else:
                segments.sort(key=lambda s: s[4])

            isochrone = _build_polar_isochrone(origin_lat, origin_lng, reached_pts, pad_m=12.0, max_r_m=float(max_dist_m))
        else:
            zone_node_count = sum(1 for du in dist.values() if du <= zone_budget)

        target_distances: Dict[int, int] = {}
        all_distances: Dict[int, int] = {}
        if targets:
            for tid, tlat, tlgn in targets:
                straight_m = _dist_m_fast(origin_lat, origin_lng, tlat, tlgn)
                if straight_m > eff_measure_m + 15.0:
                    continue
                tsnap = self._snap_to_street(tlat, tlgn, max_snap_m=220.0)
                if tsnap is None:
                    continue
                tu, tv, tt, t_snap, t_len = tsnap
                target_penalty = max(0.0, t_snap - 65.0)
                best_walk = 1e18
                if ou != ov and tu == ou and tv == ov:
                    best_walk = abs(tt - ot) * o_len
                if tu in dist:
                    cand = dist[tu] + tt * t_len
                    if cand < best_walk:
                        best_walk = cand
                if tv in dist:
                    cand = dist[tv] + (1.0 - tt) * t_len
                    if cand < best_walk:
                        best_walk = cand
                if best_walk >= 1e17:
                    continue
                total_walk = max(straight_m, origin_penalty + target_penalty + best_walk)
                rounded = max(1, int(round(total_walk)))
                if total_walk <= float(max_dist_m):
                    target_distances[tid] = rounded
                if total_walk <= eff_measure_m:
                    all_distances[tid] = rounded

        return {
            "in_coverage": True,
            "isochrone": isochrone,
            "segments": segments,
            "origin_snap_m": round(o_snap, 1),
            "distances": target_distances,
            "all_distances": all_distances,
            "reached_nodes": zone_node_count,
        }


def _build_polar_isochrone(
    olat: float,
    olng: float,
    pts: List[Tuple[float, float]],
    pad_m: float = 12.0,
    n_sectors: int = 72,
    max_r_m: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Ulaşılan sokak ağı için alttaki çok silik arka plan gölgesi (şişirme olmadan) üretir."""
    if not pts:
        return None
    sect_r = [0.0] * n_sectors
    sec_step = (2.0 * math.pi) / float(n_sectors)
    ring_offsets = [
        (pad_m * math.cos(k * math.pi / 4.0), pad_m * math.sin(k * math.pi / 4.0))
        for k in range(8)
    ]

    for plat, plng in pts:
        dx0 = (plng - olng) * _EARTH_M_PER_LNG
        dy0 = (plat - olat) * _EARTH_M_PER_LAT
        for ox, oy in ring_offsets:
            dx = dx0 + ox
            dy = dy0 + oy
            r = math.hypot(dx, dy)
            if max_r_m is not None and r > max_r_m:
                r = max_r_m
            ang = math.atan2(dy, dx)
            if ang < 0.0:
                ang += 2.0 * math.pi
            idx = int(ang / sec_step) % n_sectors
            if r > sect_r[idx]:
                sect_r[idx] = r

    filled = list(sect_r)
    for i in range(n_sectors):
        if filled[i] <= 0.0:
            prev1 = filled[(i - 1) % n_sectors]
            next1 = filled[(i + 1) % n_sectors]
            if prev1 > 0.0 and next1 > 0.0:
                filled[i] = min(prev1, next1) * 0.75
    for i in range(n_sectors):
        if filled[i] <= 0.0:
            filled[i] = pad_m * 1.1

    coords: List[List[float]] = []
    for i in range(n_sectors):
        r_smooth = (
            0.15 * filled[(i - 1) % n_sectors]
            + 0.70 * filled[i]
            + 0.15 * filled[(i + 1) % n_sectors]
        )
        if max_r_m is not None and r_smooth > max_r_m:
            r_smooth = max_r_m
        theta = (i + 0.5) * sec_step
        dx = r_smooth * math.cos(theta)
        dy = r_smooth * math.sin(theta)
        plat = olat + dy / _EARTH_M_PER_LAT
        plng = olng + dx / _EARTH_M_PER_LNG
        coords.append([round(plng, 6), round(plat, 6)])

    if coords:
        coords.append(coords[0])
    return {"type": "Polygon", "coordinates": [coords]}


_CACHED_GRAPH: Optional[WalkGraph] = None
_GRAPH_TRIED = False


def get_kutahya_walk_graph(graph_path: str = _DEFAULT_GRAPH_PATH) -> Optional[WalkGraph]:
    """Kütahya yerel sokak ağı grafiğini bellekte tekil olarak yükler."""
    global _CACHED_GRAPH, _GRAPH_TRIED
    if _CACHED_GRAPH is not None:
        return _CACHED_GRAPH
    if _GRAPH_TRIED and graph_path == _DEFAULT_GRAPH_PATH:
        return None
    if graph_path == _DEFAULT_GRAPH_PATH:
        _GRAPH_TRIED = True
    if not os.path.exists(graph_path):
        return None
    try:
        t0 = time.perf_counter()
        if graph_path.endswith(".gz"):
            with gzip.open(graph_path, "rt", encoding="utf-8") as f:
                data = json.load(f)
        else:
            with open(graph_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        wg = WalkGraph(data)
        if graph_path == _DEFAULT_GRAPH_PATH:
            _CACHED_GRAPH = wg
        return wg
    except Exception:
        return None
