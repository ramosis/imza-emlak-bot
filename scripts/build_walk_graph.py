"""
Kütahya Merkez Yerel Yürüyüş Ağı İndirici (OpenStreetMap Overpass -> assets/kutahya_walk_graph.json.gz).

Kullanım:
    python scripts/build_walk_graph.py
"""
from __future__ import annotations

import heapq
import gzip
import json
import math
import os
import urllib.parse
import urllib.request

# Tüm Kütahya Merkez, Yoncalı, Enne, Hacıazizler, Karaağaç, Işıkkara, Soğukçeşme ve OSB'yi kapsayan geniş çerçeve
BBOX = (39.350, 29.780, 39.605, 30.140)  # min_lat, min_lng, max_lat, max_lng
OUT_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "kutahya_walk_graph.json.gz")
_MAX_EDGE_STEP_M = 42.0
_DIVIDED_URBAN_HIGHWAYS = {
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
}


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def fetch_osm_walkways(bbox=BBOX) -> dict:
    s, w, n, e = bbox
    query = f"""[out:json][timeout:90];
(
  way["highway"~"^(residential|living_street|pedestrian|footway|path|steps|cycleway|service|unclassified|tertiary|tertiary_link|secondary|secondary_link|primary|primary_link|track)$"]["access"!~"^(private|no)$"]["foot"!="no"]({s},{w},{n},{e});
  way["highway"~"^(trunk|trunk_link)$"]["foot"~"^(yes|designated)$"]({s},{w},{n},{e});
);
(._;>;);
out body;"""
    url = "https://overpass-api.de/api/interpreter"
    req = urllib.request.Request(
        url,
        data=("data=" + urllib.parse.quote(query)).encode("utf-8"),
        headers={"User-Agent": "ImzaGYO-WalkGraphBuilder/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _bounded_shortest_path_lt(
    adj: dict[int, list[tuple[int, float]]],
    start: int,
    goal: int,
    limit: float,
) -> bool:
    """Ham OSM grafında start->goal kısa yolu limit'in altındaysa True döner."""
    dist: dict[int, float] = {start: 0.0}
    pq: list[tuple[float, int]] = [(0.0, start)]
    while pq:
        d, x = heapq.heappop(pq)
        if x == goal:
            return True
        if d > limit:
            return False
        if d > dist.get(x, 1e18) + 1e-6:
            continue
        for y, w in adj.get(x, ()):
            nd = d + w
            if nd <= limit and nd < dist.get(y, 1e18):
                dist[y] = nd
                heapq.heappush(pq, (nd, y))
    return False


def _detect_urban_boulevard_crosswalks(
    raw_nodes: dict[int, tuple[float, float]],
    node_info: dict[int, list[tuple[int, str, str, str, bool, bool, bool]]],
    raw_adj: dict[int, list[tuple[int, float]]],
) -> list[tuple[int, int, float]]:
    """
    Şehir içi bölünmüş bulvarların (Atatürk Blv., Menderes Blv. vb.) çift şeritleri arasında
    OSM'de çizilmemiş kavşak/yaya geçidi bağlantılarını çevre yolunu ('trunk') ve site içlerini
    kesinlikle hariç tutarak güvenli biçimde tespit eder.
    """
    grid: dict[tuple[int, int], list[int]] = {}
    for nid in node_info:
        lat, lng = raw_nodes[nid]
        grid.setdefault((int(math.floor(lat / 0.0006)), int(math.floor(lng / 0.0006))), []).append(nid)

    crosswalks: list[tuple[int, int, float]] = []
    seen_pairs: set[tuple[int, int]] = set()
    link_ok_hw = _DIVIDED_URBAN_HIGHWAYS | {"footway", "pedestrian", "residential"}

    for u in sorted(node_info.keys()):
        iu = node_info[u]
        if any(x[4] or x[5] or x[1] in ("trunk", "trunk_link") for x in iu):
            continue
        hws_u = {x[1] for x in iu}
        if not (hws_u & _DIVIDED_URBAN_HIGHWAYS):
            continue
        if len(raw_adj.get(u, ())) < 3 and not any(
            x[1] in ("footway", "pedestrian", "primary_link", "secondary_link", "tertiary_link") or x[6]
            for x in iu
        ):
            continue

        layers_u = {x[3] for x in iu}
        names_u = {x[2] for x in iu if x[2]}
        ways_u = {x[0] for x in iu}
        lat1, lng1 = raw_nodes[u]
        gx = int(math.floor(lat1 / 0.0006))
        gy = int(math.floor(lng1 / 0.0006))

        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for v in grid.get((gx + dx, gy + dy), ()):
                    if v <= u or (u, v) in seen_pairs:
                        continue
                    iv = node_info[v]
                    if any(x[4] or x[5] or x[1] in ("trunk", "trunk_link") for x in iv):
                        continue
                    if not ({x[3] for x in iv} & layers_u):
                        continue
                    hws_v = {x[1] for x in iv}
                    if not (hws_v & link_ok_hw):
                        continue
                    if not (hws_v & _DIVIDED_URBAN_HIGHWAYS) and len(raw_adj.get(v, ())) < 3 and not any(x[6] for x in iv):
                        continue
                    if ways_u & {x[0] for x in iv}:
                        continue

                    names_v = {x[2] for x in iv if x[2]}
                    sd = haversine_m(lat1, lng1, *raw_nodes[v])
                    same_boulevard = bool(names_u & names_v)
                    max_gap = 38.0 if (same_boulevard or ((hws_u & _DIVIDED_URBAN_HIGHWAYS) and (hws_v & _DIVIDED_URBAN_HIGHWAYS))) else 16.0
                    if sd <= 0.5 or sd > max_gap:
                        continue
                    if not _bounded_shortest_path_lt(raw_adj, u, v, max(105.0, sd * 3.8)):
                        seen_pairs.add((u, v))
                        crosswalks.append((u, v, sd))
                        raw_adj.setdefault(u, []).append((v, sd))
                        raw_adj.setdefault(v, []).append((u, sd))
    return crosswalks


def build_compact_graph(osm_data: dict) -> dict:
    raw_nodes: dict[int, tuple[float, float]] = {}
    elements = osm_data.get("elements") or []
    for el in elements:
        if el.get("type") == "node":
            raw_nodes[int(el["id"])] = (float(el["lat"]), float(el["lon"]))

    ways: list[list[int]] = []
    node_info: dict[int, list[tuple[int, str, str, str, bool, bool, bool]]] = {}
    raw_adj: dict[int, list[tuple[int, float]]] = {}

    for el in elements:
        if el.get("type") != "way":
            continue
        nds = [int(nid) for nid in (el.get("nodes") or []) if int(nid) in raw_nodes]
        if len(nds) < 2:
            continue
        ways.append(nds)
        tags = el.get("tags") or {}
        hw = str(tags.get("highway") or "")
        name = str(tags.get("name") or "").strip()
        layer = str(tags.get("layer") or "0").strip()
        is_br = bool(tags.get("bridge"))
        is_tn = bool(tags.get("tunnel"))
        wid = int(el["id"])
        for idx, nid in enumerate(nds):
            node_info.setdefault(nid, []).append((wid, hw, name, layer, is_br, is_tn, idx == 0 or idx == len(nds) - 1))
        for a, b in zip(nds, nds[1:]):
            d = haversine_m(*raw_nodes[a], *raw_nodes[b])
            raw_adj.setdefault(a, []).append((b, d))
            raw_adj.setdefault(b, []).append((a, d))

    crosswalks = _detect_urban_boulevard_crosswalks(raw_nodes, node_info, raw_adj)

    # Derece hesabı: kavşaklar, yaya geçitleri ve uç noktalar her zaman korunur
    degree: dict[int, int] = {}
    for nds in ways:
        degree[nds[0]] = degree.get(nds[0], 0) + 1
        degree[nds[-1]] = degree.get(nds[-1], 0) + 1
        for i in range(1, len(nds) - 1):
            degree[nds[i]] = degree.get(nds[i], 0) + 2
    for u_cw, v_cw, _ in crosswalks:
        degree[u_cw] = degree.get(u_cw, 0) + 1
        degree[v_cw] = degree.get(v_cw, 0) + 1

    kept_idx: dict[int, int] = {}
    nodes_out: list[list[int]] = []

    def _add_coord_node(lat: float, lng: float) -> int:
        idx = len(nodes_out)
        nodes_out.append([int(round(lat * 1_000_000)), int(round(lng * 1_000_000))])
        return idx

    def _get_idx(osm_id: int) -> int:
        idx = kept_idx.get(osm_id)
        if idx is None:
            lat, lng = raw_nodes[osm_id]
            idx = _add_coord_node(lat, lng)
            kept_idx[osm_id] = idx
        return idx

    edges_set: dict[tuple[int, int], int] = {}

    def _add_edge_segment(u: int, v: int, dist_m: float) -> None:
        if u == v:
            return
        w = max(1, int(round(dist_m)))
        a, b = (u, v) if u < v else (v, u)
        prev_w = edges_set.get((a, b))
        if prev_w is None or w < prev_w:
            edges_set[(a, b)] = w

    def _add_densified_subchain(sub_pts: list[tuple[float, float]], u: int, v: int, acc_dist: float) -> None:
        # Uzun veya kıvrımlı sokaklarda snap doğruluğu ve akış animasyonu için > 42m aralıkları koru/böl
        if len(sub_pts) >= 2 and acc_dist > _MAX_EDGE_STEP_M:
            prev_idx = u
            total_segs = len(sub_pts) - 1
            for s_idx in range(total_segs):
                lat1, lng1 = sub_pts[s_idx]
                lat2, lng2 = sub_pts[s_idx + 1]
                seg_d = haversine_m(lat1, lng1, lat2, lng2)
                is_last_seg = s_idx == total_segs - 1
                sub_steps = max(1, int(math.ceil(seg_d / _MAX_EDGE_STEP_M)))
                step_d = seg_d / float(sub_steps)
                for k in range(1, sub_steps + 1):
                    if is_last_seg and k == sub_steps:
                        nxt_idx = v
                    else:
                        f = k / float(sub_steps)
                        nxt_idx = _add_coord_node(lat1 + f * (lat2 - lat1), lng1 + f * (lng2 - lng1))
                    _add_edge_segment(prev_idx, nxt_idx, step_d)
                    prev_idx = nxt_idx
        else:
            _add_edge_segment(u, v, acc_dist)

    for nds in ways:
        anchor = nds[0]
        acc_dist = 0.0
        sub_pts: list[tuple[float, float]] = [raw_nodes[anchor]]
        for i in range(1, len(nds)):
            prev_n = nds[i - 1]
            cur_n = nds[i]
            lat1, lng1 = raw_nodes[prev_n]
            lat2, lng2 = raw_nodes[cur_n]
            acc_dist += haversine_m(lat1, lng1, lat2, lng2)
            sub_pts.append((lat2, lng2))

            is_endpoint = i == len(nds) - 1
            is_junction = degree.get(cur_n, 0) != 2
            if is_endpoint or is_junction or acc_dist >= 35.0:
                if cur_n != anchor:
                    u = _get_idx(anchor)
                    v = _get_idx(cur_n)
                    _add_densified_subchain(sub_pts, u, v, acc_dist)
                anchor = cur_n
                acc_dist = 0.0
                sub_pts = [raw_nodes[anchor]]

    for u_cw, v_cw, sd_cw in crosswalks:
        _add_edge_segment(_get_idx(u_cw), _get_idx(v_cw), sd_cw)

    edges_out = [[u, v, w] for (u, v), w in edges_set.items()]
    return {
        "version": 2,
        "bbox": list(BBOX),
        "crosswalk_links": len(crosswalks),
        "node_count": len(nodes_out),
        "edge_count": len(edges_out),
        "nodes": nodes_out,
        "edges": edges_out,
    }


def main() -> None:
    print("Overpass API üzerinden Kütahya Merkez yürüyüş yolları indiriliyor...")
    raw = fetch_osm_walkways()
    print(f"İndirilen OSM elemanı: {len(raw.get('elements') or [])}")
    graph = build_compact_graph(raw)
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with gzip.open(OUT_PATH, "wt", encoding="utf-8") as f:
        json.dump(graph, f, separators=(",", ":"))
    size_kb = os.path.getsize(OUT_PATH) / 1024.0
    print(
        f"Hazır: {OUT_PATH} ({size_kb:.1f} KB) | "
        f"Düğüm: {graph['node_count']} | Kenar: {graph['edge_count']} | "
        f"Bulvar Geçidi: {graph.get('crosswalk_links', 0)}"
    )


if __name__ == "__main__":
    main()
