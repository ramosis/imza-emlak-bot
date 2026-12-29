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

    def in_bounds(self, lat: float, lng: float, margin_deg: float = 0.003) -> bool:
        s, w, n, e = self.bbox
        return (s - margin_deg) <= lat <= (n + margin_deg) and (w - margin_deg) <= lng <= (e + margin_deg)

    def _snap_to_street(
        self, lat: float, lng: float, max_snap_m: float = 260.0
    ) -> Optional[Tuple[int, int, float, float, float]]:
        """
        Koordinatı en yakın sokak kenarına (u, v, t, snap_m, edge_len_m) eşler.
        Önce ızgarada en yakın 16 düğümü bulup komşu kenarları tarar; bulamazsa None döner.
        """
        if not self.nodes:
            return None
        gx = int(math.floor(lat / _GRID_DEG))
        gy = int(math.floor(lng / _GRID_DEG))
        cell_r = max(1, int(math.ceil(max_snap_m / 160.0)))
        candidates: List[Tuple[float, int]] = []
        for dx in range(-cell_r, cell_r + 1):
            for dy in range(-cell_r, cell_r + 1):
                for nid in self.grid.get((gx + dx, gy + dy), ()):
                    nlat, nlng = self.nodes[nid]
                    d = _dist_m_fast(lat, lng, nlat, nlng)
                    if d <= max_snap_m + 60.0:
                        candidates.append((d, nid))
        if not candidates:
            return None
        candidates.sort(key=lambda x: x[0])

        px = (lng - self.bbox[1]) * _EARTH_M_PER_LNG
        py = (lat - self.bbox[0]) * _EARTH_M_PER_LAT

        best: Optional[Tuple[int, int, float, float, float]] = None
        best_snap = max_snap_m + 1.0
        seen_edges: set[Tuple[int, int]] = set()

        for d_node, u in candidates[:18]:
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
            return None
        return best

    def compute_walk_zone(
        self,
        origin_lat: float,
        origin_lng: float,
        max_dist_m: int,
        targets: Optional[List[Tuple[int, float, float]]] = None,
    ) -> Dict[str, Any]:
        """
        Verilen başlangıç koordinatından yerel sokak ağı boyunca max_dist_m yürüyüş poligonu
        ve hedef noktaların gerçek sokak yürüyüş mesafelerini hesaplar.
        """
        if not self.in_bounds(origin_lat, origin_lng):
            return {"in_coverage": False, "isochrone": None, "distances": {}}

        snap = self._snap_to_street(origin_lat, origin_lng, max_snap_m=450.0)
        if snap is None:
            return {"in_coverage": False, "isochrone": None, "distances": {}}

        ou, ov, ot, o_snap, o_len = snap
        # Bina/parsel ön cephe payı: sokağa <= 65 m içindeysek kaldırımdan başlat, uzaksa fazlasını ekle
        origin_penalty = max(0.0, o_snap - 65.0)
        budget = max(30.0, float(max_dist_m) - origin_penalty)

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
            if d > budget:
                break
            if d > dist.get(u, 1e18) + 1e-6:
                continue
            for v, w in self.adj[u]:
                nd = d + w
                if nd <= budget and nd < dist.get(v, 1e18):
                    dist[v] = nd
                    heapq.heappush(pq, (nd, v))

        # Ulaşılan tüm düğümler + kenar üzerindeki kısmi sınır noktaları
        reached_pts: List[Tuple[float, float]] = [(origin_lat, origin_lng)]
        for u, du in dist.items():
            ulat, ulng = self.nodes[u]
            reached_pts.append((ulat, ulng))
            for v, w in self.adj[u]:
                dv = dist.get(v)
                if dv is None:
                    rem = budget - du
                    if 0.0 < rem < w:
                        frac = rem / float(w)
                        vlat, vlng = self.nodes[v]
                        reached_pts.append((ulat + frac * (vlat - ulat), ulng + frac * (vlng - ulng)))
                elif u < v and w > 18:
                    vlat, vlng = self.nodes[v]
                    steps = max(2, int(w // 16))
                    for k in range(1, steps):
                        f = k / float(steps)
                        reached_pts.append((ulat + f * (vlat - ulat), ulng + f * (vlng - ulng)))

        isochrone = _build_polar_isochrone(origin_lat, origin_lng, reached_pts, pad_m=22.0)

        target_distances: Dict[int, int] = {}
        if targets:
            for tid, tlat, tlgn in targets:
                if _dist_m_fast(origin_lat, origin_lng, tlat, tlgn) > float(max_dist_m) + 15.0:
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
                total_walk = origin_penalty + target_penalty + best_walk
                if total_walk <= float(max_dist_m):
                    target_distances[tid] = max(1, int(round(total_walk)))

        return {
            "in_coverage": True,
            "isochrone": isochrone,
            "distances": target_distances,
            "reached_nodes": len(dist),
        }


def _build_polar_isochrone(
    olat: float, olng: float, pts: List[Tuple[float, float]], pad_m: float = 22.0, n_sectors: int = 64
) -> Optional[Dict[str, Any]]:
    """Ulaşılan sokak ağından kendine kesişmeyen (star-shaped) gerçekçi yürüyüş sınırı GeoJSON poligonu üretir."""
    if not pts:
        return None
    sect_r = [0.0] * n_sectors
    sec_step = (2.0 * math.pi) / float(n_sectors)
    # Her sokak noktası etrafında gerçek 8 yönlü 22m cephe derinliği uygula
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
            ang = math.atan2(dy, dx)
            if ang < 0.0:
                ang += 2.0 * math.pi
            idx = int(ang / sec_step) % n_sectors
            if r > sect_r[idx]:
                sect_r[idx] = r

    # Tekil/iki sektörlük blok içi boşlukları yumuşat; geniş engelsiz boşlukları bariyer girintisi olarak koru
    filled = list(sect_r)
    for i in range(n_sectors):
        if filled[i] <= 0.0:
            prev1 = filled[(i - 1) % n_sectors]
            next1 = filled[(i + 1) % n_sectors]
            if prev1 > 0.0 and next1 > 0.0:
                filled[i] = 0.5 * (prev1 + next1)
    for i in range(n_sectors):
        if filled[i] <= 0.0:
            filled[i] = pad_m * 1.25

    coords: List[List[float]] = []
    for i in range(n_sectors):
        # Komşularla 0.2 - 0.6 - 0.2 yumuşatma
        r_smooth = (
            0.2 * filled[(i - 1) % n_sectors]
            + 0.6 * filled[i]
            + 0.2 * filled[(i + 1) % n_sectors]
        )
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
