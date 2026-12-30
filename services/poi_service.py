"""
Kütahya Önemli Yerler (Okul, Cami, Hastane/ASM, Eczane, Emniyet, Kamu, Market, Park, Ulaşım)
çevrimdışı POI dizini ve gerçek sokak ağı yürüme mesafesi sorgulama servisi.
"""
from __future__ import annotations

import gzip
import json
import os
from typing import Any, Dict, List, Optional, Tuple

from services.walk_network import _dist_m_fast, get_kutahya_walk_graph

_DEFAULT_POI_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "assets", "kutahya_pois.json.gz"
)

POI_CATEGORY_META: Dict[str, Dict[str, str]] = {
    "okul": {"label": "Okul & Eğitim", "icon": "🏫", "color": "#3b82f6"},
    "cami": {"label": "Cami", "icon": "🕌", "color": "#10b981"},
    "saglik": {"label": "Hastane & ASM", "icon": "🏥", "color": "#ef4444"},
    "eczane": {"label": "Eczane", "icon": "💊", "color": "#f43f5e"},
    "guvenlik": {"label": "Emniyet & İtfaiye", "icon": "🚓", "color": "#6366f1"},
    "kamu": {"label": "Kamu Kurumu", "icon": "🏛", "color": "#a855f7"},
    "market": {"label": "Market & AVM", "icon": "🛒", "color": "#f59e0b"},
    "park": {"label": "Park & Spor", "icon": "🌳", "color": "#22c55e"},
    "ulasim": {"label": "Durak & İstasyon", "icon": "🚌", "color": "#06b6d4"},
}

_SUMMARY_CAT_ORDER = ["okul", "cami", "saglik", "eczane", "guvenlik", "market", "park", "ulasim", "kamu"]

_CACHED_POIS: Optional[List[Dict[str, Any]]] = None
_POI_TRIED = False


def load_pois(poi_path: str = _DEFAULT_POI_PATH) -> List[Dict[str, Any]]:
    global _CACHED_POIS, _POI_TRIED
    if _CACHED_POIS is not None and poi_path == _DEFAULT_POI_PATH:
        return _CACHED_POIS
    if _POI_TRIED and poi_path == _DEFAULT_POI_PATH:
        return []
    if poi_path == _DEFAULT_POI_PATH:
        _POI_TRIED = True
    if not os.path.exists(poi_path):
        return []
    try:
        if poi_path.endswith(".gz"):
            with gzip.open(poi_path, "rt", encoding="utf-8") as f:
                data = json.load(f)
        else:
            with open(poi_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        raw_list = data.get("pois") if isinstance(data, dict) else data
        pois = [p for p in (raw_list or []) if isinstance(p, dict) and p.get("cat") in POI_CATEGORY_META]
        if poi_path == _DEFAULT_POI_PATH:
            _CACHED_POIS = pois
        return pois
    except Exception:
        return []


def get_pois_payload(cats: Optional[List[str]] = None) -> Dict[str, Any]:
    pois = load_pois()
    if cats:
        allow = {c.strip() for c in cats if c.strip()}
        pois = [p for p in pois if p["cat"] in allow]
    return {
        "ok": True,
        "count": len(pois),
        "categories": POI_CATEGORY_META,
        "pois": pois,
    }


def find_nearby_pois(
    origin_lat: float,
    origin_lng: float,
    walk_graph: Any = None,
    max_walk_m: int = 1500,
    pois_override: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Seçilen koordinata göre her önemli yer kategorisindeki EN YAKIN noktayı
    (yerel sokak ağı kapsamındaysa gerçek yürüyüş mesafesiyle) döndürür.
    """
    pois = pois_override if pois_override is not None else load_pois()
    if not pois:
        return []

    with_straight: List[Tuple[int, float, Dict[str, Any]]] = []
    for idx, p in enumerate(pois):
        sd = _dist_m_fast(origin_lat, origin_lng, float(p["lat"]), float(p["lng"]))
        with_straight.append((idx, sd, p))

    wg = walk_graph if walk_graph is not None else get_kutahya_walk_graph()
    walk_dists: Dict[int, int] = {}
    if wg is not None:
        targets = [
            (idx, float(p["lat"]), float(p["lng"]))
            for idx, sd, p in with_straight
            if sd <= float(max_walk_m)
        ]
        if targets:
            wres = wg.compute_walk_zone(
                origin_lat,
                origin_lng,
                max_walk_m,
                targets=targets,
                skip_geometry=True,
            )
            if wres.get("in_coverage"):
                walk_dists = wres.get("distances") or {}

    best_by_cat: Dict[str, Dict[str, Any]] = {}
    for idx, sd, p in with_straight:
        cat = p["cat"]
        is_walk = idx in walk_dists
        dist_val = int(walk_dists[idx]) if is_walk else max(1, int(round(sd)))
        prev = best_by_cat.get(cat)
        # Yürüme mesafesi bilinenler her zaman yalnızca kuş uçuşu kalanlara göre öncelikli
        cand_key = (0 if is_walk else 1, dist_val)
        if prev is None or cand_key < (0 if prev["distance_is_walk"] else 1, prev["distance_m"]):
            meta = POI_CATEGORY_META[cat]
            best_by_cat[cat] = {
                "id": p.get("id") or f"poi:{idx}",
                "cat": cat,
                "label": meta["label"],
                "icon": meta["icon"],
                "name": p.get("name") or meta["label"],
                "lat": float(p["lat"]),
                "lng": float(p["lng"]),
                "distance_m": dist_val,
                "distance_is_walk": is_walk,
            }

    out: List[Dict[str, Any]] = []
    for cat in _SUMMARY_CAT_ORDER:
        item = best_by_cat.get(cat)
        if item:
            out.append(item)
    return out
