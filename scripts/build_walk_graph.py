"""
Kütahya Merkez Yerel Yürüyüş Ağı İndirici (OpenStreetMap Overpass -> assets/kutahya_walk_graph.json.gz).

Kullanım:
    python scripts/build_walk_graph.py
"""
from __future__ import annotations

import gzip
import json
import math
import os
import urllib.parse
import urllib.request

# Tüm Kütahya Merkez mahalle merkezlerini kapsayan geniş çerçeve (Yoncalı, İnköy, Çöğürler, OSB dahil)
BBOX = (39.375, 29.865, 39.505, 30.085)  # min_lat, min_lng, max_lat, max_lng
OUT_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "kutahya_walk_graph.json.gz")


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


def build_compact_graph(osm_data: dict) -> dict:
    raw_nodes: dict[int, tuple[float, float]] = {}
    ways: list[list[int]] = []

    for el in osm_data.get("elements") or []:
        t = el.get("type")
        if t == "node":
            raw_nodes[int(el["id"])] = (float(el["lat"]), float(el["lon"]))
        elif t == "way":
            nds = [int(nid) for nid in (el.get("nodes") or []) if int(nid) in raw_nodes]
            if len(nds) >= 2:
                ways.append(nds)

    # Derece hesabı: kavşaklar + uç noktalar her zaman tutulur; uzun düz segmentlerde şekil/yürüyüş hassasiyeti
    # için ara düğümler en az 35m aralıkla korunur (derece-2 sıkıştırma)
    degree: dict[int, int] = {}
    for nds in ways:
        degree[nds[0]] = degree.get(nds[0], 0) + 1
        degree[nds[-1]] = degree.get(nds[-1], 0) + 1
        for i in range(1, len(nds) - 1):
            degree[nds[i]] = degree.get(nds[i], 0) + 2

    kept_idx: dict[int, int] = {}
    nodes_out: list[list[int]] = []

    def _get_idx(osm_id: int) -> int:
        idx = kept_idx.get(osm_id)
        if idx is None:
            lat, lng = raw_nodes[osm_id]
            idx = len(nodes_out)
            kept_idx[osm_id] = idx
            nodes_out.append([int(round(lat * 1_000_000)), int(round(lng * 1_000_000))])
        return idx

    edges_set: dict[tuple[int, int], int] = {}

    for nds in ways:
        anchor = nds[0]
        acc_dist = 0.0
        for i in range(1, len(nds)):
            prev_n = nds[i - 1]
            cur_n = nds[i]
            lat1, lng1 = raw_nodes[prev_n]
            lat2, lng2 = raw_nodes[cur_n]
            acc_dist += haversine_m(lat1, lng1, lat2, lng2)

            is_endpoint = i == len(nds) - 1
            is_junction = degree.get(cur_n, 0) != 2
            if is_endpoint or is_junction or acc_dist >= 35.0:
                if cur_n != anchor:
                    u = _get_idx(anchor)
                    v = _get_idx(cur_n)
                    if u != v:
                        w = max(1, int(round(acc_dist)))
                        a, b = (u, v) if u < v else (v, u)
                        prev_w = edges_set.get((a, b))
                        if prev_w is None or w < prev_w:
                            edges_set[(a, b)] = w
                anchor = cur_n
                acc_dist = 0.0

    edges_out = [[u, v, w] for (u, v), w in edges_set.items()]
    return {
        "version": 1,
        "bbox": list(BBOX),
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
        f"Düğüm: {graph['node_count']} | Kenar: {graph['edge_count']}"
    )


if __name__ == "__main__":
    main()
